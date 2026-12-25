"""Typed CV consumer. Masks in source_image_px are the sole authoritative geometry.
No inference of role from port names, ndarray shape, preview colour or labels.
"""
import json
import math
from dataclasses import dataclass
import cv2
import numpy as np
from .screph_bridge import to_mask, frame_hash

ROLES=("work_area","stock","fixture","exclusion")
AREA_KINDS=("mask","instance_mask","contours","elements","detections")
DIAGNOSTIC_KINDS=("image","values","scalar","text","points","keypoints")
MAX_PIXELS=8_000_000

def capabilities(outputs,bindings):
    """Inspection only; never imports or executes the selected package."""
    rows=[]
    if len(outputs)>128:raise ValueError("Output count limit")
    keys=set()
    for p in outputs:
        key=p["key"]
        if key in keys:raise ValueError("Duplicate output key")
        keys.add(key)
        b=bindings.get(key,{})
        role=b.get("role")
        kind=p["kind"];reason=""
        if role is not None and role not in ROLES:raise ValueError("Unknown semantic role")
        if kind not in AREA_KINDS+DIAGNOSTIC_KINDS:
            status="Не поддерживается";reason="Нет адаптера для kind="+kind+"; экспортируйте typed mask/geometry/values"
        elif role and kind not in AREA_KINDS:
            status="Не поддерживается";reason="Диагностический выход не задаёт площадь; выберите геометрический порт"
        elif role and (p.get("coordinate_space") not in ("base_roi","source_image_px") or p.get("units","px")!="px"):
            status="Не поддерживается";reason="Нужно явное отображение в base_roi/source_image_px, px"
        elif role and kind=="detections" and b.get("policy")!="bbox_area":
            status="Не поддерживается";reason="BBox не точная граница: явно выберите policy=bbox_area"
        elif role and kind=="contours" and not b.get("closed"):
            status="Не поддерживается";reason="Contours require explicit closed=true binding"
        else:status="Используется" if role else "Просмотр" if kind in DIAGNOSTIC_KINDS else "Не назначен"
        rows.append(dict(key=key,kind=kind,coordinate_space=p.get("coordinate_space"),
                         units=p.get("units","px"),role=role,status=status,reason=reason))
    if set(bindings)-keys:raise ValueError("Binding refers to undeclared port")
    return rows

def diagnostic(value,depth=0):
    """Bounded typed numbers stay diagnostics; never infer images or heights."""
    if depth>12:raise ValueError("Diagnostic nesting")
    if isinstance(value,np.ndarray):
        if value.dtype.kind not in "biuf" or value.size>1024 or not np.isfinite(value).all():
            raise ValueError("Diagnostic ndarray requires <=1024 finite numeric values")
        return {"type":"ndarray","dtype":str(value.dtype),"shape":list(value.shape),"data":value.tolist()}
    if isinstance(value,dict):
        if len(value)>1024:raise ValueError("Diagnostic record budget")
        return {k:diagnostic(v,depth+1) for k,v in value.items()}
    if isinstance(value,(list,tuple)):
        if len(value)>1024:raise ValueError("Diagnostic list budget")
        return [diagnostic(v,depth+1) for v in value]
    if isinstance(value,np.generic):value=value.item()
    return value


def _points(value,w,h):
    a=np.asarray(value)
    if a.size>100_000 or a.ndim not in (2,3) or a.shape[-1]!=2:
        raise ValueError("Polygon shape/vertex budget")
    a=a.reshape(-1,2)
    if len(a)<3 or not np.issubdtype(a.dtype,np.number) or not np.isfinite(a).all():
        raise ValueError("Polygon requires >=3 finite vertices")
    if np.any(a<0) or np.any(a>=[w,h]):raise ValueError("Geometry outside ROI")
    return np.rint(a).astype(np.int32)

