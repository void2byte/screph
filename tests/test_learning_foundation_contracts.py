from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sqlite3

import pytest

from learning_data import (
    LEARNING_DATA_FAILURES,
    annotation_head_errors,
    annotation_revision_errors,
    dataset_catalog_errors,
    dataset_version_errors,
)
from project_core import (
    CANONICAL_JSON_PROFILE,
    PROJECT_FAILURES,
    CanonicalJsonError,
    ProjectContractError,
    ProjectEnvelope,
    ProjectFailureCode,
    ProjectModuleRegistration,
    canonical_json_bytes,
    canonical_json_digest,
    canonical_json_text,
    parse_canonical_json_bytes,
    project_actor_contract_errors,
    project_contract_errors,
)
from schemas.contract_validation import (
    CONTRACT_SCHEMA_RESOURCES,
    contract_schema_errors,
    contract_schema_registry,
    load_contract_schema,
)
from training_experiments import (
    TRAINING_FAILURES,
    experiment_catalog_errors,
    experiment_spec_errors,
    run_command_errors,
    run_event_errors,
)
from training_experiments.run_control import (
    ATTEMPT_TRANSITIONS,
    COMMAND_TRANSITIONS,
    RUN_CONTROL_TABLE_COLUMNS,
    RUN_TRANSITIONS,
    RUN_CONTROL_DDL_SHA256,
    RUN_CONTROL_REQUIRED_INDEXES,
    RUN_CONTROL_SCHEMA_VERSION,
    AttemptState,
    CommandState,
    ProcessIdentity,
    WindowsProcessBirth,
    LinuxProcessBirth,
    RunControlSchemaError,
    RunControlTransitionError,
    RunState,
    apply_run_control_schema,
    ensure_attempt_transition,
    ensure_command_transition,
    ensure_run_transition,
)

FIXTURE_ROOT = Path("tests/fixtures/learning_foundation")


def _fixture(name: str) -> dict:
    payload = json.loads(
        (FIXTURE_ROOT / "contracts_v1.json").read_text(encoding="utf-8")
    )
    return payload[name]


def _supported_modules() -> dict[str, tuple[str, ...]]:
    return {
        "datasets.catalog": ("1.0.0",),
        "experiments.catalog": ("1.0.0",),
    }


def test_all_learning_foundation_schemas_compile_with_complete_registry():
    registry = contract_schema_registry()
    assert len(CONTRACT_SCHEMA_RESOURCES) == 21
    assert {
        "screph-dataset-model-relation-1.0.0.schema.json",
        "screph-dataset-model-relation-index-1.0.0.schema.json",
    } <= set(CONTRACT_SCHEMA_RESOURCES)
    for resource_name in CONTRACT_SCHEMA_RESOURCES:
        schema = load_contract_schema(resource_name)
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert registry.get(schema["$id"]) is not None


def test_canonical_json_v1_golden_vectors_are_exact():
    manifest = json.loads(
        (FIXTURE_ROOT / "canonical_json_v1.json").read_text(encoding="utf-8")
    )
    assert manifest["profile"] == CANONICAL_JSON_PROFILE
    assert {item["id"] for item in manifest["vectors"]} == {
        "unicode_controls_and_empty_collection",
        "finite_numbers_and_signed_limits",
        "nested_key_order",
    }
    for vector in manifest["vectors"]:
        encoded = canonical_json_bytes(vector["value"])
        assert canonical_json_text(vector["value"]) == vector["expected_text"]
        assert canonical_json_digest(vector["value"]) == vector["expected_sha256"]
        assert encoded == vector["expected_text"].encode("utf-8")
        assert not encoded.startswith(b"\xef\xbb\xbf")
        assert not encoded.endswith(b"\n")


def test_canonical_json_v1_rejects_non_domain_values():
    cycle: list[object] = []
    cycle.append(cycle)
    invalid = {
        "nan": float("nan"),
        "positive_infinity": float("inf"),
        "negative_infinity": float("-inf"),
        "non_string_key": {1: "value"},
        "tuple": ("value",),
        "signed_integer_overflow": 2**63,
        "cycle": cycle,
    }
    manifest = json.loads(
        (FIXTURE_ROOT / "canonical_json_v1.json").read_text(encoding="utf-8")
    )
    assert set(manifest["required_rejections"]) == set(invalid)
    for value in invalid.values():
        with pytest.raises(CanonicalJsonError):
            canonical_json_bytes(value)  # type: ignore[arg-type]

    class CoercibleString(str):
        pass

    with pytest.raises(CanonicalJsonError):
        canonical_json_bytes(CoercibleString("not-a-plain-json-value"))


