"""Deterministic finite packing; filled, non-convex pixel footprints.

CAM coordinates are tool centre lines. Filled products expanded by tool radius,
uncertainty, stability reserve, inter-product gap and raster allowance cannot
overlap. This is deliberately conservative, not a material-removal simulator.
"""
import copy
import hashlib
import math
import time
import random
import cv2
import numpy as np
from . import placement
from .toolpath import parse

DEFAULT={"mode":"nesting","algorithm":"auto","gap_mm":0.0,"arc":0,"circle":0,"cross":0,
         "source":1,"budget":3000,"rotate_for_density":False,"objective":"order","leftover_edge":"TopRight","solver_seconds":3.0}
def settings(value):
    allowed=set(DEFAULT)|{'dimensions','route','balance','optimize','manual','solver_zero_only'}
    if set(value)-allowed:raise ValueError('Unknown nesting settings')
    s={**DEFAULT,**value}
    if s['mode'] not in ('per_stock','nesting'):raise ValueError('Placement mode')
    for edit in s.get('manual',{}).values():
        if set(edit)!={'stock_key','source_sha256','local','pinned','identity'} or len(edit['local'])!=3 or not all(math.isfinite(v) for v in edit['local']) or not isinstance(edit['pinned'],bool):raise ValueError('Manual placement contract')
    if s["algorithm"] not in ("first_fit","best_fit","multistart","tree_search","svc","auto"):raise ValueError("Алгоритм компоновки")
    if not math.isfinite(s["gap_mm"]) or not 0<=s["gap_mm"]<=100:raise ValueError("Зазор")
    if not 10<=s["budget"]<=20000:raise ValueError("Бюджет")
    for k in ("arc","circle","cross","source"):
        if not isinstance(s[k],int) or not 0<=s[k]<=50:raise ValueError("Количество 0…50")
    if not sum(s[k] for k in ("arc","circle","cross","source")):raise ValueError("Пустой заказ")
    if s["objective"] not in ("order","leftover","fill"):raise ValueError("Nesting objective")
    if s["leftover_edge"] not in ("TopRight","TopLeft","BottomRight","BottomLeft","Left","Right","Top","Bottom"):raise ValueError("Leftover edge")
    if not .1<=s["solver_seconds"]<=60:raise ValueError("Solver time .1…60 s")
    catalog("",s.get("dimensions"))
    from .routing import settings as route_settings
    route_settings(s.get("route",{}))
    if not 0<=s.get("balance",100)<=100:raise ValueError("Balance 0…100")
    return s

def cam(points):
    return "G21 G90 G17 G91.1\nG0 X%.6f Y%.6f Z8\nG1 Z-1 F300\n"%points[0]+"\n".join(
        "G1 X%.6f Y%.6f"%p for p in points[1:])+"\nG0 Z8\nM2\n"

def catalog(source, dimensions=None):
    # Fixed sizes selected BEFORE any search; no resizing, mirroring or clipping.
    library = {
      "arc":"G21 G90 G17 G91.1\nG0 X0 Y0 Z8\nG1 Z-1 F300\nG1 X18 Y0\nG3 X24 Y6 I0 J6\nG1 X0 Y6\nG1 X0 Y0\nG0 Z8\nM2\n",
      "circle":"G21 G90 G17 G91.1\nG0 X6 Y0 Z8\nG1 Z-1 F300\nG3 X-6 Y0 I-6 J0\nG3 X6 Y0 I6 J0\nG0 Z8\nM2\n",
      "cross":cam([(-3,-9),(3,-9),(3,-3),(9,-3),(9,3),(3,3),(3,9),(-3,9),(-3,3),(-9,3),(-9,-3),(-3,-3),(-3,-9)]),
      "source":source}
    d={"arc_width":24.,"arc_radius":6.,"circle_diameter":12.,"cross_size":18.,"cross_arm":6.,**(dimensions or {})}
    if set(d)!={"arc_width","arc_radius","circle_diameter","cross_size","cross_arm"} or not all(math.isfinite(v) and .1<=v<=1000 for v in d.values()):raise ValueError("Template dimensions .1…1000 mm")
    w,r,diam,size,arm=(d[k] for k in ("arc_width","arc_radius","circle_diameter","cross_size","cross_arm"))
    if r>=w or arm>=size:raise ValueError("Radius < width; arm < size")
    library['arc']=f"G21 G90 G17 G91.1\nG0 X0 Y0 Z8\nG1 Z-1 F300\nG1 X{w-r} Y0\nG3 X{w} Y{r} I0 J{r}\nG1 X0 Y{r}\nG1 X0 Y0\nG0 Z8\nM2\n"
    r=diam/2
    library['circle']=f"G21 G90 G17 G91.1\nG0 X{r} Y0 Z8\nG1 Z-1 F300\nG3 X{-r} Y0 I{-r} J0\nG3 X{r} Y0 I{r} J0\nG0 Z8\nM2\n"
    a,b=arm/2,size/2
    library['cross']=cam([(-a,-b),(a,-b),(a,-a),(b,-a),(b,a),(a,a),(a,b),(-a,b),(-a,a),(-b,a),(-b,-a),(-a,-a),(-a,-b)])
    return library


