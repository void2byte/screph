"""Conservative engineering estimate, NOT a certified uncertainty budget."""
import math
import numpy as np

def estimate(profile, pose, path, jitter_mm=0.5, jitter_deg=0.5):
    c=profile.calibration
    result={"required_mm":profile.required_error_mm,"required_deg":profile.required_angle_deg,
            "estimated_mm":None,"estimated_deg":None,"qualified":False,
            "purpose":c.purpose,"status":"точность не подтверждена"}
    height_report=None
    if c.camera_model or c.stock_height_mm != 0 or c.height_validation:
        try:
            height_report=c.qualify_height(np.concatenate([np.asarray(pose.corners),np.asarray(path.transformed(pose))[:,:2]]))
        except (ValueError,KeyError,TypeError) as e:
            result["status"]=str(e)
            return result
    p=np.asarray(c.check_pixels,float)
    q=np.asarray(c.check_machine,float)
    if height_report:
        # Independent XYZ validation already evaluated at each measured height.
        p=c.transform(np.array([[height_report["area_mm"][0],height_report["area_mm"][1]],
                               [height_report["area_mm"][2],height_report["area_mm"][1]],
                               [height_report["area_mm"][2],height_report["area_mm"][3]]]),True)
        q=c.transform(p)
    if len(p)<3 or p.shape!=q.shape or p.ndim!=2 or p.shape[1]!=2:
        return result
    if not np.isfinite(p).all() or not np.isfinite(q).all(): return result
    # Independent coordinates must not simply duplicate fit points.
    if not height_report and any(np.min(np.linalg.norm(np.asarray(c.pixel_points)-v,axis=1))<2 for v in p):
        return result
    if np.linalg.matrix_rank(p-p.mean(axis=0))<2:return result
    residual=(height_report["residual_mm"]+height_report["height_budget_mm"] if height_report
              else float(np.max(np.linalg.norm(c.transform(p)-q,axis=1))))
    if height_report:result["height_validation"]=height_report
    # Worst local scale at corners and checks, rather than a single global px/mm.
    samples=np.concatenate([p,np.asarray(c.pixel_points,float)])
    origin=c.transform(samples)
    scale=max(float(np.max(np.linalg.norm(c.transform(samples+[1,0])-origin,axis=1))),
              float(np.max(np.linalg.norm(c.transform(samples+[0,1])-origin,axis=1))))
    edge=2*scale  # segmentation/raster edge budget; validate for the actual camera/material
    angle=math.degrees(math.atan2(2*edge,max(pose.length,1e-9)))+jitter_deg
    radius=float(np.max(np.linalg.norm(np.asarray(path.points)[:,:2],axis=1)))
    error=residual+edge+jitter_mm+2*radius*math.sin(math.radians(angle)/2)+0.02
    result.update(estimated_mm=error,estimated_deg=angle,check_max_mm=residual,
                  local_mm_per_pixel=scale,jitter_mm=jitter_mm,jitter_deg=jitter_deg,
                  farthest_path_radius_mm=radius,
                  qualified=error<=profile.required_error_mm and angle<=profile.required_angle_deg,
                  status="синтетическая оценка" if c.purpose=="synthetic" else "инженерная оценка по контрольным точкам")
    return result

def require_accuracy(profile,pose,path):
    report=estimate(profile,pose,path)
    if not report["qualified"]:raise ValueError("Допуск не подтверждён: "+str(report))
    return report