def test_closed_project_contract_accepts_fixture_and_rejects_unknown_material_module():
    payload = _fixture("project")
    assert (
        project_contract_errors(
            payload,
            supported_material_modules=_supported_modules(),
            required_module_ids=("datasets.catalog", "experiments.catalog"),
        )
        == ()
    )
    envelope = ProjectEnvelope.from_mapping(
        payload,
        supported_material_modules=_supported_modules(),
        required_module_ids=("datasets.catalog", "experiments.catalog"),
    )
    assert envelope.project_revision == 1
    with pytest.raises(ProjectContractError):
        ProjectModuleRegistration(
            "datasets.catalog",
            "1.0.0",
            "learning_data",
            "datasets/catalog.json",
            "sha256:" + "1" * 64,
            "unknown",
        )

    unknown = deepcopy(payload)
    unknown["modules"].append(
        {
            "module_id": "unknown.material",
            "module_contract_version": "1.0.0",
            "owner_id": "unknown_owner",
            "artifact_ref": "unknown/catalog.json",
            "content_sha256": "sha256:" + "0" * 64,
            "materiality": "material",
        }
    )
    assert any(
        "unknown material module" in error
        for error in project_contract_errors(
            unknown,
            supported_material_modules=_supported_modules(),
        )
    )

    derived = deepcopy(unknown)
    derived["modules"][-1]["materiality"] = "derived"
    assert (
        project_contract_errors(
            derived,
            supported_material_modules=_supported_modules(),
        )
        == ()
    )


@pytest.mark.skipif(
    not Path("docs/architecture").is_dir(),
    reason="architecture documents are not part of the open-source tree",
)
def test_adr_023_project_example_is_fixture_exact_and_schema_valid():
    adr = Path("docs/architecture/ADR_023_PROJECT_CONTAINER_AND_WORKBENCH.md")
    text = adr.read_text(encoding="utf-8")
    fragment = text.split(
        "<!-- BEGIN SCHEMA_VALIDATED_PROJECT_EXAMPLE -->",
        1,
    )[
        1
    ].split("<!-- END SCHEMA_VALIDATED_PROJECT_EXAMPLE -->", 1)[0]
    lines = fragment.strip().splitlines()
    assert lines[0] == "```json"
    assert lines[-1] == "```"
    payload = json.loads("\n".join(lines[1:-1]))

    assert payload == _fixture("project")
    assert (
        project_contract_errors(
            payload,
            supported_material_modules=_supported_modules(),
            required_module_ids=("datasets.catalog", "experiments.catalog"),
        )
        == ()
    )


@pytest.mark.parametrize(
    "mutation",
    ["unknown_field", "wrong_version", "backslash_ref", "dot_segment_ref"],
)
def test_project_v1_has_no_shape_version_or_path_fallback(mutation: str):
    payload = _fixture("project")
    if mutation == "unknown_field":
        payload["legacy_payload"] = {}
    elif mutation == "wrong_version":
        payload["schema_version"] = "0.3.0"
    elif mutation == "backslash_ref":
        payload["modules"][0]["artifact_ref"] = "datasets\\catalog.json"
    else:
        payload["modules"][0]["artifact_ref"] = "datasets/./catalog.json"
    assert project_contract_errors(
        payload,
        supported_material_modules=_supported_modules(),
    )


def test_project_local_actor_contract_distinguishes_human_and_derived_identity():
    assert project_actor_contract_errors(_fixture("actor_human")) == ()
    assert project_actor_contract_errors(_fixture("actor_agent")) == ()

    human = _fixture("actor_human")
    human["provenance_ref"] = "identity:global-user"
    assert project_actor_contract_errors(human)

    agent = _fixture("actor_agent")
    agent["provenance_ref"] = None
    assert project_actor_contract_errors(agent)


