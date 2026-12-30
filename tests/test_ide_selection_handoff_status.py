from __future__ import annotations

import json
import uuid
from pathlib import Path
import threading
import pytest
from types import SimpleNamespace

from PySide6.QtGui import QColor, QPixmap
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QMainWindow

from ide_interaction.agent_handoff_v2.adapters import DeliveryResource
from ide_interaction.agent_handoff_v2.contracts import SelectionContext
from screen_selector.selector.application.selection_ide_handoff_service import (
    SelectionIdeHandoffService,
)
from screen_selector.selector.domain.models import ScreenElement


class _Settings:
    def __init__(self, **overrides):
        self.fail_key = None
        self.reads = []
        self.values = {
            "ide.send_to_ide_enabled": True,
            "ide.selected_ide": "codex_vscode",
            "agent_handoff.default_projection_strategy": "indexed_bundle",
            "agent_handoff.ask_project_file_policy": False,
            "codex_vscode.workspace": "",
            **overrides,
        }

    def get_setting(self, key, default=None, expected_type=None):
        self.reads.append((key, expected_type))
        if key == self.fail_key and expected_type is not None:
            raise TypeError("setting conversion failed")
        return self.values.get(key, default)


class _V2Sender:
    def __init__(self, results, request_path: Path | None = None):
        self.results = list(results)
        self.request_path = request_path
        self.calls = []
        self.last_error_code = ""
        self.last_request_path = None

    def send_selection_v2(self, **kwargs):
        self.calls.append(dict(kwargs))
        success, error_code = self.results.pop(0)
        self.last_error_code = error_code
        self.last_request_path = self.request_path if success else None
        return success


def _canonical_payload(project_id: str) -> dict:
    return {
        "$schema": (
            "https://screph.local/schemas/"
            "screph-project-0.3.0.schema.json"
        ),
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": project_id,
            "name": "Demo",
            "version": "2.0.0",
            "annotation_timestamp": "2026-07-25T00:00:00Z",
        },
        "artifact_root": "demo_artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "canvas_object_state": {
            "hidden_ids": {"element": [], "feature": [], "edge": []},
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": "base", "visible": True, "opacity": 1.0},
                {"id": "cv", "visible": True, "opacity": 1.0},
                {"id": "annotations", "visible": True, "opacity": 1.0},
                {"id": "features", "visible": True, "opacity": 1.0},
                {"id": "agent", "visible": True, "opacity": 1.0},
                {"id": "measurements", "visible": True, "opacity": 1.0},
            ]
        },
        "gui_elements": [],
        "image_features": [],
        "markup_groups": [],
        "edges": [],
    }


def _window(qtbot, tmp_path, *, settings=None, element_id="new-element"):
    window = QMainWindow()
    qtbot.addWidget(window)
    element = ScreenElement(
        10,
        20,
        70,
        90,
        id=element_id,
        name="Login button",
        description_human="Submit credentials",
    )
    project_path = tmp_path / "demo.json"
    project_path.write_text(
        json.dumps(_canonical_payload(str(uuid.uuid4()))),
        encoding="utf-8",
    )
    window.settings_manager = settings or _Settings(
        **{"codex_vscode.workspace": str(tmp_path / "codex-workspace")}
    )
    window.selection_manager = SimpleNamespace(selected_element_id=element.id)
    window.canvas_controller = SimpleNamespace(
        elements_cache={element.id: element},
        current_project_name="Demo",
        current_project_file_path=str(project_path),
    )
    return window, element, project_path


def _settle(qtbot, service):
    qtbot.waitUntil(lambda: not service._jobs._job.is_running and not service._jobs._queue and service._jobs._active is None, timeout=10000)


def test_pearai_selection_reaches_only_the_requested_workspace(qtbot, tmp_path):
    workspace = tmp_path / "pearai"
    settings = _Settings(**{"ide.selected_ide": "pearai", "pearai.workspace": str(workspace)})
    settings.fail_key = "codex_vscode.workspace"
    window, element, _ = _window(qtbot, tmp_path, settings=settings)
    sender = _V2Sender([(True, "")])
    service = SelectionIdeHandoffService(window, sender_factories={"pearai": lambda: sender})
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    assert [call["workspace"] for call in sender.calls] == [workspace]
    assert not any(key.startswith("codex_vscode.") for key, _ in settings.reads)


