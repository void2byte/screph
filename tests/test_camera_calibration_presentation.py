import json
import pytest

from PySide6.QtCore import Qt

from camera_calibration.ui.dialog import CalibrationDialog
from tests.test_agent_application_tools import runtime_for


def test_layout_state_is_local_validated_and_restored(qtbot, tmp_path):
    path = tmp_path / "layout.json"
    dialog = CalibrationDialog(); qtbot.addWidget(dialog)
    presenter = dialog.extensions.presentation
    presenter.activate_persistence(path)
    dialog.details.setChecked(True)
    presenter.save()
    restored = CalibrationDialog(); qtbot.addWidget(restored)
    restored.extensions.presentation.activate_persistence(path)
    assert restored.details.isChecked()
    assert not restored.assistant_side.isChecked()  # Opening a chat is explicit.
    path.write_text(json.dumps({"schema": 1, "details": True, "sample_sizes": [-1, 2]}))
    restored.extensions.presentation.load()
    assert "компоновку" in restored.status.text()


@pytest.mark.parametrize("invalid",[None, [], ["schema"], 4, True, {"schema":True,"details":False,"sample_sizes":[500,420]}])
def test_corrupt_local_state_never_prevents_opening_the_calibration_owner(qtbot,tmp_path,invalid):
    path=tmp_path/"layout.json";path.write_text(json.dumps(invalid))
    dialog=CalibrationDialog();qtbot.addWidget(dialog)
    dialog.extensions.presentation.activate_persistence(path)
    assert not dialog.details.isChecked()
    assert "компоновку" in dialog.status.text()
    dialog.show()
    assert dialog.isVisible()


def test_embedded_and_detached_assistant_reuse_same_workspace(qtbot, tmp_path, monkeypatch):
    from ai_agent.chat import AgentWorkspaceStore
    import camera_calibration.ui.assistant as module
    monkeypatch.setattr(module, "AgentWorkspaceStore", lambda **kw: AgentWorkspaceStore(sessions_root=tmp_path / "sessions", **kw))
    monkeypatch.setattr(module, "default_workspace_state_path", lambda: tmp_path / "workspace.json")
    runtime = runtime_for(tmp_path)
    dialog = CalibrationDialog(agent_runtime=runtime); qtbot.addWidget(dialog)
    dialog.resize(1400, 850); dialog.show()
    qtbot.mouseClick(dialog.assistant_side, Qt.MouseButton.LeftButton)
    window = dialog.extensions.assistant._chat_window
    assert window is not None and window.parentWidget() is dialog.assistant_host
    assert not window.isWindow() and dialog.assistant_host.isVisible()
    assert window.camera_port is dialog.extensions.port
    qtbot.mouseClick(dialog.extensions.presentation.detach, Qt.MouseButton.LeftButton)
    assert window.isWindow() and not dialog.assistant_side.isChecked()
    assert not dialog.assistant_host.isVisible()
    qtbot.mouseClick(dialog.assistant_side, Qt.MouseButton.LeftButton)
    assert dialog.extensions.assistant._chat_window is window and not window.isWindow()
    dialog.assistant_side.setChecked(False)
    assert not window.isVisible()
    dialog.extensions.assistant._open_chat()
    assert window.isVisible() and window.isWindow()
    window.close()


def test_revoked_owner_cannot_redisplay_a_cached_side_workspace(qtbot,tmp_path,monkeypatch):
    from ai_agent.chat import AgentWorkspaceStore
    import camera_calibration.ui.assistant as module
    monkeypatch.setattr(module,"AgentWorkspaceStore",lambda **kw:AgentWorkspaceStore(sessions_root=tmp_path/"sessions",**kw))
    monkeypatch.setattr(module,"default_workspace_state_path",lambda:tmp_path/"workspace.json")
    dialog=CalibrationDialog(agent_runtime=runtime_for(tmp_path));qtbot.addWidget(dialog)
    dialog.show();dialog.assistant_side.setChecked(True)
    window=dialog.extensions.assistant._chat_window
    assert window and window.isVisible()
    dialog.assistant_side.setChecked(False)
    dialog.set_action_admission(False)
    dialog.assistant_side.setChecked(True)
    assert not dialog.assistant_side.isChecked() and not dialog.assistant_host.isVisible()
    assert not window.isVisible()


