"""Public source-delivery adapter. Local code is trusted ONLY by explicit operator opt-in.
A child process and budgets are not an OS security sandbox.
"""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
import cv2
import numpy as np
MAX_BYTES=64*1024*1024
MAX_FRAME_AGE_NS=3_000_000_000
class NoNewFrame(ValueError):pass
def sha(data):return hashlib.sha256(data).hexdigest()
def frame_hash(frame):return sha(np.ascontiguousarray(frame).tobytes())
def inside(root,name):
    return _inside_resolved(Path(root).resolve(),name)

def _inside_resolved(root,name):
    """Validate a member against a root already resolved in this inspection."""
    relative=Path(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:raise ValueError("Путь вне выбранного каталога")
    p=root
    for part in relative.parts:
        p=p/part
        if p.is_symlink():raise ValueError("Symlink package path")
    p=p.resolve()
    if not p.is_relative_to(root):raise ValueError("Путь вне выбранного каталога")
    return p
def read_json(path):
    path=Path(path)
    if path.stat().st_size>1024*1024:raise ValueError("JSON слишком велик")
    return json.loads(path.read_text(encoding="utf-8"))

def _child_command(python, module, arguments, runtime_destination, *, native=False):
    """Keep the selected interpreter and the caller's existing process owner."""
    if module not in ('screph_child', 'vision_processor_child'):
        raise ValueError('Unknown CNC Runtime child')
    if not native:
        return [str(python), '-I', '-B', str(Path(__file__).with_name(module + '.py')), *map(str, arguments)]
    extension = 'cnc_runtime.cpython-312-x86_64-linux-gnu.so'
    package_file = Path(sys.modules['cnc_runtime'].__file__).resolve()
    candidates = (package_file.parent, Path(__file__).resolve().parent.parent)
    runtime_root = next((p for p in candidates if (p / extension).is_file()), None)
    if runtime_root is None:
        # The application executable owns a validated sidecar. Its staged copy
        # shares the request/Processor temporary directory and cleanup lifetime.
        from runtime.native_payload import stage_payload
        runtime_root = stage_payload('cnc-runtime', runtime_destination)
        if runtime_root is None:
            raise ValueError('CNC Runtime native payload is missing from this application installation')
    from .distribution import NATIVE_ABI_GUARD
    bootstrap = (NATIVE_ABI_GUARD + '\nsys.path.insert(0, ' + repr(str(Path(runtime_root).resolve())) + ')\n'
                 + 'from cnc_runtime.' + module + ' import main\nmain()\n')
    return [str(python), '-I', '-B', '-c', bootstrap, *map(str, arguments)]

def inspect_package(root):
    root=Path(root).resolve();m=read_json(root/"manifest.json")
    if m.get("json_role")!="cv_code_manifest" or m.get("schema_version")!="2.0.0":
        raise ValueError("Требуется штатный manifest cv_code_manifest 2.0.0")
    if m.get("entrypoint")!={"module":"pipeline","callable":"run"}:raise ValueError("Неизвестная точка входа")
    files=m["files"]
    if len(files)>512:raise ValueError("Слишком много файлов")
    total=0
    for record in files:
        p=_inside_resolved(root,record["path"])
        size=p.stat().st_size;total+=size
        if total>MAX_BYTES or size!=record["size"] or sha(p.read_bytes())!=record["sha256"]:
            raise ValueError("Нарушена целостность схемы")
    digest=sha(json.dumps(m,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode())
    return m,digest
def to_mask(bundle,port,size):
    if bundle.get("schema_version")!="1.0.0":raise ValueError("Неизвестная версия CV результата")
    p=bundle["ports"][port];source=bundle["source"]
    if p["kind"] not in ("mask","contours") or p["state"] not in ("present","empty"):
        raise ValueError("Результат не mask/contours или недоступен")
    if p["coordinate_space"]!="base_roi" or p.get("units")!="px":
        raise ValueError("Неизвестная система координат/единицы")
    roi=source["roi"];x,y,w,h=roi
    if any(type(v) is not int for v in roi) or min(x,y)<0 or min(w,h)<=0 or x+w>size[0] or y+h>size[1]:
        raise ValueError("ROI вне кадра")
    if list(p["roi_offset"])!=[x,y] or list(source["shape"][:2])!=[size[1],size[0]]:
        raise ValueError("ROI offset/размер источника не соответствует кадру")
    local=np.zeros((h,w),np.uint8)
    if p["kind"]=="mask":
        a=p["value"]
        if not isinstance(a,np.ndarray) or a.shape!=(h,w) or a.dtype!=np.uint8:
            raise ValueError("Неверная маска")
        local=(a>0).astype(np.uint8)*255
    else:
        contours=p["value"]
        if not isinstance(contours,(list,tuple)) or len(contours)>4096:raise ValueError("Неверные контуры")
        for c in contours:
            a=np.asarray(c)
            if a.size>2000000 or a.ndim not in (2,3) or a.shape[-1]!=2 or not np.isfinite(a).all():
                raise ValueError("Неверные точки контура")
            a=a.reshape(-1,2)
            if len(a)<3 or np.any(a<0) or np.any(a>=[w,h]):raise ValueError("Контур вне ROI")
            cv2.fillPoly(local,[np.rint(a).astype(np.int32)],255)
    if p["state"]=="empty" and local.any():raise ValueError("Empty state противоречит маске")
    result=np.zeros((size[1],size[0]),np.uint8)
    result[y:y+h,x:x+w]=local # ROI offset exactly ONCE
    return result
def run_package(root,port,frame,expected_digest,approved=False,timeout=6):
    if not approved:raise ValueError("Подтвердите запуск локального Python-кода")
    m,digest=inspect_package(root)
    if digest!=expected_digest:raise ValueError("Схема изменена: повторно выберите и подтвердите")
    if list(frame.shape)!=m["input"]["shape"]:raise ValueError("Размер кадра не соответствует схеме Screph")
    # Snapshot only manifest-declared files: no outside paths or mutable checkout imports.
    with tempfile.TemporaryDirectory(prefix="cnc-cv-") as temp:
        temp=Path(temp);package=temp/"package";package.mkdir()
        for record in m["files"]:
            p=inside(package,record["path"]);p.parent.mkdir(parents=True,exist_ok=True)
            data=inside(root,record["path"]).read_bytes()
            if sha(data)!=record["sha256"]:raise ValueError("Схема изменилась при копировании")
            p.write_bytes(data)
        np.save(temp/"frame.npy",frame,allow_pickle=False)
        command=_child_command(sys.executable,'screph_child',
                               [package,temp/'frame.npy',temp/'mask.npy',port],temp/'runtime',
                               native='__compiled__' in globals() and sys.platform=='linux')
        r=subprocess.run(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=timeout)
        if r.returncode==78:raise ValueError('Native CNC Runtime requires CPython 3.12 on Linux x86_64; select a compatible Python environment')
        if r.returncode:raise ValueError("Процесс Screph завершился с ошибкой; проверьте схему в Screph")
        if (temp/"mask.npy").stat().st_size>MAX_BYTES:raise ValueError("CV output budget")
        mask=np.load(temp/"mask.npy",allow_pickle=False)
    if inspect_package(root)[1]!=digest:raise ValueError("Схема изменена во время обработки")
    if mask.shape!=frame.shape[:2] or mask.dtype!=np.uint8:raise ValueError("CV mask contract")
    return mask
REPLACE_TIMEOUT=0.5
REPLACE_INTERVAL=0.005
def atomic_replace(tmp,path):
    """Single writer per exchange. Retry only Windows destination contention.

    Windows may report ERROR_ACCESS_DENIED (5), not just SHARING_VIOLATION
    (32), for replacement of a file opened without FILE_SHARE_DELETE.
    A real persistent ACL denial is still raised, with its original winerror.
    Neither bytes nor capture/publication timestamps are rebuilt on retry.
    """
    deadline=time.monotonic()+REPLACE_TIMEOUT
    while True:
        try:
            os.replace(tmp,path)
            return
        except OSError as error:
            if (sys.platform!="win32" or getattr(error,"winerror",None) not in (5,32,33)
                    or not Path(path).is_file() or not Path(tmp).is_file()):
                raise
            remaining=deadline-time.monotonic()
            if remaining<=0:
                if hasattr(error,"add_note"):
                    error.add_note("Atomic exchange publication deadline exceeded: "+str(path))
                raise
            time.sleep(min(REPLACE_INTERVAL,remaining))
def atomic_json(path,data):
    path=Path(path);tmp=path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False),encoding="utf-8")
        atomic_replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)