@pytest.mark.parametrize("target", ["pearai", "codex_vscode"])
def test_selection_rechecks_active_launcher_before_dispatch(qtbot, tmp_path, target):
    settings = _Settings(**{"ide.selected_ide": target, f"{target}.workspace": str(tmp_path)})
    window, element, _ = _window(qtbot, tmp_path, settings=settings)
    service = SelectionIdeHandoffService(window)
    snapshot = service._snapshot_for_element(element.id, service._load_settings())
    assert service._snapshot_is_current(snapshot)
    original = settings.values.copy()
    changes = {
        f"{target}.workspace": str(tmp_path / "other"),
        f"{target}.executable_path": "other.exe",
        f"{target}.extra_args": "--new-window",
        "ide.selected_ide": "trae",
        "ide.send_to_ide_enabled": False,
        "agent_handoff.default_projection_strategy": "minimal_contract",
    }
    if target == "codex_vscode":
        changes["codex_vscode.readiness_fixed_delay_ms"] = 1500
    for key, value in changes.items():
        settings.values = {**original, key: value}
        assert not service._snapshot_is_current(snapshot), key
        settings.values = original
        settings.fail_key = key
        assert not service._snapshot_is_current(snapshot), key
        settings.fail_key = None
        assert service._snapshot_is_current(snapshot)


@pytest.mark.parametrize("key", [
    "ide.selected_ide", "ide.send_to_ide_enabled", "pearai.workspace", "codex_vscode.workspace"
])
def test_selection_read_failure_never_uses_another_target(qtbot, tmp_path, key):
    target = "pearai" if key.startswith("pearai.") else "codex_vscode"
    settings = _Settings(**{"ide.selected_ide": target, f"{target}.workspace": str(tmp_path)})
    settings.fail_key = key
    window, element, _ = _window(qtbot, tmp_path, settings=settings)
    sender = _V2Sender([(True, "")])
    service = SelectionIdeHandoffService(
        window, sender_factories={name: lambda: sender for name in ("trae", "codex_vscode", "pearai")}
    )
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    assert not sender.calls
    assert not service._senders
    assert not service.pending_unmaterialized_count
    assert [kind for name, kind in settings.reads if name == key] == [
        bool if key == "ide.send_to_ide_enabled" else str
    ]


def test_new_element_waits_for_annotation_then_uses_typed_v2_boundary(
    qtbot,
    tmp_path,
):
    window, element, project_path = _window(qtbot, tmp_path)
    sender = _V2Sender(
        [(True, "")],
        request_path=tmp_path / "codex_artifacts/requests/selection.json",
    )
    service = SelectionIdeHandoffService(
        window,
        sender_factories={"codex_vscode": lambda: sender},
    )

    service.handle_element_created(element.id)
    assert sender.calls == []
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)

    assert len(sender.calls) == 1
    call = sender.calls[0]
    assert call["canonical_project_path"] == project_path.resolve()
    assert call["workspace"] == tmp_path / "codex-workspace"
    context = SelectionContext.from_dict(call["task_context"])
    assert context.element["id"] == element.id
    assert context.element["description_human"] == "Submit credentials"
    assert context.element["geometry"]["bbox"]["w"] == 60
    assert context.project_id == _canonical_payload(
        context.project_id
    )["project_info"]["project_id"]
    assert context.to_dict()["staged_not_canonical"] is True
    assert "поставлена в очередь Codex" in window.statusBar().currentMessage()