def footprint_roi(path,pose,profile,shape,pad=0,convex=False):
    points=np.asarray(path.transformed(pose));kinds=placement.motion_kinds(path)
    runs=[];run=[]
    for i,kind in enumerate(kinds):
        if kind:
            if not run:run=[points[i]]
            run.append(points[i+1])
        elif run:runs.append(np.asarray(run));run=[]
    if run:runs.append(np.asarray(run))
    if not runs:raise ValueError("No working product contour")
    world=np.concatenate(runs)[:,:2];xy=profile.calibration.transform(world,True)
    allowance=pad+.30;r=0
    for offset in ([allowance,0],[0,allowance],[-allowance,0],[0,-allowance]):
        delta=profile.calibration.transform(world+offset,True)-xy
        r=max(r,int(np.ceil(np.linalg.norm(delta,axis=1).max()))+2)
    if r>2000:raise ValueError("Raster radius")
    x,y,w,h=cv2.boundingRect(np.rint(xy).astype(np.int32))
    x0=max(0,x-r-2);y0=max(0,y-r-2);x1=min(shape[1],x+w+r+2);y1=min(shape[0],y+h+r+2)
    if x1<=x0 or y1<=y0:return 0,0,np.zeros((0,0),np.uint8)
    crop=np.zeros((y1-y0,x1-x0),np.uint8)
    if convex:
        cv2.fillPoly(crop,[cv2.convexHull(np.rint(xy-[x0,y0]).astype(np.int32))],255)
    else:
        for run in runs:
            q=np.rint(profile.calibration.transform(run[:,:2],True)-[x0,y0]).astype(np.int32)
            cv2.fillPoly(crop,[q],255)
    crop=cv2.dilate(crop,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1)))
    return x0,y0,crop


def footprint(path,pose,profile,shape,pad=0,convex=False):
    x,y,crop=footprint_roi(path,pose,profile,shape,pad,convex)
    result=np.zeros(shape,np.uint8);result[y:y+crop.shape[0],x:x+crop.shape[1]]=crop
    return result


def overlaps_roi(roi,blocked,occupied=None):
    x,y,mask=roi;h,w=mask.shape
    if np.any((mask>0)&(blocked[y:y+h,x:x+w]>0)):return True
    return occupied is not None and bool(np.any((mask>0)&(occupied[y:y+h,x:x+w]>0)))


def pair_padding(radius,gap):
    # Products on the SAME rigid stock share camera registration error. Do not
    # apply its edge/fixture clearance twice between products. The extra web
    # is measured between tool sweeps; raster allowance remains in footprint_roi.
    return radius+gap/2


def filled_rois(path,pose,profile,shape,radius,margin,gap,convex=False):
    clear=placement.clearance(profile,pose,path,radius,margin+placement.stability_reserve(pose))
    return (footprint_roi(path,pose,profile,shape,clear,convex),
            footprint_roi(path,pose,profile,shape,pair_padding(radius,gap),convex))


def fits_rois(rois,blocked,occupied):
    border,pair=rois
    return not overlaps_roi(border,blocked) and not overlaps_roi(pair,occupied)