def geometry_mask(bundle,key,size,binding):
    if len(size)!=2 or any(type(v) is not int or v<=0 for v in size) or size[0]*size[1]>MAX_PIXELS:
        raise ValueError('Source allocation budget')
    p=bundle["ports"][key];kind=p["kind"]
    if p.get("state") not in ("present","empty"):raise ValueError("Port unavailable: "+str(p.get("state")))
    if p.get("coordinate_space")=="source_image_px":
        if list(p.get("roi_offset",[]))!=[0,0]:raise ValueError("Full-frame offset must be zero")
        bundle={**bundle,"source":{**bundle["source"],"roi":[0,0,*size]},
                "ports":{key:{**p,"coordinate_space":"base_roi"}}}
        p=bundle["ports"][key]
    if p.get("coordinate_space")!="base_roi" or p.get("units")!="px":raise ValueError("No coordinate conversion")
    roi=bundle["source"]["roi"]
    if len(roi)!=4 or any(type(v) is not int for v in roi):raise ValueError("ROI integers")
    x,y,w,h=roi
    if min(x,y)<0 or min(w,h)<=0 or x+w>size[0] or y+h>size[1]:raise ValueError("ROI bounds")
    if list(p.get("roi_offset",[]))!=[x,y] or list(bundle["source"]["shape"][:2])!=[size[1],size[0]]:
        raise ValueError("ROI offset/source shape")
    if kind=="mask":
        a=p["value"]
        if not isinstance(a,np.ndarray) or a.dtype!=np.uint8 or a.shape!=(h,w) or cv2.countNonZero(cv2.inRange(a,1,254))!=0:
            raise ValueError("Binary mask must be uint8, ROI shape, values 0/255")
        return to_mask(bundle,key,size)
    if kind=="instance_mask":
        a=p["value"]
        if not isinstance(a,np.ndarray) or a.dtype not in (np.uint16,np.int32) or a.shape!=(h,w) or np.any(a<0):
            raise ValueError("Instance mask requires nonnegative uint16/int32 ROI labels")
        if len(np.unique(a))>1025:raise ValueError("Instance count")
        local=(a>0).astype(np.uint8)*255
    elif kind=="contours":
        if not binding.get("closed"):raise ValueError("Contours require explicit closed=true binding")
        return to_mask(bundle,key,size)
    else:
        value=p["value"]
        if not isinstance(value,(list,tuple)) or len(value)>1024:raise ValueError("Geometry record budget/type")
        local=np.zeros((h,w),np.uint8)
        for record in value:
            if not isinstance(record,dict):raise ValueError("Geometry record must be typed")
            fmt=record.get("geometry_format");data=record.get("data")
            if kind=="detections":
                if binding.get("policy")!="bbox_area":raise ValueError("BBox policy required")
                fmt="rect_xywh";data=record["bbox"]
                if record.get("bbox_format")=="xyxy":
                    a,b,c,d=data;data=[a,b,c-a,d-b]
                elif record.get("bbox_format")!="xywh":raise ValueError("Explicit bbox_format required")
            if fmt=="polygon":points=_points(data,w,h)
            elif fmt=="rect_xywh":
                a=np.asarray(data,float)
                if a.shape!=(4,) or not np.isfinite(a).all() or min(a[2:])<=0:raise ValueError("rect_xywh")
                xx,yy,ww,hh=a
                points=_points([[xx,yy],[xx+ww,yy],[xx+ww,yy+hh],[xx,yy+hh]],w,h)
            elif fmt=="rotated_rect":
                center,axes,angle=data
                if len(center)!=2 or len(axes)!=2 or not np.isfinite([*center,*axes,angle]).all() or min(axes)<=0:raise ValueError("rotated_rect")
                points=_points(cv2.boxPoints((tuple(center),tuple(axes),angle)),w,h)
            elif fmt in ("circles","ellipses"):
                shapes=np.asarray(data,float) if fmt=="circles" else data
                if fmt=="circles":
                    if shapes.ndim==3 and shapes.shape[0]==1:shapes=shapes[0]
                    if shapes.ndim!=2 or shapes.shape[1] not in (3,4):raise ValueError("circles Nx3/4")
                if len(shapes)>1024:raise ValueError("Shape count")
                for item in shapes:
                    if fmt=="circles":
                        xx,yy,rr=item[:3];axes=(rr,rr);angle=0.;center=(xx,yy)
                    else:
                        center,size_axes,angle=item;axes=np.asarray(size_axes,float)/2
                    if not np.isfinite([*center,*axes,angle]).all() or min(axes)<=0:raise ValueError("Ellipse/circle numbers")
                    # Polygon approximation explicitly bounded and validated before rasterization.
                    t=np.linspace(0,2*np.pi,257)[:-1];a=np.deg2rad(angle)
                    q=np.column_stack([np.cos(t)*axes[0],np.sin(t)*axes[1]])
                    q=q@np.array([[np.cos(a),np.sin(a)],[-np.sin(a),np.cos(a)]])+center
                    cv2.fillPoly(local,[_points(q,w,h)],255)
                continue
            else:raise ValueError("Geometry "+str(fmt)+" is diagnostic, not an area")
            cv2.fillPoly(local,[points],255)
    if p["state"]=="empty" and local.any():raise ValueError("Empty state contradiction")
    out=np.zeros((size[1],size[0]),np.uint8);out[y:y+h,x:x+w]=local
    return out

