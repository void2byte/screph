from types import SimpleNamespace
from pathlib import Path

import pytest

from screen_selector.cv.pipeline.persistence import (
    PIPELINE_PRESETS_KEY,
    PIPELINE_SETTINGS_KEY,
    DraftPersistenceStatus,
    PipelineArtifactHealth,
    delete_user_pipeline_preset,
    export_pipeline_presets,
    import_pipeline_presets,
    load_pipeline_spec,
    load_pipeline_spec_with_report,
    load_pipeline_spec_if_any,
    load_user_pipeline_presets,
    save_pipeline_spec,
)
from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    PipelineSpecValidationError,
    StepSpec,
    serialize_pipeline_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.persistence import (
    METHOD_FLOW_ACTIVE_TAB_KEY,
    METHOD_FLOW_DRAFT_ENVELOPE_KEY,
    METHOD_FLOW_DRAFT_JSON_ROLE,
    METHOD_FLOW_DRAFT_SCHEMA_VERSION,
    METHOD_FLOW_GRAPH_KEY,
    METHOD_FLOW_WORKSPACE_WIDTH_KEY,
    MethodFlowArtifactHealth,
    save_method_flow_state,
    load_method_flow_module_settings,
    load_method_flow_state,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphSpec,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.relationship import (
    DraftRelationshipState,
    classify_draft_relationship,
    establish_equivalent_relationship,
)
from screen_selector.cv.pipeline.method_graph_ui.adapters import (
    pipeline_spec_to_graph_spec,
)
from screen_selector.cv.pipeline.artifact_repository import (
    NamedPipelineRepository,
)
from settings_core.issues import get_settings_issue_reporter


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")

    def set_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings write failed")


class _DictSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None and not isinstance(value, expected_type):
            return default
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


class _SelectiveSettingsManager(_DictSettingsManager):
    def __init__(self, failed_keys):
        super().__init__()
        self.failed_keys = set(failed_keys)
        self.set_calls = []

    def set_setting(self, key, value):
        self.set_calls.append(key)
        if key in self.failed_keys:
            return False
        return super().set_setting(key, value)


def _build_panel():
    return SimpleNamespace(mw=SimpleNamespace(settings_manager=_BrokenSettingsManager()))


def _build_dict_panel(values=None):
    return SimpleNamespace(mw=SimpleNamespace(settings_manager=_DictSettingsManager(values)))


def _issue_keys():
    return {issue.key for issue in get_settings_issue_reporter().issues()}


def test_load_pipeline_spec_falls_back_to_empty_spec_when_settings_read_fails():
    get_settings_issue_reporter().clear()

    spec = load_pipeline_spec(_build_panel())

    assert spec.steps == []
    assert PIPELINE_SETTINGS_KEY in _issue_keys()


def test_pipeline_and_graph_settings_expose_migration_reports():
    panel = _build_dict_panel(
        {
            PIPELINE_SETTINGS_KEY: {
                "steps": [{"type": "canny", "params": {}}],
            },
            METHOD_FLOW_GRAPH_KEY: {
                "nodes": [{"node_type": "source_image"}],
                "edges": [],
            },
        }
    )

    pipeline = load_pipeline_spec_with_report(panel)
    graph_state = load_method_flow_state(panel)

    assert pipeline.spec.steps[0].id == "legacy-step-1"
    assert pipeline.migration_report.migrated is True
    assert graph_state.graph_spec is not None
    assert graph_state.graph_spec.nodes[0].id == "legacy-node-1"
    assert graph_state.graph_migration_report is not None
    assert graph_state.graph_migration_report.migrated is True
    assert (
        graph_state.graph_artifact_health
        is MethodFlowArtifactHealth.MIGRATED
    )
    assert graph_state.graph_raw_artifact == panel.mw.settings_manager.values[
        METHOD_FLOW_GRAPH_KEY
    ]


def test_method_flow_persistence_quarantines_and_preserves_bad_artifacts():
    raw = {
        "json_role": "foreign_graph",
        "schema_version_semver": "9.0.0",
        "nodes": [{"id": "do-not-lose"}],
        "edges": [],
    }
    panel = _build_dict_panel({METHOD_FLOW_GRAPH_KEY: raw})

    state = load_method_flow_state(panel)

    assert state.graph_spec is None
    assert state.graph_quarantined is True
    assert (
        state.graph_artifact_health
        is MethodFlowArtifactHealth.QUARANTINED
    )
    assert state.graph_artifact_reason == "unexpected_json_role"
    assert state.graph_raw_artifact == raw
    assert state.graph_raw_artifact is not raw
    assert "json_role" in state.graph_decode_error


def test_pipeline_persistence_quarantines_and_preserves_bad_artifacts():
    raw = {
        "json_role": "foreign_pipeline",
        "schema_version_semver": "0.2.0",
        "steps": [{"id": "do-not-lose"}],
    }
    panel = _build_dict_panel({PIPELINE_SETTINGS_KEY: raw})

    state = load_pipeline_spec_with_report(panel)

    assert state.spec is None
    assert state.quarantined is True
    assert state.artifact_health is PipelineArtifactHealth.QUARANTINED
    assert state.artifact_reason == "unexpected_json_role"
    assert state.raw_artifact == raw
    assert state.raw_artifact is not raw
    assert "json_role" in state.decode_error


def test_method_flow_persistence_quarantines_future_schema():
    raw = serialize_graph_spec(GraphSpec())
    raw["schema_version_semver"] = "9.0.0"

    state = load_method_flow_state(
        _build_dict_panel({METHOD_FLOW_GRAPH_KEY: raw})
    )

    assert state.graph_spec is None
    assert state.graph_quarantined is True
    assert state.graph_artifact_reason == "unsupported_schema"
    assert state.graph_raw_artifact == raw


def test_load_pipeline_spec_if_any_returns_none_when_settings_read_fails():
    get_settings_issue_reporter().clear()

    spec = load_pipeline_spec_if_any(_build_panel())

    assert spec is None
    assert PIPELINE_SETTINGS_KEY in _issue_keys()


def test_save_pipeline_spec_reports_settings_issue_when_write_fails():
    get_settings_issue_reporter().clear()

    outcome = save_pipeline_spec(_build_panel(), PipelineSpec())

    issues = get_settings_issue_reporter().issues()
    assert outcome.status is DraftPersistenceStatus.FAILED
    assert outcome.durable is False
    assert outcome.retryable is True
    assert outcome.failed_keys == (PIPELINE_SETTINGS_KEY,)
    assert any(
        issue.key == PIPELINE_SETTINGS_KEY and issue.reason == "save_failed"
        for issue in issues
    )


def test_load_method_flow_state_returns_defaults_when_settings_read_fails():
    get_settings_issue_reporter().clear()

    state = load_method_flow_state(_build_panel())

    assert state.graph_spec is None
    assert state.active_tab == "linear"
    assert state.graph_dirty is False
    assert METHOD_FLOW_DRAFT_ENVELOPE_KEY in _issue_keys()


def test_save_method_flow_state_reports_settings_issue_when_write_fails():
    get_settings_issue_reporter().clear()

    outcome = save_method_flow_state(_build_panel(), GraphSpec())

    issues = get_settings_issue_reporter().issues()
    assert outcome.status is DraftPersistenceStatus.FAILED
    assert outcome.durable is False
    assert outcome.retryable is True
    assert any(
        issue.key == METHOD_FLOW_DRAFT_ENVELOPE_KEY
        and issue.reason == "save_failed"
        for issue in issues
    )


def test_method_flow_primary_failure_does_not_publish_active_tab():
    settings_manager = _SelectiveSettingsManager(
        {METHOD_FLOW_DRAFT_ENVELOPE_KEY}
    )
    panel = SimpleNamespace(
        mw=SimpleNamespace(settings_manager=settings_manager)
    )

    outcome = save_method_flow_state(panel, GraphSpec())

    assert outcome.status is DraftPersistenceStatus.FAILED
    assert outcome.durable is False
    assert outcome.retryable is True
    assert outcome.failed_keys == (METHOD_FLOW_DRAFT_ENVELOPE_KEY,)
    assert settings_manager.set_calls == [METHOD_FLOW_DRAFT_ENVELOPE_KEY]
    assert METHOD_FLOW_ACTIVE_TAB_KEY not in settings_manager.values


def test_method_flow_relationship_state_round_trips_with_draft():
    panel = _build_dict_panel()
    linear = PipelineSpec()
    baseline_graph = pipeline_spec_to_graph_spec(linear)
    graph = pipeline_spec_to_graph_spec(linear)
    graph.execution_family = "temporal"
    evidence = classify_draft_relationship(
        linear,
        graph,
        previous=establish_equivalent_relationship(
            linear,
            baseline_graph,
        ),
    )

    save_method_flow_state(
        panel,
        graph,
        graph_dirty=True,
        relationship_evidence=evidence,
    )
    state = load_method_flow_state(panel)

    assert (
        panel.mw.settings_manager.values[METHOD_FLOW_DRAFT_ENVELOPE_KEY][
            "relationship_evidence"
        ]["linear_projection"]
        == "unsupported"
    )
    assert state.relationship_state is DraftRelationshipState.UNSUPPORTED


def test_legacy_dirty_method_flow_defaults_to_diverged_relationship():
    panel = _build_dict_panel(
        {
            METHOD_FLOW_GRAPH_KEY: serialize_graph_spec(GraphSpec()),
            "cv_panel.method_flow.has_local_edits": True,
        }
    )

    state = load_method_flow_state(panel)

    assert state.relationship_state is DraftRelationshipState.DIVERGED


def test_corrupted_relationship_evidence_quarantines_whole_draft_envelope():
    panel = _build_dict_panel()
    save_method_flow_state(panel, GraphSpec())
    envelope = panel.mw.settings_manager.values[
        METHOD_FLOW_DRAFT_ENVELOPE_KEY
    ]
    envelope["relationship_evidence"] = {
        "schema_version": "9.0.0",
    }

    state = load_method_flow_state(panel)

    assert state.graph_spec is None
    assert state.graph_quarantined is True
    assert state.graph_artifact_reason == "invalid_draft_envelope"


@pytest.mark.parametrize("graph_payload", ["missing", None, []])
def test_invalid_envelope_graph_is_quarantined_and_preserved(graph_payload):
    raw = {
        "json_role": METHOD_FLOW_DRAFT_JSON_ROLE,
        "schema_version": METHOD_FLOW_DRAFT_SCHEMA_VERSION,
        "relationship_evidence": None,
    }
    if graph_payload != "missing":
        raw["graph_spec"] = graph_payload
    panel = _build_dict_panel(
        {
            METHOD_FLOW_DRAFT_ENVELOPE_KEY: raw,
            METHOD_FLOW_ACTIVE_TAB_KEY: "advanced",
        }
    )

    state = load_method_flow_state(panel)

    assert state.graph_spec is None
    assert state.graph_quarantined is True
    assert state.graph_artifact_reason == "invalid_draft_envelope"
    assert state.graph_raw_artifact == raw
    assert "graph_spec" in state.graph_decode_error


def test_envelope_graph_evidence_mismatch_is_quarantined():
    linear = PipelineSpec()
    graph = pipeline_spec_to_graph_spec(linear)
    evidence = establish_equivalent_relationship(linear, graph)
    panel = _build_dict_panel()
    save_method_flow_state(
        panel,
        graph,
        relationship_evidence=evidence,
    )
    envelope = panel.mw.settings_manager.values[
        METHOD_FLOW_DRAFT_ENVELOPE_KEY
    ]
    envelope["graph_spec"]["execution_family"] = "temporal"

    state = load_method_flow_state(panel)

    assert state.graph_spec is None
    assert state.relationship_evidence is None
    assert state.graph_quarantined is True
    assert state.graph_artifact_reason == "invalid_draft_envelope"
    assert "does not match" in state.graph_decode_error


def test_torn_baseline_evidence_is_quarantined_by_pair_digest():
    linear = PipelineSpec()
    graph = pipeline_spec_to_graph_spec(linear)
    evidence = establish_equivalent_relationship(linear, graph)
    panel = _build_dict_panel()
    save_method_flow_state(
        panel,
        graph,
        relationship_evidence=evidence,
    )
    relationship_payload = panel.mw.settings_manager.values[
        METHOD_FLOW_DRAFT_ENVELOPE_KEY
    ]["relationship_evidence"]
    relationship_payload["baseline_linear_semantic_digest"] = "0" * 64

    state = load_method_flow_state(panel)

    assert state.graph_quarantined is True
    assert state.graph_artifact_reason == "invalid_draft_envelope"


def test_load_method_flow_module_settings_returns_defaults_when_settings_read_fails():
    get_settings_issue_reporter().clear()

    settings = load_method_flow_module_settings(_build_panel())

    assert settings.workspace_width == 960
    assert settings.workspace_height == 540
    assert settings.snap_to_grid is False
    assert settings.show_minimap is True
    assert METHOD_FLOW_WORKSPACE_WIDTH_KEY in _issue_keys()


def test_cv_pipeline_persistence_modules_use_settings_access_boundary():
    paths = [
        Path("screen_selector/cv/pipeline/persistence.py"),
        Path("screen_selector/cv/pipeline/method_graph_ui/persistence.py"),
    ]

    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert "get_setting(" not in source
        assert "set_setting(" not in source


def test_export_pipeline_presets_writes_role_schema_and_preset_bundle(tmp_path):
    panel = _build_dict_panel(
        {
            PIPELINE_PRESETS_KEY: {
                "User Preset": serialize_pipeline_spec(
                    PipelineSpec(steps=[StepSpec(id="edges", type="canny")])
                )
            }
        }
    )
    panel.pipeline_artifact_repository = NamedPipelineRepository(
        tmp_path / "named-pipelines"
    )
    path = tmp_path / "pipeline_presets.json"

    export_pipeline_presets(panel, str(path), include_builtin=False)

    import json

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["json_role"] == "cv_pipeline_preset_bundle"
    assert payload["schema_version_semver"] == "0.1.0"
    assert payload["producer"] == "Screph"
    assert payload["presets"]["User Preset"]["json_role"] == "cv_linear_pipeline_spec"
    assert panel.mw.settings_manager.values[PIPELINE_PRESETS_KEY] == {}


def test_legacy_preset_migrates_once_and_stays_deleted(tmp_path):
    panel = _build_dict_panel(
        {
            PIPELINE_PRESETS_KEY: {
                "Legacy": serialize_pipeline_spec(
                    PipelineSpec(steps=[StepSpec(id="edges", type="canny")])
                )
            }
        }
    )
    panel.pipeline_artifact_repository = NamedPipelineRepository(
        tmp_path / "named-pipelines"
    )

    assert tuple(load_user_pipeline_presets(panel)) == ("Legacy",)
    assert panel.mw.settings_manager.values[PIPELINE_PRESETS_KEY] == {}
    assert delete_user_pipeline_preset(panel, "Legacy") is True

    assert load_user_pipeline_presets(panel) == {}


def test_legacy_preset_conflict_preserves_both_authorities(tmp_path):
    legacy = PipelineSpec(
        steps=[StepSpec(id="legacy", type="preprocess_gamma")]
    )
    panel = _build_dict_panel(
        {
            PIPELINE_PRESETS_KEY: {
                "Shared": serialize_pipeline_spec(legacy),
            }
        }
    )
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    current = PipelineSpec(steps=[StepSpec(id="current", type="canny")])
    repository.save("Shared", current)
    panel.pipeline_artifact_repository = repository

    with pytest.raises(RuntimeError, match="conflicts"):
        load_user_pipeline_presets(panel)

    assert panel.mw.settings_manager.values[PIPELINE_PRESETS_KEY] == {
        "Shared": serialize_pipeline_spec(legacy),
    }
    assert repository.load("Shared").spec_id == current.spec_id


def test_legacy_preset_retry_accepts_identical_published_artifact(tmp_path):
    legacy = PipelineSpec(steps=[StepSpec(id="edges", type="canny")])
    serialized = serialize_pipeline_spec(legacy)
    panel = _build_dict_panel(
        {PIPELINE_PRESETS_KEY: {"Retry": serialized}}
    )
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    repository.save("Retry", legacy)
    panel.pipeline_artifact_repository = repository

    restored = load_user_pipeline_presets(panel)

    assert restored["Retry"].spec_id == legacy.spec_id
    assert panel.mw.settings_manager.values[PIPELINE_PRESETS_KEY] == {}


def test_legacy_preset_preflight_avoids_partial_manifest(tmp_path):
    valid = serialize_pipeline_spec(
        PipelineSpec(steps=[StepSpec(id="valid", type="canny")])
    )
    panel = _build_dict_panel(
        {
            PIPELINE_PRESETS_KEY: {
                "Valid": valid,
                "Broken": {"steps": [{"type": "not_registered"}]},
            }
        }
    )
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    panel.pipeline_artifact_repository = repository

    with pytest.raises(PipelineSpecValidationError, match="not registered"):
        load_user_pipeline_presets(panel)

    assert repository.manifest_path.exists() is False
    assert panel.mw.settings_manager.values[PIPELINE_PRESETS_KEY] == {
        "Valid": valid,
        "Broken": {"steps": [{"type": "not_registered"}]},
    }


@pytest.mark.parametrize("named_repository", [False, True])
def test_preset_import_validates_whole_bundle_before_writing(tmp_path, named_repository):
    import json

    panel = _build_dict_panel()
    if named_repository:
        panel.pipeline_artifact_repository = NamedPipelineRepository(tmp_path / "library")
    path = tmp_path / "presets.json"
    path.write_text(json.dumps({"presets": {
        "Valid": serialize_pipeline_spec(PipelineSpec(steps=[StepSpec(id="edges", type="canny")])),
        "Broken": {"steps": [{"type": "not_registered"}]},
    }}), encoding="utf-8")

    with pytest.raises(PipelineSpecValidationError):
        import_pipeline_presets(panel, str(path))

    assert load_user_pipeline_presets(panel) == {}
    if named_repository:
        assert not panel.pipeline_artifact_repository.manifest_path.exists()


def test_preset_import_commits_once_and_respects_normalized_name_conflicts(tmp_path, monkeypatch):
    import json

    panel = _build_dict_panel()
    repository = NamedPipelineRepository(tmp_path / "library")
    panel.pipeline_artifact_repository = repository
    original = PipelineSpec(steps=[StepSpec(id="original", type="canny")])
    repository.save("My Preset", original)
    incoming = serialize_pipeline_spec(PipelineSpec(steps=[StepSpec(id="new", type="preprocess_gamma")]))
    path = tmp_path / "presets.json"
    path.write_text(json.dumps({"presets": {"my   PRESET": incoming, "New A": incoming, "New B": incoming}}), encoding="utf-8")
    writes = []
    write_entries = repository._write_entries

    def record_write(entries):
        writes.append(entries)
        write_entries(entries)

    monkeypatch.setattr(repository, "_write_entries", record_write)

    stats = import_pipeline_presets(panel, str(path), overwrite=False)

    assert stats == {"imported": 2, "skipped": 1, "overwritten": 0}
    assert len(writes) == 1
    assert repository.load("My Preset").spec_id == original.spec_id
    assert repository.list_names() == ("My Preset", "New A", "New B")


def test_batch_preset_write_failure_preserves_previous_manifest(tmp_path, monkeypatch):
    from screen_selector.cv.pipeline import artifact_repository

    repository = NamedPipelineRepository(tmp_path / "library")
    spec = PipelineSpec(steps=[StepSpec(id="edges", type="canny")])
    repository.save("Existing", spec)
    before = repository.manifest_path.read_bytes()

    def fail_replace(*_args):
        raise OSError("manifest replacement failed")

    monkeypatch.setattr(artifact_repository.os, "replace", fail_replace)

    with pytest.raises(OSError, match="manifest replacement failed"):
        repository.save_many({"New A": spec, "New B": spec})

    assert repository.manifest_path.read_bytes() == before
    assert list(repository.root.glob("*.tmp")) == []


def test_unserializable_draft_reports_failed_save_without_replacing_previous_value():
    previous = serialize_pipeline_spec(PipelineSpec(steps=[StepSpec(id="edges", type="canny")]))
    panel = _build_dict_panel({PIPELINE_SETTINGS_KEY: previous})
    invalid = PipelineSpec(steps=[StepSpec(
        id="missing", type="not_registered", enabled=False, params={"invalid": object()},
    )])

    outcome = save_pipeline_spec(panel, invalid)

    assert outcome.status is DraftPersistenceStatus.FAILED
    assert outcome.failed_keys == (PIPELINE_SETTINGS_KEY,)
    assert panel.mw.settings_manager.values[PIPELINE_SETTINGS_KEY] == previous
