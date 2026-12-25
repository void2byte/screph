"""Industrial configuration adapter using the existing isolated CV panel role."""
import threading
import uuid
from dataclasses import replace
from pathlib import Path
from PySide6 import QtCore,QtWidgets
from runtime.qt_jobs import QtJobController
from cnc_runtime import authoring_exchange as exchange


class AuthoringSession(QtCore.QObject):
    def __init__(self,service,workbench,root):
        super().__init__(service.parent)
        self.service=service;self.root=Path(root);self.session=exchange.read_json(self.root/'session.json')
        self.stop=threading.Event();self.io_lock=threading.Lock();self.seen=set();self.dialog=None
        self.active_request=None
        self.jobs=QtJobController(self);self.jobs.finished.connect(self.loaded)
        self.timer=QtCore.QTimer(self);self.timer.timeout.connect(self.poll);self.timer.start(250)
        workbench.installEventFilter(self)
        workbench.destroyed.connect(self.retire)

    def eventFilter(self,watched,event):
        if event.type()==QtCore.QEvent.Close:self.retire()
        return False

    def retire(self,*_):
        self.stop.set();self.timer.stop();self.jobs.shutdown()
        if self.dialog:self.dialog.close()

    def drain_io(self):
        """Called by the shared close owner off the GUI thread before file removal."""
        self.stop.set()
        with self.io_lock:pass

    def request(self, role):
        self.service.require_active()
        if role not in exchange.ROLES or self.stop.is_set():
            raise ValueError('CNC authoring session is unavailable')
        exchange.write_json(self.root/'command.json', {**self.session, 'command': uuid.uuid4().hex, 'role': role})
        self.service.publish_status(self.tr(
            'Откройте CNC Runtime кнопкой Start и подключите камеру. Затем откроется обработка выбранной сущности.'))

    def poll(self):
        if self.stop.is_set():self.retire();return
        if self.jobs.is_running:return
        path=self.root/'request.json'
        if not path.exists():return
        try:
            self.service.require_active()
            document=exchange.read_json(path);identity=document.get('request')
            if identity in self.seen:return
            if len(self.seen)>=128:raise ValueError('Authoring session request limit')
            if self.dialog and self.dialog.isVisible():return
            if self.dialog and not self.dialog.jobs.cleanup_complete:return
            self.seen.add(identity)
            self.active_request=document
            def load(_request,token):
                with self.io_lock:
                    token.checkpoint()
                    if self.stop.is_set():raise ValueError('Authoring session closed')
                    return document,exchange.load_frame(self.root,document,self.session)
            self.jobs.start('load_cnc_authoring_frame',load)
        except Exception as error:
            self.service.publish_status(str(error))

    def loaded(self,result):
        if self.stop.is_set():return
        if not result.ok:
            self.service.publish_status(result.error.message)
            document={k:self.active_request.get(k) for k in ('schema','session','request','role')}
            exchange.write_json(self.root/'response.json',{**document,'status':'failed','error':result.error.message})
            return
        document,frame=result.value
        if self.dialog:self.dialog.deleteLater()
        self.dialog=ProcessingDialog(self,document,frame,self.service.parent)
        self.dialog.show();self.dialog.raise_();self.dialog.activateWindow()


