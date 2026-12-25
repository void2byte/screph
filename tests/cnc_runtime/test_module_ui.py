"""Daily UI geometry and genuine module entry without starting a camera/agent."""
from PySide6 import QtCore,QtGui,QtWidgets as W
from PySide6.QtTest import QTest
import pytest
from cnc_runtime.viewport import ImageViewport


def test_idle_daily_surface(qt_application,monkeypatch,tmp_path):
    from cnc_runtime import workflow
    monkeypatch.setattr(workflow,"location",lambda:tmp_path/"workflow.json")
    from cnc_runtime.multi_ui import Window
    window=Window()
    try:
        window.resize(1366,768);window.show();qt_application.processEvents()
        assert window.source_kind is None and not window.worker.isRunning()
        assert not window.apply.isEnabled()
        assert window.width()==1366 and window.height()==768
        assert window.canvas.width()>=800 and window.canvas.height()>=550
        window.setup.show();qt_application.processEvents()
        assert window.setup.width()<=900 and window.setup.height()<=700
        assert window.radius.window() is window.setup
        assert window.table.columnCount()==4
        label=window.apply.text();hint=window.apply.sizeHint()
        for fresh in (False,True,False):
            monkeypatch.setattr(window.batch,'fresh',lambda value=fresh:value)
            window.tick();qt_application.processEvents()
            assert window.apply.text()==label and window.apply.sizeHint()==hint
    finally:
        window.setup.close();window.close();qt_application.processEvents()
    assert not window.running()


def test_view_transform_roundtrip(qt_application):
    view=ImageViewport();view.resize(900,600)
    image=QtGui.QImage(1200,800,QtGui.QImage.Format_RGB888)
    view.set_image(image)
    for zoom in (1,3,8):
        view.zoom=zoom;view.offset=QtCore.QPointF(30,-20)
        rect=view.image_rect()
        point=QtCore.QPointF(rect.x()+rect.width()*.3,rect.y()+rect.height()*.6)
        x,y=view.source_position(point)
        assert abs(x-360)<1e-8 and abs(y-480)<1e-8
    view.fit();assert view.zoom==1 and view.offset.isNull()


@pytest.mark.parametrize('width,height,points',[(1366,768,10),(1100,700,10),(1366,768,14)])
def test_populated_inspector_preserves_camera_space(qt_application,monkeypatch,tmp_path,width,height,points):
    from pathlib import Path
    font_file=Path('C:/Windows/Fonts/segoeui.ttf')
    family=None
    if font_file.exists():
        font_id=QtGui.QFontDatabase.addApplicationFont(str(font_file))
        families=QtGui.QFontDatabase.applicationFontFamilies(font_id)
        assert families
        family=families[0]
    from cnc_runtime import workflow
    from cnc_runtime.multi_ui import Window
    monkeypatch.setattr(workflow,'location',lambda:tmp_path/'workflow.json')
    window=Window()
    try:
        font=window.font();font.setPointSize(points)
        if family:font.setFamily(family)
        window.setFont(font)
        window.resize(width,height)
        window.legend.setText('Белый — граница крепежа · Красная штриховка — отступ инструмента · Фиолетовый — зоны исключения · Колесо — масштаб')
        window.packing_summary.setText('Изделий: 7 из 7\nЗаготовок в работе: 3 из 5\nИспользование материала: 5.9%\nПоиск: 17.8 с')
        window.authoring.info.setText('Размещено: 7; заготовок: 3; переходы: 1234 мм / 20 с (оценка); сумма рамок: 1100 мм². Проверено вариантов: 4; различных: 4.')
        window.canvas.set_image(QtGui.QImage(1200,800,QtGui.QImage.Format_RGB888))
        window.show();qt_application.processEvents()
        tabs=window.findChild(W.QTabWidget,'cncInspectorTabs')
        for index in range(tabs.count()):
            QTest.mouseClick(tabs.tabBar(),QtCore.Qt.LeftButton,pos=tabs.tabBar().tabRect(index).center())
            qt_application.processEvents()
            assert window.size()==QtCore.QSize(width,height)
            assert window.canvas.width()>=width*.55
            assert window.canvas.height()>=height*.70
            if index:
                form=tabs.widget(index)
                assert form.horizontalScrollBar().maximum()==0
                assert form.widget().width()>=form.widget().minimumSizeHint().width()
            for control in window.findChildren(W.QPushButton):
                if control.isVisible():assert control.width()<=control.sizeHint().width()+2,control.objectName()
        tabs.setCurrentIndex(0);qt_application.processEvents()
        for names in [('nestingRecalculate','nestingCancel'),('batchApply','batchReject')]:
            first,second=[window.findChild(W.QPushButton,name) for name in names]
            assert first.mapTo(window,QtCore.QPoint()).y()==second.mapTo(window,QtCore.QPoint()).y()
            assert first.width()<=first.sizeHint().width()+2
            assert second.width()<=second.sizeHint().width()+2
        before=window.canvas.width()
        toggle=window.findChild(W.QToolButton,'cncInspectorToggle')
        QTest.mouseClick(toggle,QtCore.Qt.LeftButton);qt_application.processEvents()
        assert window.canvas.width()>before+200
        assert window.apply.isVisible() and window.attest.isVisible()
        QTest.mouseClick(toggle,QtCore.Qt.LeftButton);qt_application.processEvents()
        assert abs(window.canvas.width()-before)<=2
        window.setup.show();window.setup.resize(1000,760);qt_application.processEvents()
        setup_tabs=window.setup.findChild(W.QTabWidget)
        for index in range(setup_tabs.count()):
            setup_tabs.setCurrentIndex(index);qt_application.processEvents()
            assert window.setup.grab().save(str(tmp_path/f'settings-{index}.png'))
            for control in window.setup.findChildren(W.QPushButton):
                if control.isVisible():assert control.width()<=control.sizeHint().width()+2,control.objectName()
    finally:
        window.close();qt_application.processEvents()


