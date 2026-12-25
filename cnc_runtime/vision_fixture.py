"""Test-only processor source, copied into a temporary verified inventory."""
import os
import time
import numpy as np
def process(frame,context):
    mode=context["parameters"].get("mode")
    if mode=="crash":os._exit(19)
    if mode=="timeout":time.sleep(20)
    mask=np.full(frame.shape[:2],255,np.uint8)
    value=mask.astype(float) if mode=="dtype" else mask
    p={"kind":"mask","state":"present","coordinate_space":"source_image_px","units":"px","roi_offset":[0,0],"value":value}
    return {"schema_version":"1.0.0","source":{"shape":list(frame.shape),"roi":[0,0,frame.shape[1],frame.shape[0]]},"ports":{"area":p}}
