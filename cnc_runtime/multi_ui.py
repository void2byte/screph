"""Standalone Qt batch surface; actual segment playback, no hardware adapter."""
from .diagnostic_presentation import diagnostic_document
import copy
import json
import time
import threading
import hashlib
from pathlib import Path
import cv2
import numpy as np
from PySide6 import QtCore,QtGui,QtWidgets as W
from .multi import Batch,profile,render,SOURCE,digest
from .vision import detect,Parameters
from .delivery_worker import ApplyWorker

class Transfer(ApplyWorker):
    def abort(self,reason):
        self.complete({"status":"unknown_or_not_performed","loaded":False,"error":reason})
        self.process.closeWriteChannel()
        if self.process.state()!=QtCore.QProcess.NotRunning:
            QtCore.QTimer.singleShot(3000,self.kill)
    def kill(self):
        if self.process.state()!=QtCore.QProcess.NotRunning:self.process.kill()

class Preparation(QtCore.QThread):
    result=QtCore.Signal(object,object,int)
    def __init__(self,b,p,h,source,parent,radius=1,margin=2,safe_margin=10):
        super().__init__(parent);self.b=copy.deepcopy(b);self.p=copy.deepcopy(p);self.h=h;self.source=source;self.epoch=b.epoch;self.cancel=threading.Event();self.radius=radius;self.margin=margin;self.safe_margin=safe_margin
    def run(self):
        try:
            prepared=self.b.prepare(self.p,self.h,source=self.source,radius=self.radius,margin=self.margin,safe_margin=self.safe_margin,cancel=self.cancel)
            from .clamps import expanded_obstacles
            from . import placement
            from .toolpath import parse
            masks=[];clearances=[]
            for item in prepared["manifest"]["items"]:
                pose=self.b.anchor[item["stock_id"]-1]
                path=parse(item["path"])
                clear=placement.clearance(self.p,pose,path,self.radius,self.margin+placement.stability_reserve(pose))
                masks.append(expanded_obstacles(path.transformed(pose),getattr(self.b.last.obstacle_mask,"fixture",self.b.last.obstacle_mask),self.p.calibration,clear))
                clearances.append(clear)
            prepared["_routing_cache"]=self.b.routing_cache
            prepared["fixture_preview"]=np.maximum.reduce(masks)
            prepared["fixture_clearances_mm"]=clearances
            self.result.emit(prepared,None,self.epoch)
        except Exception as e:self.result.emit(None,str(e),self.epoch)

class SourceLoad(QtCore.QThread):
    result=QtCore.Signal(object,object,int)
    def __init__(self,path,generation,parent):
        super().__init__(parent);self.path=path;self.generation=generation;self.cancel=threading.Event()
    def run(self):
        source=None;error=None
        try:
            from .toolpath import parse
            if Path(self.path).stat().st_size>8_000_000:raise ValueError("G-code превышает 8 MB")
            source=Path(self.path).read_text(encoding="utf-8");parse(source)
        except Exception as e:error=str(e)
        if not self.cancel.is_set():self.result.emit(source,error,self.generation)

class Validation(QtCore.QThread):
    result=QtCore.Signal(object,object,int,float)
    def __init__(self,b,p,frozen,parent):
        super().__init__(parent);self.b=copy.deepcopy(b);self.p=copy.deepcopy(p);self.frozen=copy.deepcopy(frozen)
        self.cancel=threading.Event();self.evidence=self.b.evidence_key()
    def run(self):
        error=None
        try:self.b.validate(self.frozen,self.p,require_fresh=False)
        except Exception as e:error=str(e)
        if not self.cancel.is_set():self.result.emit(self.frozen,error,self.b.epoch,self.b.last.timestamp)

