import threading
from types import SimpleNamespace
import numpy as np
import pytest
from PySide6 import QtCore,QtWidgets
from cnc_runtime import authoring_exchange as exchange


def test_processing_authoring_retranslates_without_losing_pipeline(qtbot,tmp_path):
    from pathlib import Path
    from cnc_runtime.processing_authoring import ProcessingDialog
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE,UI_MODE_SINGLE_METHOD
    app=QtWidgets.QApplication.instance()
    root=tmp_path/'session';exchange.create_session(root)
    frame=np.full((60,80,3),127,np.uint8);request=exchange.request(root,'stock',frame)
    owner=SimpleNamespace(root=root,stop=threading.Event(),io_lock=threading.Lock())
    parent=QtWidgets.QWidget();qtbot.addWidget(parent)
    translators=[];dialog=None
    try:
        for locale,entity,send,close in (
            ('en_US','Stock','Send to CNC Runtime…','Close'),
            ('zh_CN','毛坯','发送至 CNC Runtime…','关闭'),
        ):
            translator=QtCore.QTranslator()
            assert translator.load(str(Path(__file__).resolve().parents[2]/'i18n'/f'{locale}_auto.qm'))
            app.installTranslator(translator);translators.append(translator)
            if dialog is None:
                dialog=ProcessingDialog(owner,request,frame,parent);dialog.show()
                dialog.panel.mode_box.setCurrentIndex(dialog.panel.mode_box.findData(UI_MODE_SINGLE_METHOD,MODE_KEY_ROLE))
                dialog.panel.single_method_box.setCurrentIndex(dialog.panel.single_method_box.findData('Edges',MODE_KEY_ROLE))
                pipeline=dialog.panel
            app.processEvents()
            assert dialog.windowTitle()=='CNC Runtime — '+entity
            assert dialog.send.text()==send and dialog.close_button.text()==close
            assert dialog.panel is pipeline
            assert dialog.panel.single_method_box.currentData(MODE_KEY_ROLE)=='Edges'
            assert dialog.request is request and not dialog.completed
    finally:
        if dialog is not None:
            dialog.close()
            qtbot.waitUntil(lambda:dialog.jobs.cleanup_complete,timeout=5000)
        for translator in reversed(translators):app.removeTranslator(translator)


def test_authoring_exchange_binds_pixels_and_session(tmp_path):
    root=tmp_path/'session';session=exchange.create_session(root)
    frame=np.full((60,80,3),127,np.uint8)
    request=exchange.request(root,'stock',frame)
    assert np.array_equal(exchange.load_frame(root,request,session),frame)
    with pytest.raises(ValueError):exchange.load_frame(root,{**request,'session':'wrong'},session)
    with pytest.raises(ValueError):exchange.load_frame(root,{**request,'frame':'../frame.npy'},session)
    (root/request['frame']).write_bytes(b'changed')
    with pytest.raises(ValueError):exchange.load_frame(root,request,session)


def test_real_processing_panel_publishes_portable_code_without_agent(qtbot,tmp_path):
    from cnc_runtime.processing_authoring import ProcessingDialog
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE,UI_MODE_SINGLE_METHOD
    from cnc_runtime.vision_processor import inspect_processor
    root=tmp_path/'session';exchange.create_session(root)
    frame=np.full((60,80,3),127,np.uint8);request=exchange.request(root,'stock',frame)
    owner=SimpleNamespace(root=root,stop=threading.Event(),io_lock=threading.Lock())
    parent=QtWidgets.QWidget();qtbot.addWidget(parent)
    dialog=ProcessingDialog(owner,request,frame,parent);dialog.show()
    assert dialog.panel.method_params_editor._auto_tune_controls is None
    dialog.panel.mode_box.setCurrentIndex(dialog.panel.mode_box.findData(UI_MODE_SINGLE_METHOD,MODE_KEY_ROLE))
    dialog.panel.single_method_box.setCurrentIndex(dialog.panel.single_method_box.findData('Edges',MODE_KEY_ROLE))
    qtbot.mouseClick(dialog.send,QtCore.Qt.LeftButton)
    qtbot.waitUntil(lambda:dialog.completed or (not dialog.jobs.is_running and bool(dialog.status.text())),timeout=20000)
    assert dialog.completed,dialog.status.text()
    response=exchange.read_json(root/'response.json')
    manifest,digest,kind=inspect_processor(root/response['package'])
    assert kind=='cv' and len(digest)==64 and manifest['outputs']
    assert response['role']=='stock' and response['request']==request['request']
    assert not dialog.isVisible()
    qtbot.waitUntil(lambda:dialog.jobs.cleanup_complete,timeout=5000)
    from cnc_runtime.authoring_client import ImportWorker,AuthoringClient
    imported=[]
    worker=ImportWorker(root/response['package'],tmp_path/'persistent',parent)
    worker.completed.connect(lambda path,error:imported.append((path,error)))
    worker.start()
    qtbot.waitUntil(lambda:bool(imported) and not worker.isRunning(),timeout=10000)
    assert imported[0][1] is None
    assert inspect_processor(imported[0][0])[1]==digest
    # A delayed response cannot silently configure another camera/profile.
    selected=[]
    parent.generation=2;parent.search_paused=True;parent.status=QtWidgets.QLabel()
    parent.processing_roles=SimpleNamespace(choose=lambda *args:selected.append(args))
    client=AuthoringClient(parent);client.request_generation=1;client.import_role='stock'
    client.imported(imported[0][0],None)
    assert not selected and not parent.search_paused
    client.close()
