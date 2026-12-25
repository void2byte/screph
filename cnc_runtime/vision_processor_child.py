"""Persistent data-plane child. Never imports Qt, controller or host Screph."""
import contextlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
from types import MappingProxyType
import numpy as np
import cv2
cv2.setNumThreads(1)
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from cnc_runtime import vision_wire

def freeze(v):
    if isinstance(v,dict):return MappingProxyType({k:freeze(x) for k,x in v.items()})
    if isinstance(v,list):return tuple(freeze(x) for x in v)
    return v

def main():
    root=Path(sys.argv[1]);kind=sys.argv[2];work=Path(sys.argv[3])
    # Package import stdout belongs to diagnostics, not protocol.
    with contextlib.redirect_stdout(sys.stderr):
        if kind=="cv":
            spec=importlib.util.spec_from_file_location("selected_cv",root/"__init__.py",submodule_search_locations=[str(root)])
            module=importlib.util.module_from_spec(spec);sys.modules["selected_cv"]=module;spec.loader.exec_module(module)
            from selected_cv.pipeline import run
            process=lambda frame,context:run(frame,trace=True) if context.get('trace_enabled') else run(frame)
        else:
            spec=importlib.util.spec_from_file_location("selected_processor",root/"processor.py")
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);process=module.process
    print('{"status":"ready"}',flush=True)
    while True:
        line=sys.stdin.buffer.readline(65537)
        if not line:return
        if len(line)>65536:raise ValueError("Request budget")
        request=json.loads(line)
        try:
            frame=np.load(work/"frame.npy",allow_pickle=False)
            frame.flags.writeable=False
            with contextlib.redirect_stdout(sys.stderr):
                bundle=process(frame,freeze(request["context"]))
            if not request.get('inspection') and isinstance(bundle,dict) and isinstance(bundle.get('ports'),dict):
                bundle={**bundle,'ports':dict(bundle['ports'])}
                for key in request.get('unsupported_image_ports',[]):
                    port=bundle['ports'].get(key)
                    if isinstance(port,dict) and port.get('kind')=='image' and port.get('state') in ('present','empty'):
                        bundle['ports'][key]={**port,'value':None,'state':'error',
                            'reason':'Image preview is available on request in the processing panel'}
            output=work/"output"
            if output.exists():shutil.rmtree(output)
            output.mkdir();vision_wire.write(output,bundle)
            response={"sequence":request["sequence"],"status":"ok"}
        except Exception as e:
            response={"sequence":request.get("sequence"),"status":"error","reason":str(e)[:1000]}
        print(json.dumps(response),flush=True)
if __name__=="__main__":main()
