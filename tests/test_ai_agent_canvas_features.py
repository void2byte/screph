"""Reviewed feature authoring through the real Selector owner and frame source."""

from ai_agent.adapters.canvas_features import CanvasFeaturesAgentAdapter, canvas_feature_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from tests.test_ai_agent_canvas_frames import commands, frame_owner


def _adapter(commands):
    return CanvasFeaturesAgentAdapter(
        commands.canvas, element_commands=commands.service,
        frames=commands.runtime.canvas_frame_attachment, check_policy=lambda: None,
    )


def _spec(kind):
    return next(spec for spec in canvas_feature_specs() if spec.kind == kind)


def test_create_pixel_uses_attached_pixels_and_one_undo(commands, frame_owner):
    adapter = _adapter(commands)
    frame = commands.runtime.capture_canvas_frame()
    revision = commands.service.inspect_objects({"object_kind": "feature"})["revision"]
    args = {"image_id": frame.image_id, "expected_revision": revision,
            "kind": "pixel", "name": "red pixel", "point": {"x": 2, "y": 2}}
    spec = _spec("canvas.create_feature")
    preview = adapter.preview(ActionRequest(spec.kind, args), spec)
    assert preview.status == ActionStatus.PREVIEW
    assert preview.preview_payload["feature"]["color"]["rgb"] == [120, 30, 40]
    assert len(commands.canvas.features_cache) == 1
    result = adapter.apply(ActionRequest(spec.kind, args, preview_token=preview.preview_token), spec)
    assert result.status == ActionStatus.APPLIED
    identity = result.output_payload["created_ids"][0]
    assert commands.canvas.features_cache[identity].color["hex"] == "#781E28"
    row = next(row for row in commands.service.inspect_objects({"object_kind": "feature"})["objects"]
               if row["id"] == identity)
    assert row["point"] == {
        "x": 2, "y": 2, "coordinate_space": "screenshot_raw_px"}
    commands.history.undo()
    assert identity not in commands.canvas.features_cache


def test_create_region_grid_and_edit_target_with_stale_guard(commands, frame_owner):
    adapter = _adapter(commands)
    frame = commands.runtime.capture_canvas_frame()
    revision = commands.service.inspect_objects({})["revision"]
    args = {"image_id": frame.image_id, "expected_revision": revision,
            "kind": "region_grid", "name": "sample", "box": [1, 1, 4, 3],
            "rows": 2, "columns": 2, "target_point": {"x": 2, "y": 2}}
    create = _spec("canvas.create_feature")
    prepared = adapter.preview(ActionRequest(create.kind, args), create)
    assert prepared.status == ActionStatus.PREVIEW
    assert len(prepared.preview_payload["feature"]["grid"]["cells"]) == 4
    created = adapter.apply(ActionRequest(create.kind, args, preview_token=prepared.preview_token), create)
    assert created.status == ActionStatus.APPLIED
    identity = created.output_payload["created_ids"][0]
    edit = _spec("canvas.update_feature")
    stale = adapter.preview(ActionRequest(edit.kind, {"feature_id": identity,
        "expected_revision": revision, "name": "stale"}), edit)
    assert stale.status == ActionStatus.BLOCKED and stale.error_code == "agent.canvas.stale_query"
    current = commands.service.inspect_objects({})["revision"]
    changes = {"feature_id": identity, "expected_revision": current,
               "name": "renamed", "target_point": {"x": 3, "y": 2}}
    prepared = adapter.preview(ActionRequest(edit.kind, changes), edit)
    assert prepared.status == ActionStatus.PREVIEW
    applied = adapter.apply(ActionRequest(edit.kind, changes, preview_token=prepared.preview_token), edit)
    assert applied.status == ActionStatus.APPLIED
    assert commands.canvas.features_cache[identity].name == "renamed"
    assert commands.canvas.features_cache[identity].target_offset == {"dx": 2, "dy": 1}
    commands.history.undo()
    assert commands.canvas.features_cache[identity].name == "sample"


