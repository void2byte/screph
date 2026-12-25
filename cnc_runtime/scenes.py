"""Deterministic alpha-layer renderer. Geometry is specified BEFORE detector invocation."""
from pathlib import Path
from dataclasses import asdict
import json
import hashlib
import cv2
import numpy as np
from .calibration import Calibration,Profile
from .vision import Parameters
ROOT=Path(__file__).resolve().parent / "assets"
SEED=164816
ALPHA_GEOMETRY=200
SCENES=["angled","empty","moved_dust","partial_clamp","strong_clamp","ambiguous","absent"]
def profile(workpiece_scale=2., clamp_scale=.1):
    if not np.isfinite([workpiece_scale,clamp_scale]).all() or min(workpiece_scale,clamp_scale)<=0:
        raise ValueError("Scales must be finite and positive")
    c=Calibration([[0,0],[1200,0],[1200,800],[0,800]],[[0,400],[600,400],[600,0],[0,0]],
                  image_size=[1200,800],purpose="synthetic",
                  check_pixels=[[160,180],[960,210],[500,650]],check_machine=[[80,310],[480,295],[250,75]])
    p=Parameters(min_length=170*workpiece_scale,max_length=190*workpiece_scale,min_width=60*workpiece_scale,max_width=80*workpiece_scale,
                 min_area=9000*workpiece_scale**2,max_area=15000*workpiece_scale**2,rectangularity=.88,visible_boundary=.78,
                 hue_min=5,hue_max=40,saturation_min=10,saturation_max=145,value_min=165,
                 smoothing=3,dust_kernel=3)
    return Profile(c,params=asdict(p),table_mm=[25,25,575,375],required_error_mm=4,
                   required_angle_deg=3,clamp={"height_known":True,"height_min_mm":0.,"height_max_mm":0.,"enabled":True,"color":True,"length":True,
                   "width":True,"area":True,"aspect":True,"rectangularity":True,"shape":False,
                   "min_length":45*clamp_scale,"max_length":110*clamp_scale,"min_width":10*clamp_scale,"max_width":40*clamp_scale,
                   "min_area":350*clamp_scale**2,"max_area":3500*clamp_scale**2,
                    "close_kernel":3,"min_pixels":3,"min_aspect":1.8,"max_aspect":7,
                   "min_rectangularity":.55,"hue_min":90,"hue_max":130,"saturation_min":90,
                   "margin_mm":2,"max_occlusion":.20,"min_edge_fraction":.50})
def layer(name,size_mm,center,angle):
    asset=cv2.imread(str(ROOT/name),cv2.IMREAD_UNCHANGED)
    if asset is None or asset.shape[2]!=4:raise ValueError("RGBA asset missing")
    ys,xs=np.where(asset[:,:,3]>=ALPHA_GEOMETRY)
    # Ignore halo and transparent margins for physical dimensions; keep visual layer.
    x0,x1,y0,y1=xs.min(),xs.max(),ys.min(),ys.max()
    sx=size_mm[0]*2/(x1-x0+1);sy=size_mm[1]*2/(y1-y0+1)
    t=np.deg2rad(angle);co,si=np.cos(t),np.sin(t)
    m=np.array([[co*sx,si*sy,0],[-si*sx,co*sy,0]],float)
    anchor=np.array([(x0+x1)/2,(y0+y1)/2])
    m[:,2]=np.array([center[0]*2,(400-center[1])*2])-m[:,:2]@anchor
    a=cv2.warpAffine(asset,m,(1200,800),flags=cv2.INTER_LINEAR)
    geom=cv2.warpAffine((asset[:,:,3]>=ALPHA_GEOMETRY).astype(np.uint8)*255,m,(1200,800),flags=cv2.INTER_NEAREST)
    return a,geom,m.tolist()
def composite(frame,a):
    alpha=a[:,:,3:4].astype(float)/255
    shadow=cv2.GaussianBlur(a[:,:,3],(19,19),5)/255*.22
    shadow=np.roll(shadow,5,axis=0)
    frame=frame.astype(float)*(1-shadow[:,:,None])
    return np.clip(frame*(1-alpha)+a[:,:,:3]*alpha,0,255).astype(np.uint8)
