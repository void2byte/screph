"""Bindings declared by a CNC package reach every role; open contours are refused at once."""
import hashlib
import json
from types import SimpleNamespace
from PySide6 import QtWidgets as W
from cnc_runtime.processing_roles import ProcessingRoles,entries
from cnc_runtime.vision_bindings_ui import BindingsDialog
from cnc_runtime.vision_map import capabilities

OUTPUTS=[{'key':key,'kind':'contours','coordinate_space':'source_image_px'} for key in ('blank','clamp')]


def test_contours_without_closed_are_refused_before_execution(qtbot):
    parent=W.QWidget();qtbot.addWidget(parent)
    for binding,status in (({'role':'stock'},'Не поддерживается'),({'role':'stock','closed':True},'Используется')):
        row=capabilities(OUTPUTS[:1],{'blank':binding})[0]
        assert row['status']==status
        dialog=BindingsDialog(OUTPUTS[:1],{'blank':binding},parent)
        assert dialog.buttons.button(W.QDialogButtonBox.Ok).isEnabled()==(status=='Используется')


def test_second_role_of_a_connected_package_keeps_its_declared_binding(qtbot,tmp_path,monkeypatch):
    bindings={'blank':{'role':'stock','closed':True},'clamp':{'role':'fixture','closed':True}}
    code=b'def process(frame,context):return {}\n'
    (tmp_path/'processor.py').write_bytes(code)
    (tmp_path/'runtime-vision.json').write_text(json.dumps({
        'schema':'cncvision.processor.v1','entrypoint':{'module':'processor','callable':'process'},
        'input':{'shape':[30,40,3]},'outputs':OUTPUTS,'bindings':bindings,
        'files':[{'path':'processor.py','size':len(code),'sha256':hashlib.sha256(code).hexdigest()}]}),encoding='utf-8')
    monkeypatch.setattr(BindingsDialog,'exec',lambda dialog:W.QDialog.Accepted)
    monkeypatch.setattr(W.QMessageBox,'question',lambda *args:W.QMessageBox.Yes)
    window=W.QWidget();qtbot.addWidget(window)
    window.p=SimpleNamespace(recognition={});window.status=W.QLabel(window);window.revoke=lambda *args:None
    roles=ProcessingRoles(window)
    for role in ('stock','fixture'):
        roles.choose(role,str(tmp_path))
        assert not window.status.text()
    assert [entry['bindings'] for entry in entries(window.p)]==[bindings]
