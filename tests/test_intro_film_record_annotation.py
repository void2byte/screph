"""Real Canvas apply guards and inert archive validation; no model calls."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage, QColor

from tests.test_ai_agent_canvas_frames import commands as commands_fixture, frame_owner as frame_owner_fixture, _request
from tests.test_intro_film_recordings import result
from application_test_lab.intro_film.agent_recordings.annotation_contract import (
    FORMAT, RECORDING_ID, inert_regions, validate_regions, verify_document, relative_file,
)
from application_test_lab.intro_film.agent_recordings.annotation import prepared_annotation_reply, annotation_apply_record
from application_test_lab.recorded_agent_demo.authoring import export_result, capture_result_is_accepted
from application_test_lab.recorded_agent_demo.contracts import digest_text, validate_recording

commands = commands_fixture
frame_owner = frame_owner_fixture


def pending_annotation_result():
    return replace(result(), status="awaiting_confirmation", diagnostics={"code": "agent.tool_action_prepared"},
        proposed_actions=({"kind": "canvas.create_regions", "preview_token": "UNIT-SECRET-PREVIEW",
                          "input_payload": {"grant": "UNIT-SECRET-GRANT"}},))


@pytest.mark.parametrize("phase", ["apply", "approve_apply"])
def test_apply_result_comes_from_owner_history_not_original_blocked_card(phase):
    def row(identity, status, stage, source=""):
        return {"id": identity, "action_kind": "canvas.create_regions", "status": status,
                "metadata": {"phase": stage, "source_action_record_id": source}}
    proposal = row("proposal", "blocked", "proposed_action")
    approval = row("approval", "approved", "approval", "proposal")
    assert annotation_apply_record([proposal], "proposal") is None
    assert annotation_apply_record([proposal, approval], "proposal") is None
    parent = "proposal" if phase == "apply" else "approval"
    applied = row("result", "applied", phase, parent)
    unrelated = row("other-result", "applied", phase, "other-proposal")
    rows = [proposal, approval, unrelated, applied]
    assert annotation_apply_record(rows, "proposal") is applied
    assert annotation_apply_record([unrelated], "proposal") is None
    with pytest.raises(ValueError, match="More than one"):
        annotation_apply_record(rows + [row("duplicate", "applied", phase, parent)], "proposal")


def test_annotation_execution_moves_presentation_between_owned_windows(qtbot, tmp_path):
    from PySide6.QtWidgets import QWidget
    from application_test_lab.intro_film.agent_recordings.authoring import FilmRecordingAuthoringExecution
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.guided_tour.clock import ActiveClock
    ex = FilmRecordingAuthoringExecution(SimpleNamespace(workspace_root=tmp_path),
        parameters={"show_hints": False, "narration_enabled": False})
    selector, review = QWidget(), QWidget()
    qtbot.addWidget(selector)
    qtbot.addWidget(review)
    ex.selector = ex.host = selector
    ex.clock = ActiveClock()
    ex.presentation = DemoPresentation(ex, selector)
    try:
        ex.set_host(review)
        assert ex.host is review and ex.presentation.host is review
        assert ex.presentation.overlay.parentWidget() is review
        ex.set_host(selector)
        review.close()
        assert ex.host is selector and ex.presentation.host is selector
        assert ex.presentation.overlay.parentWidget() is selector
    finally:
        ex.cleanup.close()
        ex.deleteLater()


def test_owner_applied_banana_regions_are_inert_and_old_preview_cannot_reapply(commands, frame_owner):
    from ai_agent.contracts import ActionRequest, ActionStatus
    from screen_selector.selector.persistence.serialization.elements import screen_element_to_dict
    frame = commands.runtime.capture_canvas_frame()
    session = commands.runtime.create_tool_session(_request(commands, frame), commands.context)
    assert session.invoke("canvas.describe_region_tools", {}).payload["status"] == "applied"
    proposed = session.invoke("canvas.create_regions", {"image_id": frame.image_id, "regions": [
        {"name": "бананы", "class_label": "банан", "purpose": "element", "shape": "rect", "markup_type": "OBJECT", "box": [0, 0, 2, 2]},
        {"name": "человек", "class_label": "человек", "purpose": "element", "shape": "rect", "markup_type": "OBJECT", "box": [3, 0, 3, 5]}]})
    proposal, = proposed.proposed_actions
    action = ActionRequest(kind=proposal["kind"], input_payload=proposal["input_payload"], context=commands.context,
        request_id=proposal["action_id"], preview_token=proposal["preview_token"], confirmed=True)
    applied = commands.runtime.apply_action(action)
    assert applied.status == ActionStatus.APPLIED
    ids = applied.output_payload["created_ids"]
    rows = inert_regions([screen_element_to_dict(commands.canvas.elements_cache[i]) for i in ids])
    validate_regions(rows, [7, 5])
    encoded = json.dumps(rows)
    assert "preview_token" not in encoded and frame.image_id not in encoded and "grant" not in encoded
    assert commands.history.stack.count() == 1
    assert commands.runtime.apply_action(action).status == ActionStatus.BLOCKED
    session.cancel()


def document_fixture(tmp_path, monkeypatch):
    from application_test_lab.guided_tour.recording import image_digest
    from screen_selector.selector.domain.geometry import GeometryV1, GeometryBounds
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    image = QImage(7, 5, QImage.Format.Format_RGBA8888)
    image.fill(QColor(23, 45, 67))
    assert image.save(str(tmp_path / "source.png"))
    data = (tmp_path / "source.png").read_bytes()
    entry = {"prompt": "Выдели бананы и людей", "inputs": [{"file": "source.png", "kind": "image",
        "size_bytes": len(data), "sha256": sha256(data).hexdigest()}]}
    entry["prompt_sha256"] = digest_text(entry["prompt"])
    projected = prepared_annotation_reply(pending_annotation_result(), entry=entry)
    assert "UNIT-SECRET" not in json.dumps(projected)
    assert projected["origin_receipt"]["status"] == "awaiting_confirmation"
    geometry = GeometryV1.rect(GeometryBounds.from_xywh(0, 0, 2, 2)).to_payload()
    rows = [{"id": str(i), "name": label, "geometry": geometry,
             "properties": {"agent_region": {"purpose": "element", "class_label": label}}}
            for i, label in enumerate(["банан", "человек"])]
    canonical = tmp_path / "unit-canonical.json"
    canonical.write_text(json.dumps({"json_role": "canonical_project", "gui_elements": rows}), encoding="utf-8")
    document = {"format": FORMAT, "reply": projected, "source_size": [7, 5], "regions": inert_regions(rows),
        "owner_receipt": {"kind": "canvas.create_regions", "status": "applied", "reviewed": True,
                          "created_ids": ["0", "1"], "count": 2},
        "project": {"entry_file": canonical.name, "canonical_file": canonical.name,
            "canonical_sha256": sha256(canonical.read_bytes()).hexdigest(), "pixel_sha256": image_digest(image),
            "files": [{"file": path.name, "size_bytes": path.stat().st_size,
                       "sha256": sha256(path.read_bytes()).hexdigest()} for path in [canonical, tmp_path / "source.png"]]}}
    # Only the archive projection is under test here; actual native Save/reopen
    # belongs to the parent's managed route qualification.
    package = SimpleNamespace(ok=True, payload={"json_role": "canonical_project", "gui_elements": rows},
        project_dir=str(tmp_path), base_screenshot_rel_path="source.png")
    monkeypatch.setattr(ProjectPackageReader, "read", lambda _self, _path: package)
    return document


@pytest.mark.parametrize("damage", [None, "preview", "geometry", "receipt", "pixels", "closure", "prompt", "completed_origin", "text_format"])
def test_annotation_archive_rejects_authority_stale_geometry_and_changed_closure(tmp_path, monkeypatch, damage):
    document = document_fixture(tmp_path, monkeypatch)
    if damage == "preview": document["regions"][0]["preview_token"] = "unit-token"
    elif damage == "geometry": document["regions"][0]["class_label"] = "велосипед"
    elif damage == "receipt": document["owner_receipt"]["status"] = "preview"
    elif damage == "pixels": document["project"]["pixel_sha256"] = "0" * 64
    elif damage == "closure": (tmp_path / "unit-canonical.json").write_text("changed", encoding="utf-8")
    elif damage == "prompt": document["reply"]["prompt"] += " and bicycles"
    elif damage == "completed_origin": document["reply"]["origin_receipt"]["status"] = "completed"
    elif damage == "text_format":
        from application_test_lab.recorded_agent_demo.contracts import FORMAT as TEXT_FORMAT
        document["reply"]["format"] = TEXT_FORMAT
    if damage is None:
        assert verify_document(document, tmp_path) is document
    else:
        with pytest.raises(ValueError): verify_document(document, tmp_path)


def test_archive_path_cannot_escape_owned_root(tmp_path):
    with pytest.raises(ValueError): relative_file(tmp_path, "../unit.json")


def replay_timeline(path):
    from screen_selector.capture.domain.external_sources import media_source_spec_from_path
    from screen_selector.capture.domain.project_timeline_state import build_project_timeline_state
    spec = media_source_spec_from_path(path)
    return build_project_timeline_state(sources=[spec], clips=[{
        "clip_id": spec.clip_id, "asset_id": spec.asset_id,
        "asset_revision_id": spec.asset_revision_id, "source_index": 0,
        "source_kind": spec.kind, "source_path": str(path), "start_frame": 0,
        "end_frame": 0, "frame_count": 1, "source_start_frame": 0,
        "source_end_frame": 0, "recursive": False, "sort": "natural_name"}],
        frame_count=1, current_frame=0, timeline_id="recorded-project-timeline")


def test_replay_relocates_only_working_timeline_source_not_canonical(tmp_path):
    from application_test_lab.intro_film.agent_recordings.replay_capture import relocate_photo_timeline
    from screen_selector.capture.domain.project_timeline_state import project_timeline_state_path
    canonical = tmp_path / "canonical.json"
    canonical.write_bytes(b"unchanged genuine canonical publication")
    state = replay_timeline(tmp_path / "historical.png")
    sidecar = project_timeline_state_path(canonical)
    original = state.to_dict()
    sidecar.write_text(json.dumps(original), encoding="utf-8")
    owned = tmp_path / "owned.png"
    owned.write_bytes(b"owned photo")
    relocated = relocate_photo_timeline(canonical, owned)
    expected = deepcopy(original)
    expected["sources"][0]["path"] = str(owned.resolve())
    expected["clips"][0]["source_path"] = str(owned.resolve())
    assert relocated.to_dict() == expected
    assert canonical.read_bytes() == b"unchanged genuine canonical publication"
    assert json.loads(sidecar.read_text(encoding="utf-8")) == expected


@pytest.mark.parametrize("replacement", [None, "timeline", "clip", "settings"])
def test_project_replay_owns_one_canvas_import_and_rejects_foreign_cleanup(tmp_path, replacement):
    from tests.test_applied_photo_capture_scope import environment
    from application_test_lab.intro_film.agent_recordings.replay_capture import OwnedReplayCaptureScope
    env = environment(tmp_path)
    state = replay_timeline(env.path)
    def load_project(_entry):
        env.events.append("canvas-load")
        assert env.frames.count == 0  # No competing preimport before Canvas.
        env.source.replace_media_sources([str(env.path)])
        env.frames.specs = list(state.sources)
        env.frames.timeline_id = state.timeline_id
        return True
    env.ex.canvas = SimpleNamespace(load_project=load_project)
    scope = OwnedReplayCaptureScope(env.ex)
    scope.load_project(tmp_path / "entry.json", state)
    assert env.events.count("canvas-load") == env.events.count("import") == 1
    if replacement == "timeline": env.frames.timeline_id = "foreign"
    elif replacement == "clip": env.frames.specs = [replace(env.frames.specs[0], clip_id="foreign")]
    elif replacement == "settings": env.settings.source_settings.source_path = "foreign.png"
    if replacement:
        with pytest.raises(RuntimeError, match="чуж"):
            scope.close()
        assert "clear" not in env.events and env.frames.count == 1
        assert env.ex.context.session_tainted
    else:
        scope.close()
        assert env.events.count("clear") == 1
        assert all(row["passed"] for row in env.ex.audit.verify())
        assert not env.ex.context.session_tainted


def test_project_replay_cannot_acquire_a_different_imported_source(tmp_path):
    from tests.test_applied_photo_capture_scope import environment
    from application_test_lab.intro_film.agent_recordings.replay_capture import OwnedReplayCaptureScope
    env = environment(tmp_path)
    state = replay_timeline(env.path)
    def load_project(_entry):
        env.source.replace_media_sources([str(env.path)])
        env.frames.timeline_id = state.timeline_id
        env.frames.specs = [replace(state.sources[0], clip_id="foreign")]
        return True
    env.ex.canvas = SimpleNamespace(load_project=load_project)
    scope = OwnedReplayCaptureScope(env.ex)
    with pytest.raises(RuntimeError, match="exact recorded"):
        scope.load_project(tmp_path / "entry.json", state)
    with pytest.raises(Exception, match="чуж"):
        scope.close()
    assert "clear" not in env.events and env.frames.count == 1


def test_reopen_uses_canonical_timeline_entry_and_visible_viewport(tmp_path, monkeypatch):
    from application_test_lab.intro_film.agent_recordings.playback import reopen_annotation
    from application_test_lab.intro_film.agent_recordings import replay_capture
    from screen_selector.selector.persistence.serialization import elements
    document = document_fixture(tmp_path, monkeypatch)
    descriptor = tmp_path / "result.json"
    descriptor.write_text('{"json_role":"result_project"}', encoding="utf-8")
    document["project"]["entry_file"] = descriptor.name
    document["project"]["files"].append({"file": descriptor.name,
        "size_bytes": descriptor.stat().st_size, "sha256": sha256(descriptor.read_bytes()).hexdigest()})
    output = tmp_path / "output"
    output.mkdir()
    calls, viewport = [], object()
    def relocate(canonical, _image):
        calls.append(("relocate", canonical))
        return SimpleNamespace(timeline_id="project-timeline")
    class Scope:
        def __init__(self, _ex, **_kwargs): pass
        def load_project(self, entry, _state): calls.append(("load", entry))
    def point(widget):
        calls.append(("point", widget))
        yield None
    monkeypatch.setattr(replay_capture, "relocate_photo_timeline", relocate)
    monkeypatch.setattr(replay_capture, "OwnedReplayCaptureScope", Scope)
    rows = json.loads((tmp_path / "unit-canonical.json").read_text(encoding="utf-8"))["gui_elements"]
    monkeypatch.setattr(elements, "screen_element_to_dict", lambda row: row)
    ex = SimpleNamespace(parameters={}, output=output, canvas=SimpleNamespace(elements_map={row["id"]: row for row in rows},
        image_source=SimpleNamespace(image=QImage(str(tmp_path / "source.png")))),
        selector=SimpleNamespace(screen_capture_widget=SimpleNamespace(get_frame_count=lambda: 1,
            go_to_frame=lambda _index: None), fit_image_action=SimpleNamespace(trigger=lambda: None),
            active_scroll_area=SimpleNamespace(viewport=lambda: viewport)),
        presentation=SimpleNamespace(point=point, timing=SimpleNamespace(result_hold=0)),
        wait=lambda *_args: None, settle=lambda _seconds: None, screenshot=lambda name: name + ".png")
    flow = reopen_annotation(ex, tmp_path, document)
    while True:
        try: next(flow)
        except StopIteration as finished:
            receipt = finished.value
            break
    canonical = output / "replay-project" / "unit-canonical.json"
    assert calls == [("relocate", canonical), ("load", canonical), ("point", viewport)]
    assert canonical.read_bytes() == (tmp_path / "unit-canonical.json").read_bytes()
    assert receipt["geometry_readback"] and receipt["pixel_readback"]
    assert receipt["screenshot"] == "reopened-annotation.png"


def test_annotation_result_still_cannot_use_shared_text_publisher(tmp_path):
    entry = {"prompt": "Выдели бананы и людей", "prompt_sha256": digest_text("Выдели бананы и людей"),
             "inputs": [{"file": "unit.png", "kind": "image", "sha256": "1" * 64, "size_bytes": 1}]}
    with pytest.raises(ValueError, match="содержит действия"):
        export_result(pending_annotation_result(),
                      recording_id=RECORDING_ID, entry=entry, output=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("damage", [None, "completed", "cancelled", "failed", "code", "kind", "empty", "multiple"])
def test_only_exact_pending_canvas_proposal_can_enter_annotation_review(damage):
    pending = pending_annotation_result()
    if damage in {"completed", "cancelled", "failed"}: pending = replace(pending, status=damage)
    elif damage == "code": pending = replace(pending, diagnostics={"code": "agent.other"})
    elif damage == "kind": pending = replace(pending, proposed_actions=({"kind": "agent.request_user_input"},))
    elif damage == "empty": pending = replace(pending, proposed_actions=())
    elif damage == "multiple": pending = replace(pending, proposed_actions=pending.proposed_actions * 2)
    assert not capture_result_is_accepted(pending)
    assert capture_result_is_accepted(pending, annotation_proposal=True) is (damage is None)
    entry = {"prompt": "Выдели бананы и людей", "inputs": [{"file": "unit.png", "kind": "image",
        "sha256": "1" * 64, "size_bytes": 1}]}
    if damage is None:
        projected = prepared_annotation_reply(pending, entry=entry)
        assert pending.status == projected["origin_receipt"]["status"] == "awaiting_confirmation"
        assert projected["answer"] == pending.answer
        with pytest.raises(ValueError):
            validate_recording(projected, recording_id=RECORDING_ID, entry=entry)
        from application_test_lab.recorded_agent_demo.contracts import FORMAT as TEXT_FORMAT
        projected["format"] = TEXT_FORMAT
        with pytest.raises(ValueError, match="завершённого"):
            validate_recording(projected, recording_id=RECORDING_ID, entry=entry)
    else:
        with pytest.raises(ValueError, match="awaiting confirmation"):
            prepared_annotation_reply(pending, entry=entry)
