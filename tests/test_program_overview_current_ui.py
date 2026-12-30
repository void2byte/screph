"""Regressions for the overview's current Capture and Agent presentations."""
from types import SimpleNamespace

import pytest


def test_capture_scope_restores_source_when_presentation_is_cancelled(qtbot, monkeypatch):
    from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget
    from application_test_lab.program_overview import cues
    from application_test_lab.program_overview.navigation import OverviewNavigation

    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    combo = QComboBox(host)
    combo.addItem("Files", "media_files")
    combo.addItem("Screen", "screen")
    scope = QComboBox(host)
    layout.addWidget(combo)
    layout.addWidget(scope)
    host.show()
    scope.hide()
    state = SimpleNamespace(source_type="media_files")

    def update(*, source_type):
        state.source_type = source_type
        combo.setCurrentIndex(combo.findData(source_type))
        scope.setVisible(source_type == "screen")
        return True

    combo.currentIndexChanged.connect(lambda _: update(source_type=combo.currentData()))
    settings = SimpleNamespace(source_settings=state, update_source_settings=update)
    source = SimpleNamespace(is_stream_active=False, is_media_update_pending=False,
                             has_active_media_import=lambda: False)
    panel = SimpleNamespace(source_type_combo=combo, scope_picker=SimpleNamespace(scope_combo=scope))
    capture = SimpleNamespace(model=SimpleNamespace(capture_settings=settings), source_controller=source,
                              view=SimpleNamespace(ui_manager=SimpleNamespace(source_panel=panel)),
                              playback_controller=SimpleNamespace(is_playing=False),
                              is_recording=lambda: False, is_paused=lambda: False)
    nav = OverviewNavigation.__new__(OverviewNavigation)
    nav.selector = SimpleNamespace(screen_capture_widget=SimpleNamespace(controller=capture))
    nav.ex = SimpleNamespace(presentation=SimpleNamespace(point=object()),
                             wait=lambda predicate, *_: predicate())
    nav._capture_source_type = None

    def choose(_presenter, control, value, **_):
        control.setCurrentIndex(control.findData(value))
        yield None

    def present(_nav, _surface, _evidence):
        yield from nav.show_capture_scope()
        yield "ready"

    monkeypatch.setattr("application_test_lab.demo_choices.choose_combo", choose)
    monkeypatch.setattr(cues, "_present_cues", present)
    flow = cues.present_cues(nav, "capture")
    next(flow)
    assert state.source_type == "screen" and scope.isVisible()
    flow.close()
    assert state.source_type == "media_files" and not scope.isVisible()
    assert combo.currentData() == "media_files"


@pytest.mark.parametrize("fail_point", [False, True])
def test_agent_context_uses_real_details_menu_and_restores_host(qtbot, fail_point):
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
    from ai_agent.ui.workspace_page_menu import WorkspacePageMenu, WorkspaceTabs
    from application_test_lab.program_overview.agent_context import present_agent_context

    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    tabs = WorkspaceTabs(window)
    tabs.addTab(QWidget(), "Chat")
    label = QLabel("Current Canvas and project", window)
    button = WorkspacePageMenu(tabs, (), (label,), window)
    layout.addWidget(button)
    layout.addWidget(tabs)
    window.show()
    assert not label.isVisible()
    ex = SimpleNamespace(host=window, parameters={}, cancel_requested=False)
    hosts, points = [], []

    def set_host(host):
        ex.host = host
        hosts.append(host)

    def point(target, **_):
        assert target.isVisible()
        points.append(target)
        if target is label and fail_point:
            raise RuntimeError("Interrupted context presentation")
        yield None

    ex.set_host = set_host
    ex.wait = lambda predicate, *_: predicate()
    ex.settle = lambda *_: None
    ex.presentation = SimpleNamespace(point=point, timing=SimpleNamespace(region_dwell=0))
    nav = SimpleNamespace(ex=ex, _agent_window=SimpleNamespace(
        views=SimpleNamespace(details_button=button, context_chips_label=label)))
    # The real execution host is the actual owning QWidget.
    nav._agent_window = window
    window.views = SimpleNamespace(details_button=button, context_chips_label=label)
    flow = present_agent_context(nav)
    if fail_point:
        with pytest.raises(RuntimeError, match="Interrupted context"):
            list(flow)
    else:
        list(flow)
    assert points == [button, label]
    assert hosts == [button.menu(), window]
    assert ex.host is window and not button.menu().isVisible()