def test_dataset_contract_fixtures_pass_schema_and_semantic_validation():
    assert annotation_revision_errors(_fixture("annotation_revision")) == ()
    assert annotation_head_errors(_fixture("annotation_head")) == ()
    assert dataset_catalog_errors(_fixture("dataset_catalog")) == ()
    assert dataset_version_errors(_fixture("dataset_version")) == ()


def test_experiment_catalog_fixture_passes_schema_and_semantic_validation():
    assert experiment_catalog_errors(_fixture("experiment_catalog")) == ()

    invalid_parent = _fixture("experiment_catalog")
    invalid_parent["parent_catalog_ref"] = "snapshot/experiments/parent.json"
    assert experiment_catalog_errors(invalid_parent) == (
        "$.parent_catalog_ref/$.parent_catalog_digest: both must be null or set",
        "$.parent_catalog_ref: revision 1 must not have a parent",
    )


def test_dataset_version_correction_lineage_requires_parent_and_diff_pairs():
    payload = _fixture("dataset_version")
    payload.update(
        {
            "parent_version_ref": "datasets/cats/versions/parent/manifest.json",
            "parent_version_digest": "sha256:" + "7" * 64,
            "version_diff_ref": "datasets/cats/versions/next/version-diff.json",
            "version_diff_digest": "sha256:" + "8" * 64,
        }
    )
    assert dataset_version_errors(payload) == ()

    payload.pop("version_diff_ref")
    payload.pop("version_diff_digest")
    assert dataset_version_errors(payload)


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ("duplicate_object", "object_id values must be unique"),
        ("wrong_media_digest", "source digest mismatch"),
        ("outside_source", "exceeds source image bounds"),
        ("zero_area", "positive dimensions"),
        ("wrong_task_shape", "classification task forbids geometry"),
        ("wrong_coordinate_space", "dataset truth requires source_image_px"),
        ("approved_without_reviewer", "approved documents require a reviewer"),
    ],
)
def test_annotation_semantics_fail_closed(mutation: str, expected: str):
    payload = _fixture("annotation_revision")
    if mutation == "duplicate_object":
        payload["annotations"].append(deepcopy(payload["annotations"][0]))
    elif mutation == "wrong_media_digest":
        payload["annotations"][0]["geometry"]["source"]["content_sha256"] = (
            "sha256:" + "0" * 64
        )
    elif mutation == "outside_source":
        payload["annotations"][0]["geometry"]["bbox"]["x"] = 600.0
    elif mutation == "zero_area":
        payload["annotations"][0]["geometry"]["bbox"]["w"] = 0.0
    elif mutation == "wrong_task_shape":
        payload["task_ref"] = "classification.single_label.v1"
    elif mutation == "wrong_coordinate_space":
        payload["annotations"][0]["geometry"]["space"] = "screenshot_raw_px"
    else:
        payload["review_actor_refs"] = []
    assert any(expected in error for error in annotation_revision_errors(payload))


def test_dataset_catalog_and_version_cross_field_invariants():
    catalog = _fixture("dataset_catalog")
    catalog["datasets"][0]["latest_version_digest"] = None
    assert any(
        "both null or both set" in error for error in dataset_catalog_errors(catalog)
    )

    version = _fixture("dataset_version")
    version["approved_sample_count"] = 2
    assert dataset_version_errors(version) == (
        "$.approved_sample_count: cannot exceed sample_count",
    )
    version = _fixture("dataset_version")
    version["media_ownership"] = "external"
    assert dataset_version_errors(version)
    version = _fixture("dataset_version")
    version["acknowledged_warning_refs"] = ["warning:z", "warning:a"]
    assert dataset_version_errors(version) == (
        "$.acknowledged_warning_refs: entries must be sorted",
    )


def test_classification_version_has_no_geometry_dependency_and_allows_honest_prototype():
    version = _fixture("dataset_version")
    version["task_ref"] = "classification.single_label.v1"
    version["test_policy"] = "not_created_insufficient_evidence"
    version["contract_versions"].pop("geometry")
    assert dataset_version_errors(version) == ()

    version["contract_versions"]["geometry"] = "screph.geometry.v1"
    assert dataset_version_errors(version)

    detection = _fixture("dataset_version")
    detection["contract_versions"].pop("geometry")
    assert dataset_version_errors(detection)


