"""Exact FRAME selection and current Sequence experiment artifact contracts."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from project_core.storage import ArtifactStore
from screen_selector.cv.sequences.experiment_manifest import (
    SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF,
    SEQUENCE_EXPERIMENT_LIBRARY_SCHEMA_VERSION,
    SEQUENCE_EXPERIMENT_MANIFEST_SCHEMA_VERSION,
    SequenceExperimentLibrary,
    SequenceExperimentManifest,
    SequenceExperimentOutputContractRef,
    SequenceExperimentRunRef,
    SequenceExperimentSelectionRef,
)
from screen_selector.selector.persistence.sequence_experiment_artifacts import (
    SEQUENCE_EXPERIMENT_PROJECT_FIELD,
    SequenceExperimentArtifactIntegrityError,
    load_sequence_experiment_project_artifact,
    write_sequence_experiment_project_artifact,
)


_PROJECT_ID = "00000000-0000-0000-0000-000000000051"
_OUTPUT_DIGEST = "a" * 64


def _selection(**changes):
    values = {
        "input_kind": "frame",
        "start_frame": 7,
        "end_frame": 7,
        "anchor_frame": 7,
        "output_kind": "presence",
        "view_kind": "table",
        "output_schema_digest": _OUTPUT_DIGEST,
    }
    values.update(changes)
    return SequenceExperimentSelectionRef(**values)


def _manifest():
    baseline = SequenceExperimentRunRef(
        run_id="baseline",
        processor_id="presence.frame.v1",
        input_snapshot_hash="1" * 64,
        config_hash="2" * 64,
        recipe_hash="3" * 64,
        implementation_id="presence.reference.v1",
        runtime_id="cpu.reference",
        authored_recipe_digest="4" * 64,
        compiled_plan_digest="5" * 64,
    )
    candidate = replace(
        baseline,
        run_id="candidate",
        config_hash="6" * 64,
        recipe_hash="7" * 64,
        authored_recipe_digest="8" * 64,
        compiled_plan_digest="9" * 64,
    )
    return SequenceExperimentManifest(
        project_ref="project-a",
        project_revision=2,
        timeline_id="timeline-a",
        timeline_revision=3,
        created_at="2026-10-08T10:00:00Z",
        baseline=baseline,
        candidate=candidate,
        selected_input=_selection(),
        output_contracts=(
            SequenceExperimentOutputContractRef(
                output_kind="presence",
                schema_version="presence.frame.v1",
                schema_digest=_OUTPUT_DIGEST,
                alignment="frame",
                coordinate_space="none",
                clock_domain="frame_index",
                presentation_kinds=("table",),
            ),
        ),
    )


def _library():
    return SequenceExperimentLibrary(project_id=_PROJECT_ID).with_manifest(
        _manifest()
    )


def _project_ref_validator():
    schema_path = (
        Path(__file__).parents[1] / "schemas/screph-project-0.3.0.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    return Draft202012Validator(
        schema["properties"][SEQUENCE_EXPERIMENT_PROJECT_FIELD]
    )


def test_frame_manifest_roundtrip_preserves_frozen_run_refs_and_identity():
    manifest = _manifest()
    payload = json.loads(json.dumps(manifest.to_dict()))
    loaded = SequenceExperimentManifest.from_mapping(payload)

    assert SEQUENCE_EXPERIMENT_MANIFEST_SCHEMA_VERSION == (
        "sequence-experiment-manifest.v2"
    )
    assert loaded == manifest
    assert loaded.selected_input.input_kind == "frame"
    assert (
        loaded.selected_input.start_frame,
        loaded.selected_input.end_frame,
        loaded.selected_input.anchor_frame,
    ) == (7, 7, 7)
    assert payload["baseline"] == manifest.baseline.to_dict()
    assert payload["candidate"] == manifest.candidate.to_dict()
    assert "source_frame_ref" not in payload["selected_input"]
    assert replace(
        manifest,
        created_at="2026-10-08T12:00:00Z",
    ).experiment_id == manifest.experiment_id
    other_frame = replace(
        manifest,
        selected_input=_selection(start_frame=8, end_frame=8, anchor_frame=8),
        experiment_id="",
    )
    same_range_window = replace(
        manifest,
        selected_input=_selection(input_kind="window"),
        experiment_id="",
    )
    assert other_frame.experiment_id != manifest.experiment_id
    assert same_range_window.experiment_id != manifest.experiment_id


@pytest.mark.parametrize(
    "bounds",
    [(-1, -1, -1), (7, 8, 7), (6, 7, 7), (7, 7, 8)],
)
def test_frame_selection_rejects_ranges_and_invalid_anchor(bounds):
    with pytest.raises(ValueError):
        _selection(
            start_frame=bounds[0],
            end_frame=bounds[1],
            anchor_frame=bounds[2],
        )


@pytest.mark.parametrize("name", ["start_frame", "end_frame", "anchor_frame"])
@pytest.mark.parametrize("value", [True, "7", 7.0, None])
def test_selection_constructor_and_reader_reject_noninteger_indices(name, value):
    with pytest.raises(TypeError, match="integer"):
        _selection(**{name: value})
    payload = _selection().to_dict()
    payload[name] = value
    with pytest.raises(TypeError, match="integer"):
        SequenceExperimentSelectionRef.from_mapping(payload)


@pytest.mark.parametrize("digest", ["", "a" * 63, "g" * 64, "sha256:" + "a" * 64])
def test_frame_selection_rejects_invalid_output_digest(digest):
    with pytest.raises(ValueError):
        _selection(output_schema_digest=digest)


def test_pair_and_window_keep_their_selection_semantics():
    pair = _selection(
        input_kind="pair", start_frame=2, end_frame=7, anchor_frame=7
    )
    window = _selection(
        input_kind="window", start_frame=2, end_frame=7, anchor_frame=4
    )
    single_window = _selection(input_kind="window")
    for selected in (pair, window, single_window):
        assert SequenceExperimentSelectionRef.from_mapping(
            selected.to_dict()
        ) == selected
    with pytest.raises(ValueError, match="two ordered frames"):
        _selection(input_kind="pair")
    with pytest.raises(ValueError, match="bounds"):
        _selection(
            input_kind="window", start_frame=2, end_frame=6, anchor_frame=7
        )


@pytest.mark.parametrize("version", ["v1", "v3"])
def test_manifest_and_library_reject_noncurrent_versions(version):
    manifest_payload = _manifest().to_dict()
    manifest_payload["schema_version"] = (
        "sequence-experiment-manifest." + version
    )
    with pytest.raises(ValueError, match="Unsupported.*manifest schema"):
        SequenceExperimentManifest.from_mapping(manifest_payload)
    library_payload = _library().to_dict()
    library_payload["schema_version"] = (
        "sequence-experiment-library." + version
    )
    with pytest.raises(ValueError, match="Unsupported.*library schema"):
        SequenceExperimentLibrary.from_mapping(library_payload)
    library_payload = _library().to_dict()
    library_payload["experiments"][0] = manifest_payload
    with pytest.raises(ValueError, match="Unsupported.*manifest schema"):
        SequenceExperimentLibrary.from_mapping(library_payload)


def test_manifest_rejects_content_identity_tampering_and_duplicate_source_ref():
    payload = _manifest().to_dict()
    payload["candidate"]["compiled_plan_digest"] = "b" * 64
    with pytest.raises(ValueError, match="identity digest mismatch"):
        SequenceExperimentManifest.from_mapping(payload)
    payload = _manifest().to_dict()
    payload["selected_input"]["source_frame_ref"] = {"frame_index": 7}
    with pytest.raises(ValueError, match="keys do not match"):
        SequenceExperimentManifest.from_mapping(payload)


def test_frame_library_roundtrip_and_content_digest_rejection():
    library = _library()
    payload = json.loads(json.dumps(library.to_dict()))
    assert SequenceExperimentLibrary.from_mapping(payload) == library
    assert library.schema_version == "sequence-experiment-library.v2"
    assert SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF == (
        "experiments/sequence_experiments.v2.json"
    )
    payload["revision"] += 1
    with pytest.raises(ValueError, match="content digest mismatch"):
        SequenceExperimentLibrary.from_mapping(payload)


def test_frame_project_artifact_roundtrip_validates_hash_and_current_schema(
    tmp_path,
):
    library = _library()
    artifact_root = tmp_path / "project_artifacts"
    project_ref = write_sequence_experiment_project_artifact(
        artifact_store=ArtifactStore(artifact_root),
        library_payload=library.to_dict(),
        project_id=_PROJECT_ID,
    )
    _project_ref_validator().validate(project_ref)
    assert project_ref["schema_version"] == (
        SEQUENCE_EXPERIMENT_LIBRARY_SCHEMA_VERSION
    )
    project_payload = {
        "project_info": {"project_id": _PROJECT_ID},
        SEQUENCE_EXPERIMENT_PROJECT_FIELD: project_ref,
    }
    load_args = {
        "project_payload": project_payload,
        "project_dir": str(tmp_path),
        "artifact_root_rel": "project_artifacts",
    }
    loaded = load_sequence_experiment_project_artifact(**load_args)
    assert loaded.ok
    assert loaded.library == library
    artifact_path = artifact_root / SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF
    encoded = artifact_path.read_bytes()
    assert project_ref["content_hash"] == hashlib.sha256(encoded).hexdigest()
    artifact_path.write_bytes(encoded + b"\n")
    corrupted = load_sequence_experiment_project_artifact(**load_args)
    assert not corrupted.ok
    assert corrupted.library is None
    assert "content hash mismatch" in corrupted.error


@pytest.mark.parametrize(
    "change",
    [
        {"artifact_ref": "experiments/sequence_experiments.v1.json"},
        {"schema_version": "sequence-experiment-library.v1"},
    ],
)
def test_current_project_schema_and_reader_reject_v1_refs(tmp_path, change):
    library = _library()
    project_ref = write_sequence_experiment_project_artifact(
        artifact_store=ArtifactStore(tmp_path / "project_artifacts"),
        library_payload=library.to_dict(),
        project_id=_PROJECT_ID,
    )
    project_ref.update(change)
    assert list(_project_ref_validator().iter_errors(project_ref))
    loaded = load_sequence_experiment_project_artifact(
        project_payload={
            "project_info": {"project_id": _PROJECT_ID},
            SEQUENCE_EXPERIMENT_PROJECT_FIELD: project_ref,
        },
        project_dir=str(tmp_path),
        artifact_root_rel="project_artifacts",
    )
    assert not loaded.ok
    assert loaded.library is None
    assert "unsupported" in loaded.error


def test_project_writer_rejects_v1_library_before_publication(tmp_path):
    payload = _library().to_dict()
    payload["schema_version"] = "sequence-experiment-library.v1"
    artifact_root = tmp_path / "project_artifacts"
    with pytest.raises(SequenceExperimentArtifactIntegrityError, match="invalid"):
        write_sequence_experiment_project_artifact(
            artifact_store=ArtifactStore(artifact_root),
            library_payload=payload,
            project_id=_PROJECT_ID,
        )
    assert not (artifact_root / SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF).exists()
