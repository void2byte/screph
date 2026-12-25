"""Known perspective raster scene; truth is returned separately, never read by vision."""
from dataclasses import asdict
from pathlib import Path
import json
import cv2
import numpy as np
from .calibration import Calibration
from .scenes import profile as flat_profile, layer, composite, ROOT

def profile():
    p=flat_profile()
    K=np.array([[1000.,0,600],[0,1000.,400],[0,0,1]])
    R=cv2.Rodrigues(np.array([.12,.16,.02]))[0] @ np.diag([1.,-1.,-1.])
    t=-R@np.array([300.,200.,1000.])
    T=np.eye(4);T[:3,:3]=R;T[:3,3]=t
    model={"K":K.tolist(),"D":[0.,0,0,0,0],"T_camera_from_plane":T.tolist(),"image_size":[1200,800]}
    def project(xy,z):
        return cv2.projectPoints(np.column_stack([xy,np.full(len(xy),z)]),cv2.Rodrigues(R)[0],t,K,np.zeros(5))[0].reshape(-1,2)
    xy=np.array([[0,0],[600,0],[600,400],[0,400]],float)
    c=Calibration(project(xy,0).tolist(),xy.tolist(),image_size=[1200,800],purpose="synthetic",camera_model=model,stock_height_mm=20)
    checks=np.array([[-5,-5],[605,-5],[605,405],[-5,405]],float)
    rows=[]
    for z in (0.,50.):
        rows.extend(np.column_stack([project(checks,z),checks,np.full(4,z)]).tolist())
    c.height_validation={"schema":1,"independent":True,"points":rows,
        "area_mm":[0,0,600,400],"height_range_mm":[0,50],"tolerance_mm":.05,
        "height_uncertainty_mm":.1,"reserve_mm":.25,
        "provenance":"analytic synthetic XYZ; not a physical camera qualification"}
    c.qualify_height()
    p.calibration=c
    p.required_error_mm=8.;p.required_angle_deg=3.
    p.clamp.update(height_known=True,height_min_mm=28.,height_max_mm=32.,
                   min_length=40.,max_length=90.,min_width=8.,max_width=30.,
                   min_area=300.,max_area=2500.)
    return p

def render():
    p=profile();c=p.calibration
    from dataclasses import replace
    src=np.array([[0,800],[1200,800],[1200,0],[0,0]],np.float32)
    world=np.array([[0,0],[600,0],[600,400],[0,400]],float)
    def warp(img,z):
        dst=replace(c,stock_height_mm=z).transform(world,True).astype(np.float32)
        return cv2.warpPerspective(img,cv2.getPerspectiveTransform(src,dst),(1200,800))
    base=cv2.resize(cv2.imread(str(ROOT/"table-background-synthetic.png")),(1200,800))
    frame=warp(base,0);empty=frame.copy()
    a,g,_=layer("workpiece-transparent.png",(360,140),(300,205),17)
    frame=composite(frame,warp(a,20));full=warp(g,20)
    obstacle=np.zeros((800,1200),np.uint8)
    angle=np.deg2rad(17)
    for v in (-78,78):
        center=(300-v*np.sin(angle),205+v*np.cos(angle))
        a,g,_=layer("clamp-blue-transparent.png",(65,18),center,17)
        frame=composite(frame,warp(a,30));obstacle|=warp(g,30)
    truth={"purpose":"synthetic_not_physical","height_mm":20,"clamp_height_mm":30,
           "x":300,"y":205,"angle":17,"length":360,"width":140}
    return frame,empty,full,obstacle,truth

def generate(directory=None):
    out=Path(directory or ROOT/"examples"/"perspective");out.mkdir(parents=True,exist_ok=True)
    frame,empty,full,obstacle,truth=render()
    for name,img in (("frame",frame),("empty",empty),("truth-workpiece",full),("truth-clamp",obstacle)):
        if not cv2.imwrite(str(out/(name+".png")),img):raise OSError(name)
    profile().save(out/"profile.json")
    (out/"truth.json").write_text(json.dumps(truth,indent=2),encoding="utf-8")