def test_experiment_and_protocol_fixtures_are_strict_and_bounded():
    assert experiment_spec_errors(_fixture("experiment_spec")) == ()
    assert run_command_errors(_fixture("run_command")) == ()
    assert run_event_errors(_fixture("run_event")) == ()

    spec = _fixture("experiment_spec")
    spec["backend"]["generated_yaml"] = "ignored: true"
    assert experiment_spec_errors(spec)

    unresolved_recipe = _fixture("experiment_spec")
    unresolved_recipe["recipe"]["batch_policy"] = {
        "kind": "automatic",
        "batch_size": None,
    }
    unresolved_recipe["recipe"]["optimizer"] = "auto"
    unresolved_recipe["recipe"]["initial_learning_rate"] = None
    assert experiment_spec_errors(unresolved_recipe)

    command = _fixture("run_command")
    command["command_type"] = "request_checkpoint"
    assert run_command_errors(command)

    oversized = _fixture("run_command")
    oversized["correlation_id"] = "x" * 70000
    assert "exceeds 65536 bytes" in run_command_errors(oversized)[0]


def test_experiment_spec_binds_license_evidence_and_denies_test_to_trainer():
    legacy_license = _fixture("experiment_spec")
    legacy_license["base_model"].pop("license_evidence")
    legacy_license["base_model"]["license_spdx"] = "MIT"
    assert experiment_spec_errors(legacy_license)

    mismatched_evidence = _fixture("experiment_spec")
    mismatched_evidence["backend"]["license_evidence"]["backend_code"][
        "subject_revision"
    ] = "different-version"
    assert experiment_spec_errors(mismatched_evidence) == (
        "$.backend.license_evidence.backend_code.subject_revision: does not match bound component",
    )

    test_leak = _fixture("experiment_spec")
    test_leak["training_data_view"]["allowed_split_roles"] = [
        "train",
        "validation",
        "test",
    ]
    assert experiment_spec_errors(test_leak)

    unresolved = _fixture("experiment_spec")
    unresolved["effective_output_disposition"]["decision"] = "unresolved_blocked"
    assert experiment_spec_errors(unresolved) == (
        "$.effective_output_disposition.decision: unresolved disposition cannot authorize a run",
    )


def test_wire_timestamps_require_one_exact_utc_z_spelling():
    annotation = _fixture("annotation_revision")
    annotation["created_at"] = "2026-08-23T12:00:00+02:00"
    assert annotation_revision_errors(annotation)

    event = _fixture("run_event")
    event["occurred_at"] = "2026-08-23T12:20:01+02:00"
    assert run_event_errors(event)


def test_run_event_semantic_invariants_reject_impossible_progress_and_ack():
    progress = _fixture("run_event")
    progress["event_type"] = "progress_reported"
    progress["payload"] = {
        "kind": "progress_reported",
        "phase": "training",
        "completed_units": 11,
        "total_units": 10,
        "unit": "epoch",
        "eta_seconds": 0.0,
    }
    assert run_event_errors(progress) == (
        "$.payload.completed_units: cannot exceed total_units",
    )

    acknowledgement = _fixture("run_event")
    acknowledgement["event_type"] = "command_acknowledged"
    acknowledgement["payload"] = {
        "kind": "command_acknowledged",
        "command_id": "command:cancel-001",
        "command_sequence": 1,
        "command_state": "rejected",
        "failure_code": None,
    }
    assert run_event_errors(acknowledgement)


def test_training_run_protocol_cannot_own_test_metrics_or_exposure_receipts():
    leaked_metric = _fixture("run_event")
    leaked_metric["event_type"] = "metric_reported"
    leaked_metric["payload"] = {
        "kind": "metric_reported",
        "metric_ref": "metric:map50-95",
        "metric_version": "1.0.0",
        "scope": "test",
        "step": 10,
        "value": 0.5,
    }
    assert run_event_errors(leaked_metric)

    final_evaluation = _fixture("run_event")
    final_evaluation["event_type"] = "final_evaluation_completed"
    final_evaluation["payload"] = {
        "kind": "final_evaluation_completed",
        "purpose": "final_test",
        "frozen_candidate_ref": "experiments/run-fixture/models/candidate.json",
        "frozen_candidate_digest": "sha256:" + "1" * 64,
        "split_assignment_ref": "datasets/fixture/splits/split-001.json",
        "split_assignment_digest": "sha256:" + "2" * 64,
        "evaluation_protocol_ref": "evaluation:detection-final-v1",
        "evaluation_protocol_version": "1.0.0",
        "exposure_receipt_ref": "experiments/run-fixture/evaluations/exposure-001.json",
        "exposure_receipt_digest": "sha256:" + "3" * 64,
        "exposure_number": 1,
        "metrics_ref": "experiments/run-fixture/evaluations/final-metrics.json",
        "metrics_digest": "sha256:" + "4" * 64,
    }
    # Final/test evaluation is a separate EvaluationRun plus dataset-version
    # TestAccessLedger transaction. It is deliberately invalid under an
    # attempt lease, including after the TrainingRun has become terminal.
    assert run_event_errors(final_evaluation)


