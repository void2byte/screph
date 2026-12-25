"""A bounded reader can finish after its workspace is deleted."""

from threading import Event, get_ident
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QThreadPool
from shiboken6 import isValid

from screen_selector.cv.sequences.ui import experiment_read_worker
from screen_selector.cv.sequences.ui.workspace import SequenceWorkspace, _SequencePresentationRunnable
from tests.test_ai_agent_cv_sequence import _owners


@pytest.mark.parametrize("kind", ("presentation", "experiment"))
def test_result_outlives_a_deleted_workspace_and_dies_in_the_gui_thread(qtbot, monkeypatch, kind):
    # This test explicitly destroys its workspace; pytest-qt owns the video
    # widget only and must not close the already deleted C++ workspace again.
    registration = SimpleNamespace(addWidget=lambda widget:
        qtbot.addWidget(widget) if not isinstance(widget, SequenceWorkspace) else None)
    _panel, workspace, video, _source = _owners(registration)
    entered, release = Event(), Event()
    delivered, destroyed = [], []

    def load(*_args, **_kwargs):
        entered.set()
        assert release.wait(5)
        return None

    if kind == "presentation":
        worker = _SequencePresentationRunnable(generation=1, context=workspace.snapshot.context,
            context_digest=workspace.snapshot.context.digest, run_id="owned-read", viewport=None,
            selection=None, sample_comparison_request=None, loader=load,
            sample_comparison_loader=None, deliver=workspace._on_presentation_loaded)
        carrier = worker._result
    else:
        monkeypatch.setattr(experiment_read_worker, "read_saved_experiment_file", load)
        worker = experiment_read_worker.ExperimentReadWorker(
            SimpleNamespace(request_id="owned-read"), Event(), workspace._on_experiment_read_completed)
        carrier = worker.result
    carrier._delivered.connect(lambda values: delivered.append(values[0]))
    carrier.destroyed.connect(lambda *_: destroyed.append(get_ident()), Qt.ConnectionType.DirectConnection)
    pool = QThreadPool()
    try:
        pool.start(worker)
        del worker
        qtbot.waitUntil(entered.is_set, timeout=5000)
        workspace.close()
        workspace.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(workspace) and isValid(carrier)
        del carrier
        release.set()
        qtbot.waitUntil(lambda: bool(destroyed), timeout=5000)
        assert destroyed == [get_ident()]
        result, = delivered
        assert not result.error
        assert (result.run_id if kind == "presentation" else result.request_id) == "owned-read"
    finally:
        release.set()
        assert pool.waitForDone(5000)
        video.shutdown()
