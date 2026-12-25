"""Material zones: one source geometry, calibrated derivation and separate safety channels."""
from dataclasses import dataclass, asdict, replace
import hashlib
import json
import math
import cv2
import numpy as np


class SafetyMask(np.ndarray):
    """Aggregate raster for existing consumers; exact semantic channels travel with it."""
    def __new__(cls, fixture, material, outside, zones):
        obj=np.maximum.reduce([fixture,material,outside]).view(cls)
        obj.fixture=fixture;obj.material=material;obj.outside=outside;obj.zones=zones
        return obj
    def __array_finalize__(self,other):
        if other is not None:self.__dict__.update(getattr(other,'__dict__',{}))
    def __reduce__(self):
        channels=[np.packbits(np.asarray(mask)>0).tobytes() for mask in (self.fixture,self.material,self.outside)]
        return restore_safety_mask,(self.shape,channels,self.zones)


def restore_safety_mask(shape,channels,zones):
    count=int(np.prod(shape))
    arrays=[np.unpackbits(np.frombuffer(bits,np.uint8),count=count).reshape(shape)*255 for bits in channels]
    return SafetyMask(*arrays,zones)



@dataclass
class Zone:
    id: str
    parent_stock_id: str
    source_kind: str
    source_revision: str
    label: str
    provenance: object
    enabled: bool
    margin_mm: float
    area_mm2: float
    contour_source_px: list


def settings(profile):
    s={'enabled':True,'extract_holes':False,'margin_mm':0.,'min_area_mm2':1.,'max_area_mm2':1000.,
       'min_size_mm':0.,'max_size_mm':100.,'disabled_ids':[],**profile.recognition.get('zones',{})}
    vals=[s[k] for k in ('margin_mm','min_area_mm2','max_area_mm2','min_size_mm','max_size_mm')]
    if not all(type(v) in (int,float) and math.isfinite(v) and v>=0 for v in vals):raise ValueError('Zone physical limits must be finite and nonnegative')
    if s['margin_mm']>100 or s['min_area_mm2']>s['max_area_mm2'] or s['min_size_mm']>s['max_size_mm']:raise ValueError('Zone limits/range')
    return s


def project_fixtures(raw,calibration,clamp):
    """Conservative endpoint hull over each pixel ray, matching the existing clamp owner."""
    lo=clamp.get('height_min_mm');hi=clamp.get('height_max_mm')
    if not clamp.get('height_known') or lo is None or hi is None or not np.isfinite([lo,hi]).all() or not 0<=lo<=hi:
        raise ValueError('Fixture height interval unavailable')
    if (lo or hi) and not calibration.camera_model:raise ValueError('Fixture height requires qualified camera model')
    result=np.zeros_like(raw)
    for contour in cv2.findContours(raw,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_NONE)[0]:
        common=np.concatenate([replace(calibration,stock_height_mm=z).transform(contour.reshape(-1,2)) for z in (lo,hi)])
        if calibration.purpose=='physical':
            for z in (lo,hi):replace(calibration,stock_height_mm=z).qualify_height(common)
        projected=calibration.transform(common,True)
        if not np.isfinite(projected).all() or np.max(np.abs(projected))>1e7:raise ValueError('Fixture projection outside bounds')
        cv2.fillConvexPoly(result,cv2.convexHull(np.rint(projected).astype(np.int32)),255)
    if calibration.camera_model:result=cv2.dilate(result,np.ones((5,5),np.uint8))
    return result


def stock_signature(pose):
    """Exact anchor binding. Loss or changed geometry deliberately requires reassignment."""
    return hashlib.sha256(json.dumps(asdict(pose),sort_keys=True).encode()).hexdigest()


