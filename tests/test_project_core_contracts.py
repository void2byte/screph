"""The typed project boundary must enforce the durable envelope contract."""

from dataclasses import replace
import json
from pathlib import Path

import pytest

from project_core import (
    ProjectContractError,
    ProjectEnvelope,
    ProjectModuleRegistration,
    project_actor_contract_errors,
    project_contract_errors,
)


_FIXTURES = Path(__file__).parent / "fixtures/learning_foundation/contracts_v1.json"
_SUPPORTED = {
    "datasets.catalog": ("1.0.0",),
    "experiments.catalog": ("1.0.0",),
}
_DIGEST = "sha256:" + "a" * 64


def _project():
    return json.loads(_FIXTURES.read_text(encoding="utf-8"))["project"]


def _envelope():
    return ProjectEnvelope.from_mapping(
        _project(), supported_material_modules=_SUPPORTED
    )


@pytest.mark.parametrize("revision", [1, 2, 2**63 - 1])
def test_typed_and_mapping_envelopes_accept_revision_boundaries(revision):
    payload = _project()
    parent = None if revision == 1 else _DIGEST
    payload.update(project_revision=revision, previous_project_digest=parent)

    assert project_contract_errors(payload, supported_material_modules=_SUPPORTED) == ()
    assert ProjectEnvelope.from_mapping(
        payload, supported_material_modules=_SUPPORTED
    ) == replace(
        _envelope(), project_revision=revision, previous_project_digest=parent
    )


@pytest.mark.parametrize("revision", [1.0, 2.0, True, "1", 0, -1, 2**63])
def test_typed_and_mapping_envelopes_reject_invalid_revisions(revision):
    payload = _project()
    parent = None if revision == 1 else _DIGEST
    payload.update(project_revision=revision, previous_project_digest=parent)

    assert project_contract_errors(payload, supported_material_modules=_SUPPORTED)
    with pytest.raises(ProjectContractError):
        ProjectEnvelope.from_mapping(payload, supported_material_modules=_SUPPORTED)
    with pytest.raises(ProjectContractError):
        replace(_envelope(), project_revision=revision, previous_project_digest=parent)


def _modules(count):
    return tuple(
        ProjectModuleRegistration(
            module_id=f"derived.{index:03d}",
            module_contract_version="1.0.0",
            owner_id="test.owner",
            artifact_ref=f"derived/{index:03d}.json",
            content_sha256=_DIGEST,
            materiality="derived",
        )
        for index in range(count)
    )


def test_typed_envelope_accepts_maximum_module_count():
    assert len(replace(_envelope(), modules=_modules(64)).modules) == 64


@pytest.mark.parametrize("count", [0, 65])
def test_typed_envelope_rejects_out_of_bounds_module_count(count):
    with pytest.raises(ProjectContractError):
        replace(_envelope(), modules=_modules(count))


@pytest.mark.parametrize("mutation", ["missing_owner", "unknown_field", "not_mapping"])
def test_module_mapping_is_a_closed_contract(mutation):
    payload = _project()["modules"][0]
    if mutation == "missing_owner":
        del payload["owner_id"]
    elif mutation == "unknown_field":
        payload["enabled"] = False
    else:
        payload = []

    with pytest.raises(ProjectContractError):
        ProjectModuleRegistration.from_mapping(payload)


@pytest.mark.parametrize("materiality", [[], {}, 1, "unknown"])
def test_invalid_materiality_raises_contract_error(materiality):
    payload = _project()["modules"][0]
    payload["materiality"] = materiality
    with pytest.raises(ProjectContractError, match="materiality"):
        ProjectModuleRegistration.from_mapping(payload)


@pytest.mark.parametrize("mutation", ["duplicate_id", "unsorted", "casefold_ref"])
def test_typed_envelope_rejects_ambiguous_module_membership(mutation):
    envelope = _envelope()
    first, second = envelope.modules
    if mutation == "duplicate_id":
        modules = (first, replace(second, module_id=first.module_id))
    elif mutation == "unsorted":
        modules = (second, first)
    else:
        modules = (first, replace(second, artifact_ref=first.artifact_ref.upper()))

    with pytest.raises(ProjectContractError):
        replace(envelope, modules=modules)


def test_required_modules_and_material_versions_are_checked_together():
    payload = _project()
    payload["modules"][0]["module_contract_version"] = "2.0.0"
    errors = project_contract_errors(
        payload,
        supported_material_modules=_SUPPORTED,
        required_module_ids=("selector.document",),
    )
    assert any("unsupported material module version datasets.catalog@2.0.0" in e for e in errors)
    assert any("missing required modules: selector.document" in e for e in errors)


@pytest.mark.parametrize("payload", [[], {1: "not a string key"}, {"extra": float("nan")}])
def test_project_and_actor_boundaries_reject_noncanonical_input(payload):
    assert project_contract_errors(payload, supported_material_modules=_SUPPORTED)
    assert project_actor_contract_errors(payload)