def render(name="angled", workpiece_scale=2., clamp_scale=.1):
    profile(workpiece_scale,clamp_scale)
    if name not in SCENES:raise ValueError("Unknown scene")
    frame=cv2.resize(cv2.imread(str(ROOT/"table-background-synthetic.png")),(1200,800))
    empty=frame.copy(); full=np.zeros(frame.shape[:2],np.uint8); obstacle=full.copy()
    poses=[];transforms=[];clamp_poses=[]
    centers=[] if name in ("empty","absent") else [((300,205),17)]
    if name=="moved_dust":centers=[((330,195),23)]
    if name=="ambiguous":centers=[((300,290),0),((300,110),0)]
    for center,angle in centers:
        # Reject layouts outside the usable table instead of silently clipping truth.
        corners=cv2.boxPoints((tuple(center),(180*workpiece_scale,70*workpiece_scale),angle))
        if np.any(corners<[25,25]) or np.any(corners>[575,375]):
            raise ValueError("Scaled workpiece lies outside the synthetic table")
        a,g,m=layer("workpiece-transparent.png",(180*workpiece_scale,70*workpiece_scale),center,angle)
        frame=composite(frame,a);full|=g
        poses.append({"x":center[0],"y":center[1],"angle":angle,"length":180*workpiece_scale,"width":70*workpiece_scale})
        transforms.append(m)
    if name in ("partial_clamp","strong_clamp"):
        t=np.deg2rad(17)
        def edge(u):
            v=35*workpiece_scale+clamp_scale
            return (300+u*np.cos(t)-v*np.sin(t),205+u*np.sin(t)+v*np.cos(t))
        specs=[(edge(0),17,(22*clamp_scale,80*clamp_scale))]
        if name=="strong_clamp":
            specs=[(edge(u*workpiece_scale),17,(32*clamp_scale,100*clamp_scale)) for u in (-55,-20,20,55)]
        for center,angle,size in specs:
            clamp_poses.append({"center_mm":center,"angle_deg":angle,"size_mm":size})
            a,g,m=layer("clamp-blue-transparent.png",size,center,angle)
            frame=composite(frame,a);obstacle|=g
    if name=="moved_dust":
        rng=np.random.default_rng(SEED)
        for x,y in rng.integers([40,40],[1160,760],size=(650,2)):
            cv2.circle(frame,(int(x),int(y)),1,(175,200,220),-1)
    truth={"seed":SEED,"scene":name,"purpose":"synthetic_not_physical_calibration",
           "scales":{"workpiece":workpiece_scale,"clamp":clamp_scale},"poses":poses,"clamps":clamp_poses,"alpha_geometry_threshold":ALPHA_GEOMETRY,"layer_transforms":transforms,
           "camera":{"image_size":[1200,800],"world_to_pixel":[[2,0,0],[0,-2,800],[0,0,1]]},
           "note":"Object dimensions use alpha>=200 bounding extent; full alpha retained visually."}
    return frame,empty,full,obstacle,truth
def generate(directory=None, workpiece_scale=2., clamp_scale=.1):
    out=Path(directory or ROOT/"examples"/"layers");out.mkdir(parents=True,exist_ok=True)
    truth={}
    for name in SCENES:
        frame,empty,full,obstacle,t=render(name,workpiece_scale,clamp_scale)
        (out/"frames").mkdir(exist_ok=True)
        cv2.imwrite(str(out/"frames"/(f"{SCENES.index(name):02d}-"+name+".png")),frame)
        for suffix,img in [("",frame),(".blank",empty),(".truth-workpiece",full),(".truth-clamp",obstacle),
                           (".truth-visible",cv2.bitwise_and(full,255-obstacle))]:
            cv2.imwrite(str(out/(name+suffix+".png")),img)
        truth[name]=t
    truth["assets_sha256"]={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in
        ("table-background-synthetic.png","workpiece-transparent.png","clamp-blue-transparent.png")}
    (out/"ground-truth.json").write_text(json.dumps(truth,ensure_ascii=False,indent=2),encoding="utf-8")
    profile(workpiece_scale,clamp_scale).save(out/"profile.json")
    return truth
if __name__=="__main__":generate()