class Window(W.QMainWindow):
    def __init__(self, *, demo=False, target_platform=None):
        super().__init__();self.title_source="CNC Runtime";self.setWindowTitle(self.tr("CNC Runtime"))
        self.generation=0;self.closing=False;self.attempt=None;self.notifications=0;self.last_notice=None;self.drain_result=None;self.source_kind="batch_demo" if demo else None;self.source_value=None;self.validator=None;self.loader=None;self.loading=False
        self.resize(1366,768);self.p=profile();self.batch=Batch();self.seq=0;self.variant="normal"
        self.source=SOURCE if demo else '';self.source_is_demo=demo;self.frame=np.zeros((800,1200,3),np.uint8);self.truth=render(truth_only=True)[1];self.transfer=None;self.receipt=None;self.receipt_history=[];self.frozen=None
        if not demo:self.p.nesting.update(source=1,arc=0,circle=0,cross=0)
        self.search_paused=False;self.rejected_evidence=None
        self.preparer=None;self.prepare_error=None;self.play=0.;self.playing=False;self.last_time=time.monotonic()
        self.displayed_revision=None
        self.preview=None;self.preview_frame=None;self.preview_poses=[];self.preview_obstacles=None;self.latest_observation=None
        self.reset_reasons=[];self.timings={"delivery_age_s":[],"pipeline":[],"tick_s":[],"preparation_s":[]}
        from .daily_view import build
        build(self)
        from .authoring_client import AuthoringClient
        self.authoring_client=AuthoringClient(self)
        from .batch_capture import Capture
        self.worker=Capture(self);self.worker.scene="normal"
        self.worker.result.connect(self.observed);self.worker.failed.connect(self.failure)
        from .processing_inspector import ProcessingInspector
        self.processing_inspector=ProcessingInspector(self)
        self.receiver.currentIndexChanged.connect(lambda:self.revoke("Получатель изменён",False))
        self.attest.toggled.connect(self.attestation_changed)
        self.enabled.toggled.connect(lambda:self.revoke("Режим изменён",False))
        self.worker.start()
        if demo:self.configure_source()
        else:self.restore_workflow()
        if target_platform is not None:self.set_target(target_platform)
        self.ui_text.add(self.update_source_label)
        self.ui_text.add(self.retranslate_details)
        self.ui_text.add(self.retranslate_live_labels)
        self.drain_timer=QtCore.QTimer(self);self.drain_timer.timeout.connect(self.drain)
        self.timer=QtCore.QTimer(self);self.timer.timeout.connect(self.tick);self.timer.start(100)
    def set_target(self,value):
        from .target_platform import validate_target
        value=validate_target(value)
        with QtCore.QSignalBlocker(self.target_platform):self.target_platform.setCurrentIndex(self.target_platform.findData(value["platform_id"]))
        with QtCore.QSignalBlocker(self.target_name):self.target_name.setText(value["custom_name"])
        self.target_changed()
    def target_changed(self,*_):
        from .target_platform import target
        platform_id=self.target_platform.currentData()
        self.target_name.setEnabled(platform_id=="custom")
        if platform_id!="custom":
            with QtCore.QSignalBlocker(self.target_name):self.target_name.clear()
        value=target(platform_id,self.target_name.text())
        if self.batch.set_target(value):
            self.search_paused=False;self.rejected_evidence=None
            self.apply.setEnabled(False);self.attempt=None;self.prepare_error=None
            if self.preparer and self.preparer.isRunning():self.preparer.cancel.set()
            if self.transfer and self.transfer.isRunning():self.transfer.abort("Платформа CNC изменена")
        self.update_target_note()
    def update_target_note(self):
        from .target_platform import CUSTOM_BLOCKER
        text={"linuxcnc":"Готовится offline файл LinuxCNC; проверьте его в предпросмотре контроллера.",
              "ncstudio":"Готовится offline файл NcStudio с приращениями IJ; проверьте диалект и G54 в контроллере.",
              "custom":CUSTOM_BLOCKER}[self.target_platform.currentData()]
        self.target_note.setText(self.tr(text))
    def runtime_ports(self):
        if self.p.recognition.get('mode')=='processors':
            self.processing_roles.edit()
            return
        from .vision_bindings_ui import BindingsDialog
        from .vision_processor import inspect_processor
        try:
            r=self.p.recognition;m,_,_=inspect_processor(r["package"])
            dialog=BindingsDialog(m["outputs"],r["bindings"],self)
            vm=getattr(self.latest_observation,"vision_map",None)
            if vm:dialog.update_runtime(vm.document["ports"])
            if dialog.exec()==W.QDialog.Accepted:
                r["bindings"]=dialog.bindings;self.revoke("Назначение выходов изменено")
        except Exception as e:self.status.setText(str(e))
    def load_gcode(self):
        file,_=W.QFileDialog.getOpenFileName(self,"G-code")
        if file:
            if self.loader and self.loader.isRunning():return
            self.revoke("Загрузка общего G-code")
            self.loading=True
            self.loader=SourceLoad(file,self.generation,self)
            self.loader.result.connect(self.loaded_source);self.loader.start()
    def loaded_source(self,source,error,generation):
        self.loading=False
        if self.closing or generation!=self.generation:return
        if error:self.prepare_error=error;self.attempt=self.batch.epoch;return
        self.source=source;self.source_is_demo=False;self.revoke("G-code изменён")
    def attestation_changed(self,checked):
        if not checked:
            self.apply.setEnabled(False)
            if self.transfer and self.transfer.isRunning():self.transfer.abort("Подтверждение снято")
    def choose(self):
        d=W.QFileDialog.getExistingDirectory(self,self.tr("Папка получателя"),str(self.folder))
        if d:self.folder=Path(d);self.revoke("Получатель изменён",False)
    def effective_profile(self):
        p=copy.deepcopy(self.p);p.calibration.stock_height_mm=self.height_input.value()
        if p.calibration.stock_height_mm or p.calibration.camera_model:p.calibration.qualify_height()
        p.validate();return p
    def cancel_search(self):
        self.revoke("Поиск отменён",False);self.search_paused=True
    def revoke(self,reason,reconfigure=True):
        self.search_paused=False;self.rejected_evidence=None
        self.batch.revoke(reason);self.apply.setEnabled(False);self.attempt=None;self.prepare_error=None
        if self.preparer and self.preparer.isRunning():self.preparer.cancel.set()
        if self.transfer and self.transfer.isRunning():self.transfer.abort(reason)
        if reconfigure:self.configure_source()
    def configure_source(self):
        self.generation+=1
        # A new capture child starts its sequence at one. Old generations are
        # rejected by observed(); do not compare their counter with this source.
        self.seq=0;self.batch.last=None;self.latest_observation=None
        self.update_source_label()
        if self.source_kind is None:
            self.worker.configure(self.p,Parameters(**self.p.params),self.generation)
            return
        try:
            p=self.effective_profile();self.worker.scene=self.variant
            self.worker.source(self.source_kind,self.source_value,self.generation,p,Parameters(**p.params))
        except Exception as e:
            self.prepare_error=str(e)
            self.worker.configure(self.p,Parameters(**self.p.params),self.generation)
    def failure(self,reason,generation):
        if generation!=self.generation or self.closing:return
        self.batch.revoke(reason);self.prepare_error=reason;self.apply.setEnabled(False)
        if self.transfer and self.transfer.isRunning():self.transfer.abort(reason)
    def selected_profile(self):
        from .calibration import Profile
        pf,_=W.QFileDialog.getOpenFileName(self,self.tr("Физический профиль камеры/стола"),filter="JSON (*.json)")
        if not pf:return None
        p=Profile.load(pf)
        if p.calibration.purpose!="physical":raise ValueError("Для камеры/фото нужен физический профиль, не synthetic homography")
        return p
    def set_input(self,p,kind,value):
        self.p=copy.deepcopy(p);self.source_kind=kind;self.source_value=value
        if kind!='batch_demo' and self.source_is_demo:
            self.source='';self.source_is_demo=False
            self.p.nesting.update(source=1,arc=0,circle=0,cross=0)
        self.nesting_controls.restore()
        self.zone_controls.restore()
        self.processing_roles.refresh()
        self.allowed_angles.setCurrentText(", ".join(map(str,p.placement_angles_deg)))
        self.height_input.blockSignals(True);self.height_input.setValue(p.calibration.stock_height_mm);self.height_input.blockSignals(False)
        self.revoke("Источник/профиль изменены")
    def camera(self):
        try:
            p=self.selected_profile()
            if p:
                self.set_input(p,"camera",self.device.value())
                self.set_runtime_title("CNC Runtime — камера с выбранным профилем")
        except Exception as e:self.status.setText(str(e))
    def load(self):
        image,_=W.QFileDialog.getOpenFileName(self,self.tr("Фото"))
        if not image:return
        try:
            p=self.selected_profile()
            if p:
                self.set_input(p,"photo",image)
                self.set_runtime_title("CNC Runtime — фото, нет live подтверждения")
        except Exception as e:self.status.setText(str(e))
    def change_scene(self,v):
        self.preview=None;self.variant=self.scene.itemData(v)
        self.source=SOURCE;self.source_is_demo=True
        self.truth=render(self.variant,truth_only=True)[1];self.set_input(profile(),"batch_demo",None);self.reset()
        self.set_runtime_title("CNC Runtime — синтетическая демонстрация")
    def start(self):
        if self.preview:self.playing=True
    def reset(self):
        self.reset_reasons.append({"at":time.monotonic(),"reason":"explicit reset / scene change"})
        self.play=0.;self.playing=False
    def apply_batch(self):
        try:
            if not self.attest.isChecked():raise ValueError("Подтвердите зажим / Z")
            if self.transfer and self.transfer.isRunning():return
            if self.closing or not self.enabled.isChecked() or self.batch.prepared is None:raise ValueError("Партия не готова")
            if not self.preview or self.displayed_revision!=self.preview["revision"] or self.preview["revision"]!=self.batch.prepared["revision"]:raise ValueError("Показано другое предложение")
            frozen=copy.deepcopy(self.preview);token=self.consume_key(frozen)
            if self.is_consumed(frozen):raise ValueError("Повтор запрещён")
            self.batch.consumed.add(token);self.batch.consumed_evidence[token]=copy.deepcopy(frozen);self.frozen=frozen;self.receipt=None
            mode=self.receiver.currentData()
            request={k:frozen[k] for k in ("revision","program","sha256")}
            request.update(schema=2,target=copy.deepcopy(frozen["manifest"]["target"]),mode=mode,axes=list(self.p.calibration.acquisition_axes_mm),synthetic=self.p.calibration.purpose=="synthetic",valid_until_monotonic=0)
            if mode=="folder":request["output_directory"]=str(self.folder.resolve())
            self.transfer=Transfer(request,self);self.validation_cache=None
            env=QtCore.QProcessEnvironment.systemEnvironment();env.insert("CNCVISION_PREPARED_DIRECTORY",str(self.folder.resolve()))
            self.transfer.process.setProcessEnvironment(env)
            self.transfer.ready.connect(lambda:setattr(self,"ready_seq",self.seq))
            self.transfer.result.connect(self.received);self.transfer.start()
        except Exception as e:self.status.setText(str(e))
    def received(self,r):
        r['ui_received_monotonic']=time.monotonic()
        r['ui_observation_age_s']=None if self.batch.last is None else time.monotonic()-self.batch.last.timestamp
        self.receipt=copy.deepcopy(r);self.receipt_history.append(copy.deepcopy(r));self.details.setPlainText(json.dumps(diagnostic_document(r),ensure_ascii=False,indent=2))
    def prepared_result(self,result,error,epoch):
        if not self.closing and epoch==self.batch.epoch:
            if self.preparer.cancel.is_set():return
            self.apply.setEnabled(False)
            if result:
                p=self.effective_profile()
                if result["manifest"]["settings"]!=digest([p.to_dict(),self.height_input.value(),self.radius.value(),self.margin.value(),self.safe_margin.value(),self.source,self.batch.target]):return
                # Epoch tracks geometry/source changes, never transient freshness gaps.
                if result["manifest"]["observation_revision"]!=self.batch.last.revision:return
                m=result["manifest"];o=self.batch.last
                if m["source_identity"]!=self.batch.identity(o) or m["safety_key"]!=self.batch.safety_key(o):return
                if len(m["stocks"])!=len(o.candidates):return
                for stock,pose in zip(m["stocks"],o.candidates):
                    a=stock["pose"]
                    if a["source_id"]!=pose.source_id or max(abs(a[k]-getattr(pose,k)) for k in ("x","y","length","width"))>.4 or abs((a["angle"]-pose.angle+90)%180-90)>.4:return
            if result:self.batch.routing_cache=result.pop("_routing_cache",None)
            self.batch.prepared=result;self.prepare_error=error
            self.timings["preparation_s"].append(time.monotonic()-self.prepare_started)
            if result:
                same=self.preview is not None and self.preview["sha256"]==result["sha256"] and all(self.preview["manifest"][key]==result["manifest"][key] for key in ("settings","stocks","fixtures_sha256"))
                if not same:
                    restart=self.playing or self.play>0
                    self.play=0.;self.playing=restart
                self.preview=copy.deepcopy(result);self.preview_frame=self.frame.copy()
                self.preview_profile=self.effective_profile();self.preview_poses=copy.deepcopy(self.batch.anchor);self.preview_obstacles=self.batch.last.obstacle_mask.copy()
    def consume_key(self,frozen):
        m=frozen["manifest"]
        return digest([m["items"],m["settings"],m["fixtures_sha256"],frozen["sha256"]])
    def is_consumed(self,frozen):
        key=self.consume_key(frozen)
        if key in self.batch.consumed:return True
        m=frozen["manifest"]
        for token,old in self.batch.consumed_evidence.items():
            if token not in self.batch.consumed:continue
            n=old["manifest"]
            if n["settings"]!=m["settings"] or n["fixtures_sha256"]!=m["fixtures_sha256"] or len(n["items"])!=len(m["items"]):continue
            same=True
            for a,b in zip(n["items"],m["items"]):
                a=a["pose"];b=b["pose"]
                if max(abs(a[k]-b[k]) for k in ("x","y","length","width"))>.4 or abs((a["angle"]-b["angle"]+90)%180-90)>.4:
                    same=False;break
            if same:return True
        return False
    def validated(self,frozen,error,epoch,timestamp,*,from_fresh_frame=False):
        t=self.transfer
        if self.closing or not t or not t.isRunning() or t.sent:return
        try:
            if error:raise ValueError(error)
            if epoch!=self.batch.epoch or self.batch.prepared is None or frozen["revision"]!=self.batch.prepared["revision"]:raise ValueError("Предложение отозвано")
            if not self.preview or self.displayed_revision!=frozen["revision"] or self.preview["revision"]!=frozen["revision"] or self.preview["program"]!=frozen["program"]:raise ValueError("Просмотр изменился")
            if not self.attest.isChecked() or not self.enabled.isChecked():raise ValueError("Подтверждение отозвано")
            key=self.validator.evidence
            if key!=self.batch.evidence_key():raise ValueError("Геометрия проверки изменилась")
            self.validation_cache=(frozen,key,epoch)
            # Do not spend the remaining frame lifetime after a long validation
            # worker result. Reuse its exact geometry proof on the NEXT matching
            # camera observation, then send only the small commit message.
            if not from_fresh_frame:return
            if not self.batch.fresh():return
            timestamp=self.batch.last.timestamp
            m=frozen["manifest"];p=self.effective_profile()
            if m["settings"]!=digest([p.to_dict(),self.height_input.value(),self.radius.value(),self.margin.value(),self.safe_margin.value(),self.source,self.batch.target]):raise ValueError("Настройки изменились")
            if m["fixtures_sha256"]!=hashlib.sha256(self.batch.last.obstacle_mask.tobytes()).hexdigest():raise ValueError("Крепления изменились")
            req=copy.deepcopy(t.request);req["valid_until_monotonic"]=timestamp+.8
            if not self.batch.fresh():return
            if time.monotonic()>=t.started_at+30:raise ValueError("Apply deadline")
            t.dispatch(req)
        except Exception as e:t.abort(str(e))
    def observed(self,payload):
        generation,frame,obs,kind,seq=payload
        if generation!=self.generation or self.closing:return
        self.frame=frame;self.seq=seq
        self.latest_observation=obs
        if obs is not None:self.zone_controls.update_observation(obs);self.authoring.observation(obs)
        if obs is None:self.failure("Нет физической калибровки",generation);return
        try:
            self.effective_profile()
            self.timings["delivery_age_s"]=(self.timings["delivery_age_s"]+[time.monotonic()-obs.timestamp])[-200:]
            self.timings["pipeline"]=(self.timings["pipeline"]+[{**getattr(obs,"pipeline_timing",{}),"delivered":time.monotonic()}])[-200:]
            old_epoch=self.batch.epoch;valid=self.batch.observe(obs)
            if self.rejected_evidence and self.batch.evidence_key()!=self.rejected_evidence:
                self.rejected_evidence=None;self.search_paused=False
            if self.batch.epoch!=old_epoch:
                self.apply.setEnabled(False)
                self.attempt=None;self.prepare_error=None
                if self.preparer and self.preparer.isRunning():self.preparer.cancel.set()
                if self.transfer and self.transfer.isRunning():self.transfer.abort("Партия или крепления изменились")
            if not self.enabled.isChecked():self.batch.prepared=None;return
            if valid and not self.search_paused and not self.loading and self.batch.prepared is None and self.attempt!=self.batch.epoch and not (self.preparer and self.preparer.isRunning()):
                self.attempt=self.batch.epoch;self.prepare_started=time.monotonic()
                self.preparer=Preparation(self.batch,self.effective_profile(),self.height_input.value(),self.source,self,self.radius.value(),self.margin.value(),self.safe_margin.value())
                self.preparer.result.connect(self.prepared_result);self.preparer.start()
            t=self.transfer
            if t and t.isRunning() and t.ready_at is not None and not t.sent and seq>self.ready_seq and not (self.validator and self.validator.isRunning()):
                if obs.timestamp<=t.ready_at:return
                if not self.batch.fresh():return
                cache=getattr(self,"validation_cache",None)
                if cache and cache[1]==self.batch.evidence_key() and cache[2]==self.batch.epoch:
                    self.validated(cache[0],None,cache[2],obs.timestamp,from_fresh_frame=True)
                else:
                    self.validator=Validation(self.batch,self.effective_profile(),self.frozen,self)
                    self.validator.result.connect(self.validated);self.validator.start()
        except Exception as e:self.failure(str(e),generation)
    def set_runtime_title(self, source):
        self.title_source=source
        self.setWindowTitle(QtCore.QCoreApplication.translate("Window", source))

    def retranslate_live_labels(self):
        self.set_runtime_title(self.title_source)
        self.legend.setText(self.tr("Белый — граница крепежа · Красная штриховка — отступ инструмента · Фиолетовый — зоны исключения · Колесо — масштаб"))
        self.apply.setToolTip(self.tr("Передать показанную траекторию") if self.batch.fresh() else self.tr("Ожидается свежий кадр для проверки показанной траектории"))

    def retranslate_details(self):
        if self.receipt is not None:
            self.details.setPlainText(json.dumps(diagnostic_document(self.receipt),ensure_ascii=False,indent=2))

    def update_source_label(self):
        label={"batch_demo":self.tr("Синтетический пример"),"camera":self.tr("Камера"),"photo":self.tr("Фотография — только проверка")}.get(self.source_kind,self.tr("Камера не настроена"))
        self.source_label.setText(label)
    def reject_proposal(self):
        if self.batch.prepared:
            self.rejected_evidence=self.batch.evidence_key()
        if self.preparer and self.preparer.isRunning():self.preparer.cancel.set()
        if self.transfer and self.transfer.isRunning():self.transfer.abort("Предложение отклонено")
        self.batch.prepared=None;self.preview=None;self.apply.setEnabled(False)
        self.search_paused=True;self.status.setText("Предложение отклонено. Измените партию или нажмите «Пересчитать».")
    def save_workflow(self):
        from .workflow import save
        try:
            save(self);self.status.setText("Рабочий процесс сохранён")
        except Exception as e:self.status.setText(str(e))
    def restore_workflow(self):
        from .workflow import restore
        try:restore(self)
        except Exception as e:self.status.setText("Не удалось восстановить процесс: "+str(e))
    def tick(self):
        try:
            now=time.monotonic();dt=now-self.last_time;self.last_time=now
            if self.closing:return
            if self.batch.last and not self.batch.fresh():
                self.batch.reason="pending_fresh"
            prepared=self.batch.prepared
            if self.preparer and self.preparer.isRunning():self.packing_summary.setText(("Расчёт компоновки в фоне; бюджет: ")+str(self.p.nesting.get("budget",3000))+(" проверок. Можно отменить поиск."))
            p=self.effective_profile()
            self.apply.setEnabled(bool(prepared and self.preview and self.displayed_revision==prepared["revision"] and prepared["revision"]==self.preview["revision"] and prepared["program"]==self.preview["program"] and self.enabled.isChecked() and self.attest.isChecked() and not self.is_consumed(prepared)))
            self.apply.setText(self.tr("Применить"))
            self.apply.setToolTip(self.tr("Передать показанную траекторию") if self.batch.fresh() else self.tr("Ожидается свежий кадр для проверки показанной траектории"))
            live_prepared=prepared
            prepared=self.preview
            if prepared:p=self.preview_profile
            # Preview is immutable evidence, never authority for Apply. Transient stale
            # observations revoke live readiness above, but must not rewind playback.
            if self.playing:self.play=min(1.,self.play+dt/20);self.playing=self.play<1
            self.progress.setValue(round(self.play*100))
            # Readiness is checked every tick; expensive immutable preview painting
            # is independently capped at 5 Hz so capture delivery cannot starve.
            if now-getattr(self,"last_paint",0)<.2:return
            self.last_paint=now
            self.legend.setText(self.tr("Белый — граница крепежа · Красная штриховка — отступ инструмента · Фиолетовый — зоны исключения · Колесо — масштаб"))
            image=(self.preview_frame if prepared else self.frame).copy()
            thickness=max(2,round(image.shape[1]/max(1,self.canvas.width())*2))
            if prepared and "fixture_preview" in prepared and self.batch.last is not None:
                from .fixture_overlay import draw
                cache=getattr(self,"fixture_image_cache",None)
                key=(prepared["revision"],thickness)
                if cache is None or cache[0]!=key:
                    draw(image,getattr(self.preview_obstacles,"fixture",self.preview_obstacles),prepared["fixture_preview"],thickness)
                    self.fixture_image_cache=(key,image.copy())
                else:image=cache[1].copy()
            display_obstacle=self.preview_obstacles if prepared else (self.latest_observation.obstacle_mask if self.latest_observation else None)
            if self.zone_controls.mask.isChecked() and self.latest_observation is not None and not prepared:
                image=cv2.cvtColor(self.latest_observation.mask,cv2.COLOR_GRAY2BGR)
            if display_obstacle is not None:
                from .exclusion_zones import draw as draw_zones
                draw_zones(image,display_obstacle,thickness)
            colors=[(30,80,255),(70,220,50),(255,100,30),(230,40,210),(40,210,230),(200,200,40)]
            poses=(self.preview_poses if prepared else self.batch.anchor) or []
            self.table.setRowCount(len(poses))
            if self.nesting_controls.stock_count!=len(poses):self.nesting_controls.availability(len(poses))
            for i,pose in enumerate(poses):
                color=colors[i%6];box=np.rint(p.calibration.transform(pose.corners,True)).astype(np.int32)
                cv2.polylines(image,[box],True,(0,0,0),thickness+3)
                cv2.polylines(image,[box],True,color,thickness)
                pt=(int(box[:,0].min()),max(25,int(box[:,1].min())-8))
                cv2.rectangle(image,(pt[0]-3,pt[1]-23),(pt[0]+30,pt[1]+5),(15,15,15),-1)
                cv2.putText(image,str(i+1),pt,cv2.FONT_HERSHEY_SIMPLEX,.8,color,2)
                count=sum(x["stock_id"]==i+1 for x in prepared["manifest"]["items"]) if prepared else 0
                values=[i+1,f"{pose.angle:.1f}°",f"{self.height_input.value():.2f}",str(count) if prepared else "—"]
                for j,value in enumerate(values):self.table.setItem(i,j,W.QTableWidgetItem(str(value)))

            if prepared:
                if getattr(self,"authoring_revision",None)!=prepared["revision"]:
                    self.authoring.refresh(prepared);self.authoring_revision=prepared["revision"]
                packing=prepared["manifest"]["packing"]
                requested=sum(packing["requested"].values());placed=sum(packing["placed"].values())
                used=len({x["stock_id"] for x in prepared["manifest"]["items"]})
                self.packing_summary.setText(("Изделий: %1 из %2\nЗаготовок в работе: %3 из %4\nИспользование материала: %5%\nПоиск: %6 с").replace("%1",str(placed)).replace("%2",str(requested)).replace("%3",str(used)).replace("%4",str(len(poses))).replace("%5",f"{packing['utilization_estimate']*100:.1f}").replace("%6",f"{packing['elapsed_s']:.1f}"))
                pts=np.asarray(prepared["points"]);pixel=p.calibration.transform(pts[:,:2],True)
                lengths=np.linalg.norm(np.diff(pts,axis=0),axis=1);cum=np.r_[0,np.cumsum(lengths)]
                distance=self.play*cum[-1]
                # Batch contiguous segments in native polylines. Thousands of
                # per-edge Python draw calls used to starve fresh capture delivery.
                ip=np.rint(pixel).astype(np.int32)
                cv2.polylines(image,[ip],False,(0,0,0),thickness+4)
                groups=[0]
                for j in range(1,len(lengths)):
                    if prepared["owners"][j]!=prepared["owners"][j-1] or prepared["kinds"][j]!=prepared["kinds"][j-1]:groups.append(j)
                groups.append(len(lengths))
                for a,b in zip(groups[:-1],groups[1:]):
                    color=colors[(prepared["owners"][a]-1)%6] if prepared["kinds"][a] else (230,180,40)
                    cv2.polylines(image,[ip[a:b+1]],False,color,thickness)
                done=min(len(lengths),max(0,int(np.searchsorted(cum,distance,side="right")-1)))
                if done:cv2.polylines(image,[ip[:done+1]],False,(255,255,255),thickness+1)
                if done<len(lengths):
                    end=np.rint(pixel[done]+(pixel[done+1]-pixel[done])*(distance-cum[done])/max(lengths[done],1e-9)).astype(int)
                    cv2.line(image,tuple(ip[done]),tuple(end),(255,255,255),thickness+1)
                idx=min(len(lengths)-1,max(0,int(np.searchsorted(cum,distance,side="right")-1)))
                alpha=np.clip((distance-cum[idx])/max(lengths[idx],1e-9),0,1)
                tool=pixel[idx]+alpha*(pixel[idx+1]-pixel[idx]);cv2.circle(image,tuple(np.rint(tool).astype(int)),8,(0,0,255),-1)
                self.status.setText("Партия готова; активная деталь %d. Предварительный просмотр; время условное. Исходный подход неизвестен."%prepared["owners"][idx])
                self.table.selectRow(prepared["manifest"]["items"][prepared["owners"][idx]-1]["stock_id"]-1)
                if packing["unplaced"]:self.status.setText("Заказ размещён частично. «Применить» передаст только показанные изделия.")
            else:self.status.setText(self.batch.reason)
            if live_prepared and not self.batch.fresh():self.status.setText("Ожидается свежий кадр для проверки показанной траектории")
            if self.prepare_error:self.status.setText(self.prepare_error)
            if prepared and (not live_prepared or prepared["revision"]!=live_prepared["revision"]):
                self.status.setText("Предыдущая траектория показана для сравнения. Проверяется новая партия.")
            if self.receipt and (live_prepared or self.receipt.get("status") in ("error","unknown_or_not_performed")):
                label={"teaching_accepted":"Учебный приёмник принял файл","file_prepared":"Файл подготовлен в папке","unknown_or_not_performed":"Исход неизвестен или действие не выполнено","error":"Ошибка получателя"}.get(self.receipt.get("status"),self.receipt.get("status","Неизвестный исход"))
                self.status.setText(label+("\n"+self.receipt["error"] if self.receipt.get("error") else ""))
            if self.batch.target["platform_id"]=="custom":
                from .target_platform import CUSTOM_BLOCKER
                self.status.setText(CUSTOM_BLOCKER)
            if self.last_notice!=self.status.text():self.last_notice=self.status.text();self.notifications+=1
            from .toolpath import parse
            from . import placement
            from .nesting import stock_key
            for item in self.authoring.rows:
                edit=self.p.nesting.get('manual',{}).get(item['instance_id'])
                if not edit:continue
                poses=self.preview_poses
                matching=[pose for pose in poses if stock_key(pose)==edit['stock_key']]
                if len(matching)!=1:continue
                path=placement.placed(parse(item['source']),edit['local'])
                draft=np.rint(self.p.calibration.transform(np.asarray(path.transformed(matching[0]))[:,:2],True)).astype(np.int32)
                cv2.polylines(image,[draft],False,(255,40,220),thickness+1)
            rgb=cv2.cvtColor(image,cv2.COLOR_BGR2RGB);q=QtGui.QImage(rgb.data,rgb.shape[1],rgb.shape[0],rgb.strides[0],QtGui.QImage.Format_RGB888).copy()

            if self.source_kind is not None:self.canvas.set_image(q)
            self.displayed_revision=prepared["revision"] if prepared else None
            self.timings["tick_s"]=(self.timings["tick_s"]+[time.monotonic()-now])[-200:]
        except Exception as e:self.apply.setEnabled(False);self.status.setText(str(e))
    def state(self):
        return copy.deepcopy({"authoring":{"schema":1,"settings":self.p.nesting,"selected":self.authoring.items.currentText(),"undo_count":len(self.authoring.undo),"redo_count":len(self.authoring.redo)},"zones":self.zone_controls.rows,"ports":getattr(getattr(self.batch.last,"vision_map",None),"document",{}).get("ports",[]),"revocations":self.batch.revocations,"timings":self.timings,"resets":self.reset_reasons,"displayed_revision":self.displayed_revision,"packing":(self.preview or {}).get("manifest",{}).get("packing"),"preview_revision":(self.preview or {}).get("revision"),"ready":self.apply.isEnabled() and self.batch.fresh(),"pending_fresh":not self.batch.fresh(),"count":self.table.rowCount(),"reason":self.status.text(),"progress":self.play,"receipt":self.receipt,"receipt_history":self.receipt_history,"revision":(self.batch.prepared or {}).get("revision"),"epoch":self.batch.epoch,"generation":self.generation,"source":self.source_kind,"receiver":self.receiver.currentData(),"target":self.batch.target,"profile_default_height":self.p.calibration.stock_height_mm,"height":self.height_input.value(),"notifications":self.notifications,"drain":self.drain_result,"observation_age":None if self.batch.last is None else time.monotonic()-self.batch.last.timestamp,"stable_count":self.batch.count,"prepare_error":self.prepare_error,"truth":self.truth})
    def closeEvent(self,e):
        if not self.running():
            self.drain_result="drained";self.timer.stop();self.drain_timer.stop();e.accept();return
        e.ignore()
        if self.closing:return
        self.closing=True;self.timer.stop();self.apply.setEnabled(False)
        self.authoring_client.close()
        self.worker.stop_event.set()
        if self.preparer:self.preparer.cancel.set()
        if self.validator:self.validator.cancel.set()
        if self.loader:self.loader.cancel.set()
        if self.transfer and self.transfer.isRunning():self.transfer.cancel()
        self.drain_deadline=time.monotonic()+3;self.drain_timer.start(50)
    def running(self):
        return self.worker.isRunning() or self.authoring_client.running() or (self.loader and self.loader.isRunning()) or (self.preparer and self.preparer.isRunning()) or (self.validator and self.validator.isRunning()) or (self.transfer and self.transfer.process.state()!=QtCore.QProcess.NotRunning)
    def drain(self):
        if not self.running():
            self.drain_result="drained";self.drain_timer.stop();self.close()
        elif time.monotonic()>self.drain_deadline:
            self.drain_result="timeout_owner_retained"
            self.status.setText("Остановка превысила 3 с; владелец камеры сохранён до завершения драйвера.")
            self.drain_timer.setInterval(500)

def run(args):
    app=W.QApplication([])
    app.setOrganizationName("Screph")
    app.setApplicationName("CNC Runtime")
    from .localization import RuntimeTranslations
    translations=RuntimeTranslations(app,getattr(args,"language","ru_RU"))
    app.cnc_translations=translations
    from .host_transport import HostTransport
    transport=HostTransport(app) if args.host_transport else None
    from .target_platform import target
    platform_id=getattr(args,"target_platform",None)
    initial_target=None if platform_id is None else target(platform_id,getattr(args,"target_name",""))
    window=Window(demo=args.demo,target_platform=initial_target)
    window.show()
    if args.state_output:
        state_timer=QtCore.QTimer(window)
        state_timer.timeout.connect(lambda:Path(args.state_output).write_text(json.dumps(window.state(),ensure_ascii=False),encoding="utf-8"))
        state_timer.start(1000)
    code=app.exec()
    if transport:transport.finish(code)
    translations.close()
    return code
