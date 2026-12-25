"""Consumer timing regressions; these do not qualify a native project reopen."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

from application_test_lab.sequence_scene_demo import execution, experiment
from application_test_lab.sequence_scene_demo.evidence import SequenceDemoOwnerGap
from screen_selector.cv.sequences.contracts import SequenceExperimentReadPresentation


@pytest.fixture
def open_gesture(qtbot):
    table = QTableWidget(1, 1)
    qtbot.addWidget(table)
    item = QTableWidgetItem('Saved experiment')
    item.setData(Qt.ItemDataRole.UserRole, 'experiment')
    table.setItem(0, 0, item)
    table.show()
    workspace = SimpleNamespace(experiment_table=table,
        snapshot=SimpleNamespace(experiment_read=None))

    def set_read(status, request_id='new', experiment_id='experiment'):
        workspace.snapshot.experiment_read = SequenceExperimentReadPresentation(
            experiment_id, status, request_id=request_id)

    set_read('ready', request_id='old')

    def point(*_args, **_kwargs):
        yield from ()

    ex = SimpleNamespace(final_evidence={},
        presentation=SimpleNamespace(point=point, cursor=SimpleNamespace(click_pulse=lambda: None)),
        wait=lambda predicate, *_args: predicate)
    nav = SimpleNamespace(ex=ex, workspace=workspace)

    def open_read(status, **identity):
        # Model only the public snapshot publication around a real Qt gesture.
        # The owner independently verifies the worker and immutable read data.
        table.cellDoubleClicked.connect(lambda *_: set_read(status, **identity))
        return experiment.open_experiment_row(nav, 'experiment')

    return ex, workspace, set_read, open_read


@pytest.mark.parametrize('observed_status', ['ready', 'loading'])
def test_new_read_accepts_terminal_before_observation_without_inventing_loading(
        open_gesture, observed_status, monkeypatch):
    ex, _workspace, set_read, open_read = open_gesture
    gesture = open_read(observed_status)
    completed = next(gesture)
    receipt = ex.final_evidence['sequence_experiment_read_request']
    assert receipt['states'] == [observed_status]
    if observed_status == 'loading':
        assert not completed()
        set_read('ready')
    assert completed()
    with pytest.raises(StopIteration) as done:
        next(gesture)
    assert done.value.value is receipt
    assert receipt['request_id'] == 'new'
    assert receipt['states'] == (['ready'] if observed_status == 'ready' else ['loading', 'ready'])

    ex.final_evidence['sequence_experiment_roundtrip'] = dict(
        saved=True, reopened=True, dependencies_verified=True, read_request=receipt)
    monkeypatch.setattr(execution, 'present_scenes', lambda *_args: iter(()))
    assert list(execution.scene_demonstration(ex)) == []


@pytest.mark.parametrize('identity', [
    {'request_id': ''}, {'request_id': 'old'}, {'experiment_id': 'another'},
])
def test_open_rejects_empty_old_or_wrong_experiment_identity(open_gesture, identity):
    _ex, _workspace, _set_read, open_read = open_gesture
    with pytest.raises(SequenceDemoOwnerGap, match='new exact request identity'):
        next(open_read('ready', **identity))


@pytest.mark.parametrize('clear', [False, True])
def test_wait_rejects_replacement_or_clear_before_terminal(open_gesture, clear):
    _ex, workspace, set_read, open_read = open_gesture
    gesture = open_read('loading')
    completed = next(gesture)
    assert not completed()
    if clear:
        workspace.snapshot.experiment_read = None
    else:
        set_read('ready', request_id='replacement')
    with pytest.raises(SequenceDemoOwnerGap, match='replaced before completion'):
        completed()