def test_transition_tables_reject_unlisted_and_terminal_transitions():
    ensure_run_transition(RunState.CREATED, RunState.PREFLIGHT)
    ensure_run_transition(RunState.INTERRUPTED, RunState.QUEUED)
    ensure_attempt_transition(AttemptState.RUNNING, AttemptState.VALIDATING)
    ensure_command_transition(CommandState.PENDING, CommandState.ACCEPTED)
    with pytest.raises(RunControlTransitionError):
        ensure_run_transition(RunState.CREATED, RunState.COMPLETED)
    with pytest.raises(RunControlTransitionError):
        ensure_attempt_transition(AttemptState.INTERRUPTED, AttemptState.RUNNING)
    with pytest.raises(RunControlTransitionError):
        ensure_command_transition(CommandState.APPLIED, CommandState.PENDING)


def test_run_control_schema_and_transition_fixture_matches_executable_contract():
    fixture = json.loads(
        (FIXTURE_ROOT / "run_control_schema_v5.json").read_text(encoding="utf-8")
    )
    assert fixture["protocol_schema_version"] == RUN_CONTROL_SCHEMA_VERSION
    assert fixture["ddl_sha256"] == RUN_CONTROL_DDL_SHA256
    assert fixture["tables"] == {
        table_name: list(columns)
        for table_name, columns in sorted(RUN_CONTROL_TABLE_COLUMNS.items())
    }
    assert fixture["required_indexes"] == sorted(RUN_CONTROL_REQUIRED_INDEXES)

    def transition_fixture(table):
        return {
            state.value: sorted(target.value for target in targets)
            for state, targets in table.items()
        }

    assert fixture["transitions"] == {
        "run": transition_fixture(RUN_TRANSITIONS),
        "attempt": transition_fixture(ATTEMPT_TRANSITIONS),
        "command": transition_fixture(COMMAND_TRANSITIONS),
    }


def test_process_identity_requires_platform_birth_nonce_and_attempt():
    identity = ProcessIdentity(WindowsProcessBirth(4321, 1787479200.125), "launch:001", "attempt:001")
    assert identity.pid == 4321
    assert ProcessIdentity.from_document(identity.to_document()) == identity
    with pytest.raises(ValueError):
        WindowsProcessBirth(0, 1787479200.125)
    with pytest.raises(ValueError):
        WindowsProcessBirth(4321, float("nan"))


@pytest.mark.parametrize("value", [True, 0, -1, "1", float("inf"), float("nan"), 1 << 63])
def test_windows_process_birth_rejects_noncanonical_creation_times(value):
    with pytest.raises(ValueError):
        WindowsProcessBirth(4321, value)
    assert WindowsProcessBirth(4321, (1 << 63) - 1).process_create_time == (1 << 63) - 1


@pytest.mark.parametrize("value", [True, 0, 1.0, 1 << 31])
def test_windows_process_birth_requires_bounded_exact_pid(value):
    with pytest.raises(ValueError):
        WindowsProcessBirth(value, 1787479200.125)


