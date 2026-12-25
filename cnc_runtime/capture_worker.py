"""Frame acquisition and configured vision; owned by the capture process."""
import copy
import json
import threading
import time
import cv2
import numpy as np
from PySide6 import QtCore
from .vision import detect, revision
from .scenes import render
from .screph_bridge import run_package, inspect_package, NoNewFrame

class Worker(QtCore.QThread):
    result=QtCore.Signal(object)
    failed=QtCore.Signal(str,int)
    inspection=QtCore.Signal(object)
    def __init__(self):
        super().__init__()
        self.lock=threading.Lock()
        self.config=None
        self.request=None
        self.stop_event=threading.Event()
        self.background_request=False
        self.clear_background=False
        self.scene="angled"
        self.receiver=None
        self.inspect_requested=False

    def inspect_next(self):
        with self.lock:self.inspect_requested=True

    def configure(self,profile,params,generation):
        with self.lock:
            self.config=(copy.deepcopy(profile),copy.deepcopy(params),generation)

    def source(self,kind,value,generation,profile,params):
        with self.lock:
            self.config=(copy.deepcopy(profile),copy.deepcopy(params),generation)
            self.request=(kind,value,generation)

    def run(self):
        cap=None
        source=None
        photo=None
        background=None
        seq=0
        batch_frame=None
        generation=-1
        processor=None
        processor_key=None
        import uuid
        session=uuid.uuid4().hex
        try:
            while not self.stop_event.is_set():
                with self.lock:
                    request=self.request
                    self.request=None
                    config=copy.deepcopy(self.config)
                    bg=self.background_request
                    self.background_request=False
                    clear=self.clear_background
                    self.clear_background=False
                    inspect_requested=self.inspect_requested
                if clear: background=None
                if request:
                    if processor is not None:processor.close();processor=None
                    processor_key=None
                    session=uuid.uuid4().hex
                    if cap is not None: cap.release()
                    cap=None
                    photo=None
                    background=None
                    source,value,generation=request
                    batch_frame=None
                    if source in ("camera","video"):
                        cap=cv2.VideoCapture(value)
                        cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC,1000)
                        if not cap.isOpened():
                            self.failed.emit("Не удалось открыть источник",generation)
                            source=None
                    elif source in ("photo","reference"):
                        photo=cv2.imread(str(value))
                        if photo is None:
                            self.failed.emit("Не удалось прочитать фото",generation)
                            source=None
                if not config or source is None:
                    self.msleep(30)
                    continue
                profile,params,cfg_generation=config
                if cfg_generation!=generation:
                    # A settings change keeps current source, but invalidates all old results.
                    generation=cfg_generation
                    # Explicit reconfiguration may retry a failed environment;
                    # healthy processors stay loaded when their recipe is unchanged.
                    if processor is None or getattr(processor,'closed',False):
                        if processor is not None:processor.close();processor=None
                        processor_key=None
                if source=="demo":
                    frame=render(self.scene)[0]
                elif source=="batch_demo":
                    from .multi import render as batch_render
                    if batch_frame is None:batch_frame=batch_render(self.scene)[0]
                    frame=batch_frame.copy()
                elif source=="perspective":
                    from .perspective import render as render_perspective
                    frame=render_perspective()[0]
                elif source=="screph":
                    frame=np.zeros((profile.calibration.image_size[1],profile.calibration.image_size[0],3),np.uint8)
                elif photo is not None:
                    frame=photo.copy()
                else:
                    ok,frame=cap.read()
                    if not ok:
                        self.failed.emit("Конец видео / камера потеряна",generation)
                        source=None
                        continue
                timestamp=time.monotonic()
                seq+=1
                if bg:
                    background=frame.copy()
                try:
                    if source=="reference" or (source not in ("demo","batch_demo","perspective","screph") and profile.calibration.purpose!="physical"):
                        self.result.emit((generation,frame,None,source,seq))
                    else:
                        supplied=None
                        settings=profile.recognition
                        if settings.get("mode") not in (None,"package","exchange","processor","processors"):raise ValueError("Обработка Screph заблокирована")
                        map_result=None
                        # Material-zone geometry is consumed by detect(), not
                        # by the approved image recipe or its process lifecycle.
                        key=json.dumps({k:v for k,v in settings.items() if k!='zones'},sort_keys=True)
                        if processor is not None and (key!=processor_key or request):
                            processor.close();processor=None
                        if settings.get("mode") in ("processor","processors"):
                            from .vision_processor import Processor
                            from .screph_bridge import frame_hash
                            if processor is None:
                                # Startup failure was already reported. Keep that
                                # original cause visible and wait for explicit
                                # reconfiguration instead of overwriting it on
                                # every subsequent frame or retrying user code.
                                if processor_key==key:raise NoNewFrame()
                                processor_key=key
                                if settings['mode']=='processors':
                                    from .processor_pipeline import ProcessorPipeline
                                    processor=ProcessorPipeline(settings['processors'])
                                else:
                                    processor=Processor(settings["package"],settings["digest"],settings["bindings"],
                                        settings["python"],settings.get("approved",False),parameters=settings.get("parameters",{}))
                                # Environment startup is not a fresh capture; acquire the next frame.
                                continue
                            identity={"source":str(source),"session":session,"sequence":seq,"captured_ns":round(timestamp*1e9),
                                      "clock_domain":"host_monotonic_ns","frame_digest":frame_hash(frame),"shape":list(frame.shape),
                                      "profile_digest":revision(profile,params)}
                            map_result=processor.process_frame(frame,identity,**({'inspection':True} if inspect_requested else {}))
                            if inspect_requested:
                                snapshots=processor.last_inspection
                                if not isinstance(snapshots,list):snapshots=[snapshots]
                                self.inspection.emit((generation,frame,identity,snapshots))
                                with self.lock:self.inspect_requested=False
                        elif inspect_requested:
                            self.inspection.emit((generation,frame,{'sequence':seq,'source':source,'captured_ns':round(timestamp*1e9)},[]))
                            with self.lock:self.inspect_requested=False
                        if settings.get("mode")=="package":
                            supplied=run_package(settings["package"],settings["port"],frame,settings["digest"],settings.get("approved",False))
                        elif settings.get("mode")=="exchange":
                            if self.receiver is None:raise ValueError("Обработка Screph: нет подключения")
                            if self.receiver.request["revision"]!=revision(profile,params):raise ValueError("Настройки/калибровка изменены: переподключите Screph")
                            if inspect_package(settings["package"])[1]!=settings["digest"]:raise ValueError("Схема изменена: переподключитесь")
                            frame,supplied,meta=self.receiver.receive()
                            if profile.calibration.purpose=="synthetic" and meta["source_kind"]!="recorded":raise ValueError("Физический источник требует физической калибровки")
                            timestamp=meta["captured_ns"]/1e9
                            if list(frame.shape[1::-1])!=profile.calibration.image_size:raise ValueError("Screph frame size")
                        processed=time.monotonic()
                        obs=detect(frame,profile,params,seq,timestamp,background,supplied,vision_map=map_result)
                        obs.pipeline_timing={"acquired":timestamp,"processed":processed,"detected":time.monotonic()}
                        self.result.emit((generation,frame,obs,source,seq))
                except NoNewFrame:
                    pass # unchanged mailbox is not another observation; age gate still expires
                except Exception as e:
                    if inspect_requested:
                        snapshots=getattr(processor,'last_inspection',None)
                        if snapshots:
                            if not isinstance(snapshots,list):snapshots=[snapshots]
                            self.inspection.emit((generation,frame,{**identity,'error':str(e)},snapshots))
                        else:self.inspection.emit((generation,None,{'error':str(e)},[]))
                        with self.lock:self.inspect_requested=False
                    self.failed.emit(str(e),generation)
                if photo is not None:
                    # Still photos cannot supply independent temporal confirmation.
                    source=None
                # 10 Hz ceiling includes processing and delivery; do not add
                # another 100 ms after an already expensive fresh-frame cycle.
                self.msleep(max(1,round(100-(time.monotonic()-timestamp)*1000)))
        finally:
            if processor is not None:processor.close()
            if cap is not None: cap.release()
