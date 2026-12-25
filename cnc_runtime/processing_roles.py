"""Role-oriented configuration; the pipeline deduplicates shared processors."""
from .workspace_widgets import TextBindings
from PySide6.QtCore import QCoreApplication
import copy
import sys
from pathlib import Path
from PySide6 import QtWidgets as W
from .vision_processor import inspect_processor
from .processor_pipeline import grouped
from .exclusion_zones import settings as zone_settings
from .workspace_widgets import ActionButton

LABELS={'work_area':'Рабочая поверхность','stock':'Заготовки','fixture':'Крепёж','exclusion':'Зоны исключения'}


def entries(profile):
    value=profile.recognition
    if value.get('mode')=='processor':return [{k:v for k,v in value.items() if k not in ('mode','zones')}]
    if value.get('mode')=='processors':return copy.deepcopy(value['processors'])
    return []


class ProcessingRoles(W.QGroupBox):
    def __init__(self,window):
        super().__init__(self.tr('Обработки по сущностям'),window)
        self.w=window;self.labels={};layout=W.QGridLayout(self)
        for index,(role,label) in enumerate(LABELS.items()):
            layout.addWidget(W.QLabel(QCoreApplication.translate('ProcessingRoles', label)),index,0)
            state=W.QLabel();state.setWordWrap(True);self.labels[role]=state;layout.addWidget(state,index,1)
            add=ActionButton(self.tr('Подключить…'));add.setObjectName('cncProcessing_'+role);layout.addWidget(add,index,2)
            add.clicked.connect(lambda checked=False,r=role:self.choose(r))
            edit=ActionButton(self.tr('Настроить в Screph…'));edit.setObjectName('cncAuthor_'+role);layout.addWidget(edit,index,3)
            edit.clicked.connect(lambda checked=False,r=role:self.author(r))
        layout.setColumnStretch(1,1)
        self.refresh()
        self.texts=TextBindings(self)
        self.texts.capture_static()
        self.texts.add(self.refresh)

    def refresh(self):
        current=entries(self.w.p)
        for role,label in self.labels.items():
            outputs=[Path(e['package']).name+' / '+key for e in current for key,b in e['bindings'].items() if b.get('role')==role]
            label.setText('\n'.join(outputs) if outputs else self.tr('Встроенная обработка') if not current else self.tr('Не подключено'))

    def author(self,role):
        try:self.w.authoring_client.start(role)
        except Exception as error:self.w.status.setText(str(error))

    def edit(self):
        choices=[(role,entry['package']) for role in LABELS for entry in entries(self.w.p)
                 if any(b.get('role')==role for b in entry['bindings'].values())]
        if not choices:return
        labels=[QCoreApplication.translate('ProcessingRoles', LABELS[role])+' — '+Path(package).name for role,package in choices]
        label,ok=W.QInputDialog.getItem(self,self.tr('Выходы обработки'),self.tr('Выберите сущность'),labels,editable=False)
        if ok:
            role,package=choices[labels.index(label)];self.choose(role,package)

    def choose(self,role,package=None):
        from .vision_bindings_ui import BindingsDialog
        from .vision_map import AREA_KINDS
        package=package or W.QFileDialog.getExistingDirectory(self,self.tr('Пакет обработки: ')+QCoreApplication.translate('ProcessingRoles', LABELS[role]))
        if not package:return
        try:
            manifest,digest,kind=inspect_processor(package)
            current=entries(self.w.p)
            previous=next((e for e in current if Path(e['package']).resolve()==Path(package).resolve() and e['digest']==digest),None)
            bindings=copy.deepcopy(previous['bindings'] if previous else {})
            # A role not connected yet starts from the package bindings: they carry closed and policy.
            if all(b.get('role')!=role for b in bindings.values()):
                bindings={**copy.deepcopy(manifest.get('bindings',{})),**bindings}
            compatible=[p for p in manifest['outputs'] if p['kind'] in AREA_KINDS]
            if not bindings and len(compatible)==1:bindings={compatible[0]['key']:{'role':role}}
            dialog=BindingsDialog(manifest['outputs'],bindings,self)
            if dialog.exec()!=W.QDialog.Accepted:return
            selected={k:v for k,v in dialog.bindings.items() if v.get('role')==role}
            if not selected:raise ValueError(self.tr('Выберите хотя бы один выход для этой сущности'))
            python=previous['python'] if previous else sys.executable
            if not previous:
                answer=W.QMessageBox.question(self,self.tr('Подключить обработку'),self.tr('Выполнять выбранный локальный Python-код для кадров камеры?\nСреда: ')+python+'\nSHA-256: '+digest)
                if answer!=W.QMessageBox.Yes:return
            # This role has one deliberate current set of publishers. Other roles
            # in a shared package remain attached to the same process.
            for entry in current:entry['bindings']={k:v for k,v in entry['bindings'].items() if v.get('role')!=role}
            if previous:
                # 'previous' refers to an entry of current; re-use its approval.
                previous['bindings'].update(selected)
            else:current.append(dict(package=package,digest=digest,python=python,approved=True,bindings=selected,parameters=manifest.get('parameters',{})))
            current=grouped([e for e in current if e['bindings']])
            self.w.p.recognition={'mode':'processors','processors':current,'zones':zone_settings(self.w.p)}
            self.refresh();self.w.revoke('Обработка сущности изменена')
        except Exception as error:self.w.status.setText(str(error))