def test_camera_setup_can_be_saved_before_loading_a_toolpath(qt_application,monkeypatch,tmp_path):
    from cnc_runtime import workflow
    from cnc_runtime.multi_ui import Window
    monkeypatch.setattr(workflow,'location',lambda:tmp_path/'workflow.json')
    window=Window()
    try:
        window.source_kind='batch_demo'
        workflow.save(window)
        restored=[]
        monkeypatch.setattr(window,'set_input',lambda profile,kind,value:restored.append((profile,kind,value)))
        assert workflow.restore(window)
        assert window.source=='' and restored[0][1]=='batch_demo'
    finally:window.close();qt_application.processEvents()


def test_material_score_and_straight_preference():
    from cnc_runtime.candidate_selection import choose
    def candidate(area,angle,seconds,bbox):
        return ([{'placement':{'local':[0,0,angle]}}],{'stock_area_mm2':area,'useful_remainder_mm2':0},
                {'rapid_estimate_s':seconds,'envelope_area_mm2':bbox})
    straight=candidate(5000,0,9,200);rotated=candidate(5000,45,8,100)
    more_material=candidate(10000,0,1,50)
    assert choose([rotated,more_material,straight],{}) is straight
    assert choose([rotated,more_material,straight],{'balance':0}) is more_material
    assert choose([rotated,straight],{'rotate_for_density':True}) is rotated


def test_new_profile_uses_imported_cam_without_example_products():
    from cnc_runtime.nesting import settings
    from cnc_runtime.multi import profile
    ordinary=settings({})
    assert [ordinary[k] for k in ('source','arc','circle','cross')]==[1,0,0,0]
    demonstration=settings(profile().nesting)
    assert [demonstration[k] for k in ('source','arc','circle','cross')]==[0,2,3,2]


def test_remainder_rectangle():
    import numpy as np
    from cnc_runtime.material_metrics import largest_rectangle
    assert largest_rectangle(np.ones((5,7),bool))==35
    m=np.ones((5,7),bool);m[:,3]=False
    assert largest_rectangle(m)==15


def test_builtin_export_is_same_module(tmp_path):
    from pathlib import Path
    from cnc_runtime.distribution import export_package
    from ide_interaction.codegen.industrial_package import inspect_industrial_package
    root=tmp_path/'standalone';manifest=export_package(root)
    package=inspect_industrial_package(manifest)
    assert package.identity=='screph.cnc-runtime'
    assert package.minimum_python==(3,12)
    for name,data in package.files.items():
        if name.startswith('cnc_runtime/'):
            assert data==Path(name).read_bytes()
    assert package.arguments==('--host-transport',)
    assert not any(name in package.files for name in (
        'cnc_runtime/plugin.py', 'cnc_runtime/plugin_workspace.py',
        'cnc_runtime/processing_authoring.py'))
