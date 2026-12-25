"""Owner adapters preserve exact lifecycle identity and scoped authority."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from mode_plugins.owner_adapter import install_workspace, owner_service


def test_installer_failure_before_replacement_never_stops_previous_workspace(qtbot):
    panel = QWidget()
    qtbot.addWidget(panel)
    effects, handles = [], []
    previous = SimpleNamespace(_jobs=SimpleNamespace(is_running=True),
                               shutdown=lambda: effects.append("foreign_stop"))
    panel.audit_workspace = previous
    host = SimpleNamespace(parent=panel, _manager=SimpleNamespace(panel=panel),
                           _mount=SimpleNamespace(surfaces={}), add_widget=lambda widget: None,
                           own_lifecycle=handles.append)

    def installer(panel, layout):
        panel.audit_command = lambda: None
        raise ValueError("failed before assigning workspace")

    with pytest.raises(ValueError, match="before assigning"):
        install_workspace(host, installer, lambda panel: None, "audit_workspace", "audit.workspace")
    handle, = handles
    handle.shutdown()
    assert effects == []
    assert handle.transition_blocker() is None
    assert panel.audit_workspace is previous
    assert not hasattr(panel, "audit_command")


@pytest.mark.parametrize("replace_binding", (False, True))
def test_workspace_stop_retains_original_busy_owner_and_bindings_until_drain(qtbot, replace_binding):
    panel = QWidget()
    qtbot.addWidget(panel)
    prior, replacement, effects = object(), object(), []
    panel.audit_workspace = prior
    jobs = SimpleNamespace(is_running=True)
    workspace = SimpleNamespace(_jobs=jobs, shutdown=lambda: effects.append("stop"))
    command = lambda: None
    host = SimpleNamespace(parent=panel, _manager=SimpleNamespace(panel=panel),
                           _mount=SimpleNamespace(surfaces={}), add_widget=lambda widget: None,
                           own_lifecycle=lambda handle: None)

    def installer(panel, layout):
        panel.audit_workspace = workspace
        panel.audit_command = command

    handle = install_workspace(host, installer, lambda panel: None,
                               "audit_workspace", "audit.workspace")
    if replace_binding:
        panel.audit_workspace = replacement
    assert handle.transition_blocker() == "audit.workspace:operation_active"
    handle.shutdown()
    assert effects == ["stop"]
    assert handle.transition_blocker() == "audit.workspace:operation_active"
    assert panel.audit_command is command
    assert panel.audit_workspace is (replacement if replace_binding else workspace)
    jobs.is_running = False
    assert handle.transition_blocker() is None
    assert panel.audit_workspace is (replacement if replace_binding else prior)
    assert not hasattr(panel, "audit_command")
    handle.shutdown()
    assert effects == ["stop"]


@pytest.mark.parametrize("method", ("require_active", "publish_status", "configuration_blocker", "open"))
def test_industrial_service_rejects_revoked_host_before_owner_access(qtbot, monkeypatch, method):
    from screen_selector.program_mode import ProgramMode
    from screen_selector.selector.application import industrial_program_service as service

    owner = QWidget()
    qtbot.addWidget(owner)
    handler = SimpleNamespace(main_window_ref=owner,
                              _current_program_mode=lambda: ProgramMode.INDUSTRIAL)
    panel = SimpleNamespace(mw=SimpleNamespace(action_handler=handler))
    state, effects = {"active": True}, []

    def guard():
        if not state["active"]:
            raise RuntimeError("extension_context_inactive")

    monkeypatch.setattr(service, "_publish_runtime_status", lambda *args: effects.append("status"))
    monkeypatch.setattr(service, "transition_blocker", lambda *args: effects.append("read"))
    monkeypatch.setattr(service, "open_industrial_program", lambda *args, **kwargs: effects.append("open"))
    port = owner_service(panel, "industrial.program", guard=guard)
    invoke = lambda: getattr(port, method)(*( ("ready",) if method == "publish_status" else ()))
    invoke()
    before = list(effects)
    state["active"] = False  # Engine mode remains Industrial after host revocation.
    with pytest.raises(RuntimeError, match="extension_context_inactive"):
        invoke()
    assert effects == before
