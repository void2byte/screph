from dataclasses import dataclass, asdict
import time
import hashlib
import json
import math
import cv2
import numpy as np

@dataclass
class Parameters:
    min_length: float = 30
    max_length: float = 130
    min_width: float = 15
    max_width: float = 90
    min_area: float = 450
    max_area: float = 12000
    min_aspect: float = 1.15
    max_aspect: float = 6
    max_angle: float = 90
    rectangularity: float = 0.92
    visible_boundary: float = 0.90
    hue_min: int = 5
    hue_max: int = 35
    saturation_min: int = 70
    saturation_max: int = 255
    value_min: int = 50
    value_max: int = 255
    min_noise_pixels: int = 30
    smoothing: int = 3
    dust_kernel: int = 3
    background_delta: int = 25

    def validate(self):
        d = asdict(self)
        if not all(math.isfinite(v) for v in d.values()):
            raise ValueError("Нечисловые параметры")
        for a,b in (("min_length","max_length"),("min_width","max_width"),
                    ("min_area","max_area"),("min_aspect","max_aspect"),
                    ("hue_min","hue_max"),("saturation_min","saturation_max"),("value_min","value_max")):
            if d[a] < 0 or d[a] > d[b]:
                raise ValueError("Неверный диапазон: " + a)
        if not 0 < self.rectangularity <= 1 or not 0 < self.visible_boundary <= 1:
            raise ValueError("Доля должна быть (0,1]")
        if not 0 <= self.max_angle <= 90 or not 0 <= self.hue_max <= 179:
            raise ValueError("Угол/HSV")
        if self.saturation_max > 255 or self.value_max > 255:
            raise ValueError("HSV <=255")
        if not 1 <= self.smoothing <= 31 or not 1 <= self.dust_kernel <= 31 or self.min_noise_pixels < 1:
            raise ValueError("Размер фильтра 1..31, площадь шума >=1")
        return self

@dataclass
class Pose:
    x: float
    y: float
    angle: float
    length: float
    width: float
    corners: list
    source_id: str = ""

@dataclass
class Observation:
    candidates: list
    reasons: list
    mask: object
    timestamp: float
    sequence: int
    revision: str
    obstacle_mask: object = None
    usable_mask: object = None
    clamp_diagnostics: object = None

def revision(profile, params):
    data=profile.to_dict();data.pop("nesting",None) # CAM authoring does not change camera evidence
    return hashlib.sha256(json.dumps([data, asdict(params)], sort_keys=True).encode()).hexdigest()

def _visible_edges(corners,distance,dx,dy):
    t=np.linspace(0,1,80)[None,:,None]
    points=np.rint(corners[:,None,:]*(1-t)+np.roll(corners,-1,axis=0)[:,None,:]*t).astype(int)
    x=points[:,:,0]-dx;y=points[:,:,1]-dy
    visible=(x>=0)&(x<distance.shape[1])&(y>=0)&(y<distance.shape[0])
    visible[visible]=distance[y[visible],x[visible]]<=3
    return visible

