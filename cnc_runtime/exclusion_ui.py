"""Controls embedded in the actual batch window; settings belong to its profile."""
from .diagnostic_presentation import diagnostic_text
from .workspace_widgets import TextBindings
from PySide6.QtCore import QCoreApplication
import copy
import json
from pathlib import Path
from PySide6 import QtCore,QtWidgets as W
from .exclusion_zones import settings


class ZoneControls(W.QGroupBox):
    def __init__(self,window):
        super().__init__(QCoreApplication.translate('ZoneControls', 'Зоны исключения'),window);self.window=window;self.setObjectName('exclusionZones')
        layout=W.QVBoxLayout(self);row=W.QVBoxLayout();layout.addLayout(row)
        self.enabled=W.QCheckBox(self.tr('Учитывать зоны'));self.enabled.setObjectName('zonesEnabled');row.addWidget(self.enabled)
        self.holes=W.QCheckBox(self.tr('Извлекать отверстия цветовой маски'));self.holes.setObjectName('zonesExtractHoles');row.addWidget(self.holes)
        self.margin=W.QDoubleSpinBox();self.margin.setRange(0,100);self.margin.setObjectName('zoneMarginMm')
        self.minimum=W.QDoubleSpinBox();self.minimum.setRange(0,1000000);self.minimum.setObjectName('zoneMinAreaMm2')
        self.maximum=W.QDoubleSpinBox();self.maximum.setRange(0,1000000);self.maximum.setObjectName('zoneMaxAreaMm2')
        form=W.QFormLayout();row.addLayout(form)
        for label,widget in ((self.tr('Отступ от зоны, мм'),self.margin),(self.tr('Площадь от, мм²'),self.minimum),(self.tr('до, мм²'),self.maximum)):
            form.addRow(label,widget)
        self.mask=W.QCheckBox(self.tr('Исходная цветовая маска'));self.mask.setObjectName('zonesSourceMask');row.addWidget(self.mask)
        self.table=W.QTableWidget(0,5);self.table.setObjectName('zoneObjects');self.table.setHorizontalHeaderLabels([self.tr('Активна'),self.tr('ID / заготовка'),self.tr('Метка / причина'),self.tr('Происхождение'),self.tr('мм²')]);self.table.setMaximumHeight(112);layout.addWidget(self.table)
        self.note=W.QLabel(self.tr('Фиолетовый: исходный контур и дополнительный отступ. Заполненная площадь изделия исключается; safe-Z пролёт допускается. Цвет не доказывает дефект.'));self.note.setWordWrap(True);layout.addWidget(self.note)
        self.restore()
        for box in (self.enabled,self.holes):box.toggled.connect(self.changed)
        for spin in (self.margin,self.minimum,self.maximum):spin.valueChanged.connect(self.changed)
        self.table.itemChanged.connect(self.item_changed)
        self.rows=[]
        self.texts=TextBindings(self)
        self.texts.capture_static()
        self.texts.add(self.retranslate_rows)
    def retranslate_rows(self):
        blocker = QtCore.QSignalBlocker(self.table)
        for index, row in enumerate(self.rows):
            self.table.item(index, 2).setText(diagnostic_text(row['label']))
        del blocker

    def restore(self):
        s=settings(self.window.p)
        for widget,value in ((self.enabled,s['enabled']),(self.holes,s['extract_holes']),(self.margin,s['margin_mm']),(self.minimum,s['min_area_mm2']),(self.maximum,s['max_area_mm2'])):
            blocker=QtCore.QSignalBlocker(widget)
            widget.setChecked(value) if isinstance(widget,W.QCheckBox) else widget.setValue(value)
            del blocker
    def changed(self,*args):
        s={**settings(self.window.p),'enabled':self.enabled.isChecked(),'extract_holes':self.holes.isChecked(),
           'margin_mm':self.margin.value(),'min_area_mm2':self.minimum.value(),'max_area_mm2':self.maximum.value()}
        self.window.p.recognition['zones']=s;self.window.revoke('Зоны исключения изменены')
    def item_changed(self,item):
        if item.column()!=0:return
        zone=self.rows[item.row()];oid=zone['id']+'@'+zone['source_revision'];s=settings(self.window.p);ids=set(s['disabled_ids'])
        if item.checkState()==QtCore.Qt.Checked:ids.discard(oid)
        else:ids.add(oid)
        s['disabled_ids']=sorted(ids);self.window.p.recognition['zones']=s;self.window.revoke('Активность зоны изменена')
    def update_observation(self,observation):
        rows=getattr(observation.obstacle_mask,'zones',[])
        if rows==self.rows:return
        self.rows=copy.deepcopy(rows);blocker=QtCore.QSignalBlocker(self.table);self.table.setRowCount(len(rows))
        for i,z in enumerate(rows):
            item=W.QTableWidgetItem();item.setFlags(QtCore.Qt.ItemIsUserCheckable|QtCore.Qt.ItemIsEnabled|QtCore.Qt.ItemIsSelectable)
            item.setCheckState(QtCore.Qt.Checked if z['enabled'] else QtCore.Qt.Unchecked);self.table.setItem(i,0,item)
            for j,value in enumerate((z['id']+' / '+z['parent_stock_id'],diagnostic_text(z['label']),str(z['provenance']),round(z['area_mm2'],3)),1):
                item=W.QTableWidgetItem(str(value));item.setFlags(QtCore.Qt.ItemIsEnabled|QtCore.Qt.ItemIsSelectable);self.table.setItem(i,j,item)
        del blocker;self.table.resizeColumnsToContents()


def choose_processor(window):
    from .vision_processor import inspect_processor
    from .vision_bindings_ui import BindingsDialog
    package=W.QFileDialog.getExistingDirectory(window,QCoreApplication.translate('ZoneControls', 'Папка Python-обработчика'))
    if not package:return
    try:
        manifest,digest,kind=inspect_processor(package)
        dialog=BindingsDialog(manifest['outputs'],manifest.get('bindings',{}),window)
        if dialog.exec()!=W.QDialog.Accepted:return
        python,_=W.QFileDialog.getOpenFileName(window,QCoreApplication.translate('ZoneControls', 'Выбранный Python обработчика'))
        if not python:return
        answer=W.QMessageBox.question(window,QCoreApplication.translate('ZoneControls', 'Запуск локального кода'),QCoreApplication.translate('ZoneControls', 'Разрешить выполнение выбранного пакета? Digest: ')+digest)
        if answer!=W.QMessageBox.Yes:return
        window.p.recognition={'mode':'processor','package':package,'digest':digest,'python':python,
                              'approved':True,'bindings':dialog.bindings,'parameters':manifest.get('parameters',{}),
                              'zones':settings(window.p)}
        window.revoke('Обработчик изменён')
    except Exception as e:window.status.setText(str(e))


def profile_file(window,save):
    from .calibration import Profile
    if save:
        filename,_=W.QFileDialog.getSaveFileName(window,QCoreApplication.translate('ZoneControls', 'Сохранить профиль CNC Runtime'),filter='JSON (*.json)')
        if filename:window.effective_profile().save(filename)
    else:
        filename,_=W.QFileDialog.getOpenFileName(window,QCoreApplication.translate('ZoneControls', 'Открыть профиль CNC Runtime'),filter='JSON (*.json)')
        if filename:
            try:window.set_input(Profile.load(filename),window.source_kind,window.source_value)
            except Exception as e:window.status.setText(str(e))