def connect_exchange(root,recipe_digest,revision,port):
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True)
    request={"version":1,"token":uuid.uuid4().hex,"recipe_digest":recipe_digest,"revision":revision,
             "port":port,"clock_domain":"host_monotonic_ns","requested_ns":time.monotonic_ns()}
    atomic_json(root/"connection.json",request)
    return request
def publish(root,request,frame,mask,sequence,session,recipe_digest,captured_ns,source_kind):
    root=Path(root);payload=root/"payload.npz";tmp=root/"payload.tmp"
    published_ns=time.monotonic_ns()
    try:
        with tmp.open("wb") as f:np.savez_compressed(f,frame=frame,mask=mask)
        data=tmp.read_bytes()
        if len(data)>MAX_BYTES:raise ValueError("Exchange budget")
        atomic_replace(tmp,payload)
    finally:
        tmp.unlink(missing_ok=True)
    meta={"version":1,"token":request["token"],"session":session,"sequence":sequence,
          "recipe_digest":recipe_digest,"source_digest":frame_hash(frame),
          "revision":request["revision"],"port":request["port"],"frame_hash":frame_hash(frame),
          "frame_size":list(frame.shape[1::-1]),"captured_ns":captured_ns,"published_ns":published_ns,
          "clock_domain":"host_monotonic_ns","coordinate_space":"source_image_px","units":"px",
          "roi":[0,0,frame.shape[1],frame.shape[0]],"status":"ok","errors":[],
          "source_kind":source_kind,"payload":"payload.npz","payload_sha256":sha(data)}
    atomic_json(root/"result.json",meta)
