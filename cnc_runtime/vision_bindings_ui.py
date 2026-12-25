"""Small real capability/binding screen; no execution during inspection."""
from .diagnostic_presentation import diagnostic_text
from .workspace_widgets import TextBindings
from PySide6.QtCore import QCoreApplication
from PySide6 import QtWidgets as W
from .vision_map import capabilities, ROLES

class BindingsDialog(W.QDialog):
    def __init__(self,outputs,bindings=None,parent=None):
        super().__init__(parent);self.setWindowTitle(self.tr("Результаты обработки и сущности"))
        self.outputs=outputs;self.bindings=dict(bindings or {});self.runtime_rows=None
        layout=W.QVBoxLayout(self)
        self.table=W.QTableWidget(len(outputs),6);self.table.setObjectName("vision_port_bindings")
        self.table.setHorizontalHeaderLabels([QCoreApplication.translate('BindingsDialog', t) for t in ("Выход","Тип","Координаты / единицы","Сущность","Статус","Причина / действие")])
        self.table.setMinimumHeight(345);layout.addWidget(self.table);self.combos={}
        for i,p in enumerate(outputs):
            for col,text in ((0,p["key"]),(1,p["kind"]),(2,p.get("coordinate_space","")+" / "+p.get("units","px"))):
                self.table.setItem(i,col,W.QTableWidgetItem(text))
            combo=W.QComboBox();combo.addItem("—",None);combo.setObjectName("vision_binding_"+str(i))
            from .processing_roles import LABELS
            for role in ROLES:combo.addItem(QCoreApplication.translate('BindingsDialog', LABELS[role]),role)
            combo.setCurrentIndex(max(0,combo.findData(self.bindings.get(p["key"],{}).get("role"))))
            self.combos[p["key"]]=combo;self.table.setCellWidget(i,3,combo)
            combo.currentTextChanged.connect(self.refresh)
        self.note=W.QLabel(self.tr("Неподдерживаемый результат можно оставить без назначения.\n"
                           "Для рамок требуется явная политика bbox_area, для контуров — closed=true в пакете."))
        layout.addWidget(self.note)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.Ok|W.QDialogButtonBox.Cancel)
        self.buttons=buttons
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
        self.resize(1050,420);self.refresh()
        self.texts=TextBindings(self)
        self.texts.capture_static()
        self.texts.add(self.retranslate_results)
    def update_runtime(self,rows):
        self.runtime_rows=rows
        runtime={r["key"]:r for r in rows}
        for i,row in enumerate(self.rows):
            actual=runtime.get(row["key"],{})
            self.table.setItem(i,5,W.QTableWidgetItem(diagnostic_text(row["reason"])+" / runtime: "+actual.get("payload_status","not_observed")+" "+diagnostic_text(actual.get("reason",""))))
        self.table.resizeColumnsToContents()
    def retranslate_results(self):
        for index, row in enumerate(self.rows):
            self.table.item(index, 4).setText(diagnostic_text(row["status"]))
            self.table.item(index, 5).setText(diagnostic_text(row["reason"]))
        if self.runtime_rows is not None:
            self.update_runtime(self.runtime_rows)

    def refresh(self,*args):
        for key,combo in self.combos.items():
            role=combo.currentData()
            if role is None:self.bindings.pop(key,None)
            else:self.bindings[key]={**self.bindings.get(key,{}),"role":role}
        self.rows=capabilities(self.outputs,self.bindings)
        for i,row in enumerate(self.rows):
            self.table.setItem(i,4,W.QTableWidgetItem(diagnostic_text(row["status"])))
            self.table.setItem(i,5,W.QTableWidgetItem(diagnostic_text(row["reason"])))
        self.table.resizeColumnsToContents()
        self.buttons.button(W.QDialogButtonBox.Ok).setEnabled(not any(row['role'] and row['status']=='Не поддерживается' for row in self.rows))