def test_selection_crop_is_delivery_scoped_on_demand_resource(qtbot, tmp_path):
    window, element, _project_path = _window(qtbot, tmp_path)
    pixmap = QPixmap(100, 100)
    pixmap.fill(QColor("red"))
    window.canvas_controller.base_pixmap = pixmap
    sender = _V2Sender([(True, "")])
    service = SelectionIdeHandoffService(
        window,
        sender_factories={"codex_vscode": lambda: sender},
    )

    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)

    context = SelectionContext.from_dict(sender.calls[0]["task_context"])
    resources = sender.calls[0]["delivery_resources"]
    assert context.visual_evidence["availability"] == "attached"
    assert len(resources) == 1
    resource = resources[0]
    assert isinstance(resource, DeliveryResource)
    assert resource.semantic_role == "selection_visual_evidence"
    assert resource.availability == "on_demand"
    assert resource.resource_id == context.visual_evidence["resource_id"]
    assert resource.sha256_bytes == context.visual_evidence["sha256_bytes"]


def test_screph_code_selection_uses_canonical_workspace_and_v2_boundary(
    qtbot,
    tmp_path,
):
    settings = _Settings(**{"ide.selected_ide": "codegen"})
    window, element, project_path = _window(
        qtbot,
        tmp_path,
        settings=settings,
    )
    sender = _V2Sender(
        [(True, "")],
        request_path=tmp_path / "screph-code-request.json",
    )
    service = SelectionIdeHandoffService(
        window,
        sender_factories={"codegen": lambda: sender},
    )

    service.handle_element_created(element.id)
    service.handle_annotation_updated(
        element.id,
        element.description_human,
    )
    _settle(qtbot, service)

    assert len(sender.calls) == 1
    call = sender.calls[0]
    assert call["canonical_project_path"] == project_path.resolve()
    assert call["workspace"] == project_path.parent.resolve()
    assert (
        SelectionContext.from_dict(call["task_context"]).element["id"]
        == element.id
    )
    assert "Screph Code/OpenHands" in window.statusBar().currentMessage()


def test_screph_code_selection_failure_names_the_actual_adapter(
    qtbot,
    tmp_path,
):
    settings = _Settings(**{"ide.selected_ide": "codegen"})
    window, element, _project_path = _window(
        qtbot,
        tmp_path,
        settings=settings,
    )
    sender = _V2Sender([(False, "adapter_unavailable")])
    service = SelectionIdeHandoffService(
        window,
        sender_factories={"codegen": lambda: sender},
    )

    service.handle_element_created(element.id)
    service.handle_annotation_updated(
        element.id,
        element.description_human,
    )
    _settle(qtbot, service)

    message = window.statusBar().currentMessage()
    assert "Screph Code" in message
    assert "Trae" not in message


def test_disabled_selection_handoff_creates_no_adapter(qtbot, tmp_path):
    settings = _Settings(**{"ide.send_to_ide_enabled": False})
    window, element, _project_path = _window(
        qtbot,
        tmp_path,
        settings=settings,
    )
    created = []
    service = SelectionIdeHandoffService(
        window,
        sender_factories={
            "codex_vscode": lambda: created.append(True),
        },
    )

    service.handle_element_created(element.id)

    assert created == []
    assert window.statusBar().currentMessage() == ""


def test_cold_bridge_retries_same_v2_snapshot_without_reencoding(
    qtbot,
    tmp_path,
    monkeypatch,
):
    request_path = tmp_path / "codex_artifacts/requests/selection.json"
    sender = _V2Sender(
        [(False, "adapter_starting"), (True, "")],
        request_path=request_path,
    )
    window, element, _project_path = _window(qtbot, tmp_path)
    service = SelectionIdeHandoffService(
        window,
        sender_factories={"codex_vscode": lambda: sender},
    )
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    snapshot = service._pending_snapshots[0].snapshot
    monkeypatch.setattr(
        service,
        "_snapshot_for_element",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("retry must use cheap freshness token")
        ),
    )

    service._retry_pending_codex_handoff()
    _settle(qtbot, service)

    assert len(sender.calls) == 2
    assert sender.calls[0]["task_context"] == sender.calls[1]["task_context"]
    assert sender.calls[0]["delivery_resources"] == (
        sender.calls[1]["delivery_resources"]
    )
    assert service._active_marker_request == request_path
    assert snapshot.task_context["selection_id"] == (
        sender.calls[1]["task_context"]["selection_id"]
    )


