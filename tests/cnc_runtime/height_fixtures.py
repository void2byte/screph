import cv2
import json
import numpy as np


def scene():
    K=np.array([[850.,0,400],[0,830,300],[0,0,1]])
    R=cv2.Rodrigues(np.array([.18,.24,.03]))[0] @ np.diag([1.,-1.,-1.])
    C=np.array([100.,75.,600.])
    t=-R@C
    T=np.eye(4);T[:3,:3]=R;T[:3,3]=t
    H=np.linalg.inv(K@np.column_stack([R[:,:2],t]))
    document={"version":1,"digest_contract":"cncvision.canonical-json-v1","schema":"screph.camera-calibration-advanced","task":"plane","result":{
        "qualified":True,"units":"mm","input_space":"raw_image_px","frame":"measurement_plane",
        "lens":{"K":K.tolist(),"D":[0,0,0,0,0],"image_size":[800,600]},
        "T_camera_from_plane":T.tolist(),"H_plane_from_corrected_px":H.tolist()}}
    checks=np.array([[10,10],[190,10],[190,140],[10,140]],float)
    points=[]
    for z in (0.,50.):
        pixels=cv2.projectPoints(np.column_stack([checks,np.full(4,z)]),cv2.Rodrigues(R)[0],t,K,np.zeros(5))[0].reshape(-1,2)
        points.extend(np.column_stack([pixels,checks,np.full(4,z)]).tolist())
    document["height_validation"]={"schema":1,"independent":True,"points":points,
        "area_mm":[20,20,180,130],"height_range_mm":[0,50],"tolerance_mm":.01,
        "height_uncertainty_mm":.1,"reserve_mm":.2}
    return seal(document)

def seal(document):
    import hashlib
    document.pop("digest",None)
    document["digest"]=hashlib.sha256(json.dumps(document,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest()
    return document