def test_pattern_saves_real_crop_with_one_undo_and_redo(commands, frame_owner, tmp_path):
    project = tmp_path / "features.json"
    project.write_text("{}", encoding="utf-8")
    commands.canvas.current_project_file_path = str(project)
    adapter = _adapter(commands)
    frame = commands.runtime.capture_canvas_frame()
    revision = commands.service.inspect_objects({})["revision"]
    spec = _spec("canvas.create_feature")
    result = adapter.preview(ActionRequest(spec.kind, {"image_id": frame.image_id,
        "expected_revision": revision, "kind": "pattern", "name": "template",
        "box": [1, 1, 3, 3]}), spec)
    assert result.status == ActionStatus.PREVIEW
    args = dict(result.preview_payload["arguments"])
    before = commands.history.stack.count()
    applied = adapter.apply(ActionRequest(spec.kind, args, preview_token=result.preview_token), spec)
    assert applied.status == ActionStatus.APPLIED
    assert commands.history.stack.count() == before + 1
    identity = applied.output_payload["created_ids"][0]
    feature = commands.canvas.features_cache[identity]
    assert feature.asset_ref and feature.asset_meta["crop"]
    from hashlib import sha256
    from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
    from screen_selector.selector.settings_access import (
        png_compression_level_to_qt_quality, selector_file_settings_for_canvas_controller,
    )
    from screen_selector.selector.application.feature_issue_service import validate_feature
    png_comp = selector_file_settings_for_canvas_controller(
        commands.canvas, context="DataManager.agent_feature_create",
    ).png_compression
    source_hash = sha256(qimage_to_png_bytes(
        frame_owner.source.image, png_quality=png_compression_level_to_qt_quality(png_comp),
    )).hexdigest()
    assert source_hash != frame.reference()["sha256"]
    assert feature.asset_meta["crop"]["created_from_screenshot_sha256"] == source_hash
    issues = validate_feature(feature, features_map=commands.canvas.features_cache,
                              current_source_hash=source_hash)
    assert "feature_asset_source_hash_mismatch" not in {issue.code for issue in issues}
    from project_core.storage import ArtifactStore
    crop = ArtifactStore(tmp_path / "features_artifacts").resolve_ref(feature.asset_ref)
    assert crop.is_file() and crop.read_bytes().startswith(b"\x89PNG")
    commands.history.undo()
    assert identity not in commands.canvas.features_cache and not crop.exists()
    commands.history.redo()
    assert identity in commands.canvas.features_cache and crop.is_file()


def test_pattern_write_failure_restores_canvas_and_files(commands, frame_owner, tmp_path, monkeypatch):
    project = tmp_path / "features.json"
    project.write_text("{}", encoding="utf-8")
    commands.canvas.current_project_file_path = str(project)
    adapter = _adapter(commands)
    frame = commands.runtime.capture_canvas_frame()
    revision = commands.service.inspect_objects({})["revision"]
    spec = _spec("canvas.create_feature")
    args = {"image_id": frame.image_id, "expected_revision": revision,
            "kind": "pattern", "name": "failed template", "box": [1, 1, 3, 3]}
    prepared = adapter.preview(ActionRequest(spec.kind, args), spec)
    assert prepared.status == ActionStatus.PREVIEW
    from screen_selector.selector.persistence.feature_artifact_writer import FeatureArtifactWriter
    original = FeatureArtifactWriter.write_projection

    def fail_after_write(self, *values, **kwargs):
        assert original(self, *values, **kwargs)
        return False

    monkeypatch.setattr(FeatureArtifactWriter, "write_projection", fail_after_write)
    before_ids = set(commands.canvas.features_cache)
    before_count = commands.history.stack.count()
    result = adapter.apply(ActionRequest(spec.kind, args, preview_token=prepared.preview_token), spec)
    assert result.status == ActionStatus.BLOCKED
    assert set(commands.canvas.features_cache) == before_ids
    assert commands.history.stack.count() == before_count
    artifact_root = tmp_path / "features_artifacts"
    assert not any(path.is_file() for path in artifact_root.rglob("*"))


def test_pattern_owner_geometry_change_rolls_back_files_and_feature(commands, frame_owner, tmp_path, monkeypatch):
    project = tmp_path / "features.json"
    project.write_text("{}", encoding="utf-8")
    commands.canvas.current_project_file_path = str(project)
    adapter = _adapter(commands)
    frame = commands.runtime.capture_canvas_frame()
    revision = commands.service.inspect_objects({})["revision"]
    spec = _spec("canvas.create_feature")
    args = {"image_id": frame.image_id, "expected_revision": revision,
            "kind": "pattern", "name": "must stay exact", "box": [1, 1, 3, 3]}
    prepared = adapter.preview(ActionRequest(spec.kind, args), spec)
    assert prepared.status == ActionStatus.PREVIEW
    from screen_selector.selector.ui.canvas.features.store import FeatureStoreCommands
    original = FeatureStoreCommands.add_feature_programmatically

    def corrupt_geometry(self, feature, *, select=True):
        added = original(self, feature, select=select)
        feature.geometry.bbox["w"] = 2
        return added

    monkeypatch.setattr(FeatureStoreCommands, "add_feature_programmatically", corrupt_geometry)
    before_ids = set(commands.canvas.features_cache)
    before_count = commands.history.stack.count()
    result = adapter.apply(ActionRequest(spec.kind, args, preview_token=prepared.preview_token), spec)
    assert result.status == ActionStatus.BLOCKED
    assert set(commands.canvas.features_cache) == before_ids
    assert commands.history.stack.count() == before_count
    assert not any(path.is_file() for path in (tmp_path / "features_artifacts").rglob("*"))