def test_small_window_keeps_calibration_actions_reachable_with_shared_assistant(qtbot,tmp_path,monkeypatch):
    from ai_agent.chat import AgentWorkspaceStore
    from PySide6.QtCore import QPoint
    import camera_calibration.ui.assistant as module
    monkeypatch.setattr(module,"AgentWorkspaceStore",lambda **kw:AgentWorkspaceStore(sessions_root=tmp_path/"sessions",**kw))
    monkeypatch.setattr(module,"default_workspace_state_path",lambda:tmp_path/"workspace.json")
    dialog=CalibrationDialog(agent_runtime=runtime_for(tmp_path));qtbot.addWidget(dialog)
    dialog.show();dialog.resize(760,560)
    dialog.assistant_side.setChecked(True)
    qtbot.waitUntil(lambda:dialog.assistant_host.isVisible())
    assert dialog.width()<=760
    for control in (dialog.close_button,dialog.solve,dialog.assistant_side):
        rect=control.rect().translated(control.mapTo(dialog,QPoint()))
        assert dialog.rect().contains(rect)
    dialog.close()
    window=dialog.extensions.assistant._chat_window
    assert not window.isVisible() and window._camera_owner_paused
    dialog.extensions.assistant.resume_for_owner_show()
    dialog.show()
    assert window.isVisible() and not window._camera_owner_paused


@pytest.mark.parametrize("change", ["new_set", "restore_zip"])
def test_session_change_retires_embedded_authority_and_preserves_history(qtbot,tmp_path,monkeypatch,change):
    from dataclasses import asdict
    from threading import Event
    from ai_agent.chat import AgentWorkspaceStore
    import camera_calibration.ui.assistant as module
    monkeypatch.setattr(module,"AgentWorkspaceStore",lambda **kw:AgentWorkspaceStore(sessions_root=tmp_path/"sessions",**kw))
    monkeypatch.setattr(module,"default_workspace_state_path",lambda:tmp_path/"workspace.json")
    dialog=CalibrationDialog(agent_runtime=runtime_for(tmp_path));qtbot.addWidget(dialog)
    dialog.show();dialog.assistant_side.setChecked(True)
    panel=dialog.extensions.assistant
    old=panel._chat_window
    old.store.append_message(role="user",content="Сохранённая история оборудования")
    previous_session=old.store.session_id
    old._task_state.phase="awaiting_confirmation"
    cancelled=Event()
    old._photo_jobs["pending"]=(cancelled,None,dialog.extensions.port.revision())
    old._photo_job="pending"
    if change=="new_set":
        dialog._new_set()
    else:
        # ZIP completion restores the validated manifest and then syncs the
        # same retained owner, just like the worker's load_dataset callback.
        manifest={"target":asdict(dialog.session.target),"model":dialog.session.model,"items":[]}
        dialog._restore_manifest(manifest)
        dialog._sync()
    assert cancelled.is_set()
    old._photo_finished("pending")  # The cancelled worker drains normally.
    assert not old.isVisible() and old._camera_owner_paused
    assert old._task_state.phase=="cancelled"
    assert panel._chat_window is None and dialog.camera_agent_workspace is None
    assert not dialog.assistant_side.isChecked() and not dialog.assistant_host.isVisible()
    assert old.store.load_messages()[-1]["content"]=="Сохранённая история оборудования"
    dialog.assistant_side.setChecked(True)
    fresh=panel._chat_window
    assert fresh is not old and fresh.isVisible()
    assert fresh._camera_session_id==dialog._session_id
    assert fresh.store.session_id!=previous_session
    assert old.store.load_messages()[-1]["content"]=="Сохранённая история оборудования"
    fresh.close()