def collect(profile,mask,fixture,vision_map=None,poses=()):
    """Zones are observed per revision. IDs never imply tracking across lost stocks."""
    s=settings(profile);zones=[];material=np.zeros_like(mask)
    source_revision=hashlib.sha256(mask.tobytes()+fixture.tobytes()+
        (vision_map.layers['exclusion'].tobytes() if vision_map is not None else b'')).hexdigest()
    candidates=[]
    if vision_map is not None:
        for obj in vision_map.document['objects']:
            if obj['role']=='exclusion':
                candidates.append((obj['id'],obj['parent_stock_id'],vision_map.object_masks[obj['id']],
                                   obj['label'],obj['provenance'],'source_image_px'))
    if s['extract_holes']:
        # Use actual holes of the observed stock colour mask, never renderer positions.
        contours,hierarchy=cv2.findContours(mask,cv2.RETR_CCOMP,cv2.CHAIN_APPROX_SIMPLE)
        if hierarchy is not None:
            expanded_fixture=cv2.dilate(fixture,np.ones((5,5),np.uint8))
            for i,c in enumerate(contours):
                parent=int(hierarchy[0,i,3])
                if parent<0:continue
                hole=np.zeros_like(mask);cv2.drawContours(hole,[c],-1,255,cv2.FILLED)
                # Reject any fixture-associated hole, including the raster boundary.
                if np.any((hole>0)&(expanded_fixture>0)):continue
                # The colour mask also contains rejected table/noise components.
                # A material zone must belong to exactly one detected stock.
                metric=profile.calibration.transform(c.reshape(-1,2))
                parents=[pose for pose in poses if all(cv2.pointPolygonTest(
                    np.asarray(pose.corners,np.float32),tuple(point),False)>=0 for point in metric)]
                if len(parents)!=1:continue
                candidates.append(('hole:'+str(i),parents[0].source_id or stock_signature(parents[0]),hole,
                                   'Контрастный участок','Цветовая маска','source_image_px'))
    manual=s.get('manual',[])
    if not isinstance(manual,list) or len(manual)>128:raise ValueError('Manual zone count/type')
    for entry in manual:
        parents=[pose for pose in poses if stock_signature(pose)==entry['parent_signature']]
        if len(parents)!=1:raise ValueError('Manual zone parent lost: '+str(entry.get('id')))
        pose=parents[0];polygon=np.asarray(entry['polygon_local_mm'],float)
        if polygon.ndim!=2 or polygon.shape[1]!=2 or not 3<=len(polygon)<=1024 or not np.isfinite(polygon).all():raise ValueError('Manual polygon requires bounded finite local_stock_mm vertices')
        t=math.radians(pose.angle);axes=np.array([[math.cos(t),math.sin(t)],[-math.sin(t),math.cos(t)]])
        world=polygon@axes+[pose.x,pose.y]
        hull=np.asarray(pose.corners,np.float32)
        if any(cv2.pointPolygonTest(hull,(float(x),float(y)),False)<0 for x,y in world):raise ValueError('Manual zone outside parent')
        pixel=profile.calibration.transform(world,True)
        if not np.isfinite(pixel).all() or np.any(pixel<0) or np.any(pixel>=mask.shape[1::-1]):raise ValueError('Manual zone outside source')
        raw=np.zeros_like(mask);cv2.fillPoly(raw,[np.rint(pixel).astype(np.int32)],255)
        candidates.append(('manual:'+str(entry['id']),entry['parent_signature'],raw,entry.get('label','Участок'),
                           {'kind':'manual','canonical':entry},'local_stock_mm'))
    for oid,parent,raw,label,origin,source_kind in candidates:
        cs=cv2.findContours(raw,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
        area=0.;largest=0.
        for c in cs:
            metric=profile.calibration.transform(c.reshape(-1,2)).astype(np.float32)
            area+=abs(cv2.contourArea(metric));largest=max(largest,max(cv2.minAreaRect(metric)[1]))
        if not s['min_area_mm2']<=area<=s['max_area_mm2'] or not s['min_size_mm']<=largest<=s['max_size_mm']:continue
        enabled=s['enabled'] and oid+'@'+source_revision not in s['disabled_ids']
        zone=Zone(oid,parent,source_kind,source_revision,label,origin,enabled,s['margin_mm'],area,
                  [c.reshape(-1,2).tolist() for c in cs])
        zones.append(asdict(zone))
        if enabled:
            derived=raw
            if s['margin_mm']:
                from .clamps import expanded_obstacles
                world=np.concatenate([profile.calibration.transform(c.reshape(-1,2)) for c in cs])
                derived=expanded_obstacles(np.column_stack([world,np.zeros(len(world))]),raw,profile.calibration,s['margin_mm'])
            material=np.maximum(material,derived)
    return material,zones


def geometry_digest(obstacle):
    h=hashlib.sha256(np.asarray(obstacle).tobytes())
    h.update(json.dumps(getattr(obstacle,'zones',[]),sort_keys=True,ensure_ascii=False).encode())
    return h.hexdigest()


def draw(image,obstacle,thickness=2):
    if not hasattr(obstacle,'material'):return
    active=obstacle.material>0
    image[active]=(image[active]*.7+np.array([220,20,220])*.3).astype(np.uint8)
    cs=cv2.findContours(obstacle.material,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
    cv2.drawContours(image,cs,-1,(230,80,230),thickness)
    for zone in obstacle.zones:
        contours=[np.asarray(c,np.int32) for c in zone['contour_source_px']]
        cv2.drawContours(image,contours,-1,(170,0,170) if zone['enabled'] else (130,130,130),thickness)
        if contours:
            x,y=contours[0][0];cv2.putText(image,'Z '+zone['id'].split(':')[-1],(int(x),int(y)),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,150,255),1)
