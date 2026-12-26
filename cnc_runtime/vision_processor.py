"""One persistent child per approved exact package, serial requests and bounded IPC.
Called off the GUI thread by the existing Capture owner. Not an OS sandbox.
"""
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from .screph_bridge import inspect_package, inside, sha, read_json, MAX_BYTES, frame_hash, NoNewFrame, _child_command
from .vision_map import adapt, ROLES
from . import vision_wire
import numpy as np

def inspect_processor(root):
    root=Path(root)
    if (root/"manifest.json").exists():return (*inspect_package(root),"cv")
    m=read_json(root/"runtime-vision.json")
    if m.get("schema")!="cncvision.processor.v1" or m.get("entrypoint")!={"module":"processor","callable":"process"}:
        raise ValueError("Processor manifest/entrypoint")
    if not 1<=len(m["files"])<=512:raise ValueError("Processor inventory count")
    total=0;names=set()
    for f in m["files"]:
        name=f["path"]
        if name in names or Path(name).is_absolute() or ".." in Path(name).parts:raise ValueError("Processor inventory path")
        names.add(name);p=inside(root,name);data=p.read_bytes();total+=len(data)
        if len(data)!=f["size"] or sha(data)!=f["sha256"] or total>MAX_BYTES:raise ValueError("Processor inventory integrity")
    if "processor.py" not in names:raise ValueError("Missing processor entrypoint")
    return m,sha(json.dumps(m,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()),"processor"

class Processor:
    def __init__(self,root,digest,bindings,python,approved=False,timeout=3,required=ROLES,parameters=None):
        if not approved:raise ValueError("Explicit code approval required")
        if not Path(python).is_absolute() or not Path(python).is_file():raise ValueError("Select an explicit Python environment")
        self.root=Path(root);self.digest=digest;self.bindings=json.loads(json.dumps(bindings));self.required=tuple(required)
        self.parameters=json.loads(json.dumps(parameters or {},allow_nan=False));self.timeout=timeout;self.last_sequence=-1;self.session=None
        self.last_failure=None;self.stderr_tail=b"";self.last_document=None;self.latency=None;self.lock=threading.Lock();self.closed=False
        m,actual,self.kind=inspect_processor(root)
        if digest!=actual:raise ValueError("Processor changed; select and approve again")
        self.manifest=m
        self.temp=tempfile.TemporaryDirectory(prefix="cnc-processor-");self.base=Path(self.temp.name)
        package=self.base/"package";package.mkdir()
        try:
            for f in m["files"]:
                p=inside(package,f["path"]);p.parent.mkdir(parents=True,exist_ok=True)
                data=inside(root,f["path"]).read_bytes()
                if sha(data)!=f["sha256"]:raise ValueError("Changed during snapshot")
                p.write_bytes(data)
            self.work=self.base/"data";self.work.mkdir()
            self.responses=queue.Queue(maxsize=2)
            command=_child_command(python,'vision_processor_child',[package,self.kind,self.work],self.base/'runtime',
                                   native='__compiled__' in globals() and sys.platform=='linux')
            env=os.environ.copy();env["OPENBLAS_NUM_THREADS"]="1";env["OMP_NUM_THREADS"]="1"
            from .process_tree import ProcessTree
            self.tree=ProcessTree(command,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
            self.process=self.tree.process
            def errors():
                try:
                    while True:
                        data=self.process.stderr.read1(1024)
                        if not data:break
                        self.stderr_tail=(self.stderr_tail+data)[-8192:]
                except (ValueError,OSError):pass
            self.error_reader=threading.Thread(target=errors,daemon=True);self.error_reader.start()
            self.pid=self.process.pid
            def pump():
                try:
                    while True:
                        line=self.process.stdout.readline(65537)
                        if not line:break
                        self.responses.put_nowait(line)
                except (ValueError,queue.Full):pass
                finally:
                    try:self.responses.put_nowait(b"")
                    except queue.Full:pass
            self.reader=threading.Thread(target=pump,daemon=True);self.reader.start()
            try:ready=self.responses.get(timeout=8)
            except queue.Empty:raise TimeoutError("Processor environment startup deadline")
            if not ready or json.loads(ready)!={"status":"ready"}:
                self.error_reader.join(timeout=.2)
                raise ValueError("Processor import failed: "+self.stderr_tail.decode(errors="replace")[-4000:])
        except Exception:
            if hasattr(self,"process"):self.close()
            else:self.temp.cleanup()
            raise

    def process_frame(self,frame,identity,*,raw=False,inspection=False):
        # No unbounded queue: concurrent callers are rejected, Capture owns latest source.
        if not self.lock.acquire(blocking=False):raise ValueError("Processor busy")
        try:
            self.last_inspection=None
            if self.closed:raise ValueError("Processor stopped: "+str(self.last_failure))
            if inspect_processor(self.root)[1]!=self.digest:raise ValueError("Processor bytes changed; approval revoked")
            if identity.get("clock_domain")!="host_monotonic_ns" or not identity.get("source") or not identity.get("profile_digest"):
                raise ValueError("Source/clock/profile identity")
            if type(identity["sequence"]) is not int or type(identity["captured_ns"]) is not int:raise ValueError("Sequence/clock type")
            if identity["sequence"]<=self.last_sequence or self.session not in (None,identity["session"]):raise ValueError("Replay/session mismatch")
            if identity["frame_digest"]!=frame_hash(frame) or identity["shape"]!=list(frame.shape):raise ValueError("Input identity mismatch")
            age=time.monotonic_ns()-identity['captured_ns']
            if age<0:raise ValueError('Capture clock is in the future')
            if age>800_000_000:raise NoNewFrame('Stale input')
            if frame.dtype!=np.uint8 or list(frame.shape)!=self.manifest["input"]["shape"] or frame.nbytes>MAX_BYTES:raise ValueError("Input shape/dtype")
            self.last_sequence=identity["sequence"];self.session=identity["session"]
            started=time.monotonic()
            np.save(self.work/"frame.npy",frame,allow_pickle=False)
            # Image ports currently have an explicit unsupported-preview warning
            # in VisionMap. Avoid transporting unused RGB arrays each frame.
            unused_images=[p['key'] for p in self.manifest['outputs']
                           if p['kind']=='image' and not self.bindings.get(p['key'],{}).get('role')]
            self.last_inspection=None
            request={"sequence":identity["sequence"],"context":{"identity":identity,"parameters":self.parameters,
                     'inspection':inspection,'trace_enabled':inspection and self.manifest.get('inspection',{}).get('schema')=='cv.processing-trace.v1'},
                     'unsupported_image_ports':unused_images,'inspection':inspection}
            self.process.stdin.write(json.dumps(request,allow_nan=False).encode()+b"\n");self.process.stdin.flush()
            try:line=self.responses.get(timeout=self.timeout)
            except queue.Empty:raise TimeoutError("Processor deadline")
            if len(line)>65536 or not line:raise ValueError("Processor crashed/closed: "+self.stderr_tail.decode(errors="replace")[-2000:])
            receipt=json.loads(line)
            if receipt!={"sequence":identity["sequence"],"status":"ok"}:raise ValueError("Processor error: "+str(receipt)[:1024])
            bundle=vision_wire.read(self.work/"output")
            for key in ("shape","roi","source_ref","source_revision","context_revision"):
                if key in self.manifest["input"] and bundle.get("source",{}).get(key)!=self.manifest["input"][key]:
                    raise ValueError("Returned source contract differs: "+key)
            if inspect_processor(self.root)[1]!=self.digest:raise ValueError("Processor changed during execution")
            if inspection:
                from .processing_snapshot import processor_snapshot
                self.last_inspection=processor_snapshot(self.manifest,bundle,self.bindings,self.digest,self.parameters)
            if raw:
                self.latency=time.monotonic()-started
                return bundle
            result=adapt(bundle,self.manifest["outputs"],self.bindings,identity,frame,self.required)
            self.latency=time.monotonic()-started
            result.document["processor_digest"]=self.digest;result.document["latency_s"]=self.latency;result.document["worker_pid"]=self.pid
            result.document["parameters_digest"]=sha(json.dumps(self.parameters,sort_keys=True,separators=(",",":")).encode())
            self.last_document=result.document
            if not result.document["ready"]:raise ValueError("Vision map not ready: "+str(result.document["errors"]))
            return result
        except NoNewFrame:
            # Discard an expired frame before sending it to user code. The next
            # capture may be fresh; no source/profile approval is changed.
            raise
        except Exception as error:
            self.last_failure=str(error)[:2048];self.close();raise
        finally:self.lock.release()

    def close(self):
        if self.closed:return
        self.closed=True
        if hasattr(self,"process"):
            try:self.process.stdin.close()
            except (OSError,ValueError):pass
            try:self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                print("Processor EOF drain required terminate",file=__import__("sys").stderr,flush=True)
                self.process.terminate()
                try:self.process.wait(timeout=.5)
                except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=1)
            if hasattr(self,"tree"):self.tree.close()
            if hasattr(self,"reader"):self.reader.join(timeout=.5)
            if hasattr(self,"error_reader"):self.error_reader.join(timeout=.5)
            self.process.stdout.close();self.process.stderr.close()
        self.temp.cleanup()
