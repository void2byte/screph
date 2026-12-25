"""Reusable authoring controls; all edits are model transactions, not pixmap edits."""
from .diagnostic_presentation import DiagnosticLabel
from .workspace_widgets import TextBindings
from PySide6.QtCore import QCoreApplication
import copy
import math
from PySide6 import QtCore,QtWidgets as W
import numpy as np
from .nesting import stock_key
from .routing import DEFAULT
from .workspace_widgets import ActionButton, compact_choice

class AuthoringControls(W.QWidget):
    def __init__(self,window):
        super().__init__(window);self.setObjectName('cncManualForm');self.w=window;self.undo=[];self.redo=[];self.rows=[];self.drag=None
        layout=W.QVBoxLayout(self);row=W.QVBoxLayout();layout.addLayout(row)
        self.items=W.QComboBox();self.items.setObjectName('manualInstance');row.addWidget(self.items);self.items.currentIndexChanged.connect(self.select)
        compact_choice(self.items)
        self.coords=W.QComboBox();self.coords.setObjectName('manualCoordinates');self.coords.addItems([self.tr('Заготовка'),self.tr('Станок')]);row.addWidget(self.coords);self.coords.currentIndexChanged.connect(self.select)
        self.fields={};form=W.QFormLayout();row.addLayout(form)
        for key,label,value in [('x','X мм',0),('y','Y мм',0),('angle','Угол °',0),('grid','Сетка мм',1),('snap','Шаг °',15)]:
            spin=W.QDoubleSpinBox();spin.setRange(-10000,10000) if key in ('x','y','angle') else spin.setRange(.01,1000);spin.setDecimals(3);spin.setValue(value);spin.setObjectName('manual'+key.title());self.fields[key]=spin;form.addRow(QCoreApplication.translate('AuthoringControls', label),spin)
        self.pin=W.QCheckBox(self.tr('Закрепить'));self.pin.setObjectName('manualPin');row.addWidget(self.pin);self.pin.clicked.connect(self.commit)
        actions=W.QGridLayout();row.addLayout(actions)
        for index,(name,label,fn) in enumerate([('manualCommit','Задать',self.commit),('manualRotate','Повернуть',self.rotate),('manualUndo','Отменить',lambda:self.history(False)),('manualRedo','Вернуть',lambda:self.history(True))]):
            b=ActionButton(QCoreApplication.translate('AuthoringControls', label));b.setObjectName(name);actions.addWidget(b,index//2,index%2);b.clicked.connect(fn)
        actions.setColumnStretch(2,1)
        self.strategy=W.QComboBox();self.strategy.setObjectName('routeStrategy')
        for key,label in [('original','Исходный'),('nearest','Ближайший'),('improved','Улучшение'),('rows_x','Рядами X'),('rows_y','Рядами Y')]:self.strategy.addItem(QCoreApplication.translate('AuthoringControls', label),key)
        self.strategy.setCurrentIndex(self.strategy.findData(window.p.nesting.get('route',{}).get('strategy',DEFAULT['strategy'])))
        row=W.QVBoxLayout();layout.addLayout(row);row.addWidget(self.strategy);self.strategy.currentIndexChanged.connect(self.route)
        self.slider=W.QSlider(QtCore.Qt.Horizontal);self.slider.setRange(0,100);self.slider.setValue(window.p.nesting.get("balance",100));self.slider.setObjectName('routeBalance')
        balance_label=W.QLabel(self.tr('Быстрее перемещения ↔ Меньше отходов'));balance_label.setWordWrap(True);row.addWidget(balance_label);row.addWidget(self.slider)
        self.debounce=QtCore.QTimer(self);self.debounce.setSingleShot(True);self.debounce.setInterval(300);self.debounce.timeout.connect(self.balance)
        self.slider.valueChanged.connect(self.balance_pending)
        self.info=DiagnosticLabel();self.info.setObjectName('routeMetrics');self.info.setWordWrap(True);layout.addWidget(self.info)
        layout.addStretch()
        self.roles=W.QTreeWidget();self.roles.setObjectName('manualMapRoles');self.roles.setHeaderLabels([self.tr('Роль / объект'),self.tr('Источник')])
        self.role_key=None
        window.canvas.installEventFilter(self)
        self.texts=TextBindings(self)
        self.texts.capture_static()
        self.texts.add(self.retranslate_roles)
    def retranslate_roles(self):
        labels = ('Заготовки', 'Крепёж', 'Зоны исключения', 'Рабочая область')
        for index, source in enumerate(labels):
            item = self.roles.topLevelItem(index)
            if item is not None:
                item.setText(0, QCoreApplication.translate("AuthoringControls", source))

    def observation(self,obs):
        objects=getattr(getattr(obs,'vision_map',None),'document',{}).get('objects',[])
        key=str(objects)
        if key==self.role_key:return
        self.role_key=key;self.roles.clear()
        labels={'stock':'Заготовки','fixture':'Крепёж','exclusion':'Зоны исключения','work_area':'Рабочая область'}
        for role,label in labels.items():
            root=W.QTreeWidgetItem([QCoreApplication.translate('AuthoringControls', label),'']);self.roles.addTopLevelItem(root)
            for obj in objects:
                if obj['role']==role:root.addChild(W.QTreeWidgetItem([obj.get('label',obj['id']),str(obj.get('provenance',[]))]))
        self.roles.expandAll()
    def balance_pending(self):
        self.w.revoke('Цель изменена',False);self.w.search_paused=True;self.debounce.start()
    def balance(self):
        self.w.p.nesting.update(balance=self.slider.value(),optimize=True);self.w.revoke('Цель изменена',False)
    def route(self):
        route=dict(self.w.p.nesting.get('route',{}));route['strategy']=self.strategy.currentData();self.w.p.nesting['route']=route;self.w.revoke('Маршрут изменён',False)
    def refresh(self,prepared):
        if not prepared:return
        rows=prepared['manifest']['items'];ids=[i['instance_id'] for i in rows]
        if ids!=[i['instance_id'] for i in self.rows]:
            selected=self.items.currentText();self.items.blockSignals(True);self.items.clear();self.items.addItems(ids);self.items.setCurrentIndex(max(0,self.items.findText(selected)));self.items.blockSignals(False)
        self.rows=copy.deepcopy(rows);self.select()
        m=prepared['manifest'].get('route_metrics',{});self.info.setText(('Размещено: %1; заготовок: %2; переходы: %3 мм / %4 с (оценка); сумма рамок: %5 мм². Проверено вариантов: %6; различных: %7. Глобальный оптимум не гарантирован.').replace('%1',str(m.get('placed'))).replace('%2',str(m.get('used_stocks'))).replace('%3',str(round(m.get('rapid_length_mm',0),2))).replace('%4',str(round(m.get('rapid_estimate_s',0),2))).replace('%5',str(round(m.get('envelope_area_mm2',0),2))).replace('%6',str(m.get('candidate_count'))).replace('%7',str(m.get('distinct_metrics'))))
    def select(self,*_):
        i=self.items.currentIndex()
        if not 0<=i<len(self.rows):return
        item=self.rows[i];local=item['placement']['local'];pose=self.w.preview_poses[item['stock_id']-1]
        edit=self.w.p.nesting.get('manual',{}).get(item['instance_id']);local=edit['local'] if edit else local
        x,y,a=local
        if self.coords.currentIndex():
            t=math.radians(pose.angle);x,y=pose.x+x*math.cos(t)-y*math.sin(t),pose.y+x*math.sin(t)+y*math.cos(t);a+=pose.angle
        for key,v in zip(('x','y','angle'),(x,y,a)):self.fields[key].setValue(v)
        self.pin.setChecked(bool(edit and edit.get('pinned')))
    def commit(self,*_):
        i=self.items.currentIndex()
        if not 0<=i<len(self.rows):return
        item=self.rows[i];pose=self.w.preview_poses[item['stock_id']-1]
        x,y,a=[self.fields[k].value() for k in ('x','y','angle')]
        if self.coords.currentIndex():
            t=math.radians(pose.angle);dx,dy=x-pose.x,y-pose.y;x,y=dx*math.cos(t)+dy*math.sin(t),-dx*math.sin(t)+dy*math.cos(t);a-=pose.angle
        grid=self.fields['grid'].value();snap=self.fields['snap'].value();local=[round(x/grid)*grid,round(y/grid)*grid,round(a/snap)*snap]
        self.undo.append(copy.deepcopy(self.w.p.nesting));self.undo=self.undo[-100:];self.redo.clear()
        self.w.p.nesting.setdefault('manual',{})[item['instance_id']]=dict(identity=self.w.batch.identity(self.w.batch.last),stock_key=stock_key(pose),source_sha256=item['source_sha256'],local=local,pinned=self.pin.isChecked())
        self.w.revoke('Ручной черновик: требуется проверка',False)
    def rotate(self):
        self.fields['angle'].setValue(self.fields['angle'].value()+self.fields['snap'].value());self.commit()
    def history(self,redo):
        source,target=(self.redo,self.undo) if redo else (self.undo,self.redo)
        if not source:return
        target.append(copy.deepcopy(self.w.p.nesting));self.w.p.nesting=source.pop();self.w.revoke('Undo/Redo',False);self.select()
    def settings(self):
        from .nesting import catalog
        dialog=W.QDialog(self);dialog.setWindowTitle(self.tr('Траектория центра инструмента; компенсация не выполняется'))
        outer=W.QVBoxLayout(dialog);tabs=W.QTabWidget();outer.addWidget(tabs)
        sizes=W.QWidget();form=W.QFormLayout(sizes);tabs.addTab(sizes,self.tr('Размеры изделий'))
        fields={};dims={'arc_width':24.,'arc_radius':6.,'circle_diameter':12.,'cross_size':18.,'cross_arm':6.,**self.w.p.nesting.get('dimensions',{})};route={**DEFAULT,**self.w.p.nesting.get('route',{})}
        labels={'arc_width':'Длина контура, мм','arc_radius':'Радиус закругления, мм','circle_diameter':'Диаметр диска, мм','cross_size':'Размер креста, мм','cross_arm':'Ширина плеча креста, мм'}
        for key,value in dims.items():
            spin=W.QDoubleSpinBox();spin.setRange(.1,1000);spin.setValue(value);spin.setObjectName('template_'+key);form.addRow(QCoreApplication.translate('AuthoringControls', labels[key]),spin);fields[key]=spin
        motion=W.QWidget();grid=W.QGridLayout(motion);tabs.addTab(motion,self.tr('Переезды'))
        labels={'velocity':'Скорость, мм/с','acceleration':'Ускорение, мм/с²','start':'Начало, мм','end':'Конец, мм'}
        for j,axis in enumerate('XYZ'):grid.addWidget(W.QLabel(axis),0,j+1)
        axes={}
        for row,key in enumerate(('velocity','acceleration','start','end'),1):
            grid.addWidget(W.QLabel(QCoreApplication.translate('AuthoringControls', labels[key])),row,0)
            for j,axis in enumerate('XYZ'):
                spin=W.QDoubleSpinBox();spin.setRange(.01,100000) if key in ('velocity','acceleration') else spin.setRange(-100000,100000);spin.setValue(route[key][j]);spin.setObjectName('estimate_'+key+axis);grid.addWidget(spin,row,j+1);axes[key,j]=spin
        note=W.QLabel(self.tr('Оценка времени учитывает скорости и ускорения осей. Начало и конец заданы оператором, а не прочитаны со станка. Эти значения не меняют настройки контроллера.'));note.setWordWrap(True);grid.addWidget(note,5,0,1,4)
        message=DiagnosticLabel();outer.addWidget(message);ok=ActionButton(self.tr('Сохранить'));ok.setObjectName('manualSettingsSave');outer.addWidget(ok)
        def save():
            try:
                d={k:w.value() for k,w in fields.items()};catalog('',d)
                r={**route,**{k:[axes[k,j].value() for j in range(3)] for k in ('velocity','acceleration','start','end')}}
                from .routing import settings
                settings(r);self.w.p.nesting.update(dimensions=d,route=r);self.w.revoke('Размеры/оценка изменены',False);dialog.accept()
            except ValueError as e:message.setText(str(e))
        texts=TextBindings(dialog);texts.capture_static(context="AuthoringControls")
        ok.clicked.connect(save);dialog.exec()
    def eventFilter(self,obj,event):
        if event.type() not in (QtCore.QEvent.MouseButtonPress,QtCore.QEvent.MouseButtonRelease):return False
        if event.button()!=QtCore.Qt.LeftButton or not self.rows:return False
        pos=obj.source_position(event.position())
        if pos is None:return False
        x,y=pos
        world=self.w.p.calibration.transform([[x,y]])[0]
        if event.type()==QtCore.QEvent.MouseButtonPress:
            distances=[]
            for item in self.rows:
                points=np.asarray(item['world_points'])[:,:2];distances.append(np.linalg.norm(points-world,axis=1).min())
            self.items.setCurrentIndex(int(np.argmin(distances)));self.select();self.drag=(world,[self.fields[k].value() for k in ('x','y')]);return True
        if self.drag:
            start,values=self.drag;delta=world-start
            if not self.coords.currentIndex():
                pose=self.w.preview_poses[self.rows[self.items.currentIndex()]['stock_id']-1];t=math.radians(pose.angle);delta=np.array([delta[0]*math.cos(t)+delta[1]*math.sin(t),-delta[0]*math.sin(t)+delta[1]*math.cos(t)])
            for k,v,d in zip(('x','y'),values,delta):self.fields[k].setValue(v+d)
            self.drag=None;self.commit();return True
        return False
