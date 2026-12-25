"""Rigid local placement, conservative full-path checks and bounded cancellable search."""
import hashlib
import json
import math
from dataclasses import asdict
from types import SimpleNamespace
import cv2
import numpy as np
from .toolpath import validate_placement
from .ncstudio import export_nc, parse_nc
from .accuracy import estimate, require_accuracy
from .clamps import path_clear

class RigidPath:
    """Exact rigid geometry for search; serialize/reparse only accepted candidates.

    Motion kinds and arc subdivision come from the already validated source.
    No projection or raster is approximated by translation.
    """
    def __init__(self,path,local):
        from .toolpath import transform
        self.original=path;self.pose=SimpleNamespace(x=local[0],y=local[1],angle=local[2])
        self.points=transform(path.points,self.pose)
        self._motion_kinds=motion_kinds(path)
        self.segments=[]
        for seg in path.segments:
            row={**seg, "start":transform([seg["start"]],self.pose)[0],
                 "end":transform([seg["end"]],self.pose)[0]}
            if "center" in seg:row["center"]=transform([[*seg["center"],0]],self.pose)[0][:2]
            self.segments.append(row)
    def transformed(self,pose):
        from .toolpath import transform
        return transform(self.points,pose)
    @property
    def source(self):
        return export_nc(self.original,self.pose,0,True).replace("G54\n","G91.1\n")

def placed(path, local):
    if tuple(local)==(0,0,0):return path
    return RigidPath(path,local)


def clearance(profile,pose,path,radius,margin):
    if not all(math.isfinite(v) and v>=0 for v in (radius,margin)):
        raise ValueError("Радиус и запас должны быть конечными и >=0")
    error=estimate(profile,pose,path)["estimated_mm"]
    if error is None: raise ValueError("Нет оценки погрешности: размещение запрещено")
    return radius+margin+error

def check(path,pose,profile,obstacle,radius,margin):
    r=clearance(profile,pose,path,radius,margin)
    points=validate_placement(path,pose,profile,r)
    if not path_clear(points,np.maximum(obstacle.fixture,obstacle.outside) if hasattr(obstacle,"fixture") else obstacle,profile.calibration,r):
        raise ValueError("Крепёж/зоны исключения: радиус + запас + оценка погрешности")
    if hasattr(obstacle,"material") or profile.recognition.get("mode")=="processor":
        # Filled product interior is checked, not only the tool centre line.
        from .nesting import footprint_roi,overlaps_roi
        if overlaps_roi(footprint_roi(path,pose,profile,obstacle.shape,r,convex=False),np.asarray(obstacle)):
            raise ValueError("Заполненная площадь изделия пересекает зону исключения/крепёж")
    return points

def fingerprint(path,pose,profile,obstacle,radius,margin,step,angles):
    h=hashlib.sha256(json.dumps([path.source,asdict(pose),profile.to_dict(),
                               radius,margin,step,angles],sort_keys=True).encode())
    if obstacle is not None:h.update(obstacle.tobytes())
    return h.hexdigest()


def stability_reserve(pose):
    # Full accepted PoseGate translation, angular lever arm and size budget.
    return .5 + math.hypot(pose.length,pose.width)*math.sin(math.radians(.5)) + .5

def fixed_path(path,frozen,fresh):
    """Represent the frozen world trajectory in the fresh stock frame."""
    t=math.radians(fresh.angle)
    delta=np.array([frozen.x-fresh.x,frozen.y-fresh.y])
    local=delta @ np.array([[math.cos(t),-math.sin(t)],[math.sin(t),math.cos(t)]])
    return placed(path,(*local,frozen.angle-fresh.angle))


def check_fixed(path,frozen,fresh,profile,obstacle,radius,margin):
    """Check the SAME world trajectory against newly observed stock and fixtures."""
    return check(fixed_path(path,frozen,fresh),fresh,profile,obstacle,radius,margin+stability_reserve(frozen))