def detect(frame, profile, params, sequence=0, timestamp=None, background=None, supplied_mask=None, vision_map=None):
    params.validate()
    profile.validate()
    if frame is None or frame.ndim != 3 or list(frame.shape[1::-1]) != profile.calibration.image_size:
        raise ValueError("Разрешение кадра не соответствует калибровке")
    h = profile.calibration.matrix()
    blur = int(params.smoothing) | 1
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (int(params.hue_min), int(params.saturation_min), int(params.value_min)),
                      (int(params.hue_max), int(params.saturation_max), int(params.value_max)))
    from .clamps import segment
    if vision_map is not None:
        from .screph_bridge import frame_hash
        identity=vision_map.document["identity"]
        if not vision_map.document["ready"] or identity["sequence"]!=sequence or identity["frame_digest"]!=frame_hash(frame):
            raise ValueError("Vision map source/readiness mismatch")
        if timestamp is None or abs(timestamp-identity["captured_ns"]/1e9)>1e-6:
            raise ValueError("Vision map capture clock mismatch")
        supplied_mask=vision_map.layers["stock"]
        from .exclusion_zones import project_fixtures
        obstacles=project_fixtures(vision_map.layers["fixture"],profile.calibration,profile.clamp)
        clamp_diagnostics={"source":"vision_map","ports":vision_map.document["ports"]}
    else:
        obstacles,clamp_diagnostics=segment(frame,profile.calibration,profile.clamp)
    if supplied_mask is not None:
        if supplied_mask.shape != mask.shape or supplied_mask.dtype != np.uint8:
            raise ValueError("Screph mask shape/dtype")
        mask=supplied_mask.copy()
    # Material exclusions are NOT missing outer stock boundary evidence.
    # Only fixture occlusion cuts the stock detection mask; all safety consumers still see zones.
    detection_obstacles=vision_map.layers["fixture"] if vision_map is not None else obstacles
    mask[detection_obstacles>0]=0
    if background is not None and supplied_mask is None:
        if background.shape != frame.shape:
            raise ValueError("Фон другого разрешения")
        changed = np.max(cv2.absdiff(frame, background), axis=2) >= params.background_delta
        mask[~changed] = 0
    if blur > 1:
        mask = cv2.medianBlur(mask, blur)
    k = int(params.dust_kernel) | 1
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((k,k), np.uint8))
    allowed = np.zeros(mask.shape, np.uint8)
    def poly(box):
        x,y,X,Y=box
        return np.round(profile.calibration.transform([[x,y],[X,y],[X,Y],[x,Y]], True)).astype(np.int32)
    cv2.fillPoly(allowed, [poly(profile.table_mm)], 255)
    calibrated=np.zeros_like(allowed)
    hull=cv2.convexHull(np.asarray(profile.calibration.pixel_points,np.float32)).astype(np.int32)
    cv2.fillPoly(calibrated,[hull],255)
    allowed=cv2.bitwise_and(allowed,calibrated)
    if vision_map is not None:
        allowed=cv2.bitwise_and(allowed,vision_map.layers["work_area"])
    for box in profile.exclusions_mm:
        cv2.fillPoly(allowed, [poly(box)], 0)
    mask = cv2.bitwise_and(mask, allowed)
    contour_sources=[]
    if vision_map is not None:
        for obj in vision_map.document["objects"]:
            if obj["role"]!="stock":continue
            component=cv2.bitwise_and(vision_map.object_masks[obj["id"]],allowed)
            component[detection_obstacles>0]=0
            if blur>1:component=cv2.medianBlur(component,blur)
            component=cv2.morphologyEx(component,cv2.MORPH_OPEN,np.ones((k,k),np.uint8))
            cs=cv2.findContours(component,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
            contour_sources.extend((c,obj["id"]) for c in cs)
    else:
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        contour_sources=[(c,"") for c in contours]
    candidates, reasons = [], []
    safe_distance=cv2.distanceTransform(allowed,cv2.DIST_L2,3)
    for c,source_id in contour_sources:
        if cv2.contourArea(c) < params.min_noise_pixels:
            reasons.append("Пыль/малый компонент")
            continue
        metric = profile.calibration.transform(c.reshape(-1,2)).astype(np.float32).reshape(-1,1,2)
        rect = cv2.minAreaRect(metric)
        (cx,cy),(a,b),ang=rect
        if a < b:
            a,b=b,a
            ang += 90
        ang = (ang + 90) % 180 - 90
        area=abs(cv2.contourArea(metric))
        reject=[]
        cp=c.reshape(-1,2)
        if (np.any(cp[:,0]<=2) or np.any(cp[:,1]<=2) or np.any(cp[:,0]>=mask.shape[1]-3)
                or np.any(cp[:,1]>=mask.shape[0]-3) or np.any(safe_distance[cp[:,1],cp[:,0]]<=2)):
            reject.append("контур касается края ROI/кадра/прижима")
        if not params.min_length <= a <= params.max_length: reject.append("длина")
        if not params.min_width <= b <= params.max_width: reject.append("ширина")
        if not params.min_area <= area <= params.max_area: reject.append("площадь")
        if b <= 0 or not params.min_aspect <= a/max(b,1e-9) <= params.max_aspect: reject.append("пропорции")
        if abs(ang) > params.max_angle: reject.append("угол")
        fitted=np.zeros_like(mask)
        pixel_box=np.rint(profile.calibration.transform(cv2.boxPoints(rect),True)).astype(np.int32)
        cv2.fillConvexPoly(fitted,pixel_box,255)
        occluded=(fitted>0)&(detection_obstacles>0)
        fraction=float(np.count_nonzero(occluded)/max(1,np.count_nonzero(fitted)))
        if fraction>profile.clamp.get("max_occlusion",.20):reject.append("слишком сильное перекрытие крепежом")
        coverage=area/max(a*b,1e-9)+fraction
        if a*b <= 0 or coverage < params.rectangularity: reject.append("прямоугольность")
        corners=cv2.boxPoints(rect)
        for x,y,X,Y in profile.exclusions_mm:
            box=np.array([[x,y],[X,y],[X,Y],[x,Y]],np.float32)
            overlap,_=cv2.intersectConvexConvex(corners.astype(np.float32),box)
            if overlap>1e-5:
                reject.append("прямоугольник перекрывает исключённую зону")
                break
        pixel_corners=profile.calibration.transform(corners, True)
        # Require observed contour near each expected boundary; no inference through a clamp.
        # Only distances <=3 pixels are queried. A five-pixel halo preserves
        # the full-image threshold result, including contours at frame edges.
        bx,by,bw,bh=cv2.boundingRect(c)
        dx=max(0,bx-5);dy=max(0,by-5)
        ex=min(mask.shape[1],bx+bw+5);ey=min(mask.shape[0],by+bh+5)
        contour_mask=np.zeros((ey-dy,ex-dx),np.uint8)
        cv2.drawContours(contour_mask,[c-[dx,dy]],-1,255,1)
        distance=cv2.distanceTransform(255-contour_mask,cv2.DIST_L2,3)
        samples=_visible_edges(pixel_corners,distance,dx,dy)
        edge_fractions=samples.mean(axis=1)
        if np.mean(samples) < params.visible_boundary or min(edge_fractions)<profile.clamp.get("min_edge_fraction",.50): reject.append("граница закрыта/обрезана")
        if reject:
            reasons.append("Отказ: "+", ".join(reject))
            continue
        theta=math.radians(ang + (180 if profile.flip_180 else 0))
        if profile.origin=="corner":
            cx -= math.cos(theta)*a/2 - math.sin(theta)*b/2
            cy -= math.sin(theta)*a/2 + math.cos(theta)*b/2
        candidates.append(Pose(float(cx),float(cy),float(math.degrees(theta)),float(a),float(b),corners.tolist(),source_id))
    if not candidates: reasons.append("Заготовка не найдена")
    # Multiple same-class stocks are valid; temporal association is owned by Batch.
    from collections import Counter
    reasons = [f"{reason} (×{count})" if count > 1 else reason for reason,count in Counter(reasons).items()]
    from .exclusion_zones import collect,SafetyMask
    material,zones=collect(profile,mask,obstacles,vision_map,candidates)
    obstacles=SafetyMask(obstacles,material,255-allowed,zones)
    usable=np.zeros_like(mask)
    for pose in candidates:
        box=np.rint(profile.calibration.transform(pose.corners,True)).astype(np.int32)
        cv2.fillConvexPoly(usable,box,255)
    usable=cv2.bitwise_and(cv2.bitwise_and(usable,allowed),255-obstacles)
    obs=Observation(candidates,reasons,mask,time.monotonic() if timestamp is None else timestamp,
                    sequence,revision(profile,params),obstacles,usable,clamp_diagnostics)
    obs.vision_map=vision_map
    return obs

class PoseGate:
    """Distinct fresh frames only; config changes, losses and movement invalidate immediately."""
    def __init__(self, frames=4, max_age=0.8):
        self.frames=frames
        self.max_age=max_age
        self.reset()

    def reset(self):
        self.last=None
        self.count=0
        self.confirmed=None
        self.anchor=None

    def update(self, obs, now=None):
        now=time.monotonic() if now is None else now
        if len(obs.candidates)!=1 or not 0 <= now-obs.timestamp <= self.max_age:
            self.reset()
            return False
        pose=obs.candidates[0]
        compatible=False
        if self.last is not None:
            prev=self.last
            if obs.sequence <= prev.sequence or obs.timestamp <= prev.timestamp:
                self.reset()
                return False
            p=prev.candidates[0]
            # 180-degree aliases must NOT silently preserve operator orientation.
            delta=abs(pose.angle-p.angle)
            compatible=(obs.revision==prev.revision and obs.timestamp-prev.timestamp <= self.max_age
                        and math.hypot(pose.x-p.x,pose.y-p.y)<0.5 and delta<0.5
                        and abs(pose.length-p.length)<0.5 and abs(pose.width-p.width)<0.5)
        if compatible and self.anchor is not None:
            p=self.anchor
            compatible=(math.hypot(pose.x-p.x,pose.y-p.y)<0.5
                        and abs(pose.angle-p.angle)<0.5
                        and abs(pose.length-p.length)<0.5 and abs(pose.width-p.width)<0.5)
        if not compatible:
            self.anchor=pose
        self.count=self.count+1 if compatible else 1
        self.last=obs
        self.confirmed=pose if self.count>=self.frames else None
        return self.confirmed is not None

    def require(self, rev, now=None):
        now=time.monotonic() if now is None else now
        if self.last is not None and (self.last.revision!=rev or not 0<=now-self.last.timestamp<=self.max_age):
            self.reset()
        if self.confirmed is None:
            raise ValueError("Нет свежей подтверждённой позы")
        return self.confirmed

def synthetic(center=(100,75), angle=17, size=(80,40), noise=0, second=False, seed=1):
    rng=np.random.default_rng(seed)
    frame=np.full((600,800,3),35,np.uint8)
    def rectangle(c):
        # independent analytic world->pixel, no detector geometry reused
        t=math.radians(angle)
        points=[]
        for x,y in [(-size[0]/2,-size[1]/2),(size[0]/2,-size[1]/2),
                    (size[0]/2,size[1]/2),(-size[0]/2,size[1]/2)]:
            X=c[0]+x*math.cos(t)-y*math.sin(t)
            Y=c[1]+x*math.sin(t)+y*math.cos(t)
            points.append([round(X*4),round((150-Y)*4)])
        cv2.fillPoly(frame,[np.array(points,np.int32)],(30,150,230))
    rectangle(center)
    if second: rectangle((35,125))
    for _ in range(noise):
        x,y=rng.integers([0,0],[800,600])
        cv2.circle(frame,(int(x),int(y)),1,(30,150,230),-1)
    return frame
