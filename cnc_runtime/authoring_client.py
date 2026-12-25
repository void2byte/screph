"""Optional host configuration link. Standalone processing needs no host."""
import os
from pathlib import Path
from PySide6 import QtCore
from . import authoring_exchange as exchange


class RequestWorker(QtCore.QThread):
    completed=QtCore.Signal(object,object)
    def __init__(self,root,role,frame,parent):
        super().__init__(parent);self.root=root;self.role=role;self.frame=frame.copy()
    def run(self):
        try:self.completed.emit(exchange.request(self.root,self.role,self.frame),None)
        except Exception as error:self.completed.emit(None,str(error))
        finally:self.frame=None


class ImportWorker(QtCore.QThread):
    completed=QtCore.Signal(object,object)
    def __init__(self,package,destination,parent):
        super().__init__(parent);self.package=package;self.destination=destination
    def run(self):
        try:
            from .vision_processor import inspect_processor
            from .screph_bridge import inside,sha
            manifest,digest,_=inspect_processor(self.package)
            target=self.destination/digest
            target.mkdir(parents=True,exist_ok=True)
            for record in manifest['files']:
                data=inside(self.package,record['path']).read_bytes()
                if sha(data)!=record['sha256']:raise ValueError('Authoring package changed')
                destination=inside(target,record['path']);destination.parent.mkdir(parents=True,exist_ok=True)
                if destination.exists() and destination.read_bytes()!=data:raise ValueError('Stored processor was edited; refusing overwrite')
                destination.write_bytes(data)
            data=(self.package/'manifest.json').read_bytes()
            if (target/'manifest.json').exists() and (target/'manifest.json').read_bytes()!=data:raise ValueError('Stored processor manifest changed')
            (target/'manifest.json').write_bytes(data)
            if inspect_processor(target)[1]!=digest:raise ValueError('Processor publication changed')
            self.completed.emit(str(target),None)
        except Exception as error:self.completed.emit(None,str(error))


class AuthoringClient(QtCore.QObject):
    def __init__(self,window):
        super().__init__(window);self.window=window;self.root=os.environ.get('SCREPH_CNC_AUTHORING_SESSION');self.pending=None;self.worker=None;self.closed=False
        self.last_command=None;self.importer=None;self.request_generation=None;self.import_role=None
        self.timer=QtCore.QTimer(self);self.timer.timeout.connect(self.poll);self.timer.start(250)
    @property
    def available(self):return bool(self.root and (Path(self.root)/'session.json').is_file())
    def start(self,role,*,frame=None):
        if not self.available:raise ValueError('Откройте CNC Runtime из Industrial в Screph, чтобы настроить обработку. Готовый пакет можно подключить и при отдельном запуске.')
        if self.pending or self.running():raise ValueError('Завершите текущую настройку обработки')
        if self.window.latest_observation is None:raise ValueError('Сначала получите кадр камеры')
        self.window.revoke('Настройка обработки в Screph',False);self.window.search_paused=True
        self.request_generation=self.window.generation
        self.worker=RequestWorker(self.root,role,self.window.frame if frame is None else frame,self);self.worker.completed.connect(self.sent);self.worker.start()
    def sent(self,document,error):
        if self.closed:return
        if error:self.window.search_paused=False;self.window.status.setText(error);return
        self.pending=document;self.window.status.setText('Настройте обработку в открывшейся панели Screph и нажмите «Передать в CNC Runtime»')
    def poll(self):
        if self.closed:return
        if not self.pending:
            self.poll_command()
            return
        path=Path(self.root)/'response.json'
        if not path.exists():return
        try:
            response=exchange.read_json(path)
            if any(response.get(k)!=self.pending[k] for k in ('schema','session','request','role')):return
            pending=self.pending;self.pending=None
            if response.get('status')=='cancelled':self.window.search_paused=False;self.window.status.setText('Настройка закрыта. Прежняя обработка сохранена.');return
            if response.get('status')!='ready':raise ValueError(response.get('error','Authoring failed'))
            relative='processor-'+pending['request']
            if response.get('package')!=relative:raise ValueError('Unexpected authoring package path')
            # Hashing/copying package bytes belongs off the GUI thread. Bind the
            # result only while the camera/profile generation is still current.
            package=Path(self.root)/relative
            target=Path(QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppConfigLocation))/'processors'
            self.import_role=pending['role'];self.importer=ImportWorker(package,target,self)
            self.importer.completed.connect(self.imported);self.importer.start()
        except Exception as error:self.pending=None;self.window.search_paused=False;self.window.status.setText(str(error))
    def imported(self,package,error):
        if self.closed:return
        self.window.search_paused=False
        if error:self.window.status.setText(error);return
        if self.request_generation!=self.window.generation:
            self.window.status.setText('Источник или профиль изменился. Повторите настройку на актуальном кадре.');return
        self.window.processing_roles.choose(self.import_role,package)
    def poll_command(self):
        if not self.root or self.running():return
        path=Path(self.root)/'command.json'
        if not path.exists():return
        try:
            command=exchange.read_json(path)
            if command.get('command')==self.last_command:return
            session=exchange.read_json(Path(self.root)/'session.json')
            if any(command.get(k)!=v for k,v in session.items()) or command.get('role') not in exchange.ROLES:raise ValueError('Invalid CNC configuration command')
            if self.window.latest_observation is None:
                self.window.status.setText('Подключите камеру для настройки выбранной обработки в Screph')
                return
            self.start(command['role']);self.last_command=command['command']
        except Exception as error:self.window.status.setText(str(error))
    def running(self):return any(w is not None and w.isRunning() for w in (self.worker,self.importer))
    def close(self):self.closed=True;self.timer.stop()