def test_feature_reads_and_text_only_edit_do_not_require_image_policy(commands):
    def denied():
        raise RuntimeError("images disabled")

    adapter = CanvasFeaturesAgentAdapter(
        commands.canvas, element_commands=commands.service,
        frames=commands.runtime.canvas_frame_attachment, check_policy=denied,
    )
    describe = _spec("canvas.describe_feature_tools")
    assert adapter.preview(ActionRequest(describe.kind, {}), describe).status == ActionStatus.APPLIED
    inspect = _spec("canvas.inspect_features")
    assert adapter.preview(ActionRequest(inspect.kind, {}), inspect).status == ActionStatus.APPLIED
    revision = commands.service.inspect_objects({})["revision"]
    edit = _spec("canvas.update_feature")
    prepared = adapter.preview(ActionRequest(edit.kind, {
        "feature_id": "feat_1", "expected_revision": revision, "name": "new label",
    }), edit)
    assert prepared.status == ActionStatus.PREVIEW


def _stale_pattern(commands, tmp_path):
    project = tmp_path / "features.json"
    project.write_text("{}", encoding="utf-8")
    commands.canvas.current_project_file_path = str(project)
    adapter = _adapter(commands)
    frame = commands.runtime.capture_canvas_frame()
    spec = _spec("canvas.create_feature")
    args = {"image_id": frame.image_id, "expected_revision": commands.service.inspect_objects({})["revision"],
            "kind": "pattern", "name": "sample", "box": [1, 1, 3, 3]}
    preview = adapter.preview(ActionRequest(spec.kind, args), spec)
    result = adapter.apply(ActionRequest(spec.kind, args, preview_token=preview.preview_token), spec)
    identity = result.output_payload["created_ids"][0]
    assert commands.canvas.features_cache[identity].mark_assets_stale("source_changed")
    return adapter, {"image_id": frame.image_id, "feature_id": identity,
                     "expected_revision": commands.service.inspect_objects({})["revision"]}


def test_feature_asset_inventory_refresh_and_undo(commands, frame_owner, tmp_path):
    adapter, args = _stale_pattern(commands, tmp_path)
    calls = []
    adapter.check_policy = lambda: calls.append(True)
    read = _spec("canvas.inspect_feature_assets")
    inspect = adapter.preview(ActionRequest(read.kind, {}), read)
    assert inspect.status == ActionStatus.APPLIED and not calls
    assert "artifact_ref" not in str(inspect.output_payload) and str(tmp_path) not in str(inspect.output_payload)
    identity = args["feature_id"]
    row = next(item for item in inspect.output_payload["features"] if item["id"] == identity)
    assert row["affinity"] == "current" and row["stale"] and row["assets"]
    assert all(asset["stale"] and asset["referenced"] for asset in row["assets"])
    refresh = _spec("canvas.refresh_feature_assets")
    count = commands.history.stack.count()
    preview = adapter.preview(ActionRequest(refresh.kind, args), refresh)
    assert preview.status == ActionStatus.PREVIEW and preview.requires_confirmation
    assert commands.history.stack.count() == count
    request = ActionRequest(refresh.kind, args, preview_token=preview.preview_token)
    result = adapter.apply(request, refresh)
    assert result.status == ActionStatus.APPLIED and len(calls) == 2
    assert result.output_payload["requires_save"] and not result.output_payload["stale"]
    assert commands.history.stack.count() == count + 1
    assert adapter.apply(request, refresh).status == ActionStatus.BLOCKED
    commands.history.undo()
    assert commands.canvas.features_cache[identity].asset_meta["crop"]["stale"]
    commands.history.redo()
    assert not commands.canvas.features_cache[identity].asset_meta["crop"].get("stale")


def test_refresh_rejects_another_frame_with_identical_pixels(commands, frame_owner, tmp_path):
    from tests.test_ai_agent_canvas_frames import _source

    adapter, args = _stale_pattern(commands, tmp_path)
    frame_owner.source = _source(frame_ref="timeline-frame-2")
    frame_owner.source_revision += 1
    commands.canvas.set_image_source(frame_owner.source)
    args["image_id"] = commands.runtime.capture_canvas_frame().image_id
    args["expected_revision"] = commands.service.inspect_objects({})["revision"]
    spec = _spec("canvas.refresh_feature_assets")
    preview = adapter.preview(ActionRequest(spec.kind, args), spec)
    assert preview.status == ActionStatus.BLOCKED
    assert preview.error_code == "agent.canvas.geometry_source_stale"


def test_feature_refresh_rechecks_profile_and_revision(commands, frame_owner, tmp_path, monkeypatch):
    adapter, args = _stale_pattern(commands, tmp_path)
    spec = _spec("canvas.refresh_feature_assets")
    stale = adapter.preview(ActionRequest(spec.kind, {**args, "expected_revision": "a" * 64}), spec)
    assert stale.error_code == "agent.canvas.stale_query"
    preview = adapter.preview(ActionRequest(spec.kind, args), spec)
    assert preview.status == ActionStatus.PREVIEW
    monkeypatch.setattr(commands.canvas.data_manager, "current_save_profile_payload",
                        {"feature_output_profile": {"include_assets": False}})
    result = adapter.apply(ActionRequest(spec.kind, args, preview_token=preview.preview_token), spec)
    assert result.status == ActionStatus.BLOCKED
    assert commands.canvas.features_cache[args["feature_id"]].asset_meta["crop"]["stale"]
