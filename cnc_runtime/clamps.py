"""Independent, combinable clamp features; no synthetic truth is consumed."""
import cv2
import numpy as np

def segment(frame,calibration,settings):
    mask=np.zeros(frame.shape[:2],np.uint8);diagnostics=[]
    if not settings.get("enabled",False):return mask,diagnostics
    from dataclasses import replace
    lo=settings.get("height_min_mm");hi=settings.get("height_max_mm")
    if (not settings.get("height_known",False) or lo is None or hi is None
        or not np.isfinite([lo,hi]).all() or lo<0 or hi<lo):
        mask[:]=255
        return mask,[{"limitation":"Высота крепежа неизвестна: вся область запрещена"}]
    fixture=replace(calibration,stock_height_mm=(lo+hi)/2)
    if (lo!=0 or hi!=0) and not calibration.camera_model:
        mask[:]=255
        return mask,[{"limitation":"Для высоты крепежа нужна полная камера"}]
    hsv=cv2.cvtColor(frame,cv2.COLOR_BGR2HSV)
    if settings.get("color",True):
        seed=cv2.inRange(hsv,(settings.get("hue_min",90),settings.get("saturation_min",90),35),
                         (settings.get("hue_max",130),255,255))
    else:
        gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
        edges=cv2.Canny(gray,70,160)
        seed=cv2.morphologyEx(edges,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
    kernel=max(1,int(settings.get("close_kernel",3))) | 1
    seed=cv2.morphologyEx(seed,cv2.MORPH_CLOSE,np.ones((kernel,kernel),np.uint8))
    contours,_=cv2.findContours(seed,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_NONE)
    for contour in contours:
        if cv2.contourArea(contour)<settings.get("min_pixels",3):continue
        metric=fixture.transform(contour.reshape(-1,2)).astype(np.float32)
        rect=cv2.minAreaRect(metric);a,b=sorted(rect[1],reverse=True)
        area=abs(cv2.contourArea(metric));ratio=a/max(b,1e-9);rectangularity=area/max(a*b,1e-9)
        checks={"length":settings.get("min_length",45)<=a<=settings.get("max_length",110),
                "width":settings.get("min_width",10)<=b<=settings.get("max_width",40),
                "area":settings.get("min_area",500)<=area<=settings.get("max_area",3500),
                "aspect":settings.get("min_aspect",1.8)<=ratio<=settings.get("max_aspect",7),
                "rectangularity":rectangularity>=settings.get("min_rectangularity",.55)}
        # Optional quadrilateral form: independent from fill ratio.
        approx=cv2.approxPolyDP(cv2.convexHull(metric),.04*cv2.arcLength(metric,True),True)
        checks["shape"]=len(approx)==4
        rejected=[k for k,v in checks.items() if settings.get(k,False) and not v]
        diagnostics.append({"length_mm":a,"width_mm":b,"area_mm2":area,"aspect":ratio,
                            "rectangularity":rectangularity,"rejected":rejected})
        if not rejected:
            # Hull fills dark screw/slot and conservatively encloses the colored body.
            # Each raw pixel ray spans a segment in common machine XY over the
            # fixture interval. Its endpoint hull encloses every intermediate height.
            footprints=[replace(calibration,stock_height_mm=z).transform(contour.reshape(-1,2)) for z in (lo,hi)]
            common=np.concatenate(footprints)
            if calibration.height_validation:
                try:
                    for z in (lo,hi):
                        replace(calibration,stock_height_mm=z).qualify_height(common)
                except ValueError as e:
                    mask[:]=255
                    return mask,[{"limitation":str(e)}]
            projected=calibration.transform(common,True)
            if not np.isfinite(projected).all() or np.max(np.abs(projected))>1e7:
                mask[:]=255
                return mask,[{"limitation":"Крепёж вне допустимой проекции"}]
            cv2.fillConvexPoly(mask,cv2.convexHull(np.rint(projected).astype(np.int32)),255)
    if calibration.camera_model:
        # Cover raster rounding and the sampled (one-pixel) fixture boundary.
        mask=cv2.dilate(mask,np.ones((5,5),np.uint8))
    return mask,diagnostics

def expanded_obstacles(points,obstacle,calibration,radius_mm,margin_mm=0):
    """Exact collision mask, also consumed by preview; no display-only inflation."""
    points=np.asarray(points,float)
    samples=calibration.transform(points[:,:2],True)
    pix=calibration.transform(np.concatenate([points[:,:2]+[radius_mm+margin_mm+.05,0],
                                             points[:,:2]+[0,radius_mm+margin_mm+.05]]),True)
    base=np.concatenate([samples,samples])
    radius=int(np.ceil(np.max(np.linalg.norm(pix-base,axis=1))))+2
    if radius>2000:raise ValueError("Недопустимый радиус/масштаб")
    expanded=cv2.dilate(obstacle,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*radius+1,2*radius+1)))
    return expanded


def path_clear(points,obstacle,calibration,radius_mm,margin_mm=0):
    """Rasterize ALL segments with conservative local-scale tool/clearance expansion."""
    if obstacle is None:return True
    samples=calibration.transform(np.asarray(points,float)[:,:2],True)
    # Exact same local perspective scale and raster allowance as expanded_obstacles,
    # but restrict morphology to the trace ROI plus its kernel halo.
    xy=np.asarray(points,float)[:,:2]
    offsets=np.concatenate([xy+[radius_mm+margin_mm+.05,0],xy+[0,radius_mm+margin_mm+.05]])
    pix=calibration.transform(offsets,True)
    radius=int(np.ceil(np.max(np.linalg.norm(pix-np.concatenate([samples,samples]),axis=1))))+2
    if radius>2000:raise ValueError("Недопустимый радиус/масштаб")
    x,y,w,h=cv2.boundingRect(np.rint(samples).astype(np.int32))
    x0=max(0,x-radius-3);y0=max(0,y-radius-3)
    x1=min(obstacle.shape[1],x+w+radius+3);y1=min(obstacle.shape[0],y+h+radius+3)
    if x1<=x0 or y1<=y0:return True
    crop=np.asarray(obstacle)[y0:y1,x0:x1]
    expanded=cv2.dilate(crop,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*radius+1,2*radius+1)))
    trace=np.zeros_like(crop)
    cv2.polylines(trace,[np.rint(samples-[x0,y0]).astype(np.int32)],False,255,2)
    return not np.any((trace>0)&(expanded>0))