def blockers(profile,obstacle):
    blocked=np.asarray(obstacle).copy()
    for x,y,X,Y in profile.exclusions_mm:
        polygon=profile.calibration.transform([[x,y],[X,y],[X,Y],[x,Y]],True)
        cv2.fillPoly(blocked,[np.rint(polygon).astype(np.int32)],255)
    return blocked

def verify_filled(items,poses,profile,obstacle,radius,margin,gap):
    blocked=blockers(profile,obstacle)
    occupied=np.zeros(obstacle.shape,np.uint8)
    from .vision import Pose
    for item in items:
        frozen=Pose(**item["pose"]);fresh=poses[item["stock_id"]-1]
        path=placement.fixed_path(parse(item["path"]),frozen,fresh)
        rois=filled_rois(path,fresh,profile,obstacle.shape,radius,margin,gap,item['type_id']=='source')
        if not fits_rois(rois,blocked,occupied):raise ValueError("Заполненные изделия пересекаются или задевают зону исключения/крепёж")
        x,y,crop=rois[1];occupied[y:y+crop.shape[0],x:x+crop.shape[1]]|=crop

def pack(poses,profile,obstacle,radius,margin,source,cancel):
    if profile.nesting.get('mode')=='per_stock':
        from .stock_placement import place_each
        return place_each(poses,profile,obstacle,radius,margin,source,cancel)
    if profile.nesting.get("algorithm") in ("tree_search","svc"):
        from .solver import pack as native_pack
        return native_pack(poses,profile,obstacle,radius,margin,source,cancel)
    start=time.monotonic();s=settings(profile.nesting);library=catalog(source,s.get("dimensions"))
    blocked=blockers(profile,obstacle)
    manual=s.get("manual",{})
    order=[(k,n+1) for k in library for n in range(s[k])]
    areas={k:abs(cv2.contourArea(np.ascontiguousarray(np.asarray(parse(v).points,np.float32)[:,:2]))) for k,v in library.items()}
    if s["algorithm"]!="first_fit":order.sort(key=lambda x:(-areas[x[0]],x))
    order.sort(key=lambda row:(row[0]+"-"+str(row[1])) not in manual)
    orders=[order]
    if s["algorithm"]=="multistart":
        rng=random.Random(1729)
        for _ in range(3):
            other=order.copy();rng.shuffle(other);other.sort(key=lambda row:(row[0]+"-"+str(row[1])) not in manual);orders.append(other)
    tested=0;best=[];bestmissing=order;bestscore=None
    geometry_cache={};cache_bytes=0;cache_hits=0
    for sequence in orders:
        items=[];missing=[];occupied=[np.zeros(obstacle.shape,np.uint8) for _ in poses]
        for type_id,index in sequence:
            if cancel.is_set():raise ValueError("Подготовка отменена")
            path=parse(library[type_id]);choices=[]
            key=type_id+"-"+str(index)
            if key in manual:
                edit=manual[key]
                matches=[j for j,p in enumerate(poses) if stock_key(p)==edit['stock_key']]
                if len(matches)!=1 or edit['source_sha256']!=hashlib.sha256(library[type_id].encode()).hexdigest():raise ValueError("Manual stock/source correspondence lost: "+key)
                stock=matches[0];pose=poses[stock];local=placement.placed(path,edit['local'])
                placement.check_fixed(local,pose,pose,profile,obstacle,radius,margin)
                clear=placement.clearance(profile,pose,local,radius,margin+placement.stability_reserve(pose))
                rois=filled_rois(local,pose,profile,obstacle.shape,radius,margin,s['gap_mm'],type_id=='source')
                if not fits_rois(rois,blocked,occupied[stock]):raise ValueError("Manual draft intersects product/fixture/exclusion: "+key)
                x,y,crop=rois[1];occupied[stock][y:y+crop.shape[0],x:x+crop.shape[1]]|=crop
                items.append(dict(instance_id=key,stock_id=stock+1,type_id=type_id,source=library[type_id],source_sha256=edit['source_sha256'],placement={'local':edit['local']},path=local.source,area_estimate_mm2=areas[type_id]))
                continue
            for stock,pose in enumerate(poses):
                if tested>=s["budget"]:break
                reserve=placement.stability_reserve(pose)
                clear=placement.clearance(profile,pose,path,radius,margin+reserve)
                def accept(candidate):
                    nonlocal cache_bytes,cache_hits
                    candidate_clear=placement.clearance(profile,pose,candidate,radius,margin+reserve)
                    # Scoped to this exact profile/obstacle revision. Occupancy is
                    # tested every time; only immutable candidate geometry is reused.
                    key=(type_id,stock,candidate_clear,np.asarray(candidate.points,float).tobytes())
                    roi=geometry_cache.get(key)
                    if roi is None:
                        roi=filled_rois(candidate,pose,profile,obstacle.shape,radius,margin,s['gap_mm'],type_id=='source')
                        cost=len(key[3])+sum(r[2].nbytes for r in roi)
                        if cache_bytes+cost<=32*1024*1024:
                            geometry_cache[key]=roi;cache_bytes+=cost
                    else:cache_hits+=1
                    return fits_rois(roi,blocked,occupied[stock])
                found=placement.search(path,pose,profile,obstacle,radius,margin+reserve,
                    5,profile.placement_angles_deg,cancel,limit=min(500,s["budget"]-tested),accept=accept,prefer_zero=not s["rotate_for_density"])
                tested+=found["tested"]
                if found["status"]=="cancelled":raise ValueError("Подготовка отменена")
                if found["status"]!="found":continue
                local=placement.placed(path,found["local"])
                candidate=(stock,found,local,clear)
                choices.append(candidate)
                if s["algorithm"]=="first_fit" and (s["rotate_for_density"] or abs(found["local"][2])<1e-9):break
            if not choices:missing.append((type_id,index));continue
            if not s["rotate_for_density"] and any(abs(c[1]["local"][2])<1e-9 for c in choices):
                choices=[c for c in choices if abs(c[1]["local"][2])<1e-9]
            # Best-fit prefers already occupied smaller stocks (tightest residual).
            if s["algorithm"]!="first_fit":
                choices.sort(key=lambda c:(poses[c[0]].length*poses[c[0]].width-
                    sum(areas[i["type_id"]] for i in items if i["stock_id"]==c[0]+1),
                    abs(c[1]["local"][2]),c[0]))
            stock,found,local,clear=choices[0];pose=poses[stock]
            clear=placement.clearance(profile,pose,local,radius,margin+placement.stability_reserve(pose))
            occupied[stock]=np.maximum(occupied[stock],footprint(local,pose,profile,obstacle.shape,pair_padding(radius,s['gap_mm']),convex=type_id=='source'))
            items.append({"instance_id":type_id+"-"+str(index),"stock_id":stock+1,
                "type_id":type_id,"source":library[type_id],
                "source_sha256":hashlib.sha256(library[type_id].encode()).hexdigest(),
                "placement":found,"path":local.source,"area_estimate_mm2":areas[type_id]})
        score=(len(items),sum(i["area_estimate_mm2"] for i in items),
               -sum(abs(i["placement"]["local"][2]) for i in items))
        if bestscore is None or score>bestscore:best,bestmissing,bestscore=items,missing,score
    total=sum(p.length*p.width for p in poses)
    return best,{"catalog":{k:{"source":v,"source_sha256":hashlib.sha256(v.encode()).hexdigest(),"bounds_mm":parse(v).bounds()} for k,v in library.items()},"settings":s,"geometry_cache_hits":cache_hits,"geometry_cache_bytes":cache_bytes,"tested":tested,"elapsed_s":time.monotonic()-start,
        "status":"partial" if bestmissing else "complete","requested":{k:s[k] for k in library},
        "placed":{k:sum(i["type_id"]==k for i in best) for k in library},
        "unplaced":[{"type_id":k,"instance_id":k+"-"+str(i)} for k,i in bestmissing],
        "product_area_estimate_mm2":sum(i["area_estimate_mm2"] for i in best),
        "stock_area_mm2":total,"utilization_estimate":sum(i["area_estimate_mm2"] for i in best)/total,
        "area_note":"Sampled polygon estimate / total stock area; not available area or removed material",
        "raster_allowance_mm":.30,"seed":1729,"global_optimum":False}


def stock_key(pose):
    # Conservative exact correspondence: never attach an edit to a neighboring row.
    import json
    from dataclasses import asdict
    return hashlib.sha256(json.dumps(asdict(pose),sort_keys=True).encode()).hexdigest()
