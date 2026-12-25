"""Versioned, immutable experiment artifacts for the Sequence workspace."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from typing import Any, Mapping

from .contracts import (
    SEQUENCE_COMPARISON_SCHEMA_VERSION,
    SEQUENCE_SAMPLE_COMPARISON_SCHEMA_VERSION,
    SequencePresentationStatus,
)


SEQUENCE_EXPERIMENT_MANIFEST_SCHEMA_VERSION = (
    "sequence-experiment-manifest.v2"
)
SEQUENCE_EXPERIMENT_LIBRARY_SCHEMA_VERSION = (
    "sequence-experiment-library.v2"
)
SEQUENCE_EXPERIMENT_LIBRARY_JSON_ROLE = "sequence_experiment_library"
SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF = (
    "experiments/sequence_experiments.v2.json"
)
SEQUENCE_EXPERIMENT_LIBRARY_MAX_ITEMS = 128
SEQUENCE_EXPERIMENT_MANIFEST_MAX_BYTES = 64 * 1024
SEQUENCE_EXPERIMENT_LIBRARY_MAX_BYTES = 4 * 1024 * 1024

_MAX_OUTPUT_CONTRACTS = 64
_MAX_EXTERNAL_REFS = 32


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _digest(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _text(
    name: str,
    value: object,
    *,
    required: bool = True,
    max_length: int = 512,
) -> str:
    normalized = str(value or "").strip()
    if required and not normalized:
        raise ValueError(f"{name} must not be empty.")
    if len(normalized) > max_length:
        raise ValueError(f"{name} exceeds its bounded contract.")
    return normalized


def _exact_keys(
    value: Mapping[str, Any],
    expected: set[str],
    *,
    contract: str,
) -> None:
    actual = {str(key) for key in value}
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        details = []
        if missing:
            details.append("missing=" + ",".join(missing))
        if extra:
            details.append("extra=" + ",".join(extra))
        raise ValueError(
            f"{contract} keys do not match the versioned contract"
            + (f" ({'; '.join(details)})" if details else "")
            + "."
        )


def _mapping(name: str, value: object) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping.")
    return value


def _refs(name: str, values: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    normalized = tuple(
        dict.fromkeys(
            _text(name, item, max_length=1024)
            for item in tuple(values or ())
        )
    )
    if len(normalized) > _MAX_EXTERNAL_REFS:
        raise ValueError(f"{name} exceeds its bounded contract.")
    return normalized


def _require_sha256(name: str, value: object) -> str:
    normalized = _text(name, value, max_length=64).lower()
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef" for character in normalized
    ):
        raise ValueError(f"{name} must be a lowercase sha256 digest.")
    return normalized


def _require_aware_timestamp(value: object) -> str:
    normalized = _text("created_at", value, max_length=64)
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("created_at must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("created_at must include a timezone.")
    return normalized


@dataclass(frozen=True, slots=True)
class SequenceExperimentRunRef:
    """Reproducibility identity for one immutable ADR-017 run."""

    run_id: str
    processor_id: str
    input_snapshot_hash: str
    config_hash: str
    recipe_hash: str
    implementation_id: str
    runtime_id: str
    authored_recipe_digest: str = ""
    compiled_plan_digest: str = ""
    status: str = "completed"

    def __post_init__(self) -> None:
        for name in (
            "run_id",
            "processor_id",
            "input_snapshot_hash",
            "config_hash",
            "recipe_hash",
        ):
            object.__setattr__(
                self,
                name,
                _text(name, getattr(self, name), max_length=1024),
            )
        for name in (
            "implementation_id",
            "runtime_id",
            "authored_recipe_digest",
            "compiled_plan_digest",
        ):
            object.__setattr__(
                self,
                name,
                _text(
                    name,
                    getattr(self, name),
                    required=False,
                    max_length=1024,
                ),
            )
        status = _text("status", self.status, max_length=32)
        if status != "completed":
            raise ValueError(
                "A durable Sequence experiment may reference only completed "
                "runs."
            )
        object.__setattr__(self, "status", status)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "processor_id": self.processor_id,
            "input_snapshot_hash": self.input_snapshot_hash,
            "config_hash": self.config_hash,
            "recipe_hash": self.recipe_hash,
            "implementation_id": self.implementation_id,
            "runtime_id": self.runtime_id,
            "authored_recipe_digest": self.authored_recipe_digest,
            "compiled_plan_digest": self.compiled_plan_digest,
            "status": self.status,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "SequenceExperimentRunRef":
        payload = _mapping("experiment run ref", value)
        _exact_keys(
            payload,
            {
                "run_id",
                "processor_id",
                "input_snapshot_hash",
                "config_hash",
                "recipe_hash",
                "implementation_id",
                "runtime_id",
                "authored_recipe_digest",
                "compiled_plan_digest",
                "status",
            },
            contract="SequenceExperimentRunRef",
        )
        return cls(**{key: payload[key] for key in payload})


@dataclass(frozen=True, slots=True)
class SequenceExperimentOutputContractRef:
    """Digest and identity of one exact persisted output schema."""

    output_kind: str
    schema_version: str
    schema_digest: str
    alignment: str
    coordinate_space: str
    clock_domain: str
    presentation_kinds: tuple[str, ...]

    def __post_init__(self) -> None:
        for name in (
            "output_kind",
            "schema_version",
            "alignment",
            "coordinate_space",
            "clock_domain",
        ):
            object.__setattr__(
                self,
                name,
                _text(name, getattr(self, name), max_length=256),
            )
        object.__setattr__(
            self,
            "schema_digest",
            _require_sha256("schema_digest", self.schema_digest),
        )
        kinds = tuple(
            dict.fromkeys(
                _text("presentation_kind", item, max_length=64)
                for item in tuple(self.presentation_kinds or ())
            )
        )
        if not kinds:
            raise ValueError("presentation_kinds must not be empty.")
        if len(kinds) > 8:
            raise ValueError("presentation_kinds exceeds its bounded contract.")
        object.__setattr__(self, "presentation_kinds", kinds)

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_kind": self.output_kind,
            "schema_version": self.schema_version,
            "schema_digest": self.schema_digest,
            "alignment": self.alignment,
            "coordinate_space": self.coordinate_space,
            "clock_domain": self.clock_domain,
            "presentation_kinds": list(self.presentation_kinds),
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "SequenceExperimentOutputContractRef":
        payload = _mapping("experiment output contract", value)
        _exact_keys(
            payload,
            {
                "output_kind",
                "schema_version",
                "schema_digest",
                "alignment",
                "coordinate_space",
                "clock_domain",
                "presentation_kinds",
            },
            contract="SequenceExperimentOutputContractRef",
        )
        raw_kinds = payload["presentation_kinds"]
        if not isinstance(raw_kinds, list):
            raise TypeError("presentation_kinds must be a list.")
        return cls(
            output_kind=payload["output_kind"],
            schema_version=payload["schema_version"],
            schema_digest=payload["schema_digest"],
            alignment=payload["alignment"],
            coordinate_space=payload["coordinate_space"],
            clock_domain=payload["clock_domain"],
            presentation_kinds=tuple(raw_kinds),
        )


@dataclass(frozen=True, slots=True)
class SequenceExperimentSelectionRef:
    """Exact typed frame/pair/window evidence selected for the manifest."""

    input_kind: str
    start_frame: int
    end_frame: int
    anchor_frame: int
    output_kind: str
    view_kind: str
    output_schema_digest: str

    def __post_init__(self) -> None:
        input_kind = _text("input_kind", self.input_kind, max_length=32)
        if input_kind not in {"frame", "pair", "window"}:
            raise ValueError(
                "A durable Sequence experiment selection must be a typed "
                "frame, pair or bounded window."
            )
        if any(
            isinstance(value, bool) or not isinstance(value, int)
            for value in (
                self.start_frame,
                self.end_frame,
                self.anchor_frame,
            )
        ):
            raise TypeError("Experiment frame indices must be integers.")
        start = self.start_frame
        end = self.end_frame
        anchor = self.anchor_frame
        if start < 0 or end < start or not start <= anchor <= end:
            raise ValueError("Experiment selection frame bounds are invalid.")
        if input_kind == "pair" and start >= end:
            raise ValueError("A pair selection requires two ordered frames.")
        if input_kind == "frame" and not start == end == anchor:
            raise ValueError("A frame selection requires one exact frame.")
        object.__setattr__(self, "input_kind", input_kind)
        object.__setattr__(self, "start_frame", start)
        object.__setattr__(self, "end_frame", end)
        object.__setattr__(self, "anchor_frame", anchor)
        object.__setattr__(
            self,
            "output_kind",
            _text("output_kind", self.output_kind, max_length=256),
        )
        object.__setattr__(
            self,
            "view_kind",
            _text("view_kind", self.view_kind, max_length=64),
        )
        object.__setattr__(
            self,
            "output_schema_digest",
            _require_sha256(
                "output_schema_digest",
                self.output_schema_digest,
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_kind": self.input_kind,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "anchor_frame": self.anchor_frame,
            "output_kind": self.output_kind,
            "view_kind": self.view_kind,
            "output_schema_digest": self.output_schema_digest,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "SequenceExperimentSelectionRef":
        payload = _mapping("experiment selection", value)
        _exact_keys(
            payload,
            {
                "input_kind",
                "start_frame",
                "end_frame",
                "anchor_frame",
                "output_kind",
                "view_kind",
                "output_schema_digest",
            },
            contract="SequenceExperimentSelectionRef",
        )
        for name in ("start_frame", "end_frame", "anchor_frame"):
            if isinstance(payload[name], bool) or not isinstance(
                payload[name],
                int,
            ):
                raise TypeError(f"{name} must be an integer.")
        return cls(**{key: payload[key] for key in payload})


@dataclass(frozen=True, slots=True)
class SequenceExperimentManifest:
    """Content-addressed exploratory comparison; never qualification truth."""

    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    created_at: str
    baseline: SequenceExperimentRunRef
    candidate: SequenceExperimentRunRef
    selected_input: SequenceExperimentSelectionRef
    output_contracts: tuple[SequenceExperimentOutputContractRef, ...]
    evaluation_protocol_ref: str = ""
    dataset_slice_refs: tuple[str, ...] = ()
    metric_artifact_refs: tuple[str, ...] = ()
    qualification_record_ref: str = ""
    classification: str = "exploratory"
    qualification_status: str = "not_evaluated"
    comparison_schema_version: str = SEQUENCE_COMPARISON_SCHEMA_VERSION
    sample_comparison_schema_version: str = (
        SEQUENCE_SAMPLE_COMPARISON_SCHEMA_VERSION
    )
    experiment_id: str = ""
    schema_version: str = SEQUENCE_EXPERIMENT_MANIFEST_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != SEQUENCE_EXPERIMENT_MANIFEST_SCHEMA_VERSION:
            raise ValueError("Unsupported Sequence experiment manifest schema.")
        project_ref = _text(
            "project_ref",
            self.project_ref,
            max_length=2048,
        )
        timeline_id = _text(
            "timeline_id",
            self.timeline_id,
            max_length=512,
        )
        if (
            isinstance(self.project_revision, bool)
            or isinstance(self.timeline_revision, bool)
        ):
            raise TypeError("Experiment revisions must be integers.")
        project_revision = int(self.project_revision)
        timeline_revision = int(self.timeline_revision)
        if project_revision < 0 or timeline_revision < 0:
            raise ValueError("Experiment revisions must be non-negative.")
        if not isinstance(self.baseline, SequenceExperimentRunRef):
            raise TypeError("baseline must be a SequenceExperimentRunRef.")
        if not isinstance(self.candidate, SequenceExperimentRunRef):
            raise TypeError("candidate must be a SequenceExperimentRunRef.")
        if self.baseline.run_id == self.candidate.run_id:
            raise ValueError("Experiment baseline and candidate must differ.")
        if (
            self.baseline.input_snapshot_hash
            != self.candidate.input_snapshot_hash
        ):
            raise ValueError(
                "Experiment runs must reference the same frozen input."
            )
        if not isinstance(
            self.selected_input,
            SequenceExperimentSelectionRef,
        ):
            raise TypeError(
                "selected_input must be a SequenceExperimentSelectionRef."
            )
        contracts = tuple(self.output_contracts or ())
        if not contracts or len(contracts) > _MAX_OUTPUT_CONTRACTS:
            raise ValueError(
                "output_contracts must contain a bounded non-empty set."
            )
        if any(
            not isinstance(item, SequenceExperimentOutputContractRef)
            for item in contracts
        ):
            raise TypeError(
                "output_contracts must contain typed contract refs."
            )
        kinds = tuple(item.output_kind for item in contracts)
        if len(kinds) != len(set(kinds)):
            raise ValueError("output_contracts contains duplicate output kinds.")
        selected_contract = next(
            (
                item
                for item in contracts
                if item.output_kind == self.selected_input.output_kind
            ),
            None,
        )
        if (
            selected_contract is None
            or selected_contract.schema_digest
            != self.selected_input.output_schema_digest
        ):
            raise ValueError(
                "Selected input does not reference an exact output contract."
            )
        classification = _text(
            "classification",
            self.classification,
            max_length=32,
        )
        if classification != "exploratory":
            raise ValueError(
                "Sequence experiment manifests are exploratory artifacts."
            )
        qualification_record_ref = _text(
            "qualification_record_ref",
            self.qualification_record_ref,
            required=False,
            max_length=1024,
        )
        qualification_status = _text(
            "qualification_status",
            self.qualification_status,
            max_length=64,
        )
        expected_qualification_status = (
            "external_record_linked"
            if qualification_record_ref
            else "not_evaluated"
        )
        if qualification_status != expected_qualification_status:
            raise ValueError(
                "qualification_status must not imply a qualification verdict."
            )
        if (
            self.comparison_schema_version
            != SEQUENCE_COMPARISON_SCHEMA_VERSION
            or self.sample_comparison_schema_version
            != SEQUENCE_SAMPLE_COMPARISON_SCHEMA_VERSION
        ):
            raise ValueError(
                "Experiment comparison contract versions are unsupported."
            )
        object.__setattr__(self, "project_ref", project_ref)
        object.__setattr__(self, "timeline_id", timeline_id)
        object.__setattr__(self, "project_revision", project_revision)
        object.__setattr__(self, "timeline_revision", timeline_revision)
        object.__setattr__(
            self,
            "created_at",
            _require_aware_timestamp(self.created_at),
        )
        object.__setattr__(self, "output_contracts", contracts)
        object.__setattr__(
            self,
            "evaluation_protocol_ref",
            _text(
                "evaluation_protocol_ref",
                self.evaluation_protocol_ref,
                required=False,
                max_length=1024,
            ),
        )
        object.__setattr__(
            self,
            "dataset_slice_refs",
            _refs("dataset_slice_ref", self.dataset_slice_refs),
        )
        object.__setattr__(
            self,
            "metric_artifact_refs",
            _refs("metric_artifact_ref", self.metric_artifact_refs),
        )
        object.__setattr__(
            self,
            "qualification_record_ref",
            qualification_record_ref,
        )
        object.__setattr__(self, "classification", classification)
        object.__setattr__(
            self,
            "qualification_status",
            qualification_status,
        )
        expected_id = "seqexp_" + _digest(self._identity_payload())
        supplied_id = _text(
            "experiment_id",
            self.experiment_id,
            required=False,
            max_length=72,
        )
        if supplied_id and supplied_id != expected_id:
            raise ValueError("Sequence experiment identity digest mismatch.")
        object.__setattr__(self, "experiment_id", expected_id)
        if len(_canonical_bytes(self.to_dict())) > (
            SEQUENCE_EXPERIMENT_MANIFEST_MAX_BYTES
        ):
            raise ValueError(
                "Sequence experiment manifest exceeds its byte budget."
            )

    def _identity_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project_ref": self.project_ref,
            "project_revision": self.project_revision,
            "timeline_id": self.timeline_id,
            "timeline_revision": self.timeline_revision,
            "baseline": self.baseline.to_dict(),
            "candidate": self.candidate.to_dict(),
            "selected_input": self.selected_input.to_dict(),
            "output_contracts": [
                item.to_dict() for item in self.output_contracts
            ],
            "evaluation_protocol_ref": self.evaluation_protocol_ref,
            "dataset_slice_refs": list(self.dataset_slice_refs),
            "metric_artifact_refs": list(self.metric_artifact_refs),
            "qualification_record_ref": self.qualification_record_ref,
            "classification": self.classification,
            "qualification_status": self.qualification_status,
            "comparison_schema_version": self.comparison_schema_version,
            "sample_comparison_schema_version": (
                self.sample_comparison_schema_version
            ),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "created_at": self.created_at,
            **self._identity_payload(),
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "SequenceExperimentManifest":
        payload = _mapping("Sequence experiment manifest", value)
        _exact_keys(
            payload,
            {
                "schema_version",
                "experiment_id",
                "created_at",
                "project_ref",
                "project_revision",
                "timeline_id",
                "timeline_revision",
                "baseline",
                "candidate",
                "selected_input",
                "output_contracts",
                "evaluation_protocol_ref",
                "dataset_slice_refs",
                "metric_artifact_refs",
                "qualification_record_ref",
                "classification",
                "qualification_status",
                "comparison_schema_version",
                "sample_comparison_schema_version",
            },
            contract="SequenceExperimentManifest",
        )
        for name in ("project_revision", "timeline_revision"):
            if isinstance(payload[name], bool) or not isinstance(
                payload[name],
                int,
            ):
                raise TypeError(f"{name} must be an integer.")
        raw_outputs = payload["output_contracts"]
        raw_dataset_refs = payload["dataset_slice_refs"]
        raw_metric_refs = payload["metric_artifact_refs"]
        if not isinstance(raw_outputs, list):
            raise TypeError("output_contracts must be a list.")
        if not isinstance(raw_dataset_refs, list):
            raise TypeError("dataset_slice_refs must be a list.")
        if not isinstance(raw_metric_refs, list):
            raise TypeError("metric_artifact_refs must be a list.")
        return cls(
            project_ref=payload["project_ref"],
            project_revision=payload["project_revision"],
            timeline_id=payload["timeline_id"],
            timeline_revision=payload["timeline_revision"],
            created_at=payload["created_at"],
            baseline=SequenceExperimentRunRef.from_mapping(
                _mapping("baseline", payload["baseline"])
            ),
            candidate=SequenceExperimentRunRef.from_mapping(
                _mapping("candidate", payload["candidate"])
            ),
            selected_input=SequenceExperimentSelectionRef.from_mapping(
                _mapping("selected_input", payload["selected_input"])
            ),
            output_contracts=tuple(
                SequenceExperimentOutputContractRef.from_mapping(
                    _mapping("output contract", item)
                )
                for item in raw_outputs
            ),
            evaluation_protocol_ref=payload["evaluation_protocol_ref"],
            dataset_slice_refs=tuple(raw_dataset_refs),
            metric_artifact_refs=tuple(raw_metric_refs),
            qualification_record_ref=payload["qualification_record_ref"],
            classification=payload["classification"],
            qualification_status=payload["qualification_status"],
            comparison_schema_version=payload[
                "comparison_schema_version"
            ],
            sample_comparison_schema_version=payload[
                "sample_comparison_schema_version"
            ],
            experiment_id=payload["experiment_id"],
            schema_version=payload["schema_version"],
        )


@dataclass(frozen=True, slots=True)
class SequenceExperimentLibrary:
    """One bounded project artifact containing immutable experiment manifests."""

    project_id: str
    revision: int = 0
    experiments: tuple[SequenceExperimentManifest, ...] = ()
    schema_version: str = SEQUENCE_EXPERIMENT_LIBRARY_SCHEMA_VERSION
    json_role: str = SEQUENCE_EXPERIMENT_LIBRARY_JSON_ROLE

    def __post_init__(self) -> None:
        if self.schema_version != SEQUENCE_EXPERIMENT_LIBRARY_SCHEMA_VERSION:
            raise ValueError("Unsupported Sequence experiment library schema.")
        if self.json_role != SEQUENCE_EXPERIMENT_LIBRARY_JSON_ROLE:
            raise ValueError("Unexpected Sequence experiment library json_role.")
        project_id = _text("project_id", self.project_id, max_length=128)
        if isinstance(self.revision, bool) or not isinstance(
            self.revision,
            int,
        ):
            raise TypeError("Sequence experiment library revision must be int.")
        if self.revision < 0:
            raise ValueError(
                "Sequence experiment library revision must be non-negative."
            )
        experiments = tuple(self.experiments or ())
        if len(experiments) > SEQUENCE_EXPERIMENT_LIBRARY_MAX_ITEMS:
            raise ValueError(
                "Sequence experiment library exceeds its bounded contract."
            )
        if any(
            not isinstance(item, SequenceExperimentManifest)
            for item in experiments
        ):
            raise TypeError(
                "experiments must contain SequenceExperimentManifest values."
            )
        identifiers = tuple(item.experiment_id for item in experiments)
        if len(identifiers) != len(set(identifiers)):
            raise ValueError(
                "Sequence experiment library contains duplicate identities."
            )
        object.__setattr__(self, "project_id", project_id)
        object.__setattr__(self, "experiments", experiments)
        if len(_canonical_bytes(self._content_payload())) > (
            SEQUENCE_EXPERIMENT_LIBRARY_MAX_BYTES
        ):
            raise ValueError(
                "Sequence experiment library exceeds its byte budget."
            )

    @property
    def content_digest(self) -> str:
        return _digest(self._content_payload())

    def _content_payload(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "revision": self.revision,
            "experiments": [
                item.to_dict() for item in self.experiments
            ],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._content_payload(),
            "content_digest": self.content_digest,
        }

    def with_manifest(
        self,
        manifest: SequenceExperimentManifest,
    ) -> "SequenceExperimentLibrary":
        if not isinstance(manifest, SequenceExperimentManifest):
            raise TypeError("manifest must be a SequenceExperimentManifest.")
        existing = next(
            (
                item
                for item in self.experiments
                if item.experiment_id == manifest.experiment_id
            ),
            None,
        )
        if existing is not None:
            if existing._identity_payload() != manifest._identity_payload():
                raise ValueError("Sequence experiment identity collision.")
            return self
        if len(self.experiments) >= SEQUENCE_EXPERIMENT_LIBRARY_MAX_ITEMS:
            raise ValueError(
                "Sequence experiment library is full; no record was evicted."
            )
        return SequenceExperimentLibrary(
            project_id=self.project_id,
            revision=self.revision + 1,
            experiments=(*self.experiments, manifest),
        )

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "SequenceExperimentLibrary":
        payload = _mapping("Sequence experiment library", value)
        _exact_keys(
            payload,
            {
                "json_role",
                "schema_version",
                "project_id",
                "revision",
                "experiments",
                "content_digest",
            },
            contract="SequenceExperimentLibrary",
        )
        if isinstance(payload["revision"], bool) or not isinstance(
            payload["revision"],
            int,
        ):
            raise TypeError("revision must be an integer.")
        raw_experiments = payload["experiments"]
        if not isinstance(raw_experiments, list):
            raise TypeError("experiments must be a list.")
        library = cls(
            project_id=payload["project_id"],
            revision=payload["revision"],
            experiments=tuple(
                SequenceExperimentManifest.from_mapping(
                    _mapping("experiment", item)
                )
                for item in raw_experiments
            ),
            schema_version=payload["schema_version"],
            json_role=payload["json_role"],
        )
        supplied_digest = _require_sha256(
            "content_digest",
            payload["content_digest"],
        )
        if supplied_digest != library.content_digest:
            raise ValueError(
                "Sequence experiment library content digest mismatch."
            )
        return library


@dataclass(frozen=True, slots=True)
class SequenceExperimentLibrarySnapshot:
    """Fail-closed workspace projection of the project-owned artifact."""

    status: SequencePresentationStatus
    experiments: tuple[SequenceExperimentManifest, ...] = ()
    artifact_ref: str = ""
    content_hash: str = ""
    issue_codes: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.status, SequencePresentationStatus):
            raise TypeError("status must be a SequencePresentationStatus.")
        experiments = tuple(self.experiments or ())
        if len(experiments) > SEQUENCE_EXPERIMENT_LIBRARY_MAX_ITEMS or any(
            not isinstance(item, SequenceExperimentManifest)
            for item in experiments
        ):
            raise ValueError("Invalid bounded experiment snapshot.")
        issue_codes = tuple(
            dict.fromkeys(
                _text("issue_code", item, max_length=128)
                for item in tuple(self.issue_codes or ())
            )
        )
        if len(issue_codes) > 32:
            raise ValueError("Experiment snapshot issue budget exceeded.")
        content_hash = _text(
            "content_hash",
            self.content_hash,
            required=False,
            max_length=64,
        )
        if content_hash:
            content_hash = _require_sha256("content_hash", content_hash)
        object.__setattr__(self, "experiments", experiments)
        object.__setattr__(
            self,
            "artifact_ref",
            _text(
                "artifact_ref",
                self.artifact_ref,
                required=False,
                max_length=1024,
            ),
        )
        object.__setattr__(self, "content_hash", content_hash)
        object.__setattr__(self, "issue_codes", issue_codes)
        object.__setattr__(
            self,
            "message",
            _text(
                "message",
                self.message,
                required=False,
                max_length=512,
            ),
        )


__all__ = [
    "SEQUENCE_EXPERIMENT_LIBRARY_ARTIFACT_REF",
    "SEQUENCE_EXPERIMENT_LIBRARY_JSON_ROLE",
    "SEQUENCE_EXPERIMENT_LIBRARY_MAX_BYTES",
    "SEQUENCE_EXPERIMENT_LIBRARY_MAX_ITEMS",
    "SEQUENCE_EXPERIMENT_LIBRARY_SCHEMA_VERSION",
    "SEQUENCE_EXPERIMENT_MANIFEST_MAX_BYTES",
    "SEQUENCE_EXPERIMENT_MANIFEST_SCHEMA_VERSION",
    "SequenceExperimentLibrary",
    "SequenceExperimentLibrarySnapshot",
    "SequenceExperimentManifest",
    "SequenceExperimentOutputContractRef",
    "SequenceExperimentRunRef",
    "SequenceExperimentSelectionRef",
]