@dataclass
class VisionMap:
    document: dict
    layers: dict
    object_masks: dict = None

    def __getstate__(self):
        # Private Capture IPC: preserve every authoritative bit while avoiding
        # repeated zlib scans of full-frame zero backgrounds for each object.
        packed={}
        for key,mask in (self.object_masks or {}).items():
            x,y,w,h=cv2.boundingRect(mask)
            packed[key]=(x,y,w,h,np.packbits(mask[y:y+h,x:x+w]>0).tobytes())
        return self.document,{key:np.packbits(mask>0).tobytes() for key,mask in self.layers.items()},packed

    def __setstate__(self,state):
        self.document,layers,packed=state;self.object_masks={}
        shape=self.document['identity']['shape'][:2];count=int(np.prod(shape))
        self.layers={key:np.unpackbits(np.frombuffer(bits,np.uint8),count=count).reshape(shape)*255 for key,bits in layers.items()}
        for key,(x,y,w,h,bits) in packed.items():
            mask=np.zeros(shape,np.uint8)
            if w and h:mask[y:y+h,x:x+w]=np.unpackbits(np.frombuffer(bits,np.uint8),count=w*h).reshape(h,w)*255
            self.object_masks[key]=mask


def adapt(bundle,outputs,bindings,identity,frame,required=ROLES):
    if frame.dtype!=np.uint8 or frame.ndim!=3 or frame.shape[2]!=3 or frame.shape[0]*frame.shape[1]>MAX_PIXELS:
        raise ValueError("Input must be bounded uint8 HxWx3 BGR")
    if identity["frame_digest"]!=frame_hash(frame) or identity["shape"]!=list(frame.shape):
        raise ValueError("Source identity mismatch")
    if bundle.get("schema_version")!="1.0.0" or bundle.get("source",{}).get("shape")!=list(frame.shape):
        raise ValueError("Bundle/source contract")
    rows=capabilities(outputs,bindings);layers={};diagnostics={};errors={};objects=[];object_masks={};object_bytes=0
    declared={p["key"]:p for p in outputs}
    if set(bundle["ports"])-set(declared):raise ValueError("Undeclared output")
    for row in rows:
        key=row["key"];p=bundle["ports"].get(key);role=row["role"]
        try:
            if p is None:raise ValueError("Missing port")
            if p.get("state") not in ("present","empty"):
                raise ValueError(p.get("reason","Port unavailable: "+str(p.get("state"))))
            if p["kind"]!=declared[key]["kind"]:raise ValueError("Actual kind differs from manifest")
            if p.get("coordinate_space")!=declared[key].get("coordinate_space"):raise ValueError("Actual coordinate space differs from manifest")
            if row["status"]=="Не поддерживается":raise ValueError(row["reason"])
            if role:
                mask=geometry_mask(bundle,key,list(frame.shape[1::-1]),bindings[key])
                # Explicit labels retain their identities even at a shared boundary.
                parts=[]
                if p["kind"]=="instance_mask":
                    for label in np.unique(p["value"]):
                        if label==0:continue
                        pp={**p,"kind":"mask","value":(p["value"]==label).astype(np.uint8)*255}
                        bb={**bundle,"ports":{key:pp}}
                        parts.append((int(label),geometry_mask(bb,key,list(frame.shape[1::-1]),bindings[key])))
                else:
                    count,labels,stats,_=cv2.connectedComponentsWithStats(mask,8)
                    if count>1025:raise ValueError("Object count limit")
                    # Compare only the component's measured extent. The public
                    # mask remains full-size and exact, including interior holes.
                    for i in range(1,count):
                        x,y,w,h=stats[i,:4]
                        part=np.zeros_like(mask)
                        part[y:y+h,x:x+w]=(labels[y:y+h,x:x+w]==i).astype(np.uint8)*255
                        parts.append((i,part))
                if len(objects)+len(parts)>1024 or object_bytes+len(parts)*mask.nbytes>64*1024*1024:
                    raise ValueError("Object geometry budget")
                for component,part in parts:
                    oid=(role+":"+key+":"+str(component) if p['kind']=='instance_mask'
                         else role+":"+str(1+sum(o['role']==role for o in objects)))
                    object_masks[oid]=part;object_bytes+=part.nbytes
                    objects.append({"id":oid,"role":role,"component":component,"parent_stock_id":None,
                        "label":bindings[key].get("label",role),"provenance":[key],
                        "instance_label":component if p["kind"]=="instance_mask" else None})
                if role=='work_area':
                    layers[role]=cv2.bitwise_and(layers.get(role,np.full(frame.shape[:2],255,np.uint8)),mask)
                else:
                    layers[role]=cv2.bitwise_or(layers.get(role,np.zeros(frame.shape[:2],np.uint8)),mask)
            elif p["kind"] in ("values","scalar","text"):
                if p.get("state") not in ("present","empty"):raise ValueError("Unavailable diagnostic")
                if "value" not in p:raise ValueError("Missing diagnostic value field")
                value=diagnostic(p["value"])
                raw=json.dumps(value,allow_nan=False,ensure_ascii=False)
                if len(raw.encode())>16384:raise ValueError("Diagnostic budget")
                diagnostics[key]={"state":p["state"],"value":value}
            elif row["status"]=="Просмотр":
                diagnostics[key]={'state':p['state'],'view':'processing_inspector'}
            row["payload_status"]=p.get("state")
        except (ValueError,TypeError,KeyError,OverflowError) as e:
            errors[key]=str(e);row["payload_status"]="error";row["reason"]=str(e)
    missing=[r for r in required if r not in layers]
    # A failed bound port cannot be masked by another valid port with the same role.
    ready=not missing and not any(bindings.get(k,{}).get("role") in required for k in errors)
    # Geometry determines the parent, independently of labels. Stock colour holes
    # do not remove its outer silhouette. Reject partial or multiple containment.
    stocks={}
    for obj in objects:
        if obj["role"]=="stock":
            silhouette=np.zeros(frame.shape[:2],np.uint8)
            cs=cv2.findContours(object_masks[obj["id"]],cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
            cv2.drawContours(silhouette,cs,-1,255,cv2.FILLED)
            stocks[obj["id"]]=silhouette
    occupied=np.zeros(frame.shape[:2],np.uint8)
    for oid,stock in stocks.items():
        if np.any((stock>0)&(occupied>0)):
            ready=False;errors[oid]="Overlapping stock descriptions: select distinct instances or one authoritative output"
        occupied=cv2.bitwise_or(occupied,stock)
    for obj in objects:
        if obj["role"]=="exclusion":
            zone=object_masks[obj["id"]]>0
            parents=[oid for oid,stock in stocks.items() if np.any(stock[zone]) and np.all(stock[zone]>0)]
            overlaps=[oid for oid,stock in stocks.items() if np.any(stock[zone])]
            if len(parents)!=1 or len(overlaps)!=1:
                ready=False;errors[obj["id"]]="Exclusion must be contained in exactly one stock"
            else:obj["parent_stock_id"]=parents[0]
    doc={"schema":"cncvision.vision-map.v1","identity":dict(identity),"coordinate_space":"source_image_px",
         "units":"px","geometry":"object_masks; work_area is intersection, other role layers are unions","objects":objects,"ports":rows,"diagnostics":diagnostics,
         "errors":errors,"missing_roles":missing,"ready":ready}
    return VisionMap(doc,layers,object_masks)