class Receiver:
    def __init__(self,root,request):
        self.root=Path(root);self.request=request;self.last=-1;self.session=None;self.previous=None
    def receive(self):
        root=self.root
        if len(list(root.iterdir()))>8 or sum(p.stat().st_size for p in root.iterdir() if p.is_file())>MAX_BYTES+2*1024*1024:
            raise ValueError("Exchange file budget")
        m=read_json(root/"result.json")
        for k,v in {"version":1,"token":self.request["token"],"recipe_digest":self.request["recipe_digest"],
                    "revision":self.request["revision"],"port":self.request["port"],
                    "clock_domain":"host_monotonic_ns","coordinate_space":"source_image_px","units":"px","status":"ok"}.items():
            if m.get(k)!=v:raise ValueError("Подключение: неверное поле "+k)
        if m["errors"]:raise ValueError("CV error")
        if type(m["sequence"]) is not int:raise ValueError("Sequence type")
        if self.session is not None and m["session"]!=self.session:raise ValueError("Сессия изменена: переподключитесь")
        now=time.monotonic_ns()
        if not self.request["requested_ns"]<=m["captured_ns"]<=m["published_ns"]<=now or now-m["captured_ns"]>MAX_FRAME_AGE_NS:
            raise ValueError("Устаревший кадр / неизвестная clock domain")
        p=inside(root,m["payload"])
        if p.stat().st_size>MAX_BYTES:raise ValueError("Payload budget")
        data=p.read_bytes()
        if sha(data)!=m["payload_sha256"]:raise ValueError("Payload hash")
        import zipfile,io
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if len(z.infolist())!=2 or sum(i.file_size for i in z.infolist())>MAX_BYTES:
                raise ValueError("Unsafe array archive")
        with np.load(io.BytesIO(data),allow_pickle=False) as arrays:
            frame=arrays["frame"].copy();mask=arrays["mask"].copy()
        if frame.dtype!=np.uint8 or frame.ndim!=3 or frame.shape[2]!=3 or mask.dtype!=np.uint8 or mask.shape!=frame.shape[:2]:
            raise ValueError("Array contract")
        if m["frame_size"]!=list(frame.shape[1::-1]) or frame_hash(frame)!=m["frame_hash"] or m["source_digest"]!=m["frame_hash"]:
            raise ValueError("Frame hash/size")
        if m["roi"]!=[0,0,frame.shape[1],frame.shape[0]]:raise ValueError("Exchange ROI")
        if m==self.previous:raise NoNewFrame("Ожидание нового кадра")
        if m["sequence"]<=self.last:raise ValueError("Replay sequence")
        self.previous=m.copy()
        self.last=m["sequence"];self.session=m["session"]
        return frame,mask,m
