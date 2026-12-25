import time
import numpy as np
from cnc_runtime.screph_bridge import frame_hash


def identity(frame,sequence=1):
    return {"source":"recorded-test","session":"test","sequence":sequence,"captured_ns":time.monotonic_ns(),
            "clock_domain":"host_monotonic_ns","frame_digest":frame_hash(frame),"shape":list(frame.shape),"profile_digest":"test-profile"}

def data():
    f=np.zeros((30,40,3),np.uint8)
    source={"shape":list(f.shape),"roi":[4,3,20,18]}
    ports={}
    for key in ("a","b"):
        m=np.zeros((18,20),np.uint8);m[2:10,2:10]=255
        ports[key]={"kind":"mask","state":"present","coordinate_space":"base_roi","units":"px","roi_offset":[4,3],"value":m}
    ports["shape"]={"kind":"elements","state":"present","coordinate_space":"base_roi","units":"px","roi_offset":[4,3],
        "value":[{"geometry_format":"polygon","data":[[2,2],[9,2],[9,9],[2,9]],"label":"adhesive patch"}]}
    for key,v in (("null",None),("false",False),("zero",0),("text","Другой участок")):
        ports[key]={"kind":"values","state":"present","coordinate_space":"none","units":"none","value":v}
    ports["future"]={"kind":"future_tensor","state":"present","coordinate_space":"none","value":None}
    outputs=[{"key":k,"kind":v["kind"],"coordinate_space":v["coordinate_space"]} for k,v in ports.items()]
    return f,{"schema_version":"1.0.0","source":source,"ports":ports},outputs