def search(path,pose,profile,obstacle,radius,margin,step,angles,cancel,limit=5000,accept=None,prefer_zero=True,candidate_rank=None,rank_ceiling=None):
    """Rank stock corners by table-zero distance, then minimize two-edge slack.

    Finite rigid candidates only; no nesting, scaling or clipping.
    """
    if not math.isfinite(step) or step<1:raise ValueError("Шаг поиска >=1 мм")
    if not 1<=len(angles)<=73 or not all(math.isfinite(a) for a in angles):
        from PySide6.QtCore import QCoreApplication
        raise ValueError(QCoreApplication.translate("Placement","Укажите от 1 до 73 конечных разрешённых углов"))
    # validate_placement uses strict polygon containment: reserve a numerical interior.
    t=math.radians(pose.angle)
    axes=np.array([[math.cos(t),-math.sin(t)],[math.sin(t),math.cos(t)]])
    blank=(np.asarray(pose.corners)-[pose.x,pose.y])@axes
    # Accuracy includes angular lever arm about the local origin. Bound it for ALL
    # translations inside this stock, rather than underestimate from the source near zero.
    import copy
    envelope=copy.copy(path)
    envelope.points=np.column_stack([blank,np.zeros(4)]).tolist()
    gap=max(clearance(profile,pose,path,radius,margin),
            clearance(profile,pose,envelope,radius,margin))+.03
    candidates=[]
    # Grid spans both blank and original path offset, no scaling or clipping.
    for angle in angles:
        if cancel.is_set():return {"status":"cancelled","tested":0}
        rotated=placed(path,(0,0,angle))
        p=np.asarray(rotated.points)[:,:2]
        # Blank coordinates relative to selected origin (center OR corner).
        t=math.radians(pose.angle)
        axes=np.array([[math.cos(t),-math.sin(t)],[math.sin(t),math.cos(t)]])
        blank=(np.asarray(pose.corners)-[pose.x,pose.y])@axes
        lo=blank.min(0)+gap-p.min(0); hi=blank.max(0)-gap-p.max(0)
        if np.any(lo>hi):continue
        # Bound counts BEFORE allocating grid arrays, including pathological project dimensions.
        nx=int(math.floor((hi[0]-lo[0])/step+1e-9))+1
        ny=int(math.floor((hi[1]-lo[1])/step+1e-9))+1
        if nx*ny>20000 or len(candidates)+nx*ny>20000:raise ValueError("Слишком мелкий шаг: увеличьте шаг поиска")
        xs=np.unique(np.r_[lo[0]+np.arange(nx)*step,hi[0]])
        ys=np.unique(np.r_[lo[1]+np.arange(ny)*step,hi[1]])
        origin=np.asarray(getattr(profile,"work_zero_mm",[0.,0.]),float)
        if origin.shape!=(2,) or not np.isfinite(origin).all():raise ValueError("Рабочий ноль XY")
        corners=[(i,j) for i in (0,1) for j in (0,1)]
        corners.sort(key=lambda ij:np.linalg.norm((np.where(ij,blank.max(0),blank.min(0))@axes.T+[pose.x,pose.y])-origin))
        for x in xs:
            for y in ys:
                distances=[abs(x-(hi[0] if i else lo[0]))+abs(y-(hi[1] if j else lo[1])) for i,j in corners]
                rank=min(range(4),key=lambda k:distances[k])
                # First a tight admissible corner; then nearby alternatives if fixtures obstruct it.
                candidates.append(((distances[rank],rank),float(x),float(y),angle))
    # Exhaust the original angle before any optional rotation, not just its corners.
    if candidate_rank is not None and rank_ceiling is not None:
        candidates=[c for c in candidates if candidate_rank((c[1],c[2],c[3]))<rank_ceiling]
    candidates.sort(key=(lambda c:(candidate_rank((c[1],c[2],c[3])),c[1],c[2])) if candidate_rank else
                    (lambda c:(prefer_zero and abs(c[3])>1e-9, c[0], abs(c[3]), c[1], c[2])))
    tested=0
    for _,x,y,a in candidates[:limit]:
        if cancel.is_set():return {"status":"cancelled","tested":tested}
        candidate=placed(path,(x,y,a));tested+=1
        try:
            if accept is not None and not accept(candidate):continue
            check(candidate,pose,profile,obstacle,radius,margin)
            require_accuracy(profile,pose,candidate)
        except ValueError:continue
        emitted=parse_nc(candidate.source)
        check(emitted,pose,profile,obstacle,radius,margin)
        require_accuracy(profile,pose,emitted)
        if accept is not None and not accept(emitted):continue
        pts=np.asarray(emitted.points)[:,:2]
        edges=[float(pts[:,0].min()-blank[:,0].min()),float(blank[:,0].max()-pts[:,0].max()),
               float(pts[:,1].min()-blank[:,1].min()),float(blank[:,1].max()-pts[:,1].max())]
        return {"status":"found","local":[x,y,a],"tested":tested,"edge_offsets_mm":edges,"required_clearance_mm":gap-.03,
                "corner":["-X" if edges[0]<=edges[1] else "+X","-Y" if edges[2]<=edges[3] else "+Y"],
                "reason":"Минимальный отступ к двум кромкам; при равенстве ближайший к рабочему нулю угол стола"}
    return {"status":"no_fit","tested":tested,"total_candidates":len(candidates),"exhaustive":tested==len(candidates),
            "reason":"Среди проверенных вариантов нет допустимого. Измените расположение креплений/заготовки или шаг/разрешённые углы. Автоматического движения нет."}

