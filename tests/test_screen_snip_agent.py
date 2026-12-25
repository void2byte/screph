"""Agent/MCP route to screen snips: read the desktop, start a snip, read its job."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from jsonschema import Draft202012Validator
from PySide6.QtGui import QPixmap

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.screen_snip import INSPECT, SNIP, STATUS, ScreenSnipAgentAdapter, screen_snip_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.application.screen_snip import (
    DesktopLayout, SnipTargetError, SnipWindow, rect_dict,
)
from screph_capture.contracts import PhysicalRect
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.application.canvas.source_identity import source_properties
from tests.test_screen_snip import _desktop
from tests.test_screen_snip_placement import _snip, frozen_screen, window  # noqa: F401 - real window fixtures


def _call(router, kind, payload, *, confirmed=False):
    preview = router.preview(ActionRequest(kind=kind, input_payload=payload))
    if preview.status != ActionStatus.PREVIEW:
        return preview, preview
    applied = router.apply(ActionRequest(kind=kind, input_payload=payload, confirmed=confirmed,
                                         preview_token=preview.preview_token))
    return preview, applied


def test_specs_are_registered_and_the_snip_is_reviewed():
    registry = build_default_action_registry()
    specs = {spec.kind: registry.get(spec.kind) for spec in screen_snip_specs()}
    assert set(specs) == {INSPECT, SNIP, STATUS, "capture.attach_image", "capture.frame_layout",
                          "capture.edit_frame_layout"}
    assert all(spec is not None and spec.adapter_key == "screen_snip" and spec.competence == "capture"
               for spec in specs.values())
    assert specs[INSPECT].risk_level.value == specs[STATUS].risk_level.value == "read_only"
    assert specs["capture.frame_layout"].risk_level.value == "read_only"
    assert specs["capture.edit_frame_layout"].permission_required
    assert specs[SNIP].permission_required and specs[SNIP].risk_level.value == "medium"
    for spec in specs.values():
        Draft202012Validator.check_schema(spec.input_schema)
    valid = Draft202012Validator(specs[SNIP].input_schema)
    revision = "a" * 64
    for target in ({"kind": "screen"}, {"kind": "screen", "screen": "DISPLAY2"},
                   {"kind": "window", "window_id": 7}, {"kind": "window", "title": "Game"},
                   {"kind": "region", "rect": {"x": -10, "y": 0, "w": 5, "h": 5}}):
        assert valid.is_valid({"expected_revision": revision, "target": target}), target
    for target in ({"kind": "window"}, {"kind": "window", "window_id": 7, "title": "Game"},
                   {"kind": "region"}, {"kind": "region", "rect": {"x": 0, "y": 0, "w": 0, "h": 5}},
                   {"kind": "desktop"}):
        assert not valid.is_valid({"expected_revision": revision, "target": target}), target
    for placement in ({"kind": "cursor"}, {"kind": "new_frame"}, {"kind": "new_frame", "frame_gap": 0},
                      {"kind": "extend_frame"}, {"kind": "extend_frame", "frame_index": 3},
                      {"kind": "extend_frame", "side": "pack"}, {"kind": "extend_frame", "side": "bottom"}):
        assert valid.is_valid({"expected_revision": revision, "target": {"kind": "screen"},
                               "placement": placement}), placement
    assert not valid.is_valid({"expected_revision": revision, "target": {"kind": "screen"},
                               "placement": {"kind": "new_frame", "frame_index": 1}})


def test_targets_named_in_data_are_the_rectangles_a_pick_would_give(qapp):
    top = SnipWindow(1, "Game", 10, PhysicalRect(300, 150, 600, 450))
    twin = SnipWindow(2, "Game", 11, PhysicalRect(0, 0, 100, 100))
    away = SnipWindow(3, "Away", 12, PhysicalRect(9000, 0, 10, 10))
    frozen = _desktop((top, twin, away))
    live = DesktopLayout(frozen.rect, frozen.screens, frozen.windows)
    for desktop in (frozen, live):  # the preview and the pick agree
        assert desktop.select_target({"kind": "window", "window_id": 2}).window is twin
        assert desktop.select_target({"kind": "window", "title": "Game"}).window is top
        assert desktop.select_target({"kind": "screen"}).rect == PhysicalRect(0, 0, 1920, 1080)
        assert desktop.select_target({"kind": "screen", "screen": "DISPLAY2"}).rect == PhysicalRect(1920, 0, 1600, 900)
        region = desktop.select_target({"kind": "region", "rect": {"x": -20, "y": 1000, "w": 100, "h": 200}})
        assert region.rect == PhysicalRect(0, 1000, 80, 80)
        for target, code in (({"kind": "window", "window_id": 99}, "target_window_missing"),
                             ({"kind": "window", "title": "game"}, "target_window_missing"),
                             ({"kind": "window", "window_id": 3}, "target_outside_desktop"),
                             ({"kind": "screen", "screen": "DISPLAY9"}, "target_screen_missing"),
                             ({"kind": "region", "rect": {"x": 9000, "y": 0, "w": 5, "h": 5}},
                              "target_outside_desktop"),
                             ({"kind": "region"}, "target_invalid"), ({"kind": "tab"}, "target_invalid")):
            with pytest.raises(SnipTargetError) as refused:
                desktop.select_target(target)
            assert refused.value.code == code, target
    described = live.describe()
    assert described["desktop"] == {"x": 0, "y": 0, "w": 3520, "h": 1080}
    assert described["screens"][0] == {"name": "DISPLAY1", "device_name": "DISPLAY1", "primary": True,
                                       "rect": {"x": 0, "y": 0, "w": 1920, "h": 1080}, "scale": 1.5}
    assert [row["window_id"] for row in described["windows"]] == [1, 2]  # a window off the desktop is left out
    assert described["windows"][0]["visible_rect"] == {"x": 300, "y": 150, "w": 600, "h": 450}


def _status(router, job_id):
    return _call(router, STATUS, {"job_id": job_id})[1]


def _done(router, qtbot, job_id):
    qtbot.waitUntil(lambda: _status(router, job_id).output_payload.get("state") != "pending", timeout=15000)
    return _status(router, job_id).output_payload


def test_agent_snips_a_window_as_a_frame_and_widens_it_with_a_region(window, qtbot, frozen_screen):  # noqa: F811
    router = AgentActionRouter(registry=build_default_action_registry(),
                               adapters={"screen_snip": ScreenSnipAgentAdapter(window)})
    desktop = frozen_screen.rect

    _p, read = _call(router, INSPECT, {})
    assert read.status == ActionStatus.APPLIED, read.message
    seen = read.output_payload
    assert seen["desktop"] == rect_dict(desktop) and seen["screens"][0]["rect"] == rect_dict(desktop)
    assert seen["windows"] == [{
        "window_id": 7, "title": "Game", "class_name": "", "process_id": 99,
        "rect": rect_dict(frozen_screen.window.rect), "visible_rect": rect_dict(frozen_screen.window.rect)}]
    assert seen["timeline"] == {"kind": "empty", "frame_count": 0, "current_frame": None, "cursor": None}
    assert seen["default_placement"]["kind"] == "new_frame" and seen["snip"] == {"active": False, "last": None}
    assert seen["placements"]["extend_frame"] == "unsupported"
    revision = seen["revision"]
    window_target = {"kind": "window", "window_id": 7}

    def refused(payload):
        return _call(router, SNIP, {"expected_revision": revision, **payload})[0].error_code

    assert _call(router, SNIP, {"expected_revision": "0" * 64, "target": window_target})[0].error_code == (
        "agent.capture.snip_revision_stale")
    assert refused({"target": {"kind": "window", "title": "Nope"}}) == "agent.capture.snip_target_window_missing"
    assert refused({"target": {"kind": "region", "rect": {"x": 60000, "y": 0, "w": 5, "h": 5}}}) == (
        "agent.capture.snip_target_outside_desktop")
    assert refused({"target": window_target, "placement": {"kind": "extend_frame"}}) == (
        "agent.capture.snip_frame_out_of_range")
    assert refused({"target": window_target, "placement": {"kind": "new_frame", "frame_gap": 5}}) == (
        "agent.capture.snip_frame_gap_out_of_range")
    assert frozen_screen.requests == [] and window.screen_snip_controller.snip_id == 0  # nothing was taken

    payload = {"expected_revision": revision, "target": window_target, "placement": {"kind": "new_frame"}}
    unreviewed = router.apply(ActionRequest(kind=SNIP, input_payload=payload))
    assert unreviewed.status == ActionStatus.BLOCKED and frozen_screen.requests == []
    preview, applied = _call(router, SNIP, payload, confirmed=True)
    assert preview.requires_confirmation
    assert preview.preview_payload["target"] == {
        "kind": "window", "rect": rect_dict(frozen_screen.window.rect), "size": [300, 200],
        "clipped_to_desktop": False, "window": {"window_id": 7, "title": "Game", "process_id": 99}}
    assert preview.preview_payload["placement"]["destination"] == {"kind": "new_frame", "frame_gap": 0}
    assert preview.preview_payload["summary"] == "Снимок 300×200. Снимок станет первым кадром таймлайна."
    assert applied.status == ActionStatus.APPLIED, applied.message
    assert applied.output_payload["job_id"] == "snip-1" and applied.output_payload["state"] == "pending"
    assert _call(router, SNIP, payload, confirmed=True)[0].error_code in {
        "agent.capture.snip_revision_stale", "agent.capture.snip_busy"}  # one snip at a time
    done = _done(router, qtbot, "snip-1")
    assert done["state"] == "completed" and done["shown_on_canvas"] is True
    first = done["receipt"]
    assert first["placement"] == "new_frame" and first["frame_index"] == 0 and first["size"] == [300, 200]
    assert first["timeline"] == "image_files" and first["markup"] == "none"

    # Markup drawn on the frame stays where it is when the frame grows.
    canvas = window.canvas_controller
    element = ScreenElement(20, 30, 120, 90, name="hud", properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
    canvas.create_element(element)

    _p, read = _call(router, INSPECT, {})
    seen = read.output_payload
    assert seen["revision"] != revision and seen["snip"]["last"]["job_id"] == "snip-1"
    assert seen["timeline"]["kind"] == "image_files" and seen["timeline"]["frame_count"] == 1
    assert seen["timeline"]["current_frame"] == 0 and seen["placements"]["extend_frame"] != "unsupported"
    region = {"kind": "region", "rect": {"x": desktop.left + 10, "y": desktop.top + 20, "w": 50, "h": 40}}
    payload = {"expected_revision": seen["revision"], "target": region, "placement": {"kind": "extend_frame"}}
    preview, applied = _call(router, SNIP, payload, confirmed=True)
    plan = preview.preview_payload["placement"]
    assert plan["destination"] == {"kind": "extend_frame", "frame_index": 0, "side": "pack"}
    assert plan["attached_at"] == {"x": 0, "y": 212} and plan["frame_size"] == [300, 252]
    assert plan["frame_ref"] == first["frame_ref"] and plan["markup_objects"] == 1
    assert applied.output_payload["job_id"] == "snip-2"
    done = _done(router, qtbot, "snip-2")
    assert done["state"] == "completed", done
    wide = done["receipt"]
    assert wide["placement"] == "extend_frame" and wide["frame_size"] == [300, 252]
    assert wide["piece"]["rect"] == {"x": 0, "y": 212, "w": 50, "h": 40}
    assert wide["markup"] == "transferred" and wide["markup_moved"] == 1 and wide["clip_id"] == first["clip_id"]
    moved = canvas.elements_cache[element.id]
    assert (moved.x1, moved.y1, moved.x2, moved.y2) == (20, 30, 120, 90)
    assert moved.properties["geometry_source_frame_ref"] == wide["frame_ref"]

    assert _status(router, "snip-1").error_code == "agent.capture.snip_job_unknown"  # only the latest is kept
    assert _status(router, "snip-9").error_code == "agent.capture.snip_job_unknown"

    # A locked object keeps the frame as it is; the refusal names it.
    canvas.set_objects_locked("element", [element.id], True)
    _p, read = _call(router, INSPECT, {})
    locked = _call(router, SNIP, {"expected_revision": read.output_payload["revision"], "target": region,
                                  "placement": {"kind": "extend_frame", "frame_index": 0}})[0]
    assert locked.error_code == "agent.capture.snip_frame_markup_locked" and "hud" in locked.message
    assert _call(router, SNIP, {"expected_revision": read.output_payload["revision"], "target": region,
                                "placement": {"kind": "extend_frame", "frame_index": 4}})[0].error_code == (
        "agent.capture.snip_frame_out_of_range")


def test_agent_gets_refusals_for_a_recorded_series_and_failures_as_job_states(window, qtbot, frozen_screen):  # noqa: F811
    adapter = ScreenSnipAgentAdapter(window)
    router = AgentActionRouter(registry=build_default_action_registry(), adapters={"screen_snip": adapter})
    assert window.screen_capture_widget.add_captured_frame(QPixmap.fromImage(_snip(64, 48, "#808080")))
    target = {"kind": "screen"}

    seen = _call(router, INSPECT, {})[1].output_payload
    assert seen["timeline"]["kind"] == "recorded"
    assert seen["placements"] == {"new_frame": "end only", "extend_frame": "unsupported"}
    revision = seen["revision"]
    for placement in ({"kind": "extend_frame"}, {"kind": "new_frame", "frame_gap": 0}):
        refused = _call(router, SNIP, {"expected_revision": revision, "target": target, "placement": placement})[0]
        assert refused.error_code == "agent.capture.snip_placement_unsupported", placement
        assert "Записанная серия" in refused.message
    # The user's cursor is followed the way the hotkey follows it: at the end, with a note.
    preview = _call(router, SNIP, {"expected_revision": revision, "target": target})[0]
    assert preview.status == ActionStatus.PREVIEW
    assert preview.preview_payload["placement"]["destination"] == {"kind": "new_frame", "frame_gap": 1}

    frozen_screen.answer = "error"
    _p, applied = _call(router, SNIP, {"expected_revision": revision, "target": target,
                                       "placement": {"kind": "new_frame"}}, confirmed=True)
    assert applied.output_payload["job_id"] == "snip-1"
    failed = _done(router, qtbot, "snip-1")
    assert failed == {"job_id": "snip-1", "state": "failed", "error_code": "agent.capture.snip_capture_failed",
                      "error": "backend failed"}

    frozen_screen.answer = "hold"  # the still never arrives while the job is cancelled
    revision = _call(router, INSPECT, {})[1].output_payload["revision"]
    _p, applied = _call(router, SNIP, {"expected_revision": revision, "target": target,
                                       "placement": {"kind": "new_frame"}}, confirmed=True)
    assert applied.output_payload["job_id"] == "snip-2"
    assert _status(router, "snip-2").output_payload == {"job_id": "snip-2", "state": "pending"}
    assert _call(router, INSPECT, {})[1].output_payload["snip"]["active"] is True
    adapter.cancel_owned_snip("snip-1")  # not the running job
    assert window.screen_snip_controller.active
    cancels = []
    window.screenshot_service.cancel_pending_screenshot = lambda: cancels.append(True)
    adapter.cancel_owned_snip("snip-2")
    assert cancels == [True]

    frozen_screen.answer = "busy"
    window.screen_snip_controller._on_still(None, "cancelled")  # what the service reports for a cancel
    revision = _call(router, INSPECT, {})[1].output_payload["revision"]
    _p, applied = _call(router, SNIP, {"expected_revision": revision, "target": target,
                                       "placement": {"kind": "new_frame"}}, confirmed=True)
    assert applied.status == ActionStatus.BLOCKED and applied.error_code == "agent.capture.snip_not_started"
    assert window.screen_capture_widget.controller.model.frame_manager.get_frame_count() == 1


def test_agent_attaches_a_file_and_a_frame_cut_to_a_frame_without_a_new_frame(window, qtbot, tmp_path):  # noqa: F811
    from ai_agent.adapters.screen_snip import ATTACH

    router = AgentActionRouter(registry=build_default_action_registry(),
                               adapters={"screen_snip": ScreenSnipAgentAdapter(window)})
    spec = build_default_action_registry().get(ATTACH)
    assert spec is not None and spec.permission_required and spec.adapter_key == "screen_snip"
    valid = Draft202012Validator(spec.input_schema)
    revision = "a" * 64
    assert valid.is_valid({"expected_revision": revision, "image": {"kind": "file", "path": "C:/a.png"}})
    assert valid.is_valid({"expected_revision": revision, "image": {"kind": "frame", "frame_index": 0},
                           "placement": {"side": "bottom"}})
    assert valid.is_valid({"expected_revision": revision, "image": {"kind": "frame", "frame_index": 0},
                           "placement": {"side": "pack"}})
    assert not valid.is_valid({"expected_revision": revision, "image": {"kind": "frame"}})
    assert not valid.is_valid({"expected_revision": revision, "image": {"kind": "file", "path": "C:/a.png"},
                               "placement": {"side": "left"}})

    placement = window.screen_snip_controller.placement
    base = placement.place(_snip(120, 80, "#aa0000"))
    placement.place(_snip(60, 40, "#00aa00"))
    file = tmp_path / "icons.png"
    assert _snip(40, 24, "#0000aa").save(str(file))

    seen = _call(router, INSPECT, {})[1].output_payload
    payload = {"expected_revision": seen["revision"], "image": {"kind": "file", "path": str(file)},
               "placement": {"frame_index": 0, "side": "bottom"}}
    assert _call(router, ATTACH, {**payload, "expected_revision": "0" * 64})[0].error_code == (
        "agent.capture.snip_revision_stale")
    assert _call(router, ATTACH, {**payload, "image": {
        "kind": "file", "path": str(tmp_path / "no.png")}})[0].error_code == "agent.capture.snip_image_unreadable"
    assert _call(router, ATTACH, {**payload, "image": {"kind": "frame", "frame_index": 1, "rect": {
        "x": 50, "y": 0, "w": 20, "h": 5}}})[0].error_code == "agent.capture.snip_cut_outside_frame"
    unreviewed = router.apply(ActionRequest(kind=ATTACH, input_payload=payload))
    assert unreviewed.status == ActionStatus.BLOCKED
    preview, applied = _call(router, ATTACH, payload, confirmed=True)
    assert preview.requires_confirmation
    assert preview.preview_payload["image"]["size"] == [40, 24] and preview.preview_payload["image"]["kind"] == "file"
    plan = preview.preview_payload["placement"]
    assert plan["destination"] == {"kind": "extend_frame", "frame_index": 0, "side": "bottom"}
    assert plan["attached_at"] == {"x": 0, "y": 92} and plan["frame_size"] == [120, 116]
    assert preview.preview_payload["summary"] == "Изображение 40×24 будет добавлено к кадру 1 снизу."
    assert applied.status == ActionStatus.APPLIED, applied.message
    done = _done(router, qtbot, applied.output_payload["job_id"])
    assert done["state"] == "completed", done
    receipt = done["receipt"]
    assert receipt["placement"] == "extend_frame" and receipt["frame_size"] == [120, 116]
    assert receipt["clip_id"] == base["clip_id"] and receipt["origin"] == "attached_image"
    assert window.screen_capture_widget.controller.model.frame_manager.get_frame_count() == 2

    seen = _call(router, INSPECT, {})[1].output_payload
    cut = {"expected_revision": seen["revision"], "placement": {"frame_index": 0},
           "image": {"kind": "frame", "frame_index": 1, "rect": {"x": 0, "y": 0, "w": 30, "h": 20}}}
    preview, applied = _call(router, ATTACH, cut, confirmed=True)
    assert preview.preview_payload["image"]["source_rect"] == {"x": 0, "y": 0, "w": 30, "h": 20}
    # Without a side the cut takes the free place beside the first one; the frame does not grow.
    assert preview.preview_payload["placement"]["destination"]["side"] == "pack"
    assert preview.preview_payload["placement"]["attached_at"] == {"x": 52, "y": 92}
    assert preview.preview_payload["summary"] == "Изображение 30×20 будет добавлено к кадру 1 в (52, 92)."
    done = _done(router, qtbot, applied.output_payload["job_id"])
    assert done["state"] == "completed" and done["receipt"]["frame_size"] == [120, 116]


def test_agent_reads_a_frame_layout_and_rearranges_its_pieces_with_their_markup(window, qtbot, tmp_path):  # noqa: F811
    from ai_agent.adapters.screen_snip import ATTACH, EDIT_LAYOUT, LAYOUT

    router = AgentActionRouter(registry=build_default_action_registry(),
                               adapters={"screen_snip": ScreenSnipAgentAdapter(window)})
    valid = Draft202012Validator(build_default_action_registry().get(EDIT_LAYOUT).input_schema)
    revision = "a" * 64
    for edit in ({"kind": "move", "piece_id": "p1", "x": 0, "y": 5}, {"kind": "remove", "piece_id": "p2"},
                 {"kind": "repack"}, {"kind": "trim"}):
        assert valid.is_valid({"expected_revision": revision, "edit": edit, "frame_index": 0}), edit
    for edit in ({"kind": "move", "piece_id": "p1"}, {"kind": "move", "piece_id": "one", "x": 0, "y": 0},
                 {"kind": "repack", "piece_id": "p1"}, {"kind": "flip"}):
        assert not valid.is_valid({"expected_revision": revision, "edit": edit}), edit
    assert _call(router, LAYOUT, {})[1].error_code == "agent.capture.snip_frame_out_of_range"

    placement, canvas = window.screen_snip_controller.placement, window.canvas_controller
    placement.place(_snip(200, 100, "#aa0000"))
    placement.place(_snip(90, 60, "#00aa00"))
    job = ""
    for rect in ({"x": 0, "y": 0, "w": 60, "h": 40}, {"x": 10, "y": 10, "w": 50, "h": 40}):
        seen = _call(router, INSPECT, {})[1].output_payload
        _p, applied = _call(router, ATTACH, {"expected_revision": seen["revision"], "placement": {"frame_index": 0},
                                             "image": {"kind": "frame", "frame_index": 1, "rect": rect}},
                            confirmed=True)
        job = applied.output_payload["job_id"]
        assert _done(router, qtbot, job)["state"] == "completed"
    grown = _done(router, qtbot, job)["receipt"]
    assert window.screen_capture_widget.go_to_frame(0) is not False
    qtbot.waitUntil(lambda: str(getattr(canvas.image_source, "frame_ref", "") or "") == grown["frame_ref"]
                    and bool(canvas.image_source.context.source_image_sha256), timeout=10000)
    element = ScreenElement(80, 120, 110, 140, name="in_cut", properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
    canvas.create_element(element)

    _p, read = _call(router, LAYOUT, {"frame_index": 0})
    assert read.status == ActionStatus.APPLIED, read.message
    layout = read.output_payload
    assert layout["size"] == [200, 152] and layout["recorded"] and layout["frame_ref"] == grown["frame_ref"]
    assert layout["base"] == {"x": 0, "y": 0, "w": 200, "h": 100, "markup": []}
    assert [(row["id"], row["rect"], row["markup"]) for row in layout["pieces"]] == [
        ("p1", {"x": 0, "y": 112, "w": 60, "h": 40}, []),
        ("p2", {"x": 72, "y": 112, "w": 50, "h": 40}, [element.id])]
    assert layout["pieces"][1]["origin"]["source_rect"] == {"x": 10, "y": 10, "w": 50, "h": 40}
    assert layout["pieces"][1]["origin"]["capture_provenance"] == "attached_frame_cut"
    assert _call(router, LAYOUT, {"frame_index": 7})[1].error_code == "agent.capture.snip_frame_out_of_range"

    def edit(change, **extra):
        return {"expected_revision": layout["revision"], "frame_index": 0, "edit": change, **extra}

    move = {"kind": "move", "piece_id": "p2", "x": 140, "y": 112}
    assert _call(router, EDIT_LAYOUT, {**edit(move), "expected_revision": "0" * 64})[0].error_code == (
        "agent.capture.snip_revision_stale")
    for change, code in (({"kind": "move", "piece_id": "p2", "x": 20, "y": 20}, "agent.capture.snip_layout_overlap"),
                         ({"kind": "move", "piece_id": "p7", "x": 0, "y": 0}, "agent.capture.snip_layout_piece_missing"),
                         ({"kind": "remove", "piece_id": "p2"}, "agent.capture.snip_layout_piece_has_markup"),
                         ({"kind": "trim"}, "agent.capture.snip_layout_unchanged")):
        assert _call(router, EDIT_LAYOUT, edit(change))[0].error_code == code, change
    unreviewed = router.apply(ActionRequest(kind=EDIT_LAYOUT, input_payload=edit(move)))
    assert unreviewed.status == ActionStatus.BLOCKED
    preview, applied = _call(router, EDIT_LAYOUT, edit(move), confirmed=True)
    assert preview.requires_confirmation
    planned = preview.preview_payload["layout_edit"]
    assert planned["frame_size"] == [200, 152] and planned["markup_outside_frame"] == []
    assert planned["moved_pieces"] == [{"id": "p2", "from": {"x": 72, "y": 112, "w": 50, "h": 40},
                                        "to": {"x": 140, "y": 112, "w": 50, "h": 40}, "markup": [element.id]}]
    assert preview.preview_payload["summary"] == (
        "Раскладка сборного кадра 1: 200×152 → 200×152, вырезок перемещено: 1, удалено: 0.")
    assert applied.status == ActionStatus.APPLIED, applied.message
    done = _done(router, qtbot, applied.output_payload["job_id"])
    assert done["state"] == "completed" and done["shown_on_canvas"] is True, done
    receipt = done["receipt"]
    assert receipt["placement"] == "frame_layout" and receipt["operation"] == "move"
    assert receipt["markup"] == "transferred" and receipt["markup_moved"] == 1
    moved = canvas.elements_cache[element.id]
    assert (moved.x1, moved.y1, moved.x2, moved.y2) == (148, 120, 178, 140)
    assert moved.properties["geometry_source_frame_ref"] == receipt["frame_ref"]

    layout = _call(router, LAYOUT, {"frame_index": 0})[1].output_payload
    assert layout["pieces"][1]["rect"] == {"x": 140, "y": 112, "w": 50, "h": 40}
    assert layout["pieces"][1]["markup"] == [element.id] and layout["repacked_size"] == [200, 152]
    preview, applied = _call(router, EDIT_LAYOUT, edit({"kind": "repack"}), confirmed=True)
    assert [row["id"] for row in preview.preview_payload["layout_edit"]["moved_pieces"]] == ["p2"]
    done = _done(router, qtbot, applied.output_payload["job_id"])
    assert done["state"] == "completed" and done["receipt"]["operation"] == "repack"
    back = canvas.elements_cache[element.id]
    assert (back.x1, back.y1, back.x2, back.y2) == (80, 120, 110, 140)