def test_pending_snapshot_is_replaced_in_place_for_same_element(qtbot, tmp_path):
    window, element, _project_path = _window(qtbot, tmp_path)
    sender = _V2Sender([(False, "adapter_starting")])
    service = SelectionIdeHandoffService(
        window,
        sender_factories={"codex_vscode": lambda: sender},
    )
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    first = service._pending_snapshots[0]
    replacement = type(first.snapshot)(
        **{
            **first.snapshot.__dict__,
            "task_label": "replacement",
            "freshness_fingerprint": ("replacement",),
        }
    )

    service._enqueue_deferred_snapshot(replacement)

    assert len(service._pending_snapshots) == 1
    assert service._pending_snapshots[0].snapshot.task_label == "replacement"


def test_committed_project_transition_changes_epoch_and_selection_identity(
    qtbot,
    tmp_path,
):
    window, element, _project_path = _window(qtbot, tmp_path)
    sender = _V2Sender([(True, ""), (True, "")])
    service = SelectionIdeHandoffService(
        window,
        sender_factories={"codex_vscode": lambda: sender},
    )
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    first_context = sender.calls[-1]["task_context"]

    service.suspend_for_project_transition()
    service.reset_for_project_transition()
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    second_context = sender.calls[-1]["task_context"]

    assert second_context["project_epoch"] == first_context["project_epoch"] + 1
    assert second_context["selection_id"] != first_context["selection_id"]


def test_selection_service_contains_no_v1_payload_contract():
    source = Path(
        "screen_selector/selector/application/selection_ide_handoff_service.py"
    ).read_text(encoding="utf-8")

    assert "screph.ide_selection.v1" not in source
    assert "send_json(" not in source
    assert "send_prompt(" not in source


@pytest.mark.parametrize("entry_kind", ["result", "source", "subproject"])
def test_selection_after_result_save_resolves_canonical_and_code_root(qtbot, tmp_path, entry_kind):
    from screen_selector.selector.persistence.result_project_adapter import (
        paths_for_result_project, migrate_existing_project, rebuild_result_project,
    )
    window, element, canonical = _window(qtbot, tmp_path, settings=_Settings(**{"ide.selected_ide": "codex_cli"}))
    def saved(root):
        paths = paths_for_result_project(root, "demo")
        migrate_existing_project(paths, language_code="en_US")
        paths.source_project_path.write_bytes(canonical.read_bytes())
        rebuild_result_project(paths, source_files=(), language_code="en_US")
        return paths
    parent = saved(tmp_path / "result")
    paths = saved(parent.result_root / "child") if entry_kind == "subproject" else parent
    window.canvas_controller.current_project_file_path = str(
        paths.source_project_path if entry_kind == "source" else paths.result_root / "demo.json")
    sender = _V2Sender([(True, "")])
    service = SelectionIdeHandoffService(window, sender_factories={"codex_cli": lambda: sender})
    service.handle_element_created(element.id)
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    assert sender.calls[0]["canonical_project_path"] == paths.source_project_path
    assert sender.calls[0]["workspace"] == parent.result_root
    assert "Manual" not in window.statusBar().currentMessage()


@pytest.mark.parametrize("shape", ["rect", "ellipse", "polygon", "polyline"])
def test_staged_shape_freezes_frame_and_preserves_geometry_mask(qtbot, tmp_path, shape):
    from screen_selector.selector.application.selection_handoff_capture import capture_selection, encode_selection
    window, element, _ = _window(qtbot, tmp_path)
    element.geometry_type = shape
    if shape in {"polygon", "polyline"}:
        element.geometry_data = [[-2.25, 20.5], [70.25, 20.5], [10.25, 90.5]]
    pixmap = QPixmap(100, 100); pixmap.fill(QColor("red"))
    window.canvas_controller.base_pixmap = pixmap
    capture = capture_selection(window, element)
    window.canvas_controller.base_pixmap = QPixmap(100, 100)
    window.canvas_controller.base_pixmap.fill(QColor("blue"))
    metadata, resources = encode_selection(capture, element.id)
    image = QImage.fromData(resources[0].data, "PNG")
    x, y, w, h = capture.roi
    mask = capture.geometry.rasterize(w, h, offset=(x, y))
    for py in range(h):
        for px in range(w):
            assert image.pixelColor(px, py).alpha() == mask[py][px] * 255
            if mask[py][px]:
                assert image.pixelColor(px, py).red() == 255
    assert metadata["roi_window_px"] == [x, y, w, h]
    assert capture.geometry.to_payload() == element.geometry_v1.to_payload()