def areas(shape,pose,profile,obstacle,clear):
    """Display masks use same physical erosion and expanded fixtures; full blank preserved."""
    yy,xx=np.indices(shape)
    xy=profile.calibration.transform(np.column_stack([xx.ravel(),yy.ravel()]))
    t=math.radians(pose.angle)
    axes=np.array([[math.cos(t),-math.sin(t)],[math.sin(t),math.cos(t)]])
    local=(xy-np.mean(pose.corners,axis=0))@axes
    inside=(np.abs(local[:,0])<=pose.length/2)&(np.abs(local[:,1])<=pose.width/2)
    safe=(np.abs(local[:,0])<pose.length/2-clear-.02)&(np.abs(local[:,1])<pose.width/2-clear-.02)
    x,y,X,Y=profile.table_mm
    safe &= (xy[:,0]>x+clear)&(xy[:,0]<X-clear)&(xy[:,1]>y+clear)&(xy[:,1]<Y-clear)
    for x,y,X,Y in profile.exclusions_mm:
        safe &= ~((xy[:,0]>=x-clear-.02)&(xy[:,0]<=X+clear+.02)&(xy[:,1]>=y-clear-.02)&(xy[:,1]<=Y+clear+.02))
    full=inside.reshape(shape)
    safe=safe.reshape(shape)
    blocked=np.zeros(shape,np.uint8) if obstacle is None else obstacle
    # Match conservative raster expansion in clamps.path_clear.
    anchors=np.asarray(pose.corners)
    base=profile.calibration.transform(anchors,True)
    offsets=np.concatenate([anchors+[clear+.05,0],anchors+[0,clear+.05]])
    r=int(np.ceil(np.max(np.linalg.norm(profile.calibration.transform(offsets,True)-np.concatenate([base,base]),axis=1))))+2
    if r>2000:raise ValueError("Недопустимый радиус")
    expanded=cv2.dilate(blocked,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1)))
    safe &= expanded==0
    return full,safe,expanded

def motion_kinds(path):
    """One kind per sampled edge, with subdivision matching parser's actual points."""
    cached=getattr(path,"_motion_kinds",None)
    if cached is not None:return cached
    kinds=[];i=0
    for seg in path.segments:
        while i<len(path.points)-1:
            i+=1;kinds.append(seg["kind"])
            if all(abs(float(a)-float(b))<=1e-7 for a,b in zip(path.points[i],seg["end"])):break
    return kinds

def progressive(points,fraction):
    p=np.asarray(points,float)
    lengths=np.linalg.norm(np.diff(p,axis=0),axis=1)
    cumulative=np.r_[0,np.cumsum(lengths)]
    distance=float(fraction)*cumulative[-1]
    i=min(len(p)-2,max(0,int(np.searchsorted(cumulative,distance,side="right")-1)))
    alpha=np.clip((distance-cumulative[i])/max(lengths[i],1e-12),0,1)
    return np.vstack([p[:i+1],p[i]+alpha*(p[i+1]-p[i])])
