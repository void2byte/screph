"""Reusable profile-backed nesting controls; computation stays in nesting.py."""
from PySide6.QtCore import QCoreApplication
from PySide6 import QtWidgets as W
from .nesting import settings
from .workspace_widgets import compact_choice,set_choice_enabled,TextBindings

class NestingControls(W.QWidget):
    def __init__(self,profile,changed,parent=None):
        super().__init__(parent)
        self.setObjectName("cncNestingForm")
        self.profile=profile;self.changed=changed
        layout=W.QVBoxLayout(self);top=W.QVBoxLayout();layout.addLayout(top)
        row=top;self.fields={}
        mode=W.QComboBox();mode.setObjectName('cncPlacementMode')
        mode.addItem('','per_stock');mode.addItem('','nesting')
        self.texts=TextBindings(self)
        self.texts.add(lambda:mode.setItemText(0,self.tr('Одна траектория на заготовку')))
        self.texts.add(lambda:mode.setItemText(1,self.tr('Компоновка изделий')))
        compact_choice(mode);self.fields['mode']=mode;row.addWidget(mode)
        combo=W.QComboBox();combo.setObjectName("nestingAlgorithm")
        for label,key in [("Быстрое размещение от угла","first_fit"),("PackingSolver — Tree search","tree_search"),("PackingSolver — SVC","svc"),("Авто — сравнить PackingSolver","auto")]:
            combo.addItem(QCoreApplication.translate('NestingControls', label),key)
        from .solver import readiness
        ok,reason=readiness()
        if not ok:
            for i in range(1,combo.count()):set_choice_enabled(combo,i,False);combo.setItemData(i,reason,3)
        compact_choice(combo)
        self.fields["algorithm"]=combo;row.addWidget(combo)
        objective=W.QComboBox();objective.setObjectName("nestingObjective")
        for label,key in [("Заказ — меньше материала","order"),("Заказ — полезный остаток","leftover"),("Заполнение материала","fill")]:objective.addItem(QCoreApplication.translate('NestingControls', label),key)
        compact_choice(objective)
        self.fields['objective']=objective;row.addWidget(objective)
        edge=W.QComboBox();edge.setObjectName('nestingLeftoverEdge')
        for key,label in [('TopRight','Вверху справа'),('TopLeft','Вверху слева'),('BottomRight','Внизу справа'),('BottomLeft','Внизу слева'),('Left','Слева'),('Right','Справа'),('Top','Вверху'),('Bottom','Внизу')]:edge.addItem(QCoreApplication.translate('NestingControls', label),key)
        self.fields['leftover_edge']=edge;row.addWidget(edge)
        seconds=W.QDoubleSpinBox();seconds.setObjectName('nestingSeconds');seconds.setRange(.1,60);seconds.setSuffix(self.tr(' с поиска'))
        seconds.setToolTip(self.tr('Бюджет нативного поиска. Запуск процессов, геометрическая проверка и оценка остатка требуют дополнительного времени. При невозможности полного заказа выполняется отдельная попытка частичного размещения.'))
        self.fields['solver_seconds']=seconds;row.addWidget(seconds)
        row=W.QFormLayout();layout.addLayout(row)
        for key,label in [("arc","Контур"),("circle","Диск"),("cross","Крест"),("source","Исходный CAM")]:
            spin=W.QSpinBox();spin.setRange(0,50);spin.setObjectName("nestingCount"+key.title())
            row.addRow(QCoreApplication.translate('NestingControls', label),spin);self.fields[key]=spin
        row=top
        gap=W.QDoubleSpinBox();gap.setRange(0,100);gap.setSuffix(self.tr(" мм"));gap.setObjectName("nestingGap")
        gap_label=W.QLabel();gap_label.setWordWrap(True)
        self.texts.add(lambda:gap_label.setText(self.tr('Перемычка между изделиями')))
        self.texts.add(lambda:gap.setToolTip(self.tr('Дополнительная ширина материала между проходами инструмента. 0 — без дополнительной перемычки; диаметр инструмента и растровый запас учитываются отдельно. Отступ от крепежа задаётся независимо.')))
        row.addWidget(gap_label);row.addWidget(gap);self.fields["gap_mm"]=gap
        budget=W.QSpinBox();budget.setRange(10,20000);budget.setSingleStep(500);budget.setObjectName("nestingBudget")
        row.addWidget(W.QLabel(self.tr("Бюджет")));row.addWidget(budget);self.fields["budget"]=budget
        rotate=W.QCheckBox(self.tr("Поворот ради плотности"));rotate.setObjectName("nestingRotateDensity")
        row.addWidget(rotate);self.fields["rotate_for_density"]=rotate
        self.stock_count=0;self.note=W.QLabel();self.note.setWordWrap(True);layout.addWidget(self.note);layout.addStretch();self.restore()
        self.texts.add(self.availability)

        for key,widget in self.fields.items():
            if isinstance(widget,W.QComboBox):widget.currentIndexChanged.connect(self.commit);continue
            if key=="rotate_for_density":widget.toggled.connect(self.commit)
            else:widget.valueChanged.connect(self.commit)
        self.texts.capture_static()

    def restore(self):
        s=settings(self.profile().nesting)
        for key,w in self.fields.items():
            w.blockSignals(True)
            if isinstance(w,W.QComboBox):w.setCurrentIndex(w.findData(s[key]))
            elif key=="rotate_for_density":w.setChecked(s[key])
            else:w.setValue(s[key])
            w.blockSignals(False)
        self.availability()
    def availability(self,count=None):
        from .solver import readiness,strategies
        if count is not None:self.stock_count=count
        simple=self.fields['mode'].currentData()=='per_stock'
        ok,reason=readiness();combo=self.fields["algorithm"];objective=self.fields["objective"].currentData()
        for key,widget in self.fields.items():
            widget.setEnabled(not simple or key in ('mode','budget'))
        for i in range(combo.count()):
            key=combo.itemData(i);available=key=="first_fit" or ok and (key=="auto" or key in strategies(self.stock_count,objective))
            set_choice_enabled(combo,i,available)
            combo.setItemData(i,"" if available else reason if not ok else self.tr("Нужны несколько заготовок и цель «Заказ»"),3)
        self.fields["leftover_edge"].setEnabled(not simple and objective=="leftover")
        self.fields["budget"].setEnabled(simple or combo.currentData()=="first_fit")
        self.fields["solver_seconds"].setEnabled(not simple and combo.currentData()!="first_fit")
        self.note.setText(self.tr('Исходная траектория повторяется на каждой распознанной заготовке с учётом её положения, креплений и зон исключения.') if simple else
            self.tr("Нерегулярные контуры, крепёж и зоны исключения. Поиск ограничен временем; глобальный оптимум не гарантирован.") if ok else self.tr("PackingSolver недоступен: ")+reason)
    def commit(self,*_):
        s=dict(self.profile().nesting)
        for key,w in self.fields.items():
            s[key]=w.currentData() if isinstance(w,W.QComboBox) else w.isChecked() if key=="rotate_for_density" else w.value()
        if s["algorithm"]!=self.profile().nesting.get("algorithm","first_fit"):
            s["manual"]={k:v for k,v in s.get("manual",{}).items() if v["pinned"]}
        self.profile().nesting=s
        self.availability();self.changed()
