"""Read-only processing panel for a frozen camera execution, without Screph imports."""
from .diagnostic_presentation import DiagnosticLabel, diagnostic_text, diagnostic_document
from PySide6.QtCore import QCoreApplication
import json
import time
import numpy as np
import cv2
from PySide6 import QtCore,QtGui,QtWidgets as W
from .viewport import ImageViewport
from .workspace_widgets import ActionButton,TextBindings
from .processing_roles import LABELS


class ProcessingInspector(W.QDialog):
    def __init__(self,window):
        super().__init__(window);self.w=window;self.snapshot=None;self.pending=False;self.request_time=0
        self.setObjectName('cncProcessingInspector');self.resize(1250,820)
        self.texts=TextBindings(self);self.texts.add(lambda:self.setWindowTitle(self.tr('Обработка изображения — CNC Runtime')))
        outer=W.QVBoxLayout(self);bar=W.QHBoxLayout();outer.addLayout(bar)
        self.refresh=ActionButton();self.refresh.setObjectName('cncInspectRefresh');bar.addWidget(self.refresh)
        self.texts.add(lambda:self.refresh.setText(self.tr('Получить кадр')));self.refresh.clicked.connect(self.request)
        self.follow=W.QCheckBox();self.follow.setObjectName('cncInspectFollow');bar.addWidget(self.follow)
        self.texts.add(lambda:self.follow.setText(self.tr('Обновлять')))
        self.overlay=W.QCheckBox();self.overlay.setChecked(True);self.overlay.setObjectName('cncInspectOverlay');bar.addWidget(self.overlay)
        self.texts.add(lambda:self.overlay.setText(self.tr('На исходном кадре')));self.overlay.toggled.connect(self.render)
        bar.addStretch();self.role=W.QComboBox();bar.addWidget(self.role)
        for role,label in LABELS.items():self.role.addItem(QCoreApplication.translate('ProcessingInspector', label),role)
        self.edit=ActionButton();self.edit.setObjectName('cncInspectConfigure');bar.addWidget(self.edit)
        self.texts.add(lambda:self.edit.setText(self.tr('Настроить в Screph…')));self.edit.clicked.connect(self.author)
        split=W.QSplitter();outer.addWidget(split,1)
        left=W.QWidget();column=W.QVBoxLayout(left);column.setContentsMargins(0,0,0,0)
        self.tree=W.QTreeWidget();self.tree.setObjectName('cncProcessingSteps');self.tree.setHeaderHidden(True);column.addWidget(self.tree,2)
        self.details=W.QPlainTextEdit();self.details.setReadOnly(True);self.details.setObjectName('cncProcessingParameters');column.addWidget(self.details,1)
        split.addWidget(left);self.view=ImageViewport();self.view.setObjectName('cncProcessingResult');split.addWidget(self.view)
        self.texts.add(lambda:setattr(self.view,'empty_text',self.tr('У этого результата нет изображения. Значения и пояснение показаны слева.')))
        split.setStretchFactor(0,0);split.setStretchFactor(1,1);split.setSizes([300,900])
        self.status=DiagnosticLabel();self.status.setWordWrap(True);self.status.setObjectName('cncInspectStatus');outer.addWidget(self.status)
        self.tree.currentItemChanged.connect(self.render)
        self.timer=QtCore.QTimer(self);self.timer.setInterval(2000);self.timer.timeout.connect(self.tick);self.timer.start()
        window.worker.inspection.connect(self.received)
        self.texts.capture_static()
        self.texts.add(self.retranslate_snapshot)

    def open_current(self):
        self.show();self.raise_();self.request()

    def request(self):
        if self.pending:return
        try:
            self.w.worker.inspect_next();self.pending=True;self.request_time=time.monotonic();self.refresh.setEnabled(False)
            self.status.setText('Получение следующего кадра и результатов всех шагов…')
        except Exception as error:self.status.setText(str(error))

    def tick(self):
        if not self.isVisible():return
        if self.pending and time.monotonic()-self.request_time>20:
            self.pending=False;self.refresh.setEnabled(True);self.status.setText('Результат ещё не получен. Проверьте источник и состояние обработки.')
        if self.snapshot and self.snapshot[0]!=self.w.generation:
            self.status.setText('Источник или настройки изменились. Показан предыдущий кадр; получите новый результат.')
        if self.follow.isChecked() and not self.pending:self.request()

    def received(self,payload):
        generation,frame,identity,processors=payload
        self.pending=False;self.refresh.setEnabled(True)
        if not self.isVisible() or generation!=self.w.generation:return
        if frame is None:self.status.setText(identity.get('error',''));return
        self.populate(payload)

    def populate(self, payload):
        generation,frame,identity,processors=payload
        selected=self.tree.currentItem();key=selected.data(0,QtCore.Qt.UserRole+1) if selected else None
        self.snapshot=payload;self.tree.clear()
        root=W.QTreeWidgetItem([self.tr('Исходный кадр')]);self.tree.addTopLevelItem(root);root.setData(0,QtCore.Qt.UserRole+1,'input')
        chosen=root;warnings=[]
        for index,processor in enumerate(processors):
            group=W.QTreeWidgetItem([processor['package']]);self.tree.addTopLevelItem(group)
            group.setData(0,QtCore.Qt.UserRole,{'digest':processor['digest'],'parameters':processor['parameters']})
            groups={};warnings.extend(processor['warnings'])
            for row in processor['entries']:
                step=row.get('step');step_id=step['id'] if step else 'outputs'
                if step_id not in groups:
                    title=(str(step['method'])+' · '+str(step['id'])) if step else self.tr('Выходы схемы')
                    item=W.QTreeWidgetItem([title]);item.setData(0,QtCore.Qt.UserRole,step or {})
                    group.addChild(item);groups[step_id]=item
                title=row['key']+' · '+str(row['kind'])
                if row.get('role'):title=QCoreApplication.translate('ProcessingInspector', LABELS[row['role']])+' · '+title
                if row.get('reason'):title+=' ⚠'
                item=W.QTreeWidgetItem([title]);item.setData(0,QtCore.Qt.UserRole,row)
                item_key=f'{index}/{step_id}/{row["key"]}';item.setData(0,QtCore.Qt.UserRole+1,item_key)
                groups[step_id].addChild(item)
                if key==item_key:chosen=item
        self.tree.expandAll();self.tree.setCurrentItem(chosen);self.render()
        self.status.setText('Кадр %1 · результаты одного запуска. Просмотр не изменяет траектории.'.replace('%1',str(identity['sequence']))+
                            ('\n'+identity['error'] if identity.get('error') else '')+
                            ('\n'+'\n'.join(dict.fromkeys(warnings)) if warnings else ''))

    def retranslate_snapshot(self):
        if self.snapshot is not None:
            status = self.status.source_text
            role = self.role.currentData()
            zoom, offset = self.view.zoom, QtCore.QPointF(self.view.offset)
            paths = []
            selected = self.tree.currentItem()
            def remember(parent, path=()):
                for index in range(parent.childCount()):
                    item = parent.child(index)
                    key = (*path, index)
                    paths.append((key, item.isExpanded(), item is selected))
                    remember(item, key)
            remember(self.tree.invisibleRootItem())
            self.populate(self.snapshot)
            restored = []
            for path, expanded, current in paths:
                item = self.tree.invisibleRootItem()
                for index in path:
                    item = item.child(index)
                    if item is None:
                        break
                if item is not None:
                    restored.append((item, expanded))
                    if current:
                        self.tree.setCurrentItem(item)
            for item, expanded in restored:
                item.setExpanded(expanded)
            blocker = QtCore.QSignalBlocker(self.role)
            self.role.setCurrentIndex(self.role.findData(role))
            del blocker
            self.status.setText(status)
            self.view.zoom, self.view.offset = zoom, offset
        self.view.update()

    def render(self,*_):
        if self.snapshot is None:return
        _,frame,identity,_=self.snapshot
        item=self.tree.currentItem();row=item.data(0,QtCore.Qt.UserRole) if item else None
        if row is None:
            self.show_pixels(frame);self.details.setPlainText(json.dumps(diagnostic_document(identity),ensure_ascii=False,indent=2));return
        metadata={k:v for k,v in row.items() if k!='png'}
        if row.get('role'):
            self.role.setCurrentIndex(self.role.findData(row['role']))
        self.details.setPlainText(json.dumps(diagnostic_document(metadata),ensure_ascii=False,indent=2,default=str))
        data=row.get('png')
        if not data:
            self.view.set_image(QtGui.QImage());return
        pixels=cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_UNCHANGED)
        if pixels is None:self.view.set_image(QtGui.QImage());return
        if row.get('overlay') and self.overlay.isChecked():
            x,y,w,h=row['roi'];base=frame.copy();roi=base[y:y+h,x:x+w]
            active=pixels>0 if pixels.ndim==2 else pixels.any(axis=2)
            colour=np.zeros((h,w,3),np.uint8);colour[:]=(0,220,255)
            if pixels.ndim==3:colour=pixels[:,:,:3]
            roi[active]=cv2.addWeighted(roi,.4,colour,.6,0)[active];pixels=base
        self.show_pixels(pixels)

    def show_pixels(self,pixels):
        if pixels.ndim==2:pixels=cv2.cvtColor(pixels,cv2.COLOR_GRAY2RGB)
        elif pixels.shape[2]==4:pixels=cv2.cvtColor(pixels,cv2.COLOR_BGRA2RGB)
        else:pixels=cv2.cvtColor(pixels,cv2.COLOR_BGR2RGB)
        self.view.set_image(QtGui.QImage(pixels.data,pixels.shape[1],pixels.shape[0],pixels.strides[0],QtGui.QImage.Format_RGB888).copy())

    def author(self):
        if self.snapshot is None:return
        if self.snapshot[0]!=self.w.generation:
            self.status.setText('Сначала получите кадр с текущими настройками.');return
        try:self.w.authoring_client.start(self.role.currentData(),frame=self.snapshot[1])
        except Exception as error:self.status.setText(str(error))

    def closeEvent(self,event):
        self.follow.setChecked(False);self.snapshot=None;self.tree.clear();self.details.clear();self.view.set_image(QtGui.QImage());event.accept()
