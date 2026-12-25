from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QPushButton,QVBoxLayout,QWidget

from application_test_lab.cnc_vision.popup_presentation import ProcessingPresentation
from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl


@pytest.mark.parametrize('kind,value',[('float',500),('int',7)])
@pytest.mark.parametrize('whole_value',[False,True])
def test_presented_numeric_entry_commits_before_recipe_reads_last_field(qtbot,kind,value,whole_value):
    host=QWidget();qtbot.addWidget(host)
    layout=QVBoxLayout(host)
    owner=NumericParamControl(SimpleNamespace(name='area',label='Area',kind=kind,
        default=0,min_value=0,max_value=100000,step=1),0)
    layout.addWidget(owner);layout.addWidget(QPushButton('Apply'))
    host.show();qtbot.waitExposed(host)
    execution=SimpleNamespace(parameters={'reduced_motion':True},
        defer=lambda *args:None,cancel=lambda:None,settle=lambda seconds:None)
    presentation=ProcessingPresentation(execution,host)
    spin=owner.primary_widget()
    try:
        original=presentation.timing
        if whole_value:
            for _ in presentation.fill(spin,value):QApplication.processEvents()
        else:
            list(presentation.click(spin))
            list(presentation.key(spin,Qt.Key_A,modifiers=Qt.ControlModifier))
            QTest.keyClicks(spin,str(value))
            for _ in presentation.key(spin,Qt.Key_Return):QApplication.processEvents()
        assert owner.value()==value
        assert not spin.hasFocus()
        assert presentation.timing is original
    finally:
        presentation.close()


def test_live_preview_keeps_narration_cues_without_recording_frames(qtbot,tmp_path):
    import json
    from PySide6.QtCore import QObject
    from application_test_lab.guided_tour.recording import TourRecording
    from application_test_lab.cnc_vision.presentation import cue_at

    execution=QObject()
    execution.output=tmp_path
    execution.parameters={}
    elapsed=[10.]
    execution.clock=SimpleNamespace(elapsed=lambda:elapsed[0])
    execution.final_evidence={}
    execution.recording=TourRecording(execution,video=False)
    execution.recording.start_step({'id':'preview'},'Speech',record=True)
    execution.demo_scene={'id':'preview','start':10.}
    execution.demo_narration=SimpleNamespace(_expected_duration_s=8.,busy=False)
    execution.wait=lambda predicate,label,timeout:predicate
    wait=list(cue_at(execution,.5))[0]
    assert not wait()
    elapsed[0]=14.
    assert wait()
    assert not execution.recording.timer.isActive()
    execution.recording.close()
    result=json.loads((tmp_path/'movie.json').read_text(encoding='utf-8'))
    assert result['writer_status']=='disabled'
    assert result['frame_count']==result['bytes_written']==0
    assert not (tmp_path/'frames').exists()
