"""A maximized state can arrive before its native resize event on Windows."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QRect, QSize

from application_test_lab.journeys import base


@pytest.mark.parametrize("settles", [True, False])
def test_demo_waits_for_client_geometry_and_still_rejects_clipping(
    qtbot, monkeypatch, tmp_path, settles
):
    now = [10.0]
    geometry = [QRect(-8, 0, 1296, 720)]
    monkeypatch.setattr(base, "monotonic", lambda: now[0])
    scene = SimpleNamespace(suspend_voice_autostart=Mock())
    create_scene = Mock(return_value=scene)
    monkeypatch.setattr(base, "CanvasScene", create_scene)
    monkeypatch.setattr(base, "canvas_signature", lambda _: "unchanged")
    monkeypatch.setattr(base, "resource_snapshot", lambda: {})
    monkeypatch.setattr(
        "screen_selector.voice_annotation_settings.voice_annotation_autostart_enabled",
        lambda _: False,
    )
    execution = base.LiveJourneyExecution(
        SimpleNamespace(workspace_root=tmp_path),
        scenario_id="demo.cv-code-method", parameters={},
        journey=lambda _: iter([None]), prepare=False,
    )
    execution.selector = SimpleNamespace(
        screenshot_service=SimpleNamespace(is_screenshot_pending=lambda: False),
        frame_service=SimpleNamespace(startup_pending=False),
        screen_capture_widget=SimpleNamespace(is_media_import_pending=lambda: False),
        isMinimized=lambda: False, isMaximized=lambda: True,
        screen=lambda: SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 1280, 720)),
        geometry=lambda: geometry[0], frameGeometry=lambda: geometry[0],
        minimumSize=lambda: QSize(900, 650), minimumSizeHint=lambda: QSize(900, 650),
        settings_manager=object(),
    )
    execution.canvas = object()
    execution._demo_maximized = True
    execution.ready_deadline = 20.0
    execution._finish = Mock()

    execution._advance()

    create_scene.assert_not_called()
    execution._finish.assert_not_called()
    assert not execution.advancing
    if settles:
        geometry[0] = QRect(0, 30, 1280, 690)
    else:
        now[0] = 21.0

    execution._advance()

    if settles:
        create_scene.assert_called_once()
        execution._finish.assert_not_called()
        assert execution.flow is not None
    else:
        create_scene.assert_not_called()
        assert "client=(-8, 0, 1296, 720)" in execution._finish.call_args.args[0]