def test_annotation_after_navigation_sends_creation_frame_in_worker(qtbot, tmp_path):
    window, element, _ = _window(qtbot, tmp_path)
    red = QPixmap(100, 100); red.fill(QColor("red"))
    window.canvas_controller.base_pixmap = red
    sender = _V2Sender([(True, "")])
    gui_thread = threading.get_ident()
    observed = []
    original = sender.send_selection_v2
    def send(**kwargs):
        observed.append(threading.get_ident())
        return original(**kwargs)
    sender.send_selection_v2 = send
    service = SelectionIdeHandoffService(window, sender_factories={"codex_vscode": lambda: sender})
    service.handle_element_created(element.id)
    blue = QPixmap(100, 100); blue.fill(QColor("blue"))
    window.canvas_controller.base_pixmap = blue
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    image = QImage.fromData(sender.calls[0]["delivery_resources"][0].data, "PNG")
    assert image.pixelColor(10, 10) == QColor("red")
    assert observed and observed[0] != gui_thread


def test_backend_has_one_settings_owner_and_reuses_its_own_instance(monkeypatch):
    from ide_interaction import code_interaction
    monkeypatch.setattr(code_interaction, "create_backend", lambda mode, settings: SimpleNamespace(mode=mode, settings_manager=settings))
    first = code_interaction.CodeInteractionManager(_Settings(**{"code.mode": "codex_cli"}))
    second = code_interaction.CodeInteractionManager(_Settings(**{"code.mode": "codex_cli"}))
    assert first.get_backend() is first.get_backend()
    assert first.get_backend() is not second.get_backend()
    assert second.get_backend().settings_manager is second.settings_manager


def test_staged_visual_uses_material_owner_and_rejects_source_mismatch(qtbot, tmp_path):
    from tests.test_canvas_pixel_source_resolver import _fixture, _image
    from screen_selector.selector.application.selection_handoff_capture import capture_selection, encode_selection
    from dataclasses import replace
    window, element, _ = _window(qtbot, tmp_path)
    resolver, view = _fixture()
    element.geometry_v1 = ScreenElement(0, 0, 3, 2).geometry_v1
    window.active_canvas_view = view
    window.canvas_controller.canvas_pixel_source_resolver = resolver
    captured = capture_selection(window, element)
    assert captured.image is not None, captured.reason
    view.presentation_frame = replace(view.presentation_frame, material_payload=_image(120), material_revision=8)
    metadata, resources = encode_selection(captured, element.id)
    assert QImage.fromData(resources[0].data).pixelColor(1, 1).red() == 80
    assert metadata["source"]["pixel_input"]["material_revision"] == 7
    element.properties["geometry_source_ref"] = "another-source"
    missing = capture_selection(window, element)
    assert missing.image is None and "differs" in missing.reason
    assert encode_selection(missing, element.id)[1] == ()


def test_staged_capture_memory_bound_is_explicit_and_released(qtbot, tmp_path, monkeypatch):
    from screen_selector.selector.application import selection_ide_handoff_service as module
    window, element, _ = _window(qtbot, tmp_path)
    monkeypatch.setattr(module, "_CAPTURE_MEMORY_BYTES", 4)
    sender = _V2Sender([(True, "")])
    service = SelectionIdeHandoffService(window, sender_factories={"codex_vscode": lambda: sender})
    service.handle_element_created(element.id)
    assert service._captures[element.id].image is None
    service.handle_annotation_updated(element.id, element.description_human)
    _settle(qtbot, service)
    assert not service._captures
    assert not sender.calls[0]["delivery_resources"]