def test_linux_process_identity_roundtrip_preserves_exact_birth_without_time_fallback():
    identity = ProcessIdentity(
        LinuxProcessBirth(4321, (1 << 63) - 1, "1" * 32, "2" * 32, (1 << 63) - 1),
        "launch:001", "attempt:001",
    )
    encoded = canonical_json_bytes(identity.to_document())
    assert ProcessIdentity.from_document(parse_canonical_json_bytes(encoded)) == identity
    assert identity.platform == "linux"
    assert not hasattr(identity, "process_create_time")
    for key, value in (("platform", "windows"), ("launch_nonce", True), ("attempt_id", "")):
        document = identity.to_document()
        document[key] = value
        with pytest.raises(ValueError):
            ProcessIdentity.from_document(document)
    document = identity.to_document()
    document["extra"] = 1
    with pytest.raises(ValueError):
        ProcessIdentity.from_document(document)


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_run_event_checks_exact_birth_types_and_attempt_binding(platform):
    event = _fixture("run_event")
    identity = event["payload"]["process_identity"]
    if platform == "linux":
        identity["platform"] = "linux"
        identity["birth"] = LinuxProcessBirth(4321, 123, "1" * 32, "2" * 32, 789).to_document()
    assert run_event_errors(event) == ()
    identity["birth"]["pid"] = 4321.0
    assert run_event_errors(event)
    identity["birth"]["pid"] = 4321
    identity["attempt_id"] = "attempt:other"
    assert run_event_errors(event) == (
        "$.payload.process_identity.attempt_id: does not match event attempt",
    )


def test_run_control_ddl_installs_exact_tables_and_constraints():
    connection = sqlite3.connect(":memory:")
    apply_run_control_schema(connection)
    apply_run_control_schema(connection)
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    assert tables == {
        "runs",
        "attempts",
        "execution_ownership",
        "leases",
        "events",
        "commands",
    }
    assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
    assert connection.execute("PRAGMA user_version").fetchone() == (RUN_CONTROL_SCHEMA_VERSION,)
    assert connection.execute("PRAGMA synchronous").fetchone() == (2,)
    connection.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "run:001",
            "experiment:001",
            "experiments/run-001/experiment-spec.json",
            "sha256:" + "1" * 64,
            "created",
            1,
            None,
            "2026-08-23T10:00:00Z",
            "2026-08-23T10:00:00Z",
            None,
        ),
    )
    connection.execute(
        "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "attempt:001",
            "run:001",
            1,
            "created",
            1,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            "2026-08-23T10:00:00Z",
            None,
            None,
            None,
            None,
        ),
    )
    connection.execute(
        """
        INSERT INTO leases(
            run_id, nonce, attempt_id, owner_kind, owner_id, revision,
            acquired_at, heartbeat_at, expires_at, released_at, release_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "run:001",
            "lease:001",
            "attempt:001",
            "supervisor",
            "supervisor:001",
            1,
            "2026-08-23T10:00:00Z",
            "2026-08-23T10:00:00Z",
            "2026-08-23T10:01:00Z",
            None,
            None,
        ),
    )
    event_values = (
        "event:001",
        "run:001",
        "attempt:001",
        "lease:001",
        1,
        1,
        "attempt_started",
        sqlite3.Binary(b"{}"),
        "sha256:" + "2" * 64,
        "2026-08-23T10:00:01Z",
    )
    connection.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", event_values
    )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("event:002", *event_values[1:]),
        )
    connection.execute(
        "UPDATE leases SET released_at = ?, release_reason = ? WHERE run_id = ? AND nonce = ?",
        (
            "2026-08-23T10:01:00Z",
            "superseded",
            "run:001",
            "lease:001",
        ),
    )
    connection.execute(
        """
        INSERT INTO leases(
            run_id, nonce, attempt_id, owner_kind, owner_id, revision,
            acquired_at, heartbeat_at, expires_at, released_at, release_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "run:001",
            "lease:002",
            "attempt:001",
            "reconciler",
            "reconciler:001",
            1,
            "2026-08-23T10:01:00Z",
            "2026-08-23T10:01:00Z",
            "2026-08-23T10:02:00Z",
            None,
            None,
        ),
    )
    assert connection.execute(
        "SELECT count(*), sum(released_at IS NULL) FROM leases WHERE run_id = ?",
        ("run:001",),
    ).fetchone() == (2, 1)