class ProcessingDialog(QtWidgets.QDialog):
    def __init__(self,owner,request,frame,parent):
        super().__init__(parent);self.owner=owner;self.request=request;self.completed=False;self.closed=False
        self.setObjectName('cncProcessingAuthoring');self.resize(1080,760)
        from screen_selector.cv.panel.context_adapters import build_presentation_panel_ports
        from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
        from screen_selector.cv.panel.execution_context import CVExecutionContextToken,CVPanelExecutionContext
        from screen_selector.selector.ui.cv_panel import CVPanel
        identity='cnc-frame:'+request['request']
        token=CVExecutionContextToken(identity,1,1,0,identity,1)
        context=CVPanelExecutionContext.presentation_full_image(owner_id=identity,context_token=token)
        context=replace(context,method_catalog_mode='industrial',method_catalog_submode='cnc_planar')
        snapshot=CVPanelInputSnapshot(frame,(0,0,frame.shape[1],frame.shape[0]),identity,1,1,presentation_id=identity,material_revision=1,applied_pipeline_revision=1)
        self.panel=CVPanel(self,execution_context=context,context_ports=build_presentation_panel_ports(context=context,input_provider=lambda:snapshot))
        self.panel.setObjectName('cncProcessingPanel')
        layout=QtWidgets.QVBoxLayout(self)
        self.note=QtWidgets.QLabel()
        self.note.setWordWrap(True);layout.addWidget(self.note)
        scroll=QtWidgets.QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(self.panel);layout.addWidget(scroll,1)
        self.status=QtWidgets.QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
        buttons=QtWidgets.QHBoxLayout();self.send=QtWidgets.QPushButton();self.send.setObjectName('cncPublishProcessing');self.send.clicked.connect(self.publish)
        self.close_button=QtWidgets.QPushButton();self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.send);buttons.addStretch();buttons.addWidget(self.close_button);layout.addLayout(buttons)
        self.jobs=QtJobController(self);self.jobs.finished.connect(self.published);self.jobs.idle.connect(lambda _:self.send.setEnabled(not self.closed and not self.completed))
        self.retranslate_ui()
        # The standard panel renders the explicit unprocessed input initially.
        self.panel.apply()

    def retranslate_ui(self):
        from cnc_runtime.processing_roles import LABELS
        entity=QtCore.QCoreApplication.translate('ProcessingRoles',LABELS[self.request['role']])
        self.setWindowTitle(self.tr('CNC Runtime — {entity}').format(entity=entity))
        self.note.setText(self.tr('Настройте операцию или цепочку на кадре камеры. В CNC Runtime будет передан исполнимый код этой схемы. Схема применяется затем к каждому новому кадру.'))
        self.send.setText(self.tr('Передать в CNC Runtime…'))
        self.close_button.setText(self.tr('Закрыть'))
        if self.jobs.is_running:
            self.status.setText(self.tr('Подготавливается код выбранной схемы…'))

    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==QtCore.QEvent.LanguageChange and hasattr(self,'jobs'):
            self.retranslate_ui()

    def response(self,status,**extra):
        if self.owner.stop.is_set():return
        document={k:self.request[k] for k in ('schema','session','request','role')}
        exchange.write_json(self.owner.root/'response.json',{**document,'status':status,**extra})

    def publish(self):
        from screen_selector.cv.code_export.panel_capture import capture_panel_preview
        try:
            preview=capture_panel_preview(self.panel)
        except Exception as error:self.status.setText(str(error));return
        self.send.setEnabled(False);self.status.setText(self.tr('Подготавливается код выбранной схемы…'))
        owner=self.owner;name='processor-'+self.request['request']
        def generate(_request,token):
            from screen_selector.cv.code_export.emitter import generate_bundle
            token.checkpoint();bundle=generate_bundle(preview.subject)
            if not bundle.ready:raise ValueError('\n'.join(i.code+': '+i.message for i in bundle.issues))
            with owner.io_lock:
                token.checkpoint()
                if owner.stop.is_set():raise ValueError('Authoring session closed')
                target=owner.root/name
                target.mkdir(exist_ok=False)
                # These are the CV owner's deterministic, validated finite files.
                for relative,data in bundle.files.items():
                    path=target/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            return name
        self.jobs.start('publish_cnc_processing',generate)

    def published(self,result):
        if self.closed or self.owner.stop.is_set():return
        if not result.ok:self.status.setText(result.error.message);return
        self.response('ready',package=result.value);self.completed=True
        self.status.setText(self.tr('Схема передана. В CNC Runtime назначьте её выходы и подтвердите выполнение кода.'))
        self.close()

    def closeEvent(self,event):
        if not self.closed:
            if not self.completed:self.response('cancelled')
            self.closed=True;self.panel.shutdown();self.jobs.shutdown()
        super().closeEvent(event)
