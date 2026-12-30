"""Agent/MCP route to the image edit draft and to its markup dialog."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.image_edit import ImageEditAgentAdapter, image_edit_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from gui.agent_composition import configure_builtin_agent_ui
from screen_selector.selector.application.canvas_object_inventory import ElementCommandError
from screen_selector.selector.main_window import MainWindow
from settings_modules.settings_manager import SettingsManager
from tests.capture_series import begin_test_series
import ui_common.agent_ui_hooks as agent_ui_hooks


def test_specs_are_registered_with_review_only_for_the_frame_commit():
    registry = build_default_action_registry()
    specs = {spec.kind: registry.get(spec.kind) for spec in image_edit_specs()}
    assert all(spec is not None and spec.adapter_key == "image_edit" for spec in specs.values())
    assert specs["image_edit.inspect"].risk_level.value == "read_only"
    assert specs["image_edit.commit_frame"].permission_required
    assert not specs["image_edit.apply_operation"].permission_required


def _window(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    settings = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(SettingsManager, "_instance", settings)
    monkeypatch.setattr(agent_ui_hooks, "_hooks", agent_ui_hooks._hooks)
    configure_builtin_agent_ui()
    window = MainWindow(
        settings_manager=settings, auto_save_base_dir=str(tmp_path / "autosave"),
        default_save_dir=str(tmp_path / "projects"),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
        learning_workspace_root=tmp_path / "learning",
    )
    qtbot.addWidget(window)
    if window.frame_service.startup_pending:
        window.frame_service.complete_startup(restore_ok=True)
    manager = window.screen_capture_widget.controller.model.frame_manager
    begin_test_series(manager, tmp_path / "frames", limit_mb=128)
    return window


def _call(router, kind, payload, *, confirmed=False):
    preview = router.preview(ActionRequest(kind=kind, input_payload=payload))
    if preview.status != ActionStatus.PREVIEW:
        return preview, preview
    applied = router.apply(ActionRequest(kind=kind, input_payload=payload, confirmed=confirmed,
                                         preview_token=preview.preview_token))
    return preview, applied


def test_agent_edits_commits_and_moves_markup_with_presentation(qtbot, monkeypatch, tmp_path):
    from screen_selector.selector.application.canvas.source_identity import source_properties
    from screen_selector.selector.domain.models import ScreenElement

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget
        shot = QImage(640, 360, QImage.Format.Format_RGB32)
        shot.fill(QColor(230, 230, 230))
        assert capture.add_captured_frame(QPixmap.fromImage(shot))
        qtbot.waitUntil(lambda: canvas.image_source is not None
                        and bool(canvas.image_source.context.source_image_sha256), timeout=10000)
        token = canvas.geometry_source_revision_token()
        ids = {}
        for name, bounds in {"inside": (100, 80, 220, 160), "edge": (330, 140, 470, 230)}.items():
            element = ScreenElement(*bounds, name=name, properties={
                **source_properties(canvas), "geometry_source_revision": token})
            canvas.create_element(element)
            ids[name] = element.id
        router = AgentActionRouter(registry=build_default_action_registry(),
                                   adapters={"image_edit": ImageEditAgentAdapter(window)})

        _p, read = _call(router, "image_edit.inspect", {})
        assert read.status == ActionStatus.APPLIED and read.output_payload["draft"]["active"] is False
        revision = read.output_payload["revision"]

        stale, _ = _call(router, "image_edit.apply_operation",
                         {"expected_revision": "0" * 64, "operation": {"kind": "grayscale"}})
        assert stale.error_code == "agent.image_edit.revision_stale"
        invalid, _ = _call(router, "image_edit.apply_operation",
                           {"expected_revision": revision, "operation": {"kind": "crop",
                                                                          "rect": {"x": 900, "y": 0, "w": 5, "h": 5}}})
        assert invalid.error_code == "agent.image_edit.operation_invalid"
        assert not window.image_edit_controller.active  # preview does not start a draft
        with pytest.raises(ElementCommandError):
            window.image_edit_controller.rect_for_element("deleted")
        assert not window.image_edit_controller.active  # nor does an object which is not there

        for name in (ids["inside"], canvas.elements_cache[ids["inside"]].uuid_val):
            _p, applied = _call(router, "image_edit.select_area", {"expected_revision": revision, "element_id": name})
            assert applied.output_payload["selected_area"] == {"x": 100, "y": 80, "w": 120, "h": 80}
            revision = applied.output_payload["revision"]
        _p, missing = _call(router, "image_edit.select_area", {"expected_revision": revision, "element_id": "inside"})
        assert missing.error_code == "agent.canvas.missing_subject" and "inside" in missing.output_payload["reason"]
        preview, applied = _call(router, "image_edit.select_area",
                                 {"expected_revision": revision, "rect": {"x": 60, "y": 40, "w": 340, "h": 240}})
        assert applied.status == ActionStatus.APPLIED, applied.message
        steps = ImageEditAgentAdapter(window).presentation_steps(
            ActionRequest(kind="image_edit.select_area", input_payload={}), applied)
        block = window.tools_panel.image_edit_group
        assert steps[0].resolve() is block._buttons["select"]
        assert steps[1].resolve() is canvas.view
        restore = steps[0].reveal()
        assert block.expanded and callable(restore)
        restore()
        assert not block.expanded

        revision = applied.output_payload["revision"]
        preview, applied = _call(router, "image_edit.apply_operation",
                                 {"expected_revision": revision, "operation": {"kind": "crop"}})
        assert preview.preview_payload["draft_size_after"] == [340, 240]
        assert applied.status == ActionStatus.APPLIED and applied.output_payload["size"] == [340, 240]
        crop_steps = ImageEditAgentAdapter(window).presentation_steps(
            ActionRequest(kind="image_edit.apply_operation",
                          input_payload={"operation": {"kind": "crop"}}), applied)
        assert crop_steps[0].resolve() is block._buttons["crop"]

        _p, read = _call(router, "image_edit.inspect",
                         {"markup": {"partial": "fit", "min_visible_percent": 0}})
        plan = read.output_payload["commit"]["markup_plan"]
        assert plan["counts"] == {"inside": 1, "partial": 1, "outside": 0, "excluded": 0}
        assert {row["action"] for row in plan["objects"]} == {"move", "fit"}
        revision = read.output_payload["revision"]

        markup = {"transfer": True, "partial": "clip", "outside": "keep", "min_visible_percent": 10}
        blocked = router.apply(ActionRequest(kind="image_edit.commit_frame",
                                             input_payload={"expected_revision": revision, "markup": markup}))
        assert blocked.status == ActionStatus.BLOCKED  # review is required
        preview, applied = _call(router, "image_edit.commit_frame",
                                 {"expected_revision": revision, "markup": markup}, confirmed=True)
        assert preview.requires_confirmation and preview.preview_payload["markup_plan"]["counts"]["partial"] == 1
        assert applied.status == ActionStatus.APPLIED, applied.message
        assert applied.output_payload["receipt"]["accepted"] is True
        qtbot.waitUntil(lambda: (window.image_edit_controller.last_commit or {}).get("markup") == "transferred",
                        timeout=10000)
        edge = canvas.elements_cache[ids["edge"]]
        assert (edge.x1, edge.y1, edge.x2, edge.y2) == (270, 100, 340, 190)
        _p, read = _call(router, "image_edit.inspect", {})
        assert read.output_payload["last_commit"]["transfer"]["clipped"] == [ids["edge"]]
        assert read.output_payload["draft"]["active"] is False
    finally:
        window._closing_for_update = True
        window.close()


def test_markup_dialog_is_answerable_through_the_agent_dialog_registry(qtbot):
    from screen_selector.selector.application.image_edit_markup_transfer import (
        MarkupTransferPlan, TransferItem,
    )
    from screen_selector.selector.domain.geometry import GeometryV1
    from screen_selector.selector.domain.image_edit import Crop, EditRect, ImageEditRecipe
    from screen_selector.selector.domain.image_edit_markup import classify, map_geometry, Resolution
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    from screen_selector.selector.ui.dialogs.image_edit_markup_dialog import request_markup_transfer_decision
    from ui_common.agent_dialogs import install_agent_dialogs
    from visual_authoring.geometry import GeometryBounds

    registry = install_agent_dialogs(QApplication.instance())
    recipe = ImageEditRecipe((Crop(EditRect(60, 40, 340, 240)),))
    mapped = map_geometry(recipe, GeometryV1.rect(GeometryBounds(330, 140, 470, 230),
                                                  source_size=(640, 360)), (640, 360))
    placement, visible = classify(mapped, (340, 240))
    plan = MarkupTransferPlan("a", "asset@r:0", "a", (340, 240),
                              (TransferItem(SelectionSubject.element("7"), "Edge", mapped, placement, visible, 0),))
    parent = QWidget()
    qtbot.addWidget(parent)
    outcomes = []
    dialog = request_markup_transfer_decision(parent, plan, lambda *args: outcomes.append(args))
    qtbot.waitUntil(dialog.isVisible)
    row = next(item for item in registry.list_dialogs()["dialogs"]
               if item["object_name"] == "imageEditMarkupDialog")
    radios = {field["object_name"]: field for field in row["fields"] if field["kind"] == "radio"}
    fit = radios["imageEditMarkupPartial_fit"]
    assert fit["value"] is False and fit["group_title"].startswith(dialog.partial_box.title()[:10])
    assert any("Edge" in widget["text"] for widget in row["text_widgets"])
    apply = next(action for action in row["actions"] if action["object_name"] == "imageEditMarkupApply")
    # A radio accepts only true: an exclusive choice is selected, never cleared.
    from ui_common.agent_dialogs import DialogAccessError
    try:
        registry.respond(row["dialog_id"], row["revision"], apply["action_id"], {fit["field_id"]: False})
        raise AssertionError("false must be rejected")
    except DialogAccessError as exc:
        assert str(exc) == "dialogs.field_value_invalid"
    operation = registry.respond(row["dialog_id"], row["revision"], apply["action_id"],
                                 {fit["field_id"]: True})
    qtbot.waitUntil(lambda: registry.operation_status(operation["operation_id"])["state"] == "dispatched")
    qtbot.waitUntil(lambda: bool(outcomes))
    assert outcomes[0][0] == "transfer" and outcomes[0][1].partial is Resolution.FIT