def test_run_control_schema_rejects_cross_attempt_lease_event_and_command():
    connection = sqlite3.connect(":memory:")
    apply_run_control_schema(connection)
    connection.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "run:cross-attempt",
            "experiment:cross-attempt",
            "experiments/cross-attempt/spec.json",
            "sha256:" + "1" * 64,
            "running",
            1,
            None,
            "2026-08-23T10:00:00Z",
            "2026-08-23T10:00:00Z",
            None,
        ),
    )
    for attempt_id, attempt_number in (("attempt:001", 1), ("attempt:002", 2)):
        identity_document = ProcessIdentity(
            WindowsProcessBirth(1000 + attempt_number, 1787479200.0 + attempt_number),
            f"launch:{attempt_number:03d}", attempt_id,
        ).to_document()
        connection.execute(
            "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                attempt_id,
                "run:cross-attempt",
                attempt_number,
                "running",
                1,
                sqlite3.Binary(canonical_json_bytes(identity_document)),
                canonical_json_digest(identity_document),
                None,
                None,
                f"launch:{attempt_number:03d}",
                None,
                None,
                "2026-08-23T10:00:00Z",
                "2026-08-23T10:00:01Z",
                "2026-08-23T10:00:02Z",
                None,
                None,
            ),
        )
    connection.execute(
        """
        INSERT INTO leases(
            run_id, nonce, attempt_id, owner_kind, owner_id, revision,
            acquired_at, heartbeat_at, expires_at, released_at, release_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "run:cross-attempt",
            "lease:attempt-002",
            "attempt:002",
            "supervisor",
            "supervisor:002",
            1,
            "2026-08-23T10:00:00Z",
            "2026-08-23T10:00:01Z",
            "2026-08-23T10:01:00Z",
            None,
            None,
        ),
    )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "event:foreign-lease",
                "run:cross-attempt",
                "attempt:001",
                "lease:attempt-002",
                1,
                1,
                "progress_reported",
                sqlite3.Binary(b"{}"),
                "sha256:" + "2" * 64,
                "2026-08-23T10:00:03Z",
            ),
        )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO commands VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "command:foreign-lease",
                "run:cross-attempt",
                "attempt:001",
                1,
                1,
                "lease:attempt-002",
                "cancel",
                sqlite3.Binary(b"{}"),
                "sha256:" + "3" * 64,
                "pending",
                "actor:human",
                "correlation:foreign-lease",
                "2026-08-23T10:00:03Z",
                None,
                None,
                None,
            ),
        )


def test_run_control_schema_rejects_cross_attempt_command_ack_event():
    connection = sqlite3.connect(":memory:")
    apply_run_control_schema(connection)
    connection.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "run:ack",
            "experiment:ack",
            "experiments/ack/spec.json",
            "sha256:" + "1" * 64,
            "running",
            1,
            None,
            "2026-08-23T10:00:00Z",
            "2026-08-23T10:00:00Z",
            None,
        ),
    )
    for attempt_id, attempt_number in (("attempt:ack-001", 1), ("attempt:ack-002", 2)):
        identity_document = ProcessIdentity(
            WindowsProcessBirth(2000 + attempt_number, 1787479300.0 + attempt_number),
            f"launch:ack-{attempt_number:03d}", attempt_id,
        ).to_document()
        connection.execute(
            "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                attempt_id,
                "run:ack",
                attempt_number,
                "running",
                1,
                sqlite3.Binary(canonical_json_bytes(identity_document)),
                canonical_json_digest(identity_document),
                None,
                None,
                f"launch:ack-{attempt_number:03d}",
                None,
                None,
                "2026-08-23T10:00:00Z",
                "2026-08-23T10:00:01Z",
                "2026-08-23T10:00:02Z",
                None,
                None,
            ),
        )
        connection.execute(
            """
            INSERT INTO leases(
                run_id, nonce, attempt_id, owner_kind, owner_id, revision,
                acquired_at, heartbeat_at, expires_at, released_at, release_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "run:ack",
                f"lease:ack-{attempt_number:03d}",
                attempt_id,
                "supervisor",
                f"supervisor:ack-{attempt_number:03d}",
                1,
                "2026-08-23T10:00:00Z",
                "2026-08-23T10:00:01Z",
                "2026-08-23T10:01:00Z",
                "2026-08-23T10:00:30Z" if attempt_number == 1 else None,
                "superseded" if attempt_number == 1 else None,
            ),
        )
    connection.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "event:ack-attempt-002",
            "run:ack",
            "attempt:ack-002",
            "lease:ack-002",
            1,
            1,
            "command_acknowledged",
            sqlite3.Binary(b"{}"),
            "sha256:" + "4" * 64,
            "2026-08-23T10:00:03Z",
        ),
    )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO commands VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "command:ack-attempt-001",
                "run:ack",
                "attempt:ack-001",
                1,
                1,
                "lease:ack-001",
                "cancel",
                sqlite3.Binary(b"{}"),
                "sha256:" + "5" * 64,
                "accepted",
                "actor:human",
                "correlation:ack",
                "2026-08-23T10:00:02Z",
                "2026-08-23T10:00:03Z",
                "event:ack-attempt-002",
                None,
            ),
        )
    connection.execute(
        "INSERT INTO commands VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "command:ack-attempt-002",
            "run:ack",
            "attempt:ack-002",
            1,
            1,
            "lease:ack-002",
            "cancel",
            sqlite3.Binary(b"{}"),
            "sha256:" + "6" * 64,
            "accepted",
            "actor:human",
            "correlation:ack-valid",
            "2026-08-23T10:00:02Z",
            "2026-08-23T10:00:03Z",
            "event:ack-attempt-002",
            None,
        ),
    )


