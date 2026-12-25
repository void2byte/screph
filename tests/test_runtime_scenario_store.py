from __future__ import annotations

from dataclasses import replace

import pytest

from project_core import ArtifactStore
from runtime.scenarios import (
    RuntimeAssertionSpec,
    RuntimeScenarioResolutionContext,
    RuntimeScenarioSpec,
    RuntimeSubjectRef,
    resolve_runtime_scenario,
)
from runtime.scenarios.store import (
    RuntimeScenarioStore,
    RuntimeScenarioStoreError,
    runtime_scenario_document,
    runtime_scenario_from_document,
)
from runtime.sources import (
    CoordinateSpace,
    SourceKind,
    SourceSpec,
)


def _subject(*, digest: str = "sha256:code") -> RuntimeSubjectRef:
    return RuntimeSubjectRef(
        subject_kind="final_code",
        owner_id="screph.codegen",
        subject_id="generated-code:main.py",
        revision=digest,
        digest=digest,
        schema_version="1.0",
        metadata={"file_path": "C:/project/main.py"},
    )


def _scenario(
    *,
    scenario_id: str = "scenario:final-code",
    project_revision: str = "7",
    subject: RuntimeSubjectRef | None = None,
) -> RuntimeScenarioSpec:
    return RuntimeScenarioSpec(
        scenario_id=scenario_id,
        project_id="project:exact",
        project_revision=project_revision,
        target_id="screph.codegen.final_code",
        target_provider_id="screph.codegen",
        target_version="1.0",
        source=None,
        subjects=(subject or _subject(),),
        assertions=(
            RuntimeAssertionSpec(
                assertion_id="exit.zero",
                owner_id="screph.codegen",
                assertion_type="process.exit_code",
                version="1.0",
                expected={"equals": 0},
            ),
        ),
        configuration={"timeout_seconds": 30.0},
        runtime_profile={"executable": "C:/python/python.exe"},
        safety_policy={"actuation": False},
        evidence_policy={"terminal_receipt": True},
        retention_policy={"report": "project"},
    )


def _context(
    *,
    project_revision: str = "7",
    subject: RuntimeSubjectRef | None = None,
) -> RuntimeScenarioResolutionContext:
    return RuntimeScenarioResolutionContext(
        project_id="project:exact",
        project_revision=project_revision,
        target_id="screph.codegen.final_code",
        target_provider_id="screph.codegen",
        target_version="1.0",
        source=None,
        subjects=(subject or _subject(),),
        configuration={"timeout_seconds": 30.0},
        runtime_profile={"executable": "C:/python/python.exe"},
    )


def test_runtime_scenario_store_reopens_catalog_and_exact_document(tmp_path):
    artifact_root = tmp_path / "artifacts"
    first_store = RuntimeScenarioStore(ArtifactStore(artifact_root))
    scenario = _scenario()

    ref = first_store.publish(scenario)
    reopened = RuntimeScenarioStore(ArtifactStore(artifact_root))

    assert reopened.list_refs() == (ref,)
    assert reopened.load(ref) == scenario
    assert reopened.publish(scenario) == ref


def test_runtime_scenario_store_rejects_same_id_with_different_document(tmp_path):
    store = RuntimeScenarioStore(ArtifactStore(tmp_path / "artifacts"))
    store.publish(_scenario())

    with pytest.raises(RuntimeScenarioStoreError, match="different document"):
        store.publish(_scenario(project_revision="8"))


def test_runtime_scenario_store_rejects_stale_artifact_ref(tmp_path):
    store = RuntimeScenarioStore(ArtifactStore(tmp_path / "artifacts"))
    ref = store.publish(_scenario())
    stale = replace(
        ref,
        artifact_revision="sha256:stale",
        digest="sha256:stale",
    )

    with pytest.raises(RuntimeScenarioStoreError, match="digest is stale"):
        store.load(stale)


def test_runtime_scenario_codec_rejects_unknown_fallback_fields():
    document = runtime_scenario_document(_scenario())
    document["fallback_subject"] = "latest"

    with pytest.raises(RuntimeScenarioStoreError, match="keys must be exactly"):
        runtime_scenario_from_document(document)


def test_runtime_scenario_resolution_requires_exact_project_and_subject():
    scenario = _scenario()

    ready = resolve_runtime_scenario(scenario, _context())
    stale = resolve_runtime_scenario(
        scenario,
        _context(
            project_revision="8",
            subject=_subject(digest="sha256:changed"),
        ),
    )

    assert ready.ready
    assert ready.issues == ()
    assert not stale.ready
    assert {issue.code for issue in stale.issues} == {
        "scenario.project_revision_mismatch",
        "scenario.subject_revision_mismatch",
    }


def test_runtime_scenario_resolution_does_not_match_missing_subject_by_name():
    scenario = _scenario()
    renamed = replace(
        _subject(),
        subject_id="generated-code:renamed.py",
    )

    resolution = resolve_runtime_scenario(
        scenario,
        _context(subject=renamed),
    )

    assert not resolution.ready
    assert tuple(issue.code for issue in resolution.issues) == (
        "scenario.subject_missing",
    )


def test_runtime_scenario_with_source_round_trips_and_requires_exact_revision(
    tmp_path,
):
    source = SourceSpec(
        source_id="source:video",
        kind=SourceKind.VIDEO,
        source_ref="project/video.mp4",
        source_revision="sha256:video-one",
        coordinate_space=CoordinateSpace(
            coordinate_space_id="video:1920x1080",
            revision="1",
            width=1920,
            height=1080,
        ),
        details={"codec": "h264", "streams": [0]},
    )
    scenario = replace(_scenario(), source=source)
    store = RuntimeScenarioStore(ArtifactStore(tmp_path / "artifacts"))
    reopened = store.load(store.publish(scenario))
    changed_source = replace(source, source_revision="sha256:video-two")
    context = replace(_context(), source=changed_source)

    resolution = resolve_runtime_scenario(reopened, context)

    assert reopened.source == source
    assert not resolution.ready
    assert tuple(issue.code for issue in resolution.issues) == (
        "scenario.source_mismatch",
    )