def test_run_control_schema_rejects_existing_foreign_key_violations():
    connection = sqlite3.connect(":memory:")
    apply_run_control_schema(connection)
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "run:invalid-reference",
            "experiment:invalid-reference",
            "experiments/invalid-reference/spec.json",
            "sha256:" + "7" * 64,
            "running",
            1,
            "attempt:missing",
            "2026-08-23T10:00:00Z",
            "2026-08-23T10:00:00Z",
            None,
        ),
    )
    connection.commit()

    with pytest.raises(RunControlSchemaError, match="foreign-key violations"):
        apply_run_control_schema(connection)


def test_run_control_schema_does_not_repair_partial_or_foreign_databases():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE runs (run_id TEXT PRIMARY KEY)")
    with pytest.raises(RunControlSchemaError, match="partial or foreign"):
        apply_run_control_schema(connection)
    assert {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    } == {"runs"}


def test_failure_codes_are_unique():
    catalogs = (PROJECT_FAILURES, LEARNING_DATA_FAILURES, TRAINING_FAILURES)
    codes = [
        definition.code.value for catalog in catalogs for definition in catalog.values()
    ]
    assert len(codes) == len(set(codes))
    assert ProjectFailureCode.PATH_CHANGED in PROJECT_FAILURES
    assert ProjectFailureCode.COORDINATION_CHANGED in PROJECT_FAILURES


@pytest.mark.parametrize(
    ("fixture_name", "schema_resource"),
    [
        ("actor_human", "screph-project-actor-1.0.0.schema.json"),
        ("annotation_revision", "screph-dataset-annotation-1.0.0.schema.json"),
        ("annotation_head", "screph-dataset-annotation-head-1.0.0.schema.json"),
        ("dataset_catalog", "screph-dataset-catalog-1.0.0.schema.json"),
        ("dataset_version", "screph-dataset-version-1.0.0.schema.json"),
        ("experiment_catalog", "screph-experiment-catalog-1.0.0.schema.json"),
        ("experiment_spec", "screph-experiment-spec-1.0.0.schema.json"),
        ("run_command", "screph-experiment-run-command-1.0.0.schema.json"),
        ("run_event", "screph-experiment-run-event-2.0.0.schema.json"),
    ],
)
def test_every_closed_contract_rejects_unknown_fields_and_versions(
    fixture_name: str,
    schema_resource: str,
):
    unknown = _fixture(fixture_name)
    unknown["unexpected"] = True
    assert contract_schema_errors(schema_resource, unknown)
    wrong_version = _fixture(fixture_name)
    wrong_version["schema_version"] = "9.9.9"
    assert contract_schema_errors(schema_resource, wrong_version)


def test_loaded_schema_mutation_cannot_change_cached_validation_authority():
    from schemas.contract_validation import load_contract_schema

    first = load_contract_schema("screph-project-1.0.0.schema.json")
    first["additionalProperties"] = True
    first["properties"].clear()

    second = load_contract_schema("screph-project-1.0.0.schema.json")
    assert second["additionalProperties"] is False
    assert "project_id" in second["properties"]

    invalid = deepcopy(_fixture("project"))
    invalid["unexpected"] = True
    assert contract_schema_errors("screph-project-1.0.0.schema.json", invalid)
