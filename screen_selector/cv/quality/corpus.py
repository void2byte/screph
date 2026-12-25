"""Versioned corpus identity and strict explicit-path reading for Plan 40B."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping, Protocol


CV_QUALITY_CORPUS_SCHEMA_VERSION = 1
CV_QUALITY_CORPUS_JSON_ROLE = "screph_cv_quality_corpus_manifest"
CV_QUALITY_CORPUS_MAX_BYTES = 1024 * 1024

_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_CORPUS_REF_RE = re.compile(r"cvqc:sha256:[0-9a-f]{64}\Z")


class CVQualityCorpusPrivacyClass(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    RESTRICTED = "restricted"


class CVQualityCorpusReadStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


class CVQualityCorpusArtifactStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


def _text(value: object, field_name: str, *, max_length: int = 1024) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required.")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _refs(
    values: object,
    field_name: str,
    *,
    max_items: int = 4096,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{field_name} must be a sequence.")
    normalized = tuple(
        dict.fromkeys(
            _text(item, f"{field_name} item")
            for item in tuple(values or ())
        )
    )
    if not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    if len(normalized) > max_items:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _digest(value: object, field_name: str) -> str:
    normalized = _text(value, field_name).lower()
    if not _DIGEST_RE.fullmatch(normalized):
        raise ValueError(
            f"{field_name} must use sha256:<64 lowercase hex>."
        )
    return normalized


def normalize_quality_corpus_ref(value: object) -> str:
    normalized = _text(value, "corpus_ref").lower()
    if not _CORPUS_REF_RE.fullmatch(normalized):
        raise ValueError(
            "corpus_ref must use cvqc:sha256:<64 lowercase hex>."
        )
    return normalized


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _exact_mapping(
    value: Mapping[str, Any],
    expected: set[str],
    field_name: str,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be a mapping.")
    payload = dict(value)
    if set(payload) != expected:
        raise ValueError(f"{field_name} keys do not match its contract.")
    return payload


@dataclass(frozen=True, slots=True)
class CVQualityCorpusCase:
    case_ref: str
    source_artifact_ref: str
    source_digest: str
    ground_truth_artifact_ref: str
    ground_truth_digest: str
    slice_refs: tuple[str, ...]
    annotation_revision_ref: str

    def __post_init__(self) -> None:
        for name in (
            "case_ref",
            "source_artifact_ref",
            "ground_truth_artifact_ref",
            "annotation_revision_ref",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        object.__setattr__(
            self,
            "source_digest",
            _digest(self.source_digest, "source_digest"),
        )
        object.__setattr__(
            self,
            "ground_truth_digest",
            _digest(self.ground_truth_digest, "ground_truth_digest"),
        )
        object.__setattr__(
            self,
            "slice_refs",
            _refs(self.slice_refs, "slice_refs", max_items=64),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_ref": self.case_ref,
            "source_artifact_ref": self.source_artifact_ref,
            "source_digest": self.source_digest,
            "ground_truth_artifact_ref": self.ground_truth_artifact_ref,
            "ground_truth_digest": self.ground_truth_digest,
            "slice_refs": list(self.slice_refs),
            "annotation_revision_ref": self.annotation_revision_ref,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityCorpusCase":
        payload = _exact_mapping(
            value,
            {
                "case_ref",
                "source_artifact_ref",
                "source_digest",
                "ground_truth_artifact_ref",
                "ground_truth_digest",
                "slice_refs",
                "annotation_revision_ref",
            },
            "corpus case",
        )
        if not isinstance(payload["slice_refs"], list):
            raise TypeError("slice_refs must be a list.")
        return cls(
            case_ref=payload["case_ref"],
            source_artifact_ref=payload["source_artifact_ref"],
            source_digest=payload["source_digest"],
            ground_truth_artifact_ref=payload["ground_truth_artifact_ref"],
            ground_truth_digest=payload["ground_truth_digest"],
            slice_refs=tuple(payload["slice_refs"]),
            annotation_revision_ref=payload["annotation_revision_ref"],
        )


@dataclass(frozen=True, slots=True)
class CVQualityCorpusManifest:
    dataset_revision_ref: str
    annotation_guide_ref: str
    license_refs: tuple[str, ...]
    privacy_classification: CVQualityCorpusPrivacyClass
    cases: tuple[CVQualityCorpusCase, ...]
    corpus_ref: str = ""
    schema_version: int = CV_QUALITY_CORPUS_SCHEMA_VERSION
    json_role: str = CV_QUALITY_CORPUS_JSON_ROLE

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or self.schema_version != CV_QUALITY_CORPUS_SCHEMA_VERSION
            or self.json_role != CV_QUALITY_CORPUS_JSON_ROLE
        ):
            raise ValueError("unsupported quality corpus schema.")
        object.__setattr__(
            self,
            "dataset_revision_ref",
            _text(self.dataset_revision_ref, "dataset_revision_ref"),
        )
        object.__setattr__(
            self,
            "annotation_guide_ref",
            _text(self.annotation_guide_ref, "annotation_guide_ref"),
        )
        object.__setattr__(
            self,
            "license_refs",
            _refs(self.license_refs, "license_refs", max_items=64),
        )
        privacy = (
            self.privacy_classification
            if isinstance(
                self.privacy_classification,
                CVQualityCorpusPrivacyClass,
            )
            else CVQualityCorpusPrivacyClass(
                str(self.privacy_classification)
            )
        )
        cases = tuple(self.cases or ())
        if not cases or len(cases) > 4096:
            raise ValueError("corpus cases must be bounded and non-empty.")
        if any(not isinstance(item, CVQualityCorpusCase) for item in cases):
            raise TypeError("cases must contain typed corpus cases.")
        case_refs = tuple(item.case_ref for item in cases)
        if len(case_refs) != len(set(case_refs)):
            raise ValueError("corpus contains duplicate case refs.")
        object.__setattr__(self, "privacy_classification", privacy)
        object.__setattr__(self, "cases", cases)
        expected_ref = (
            "cvqc:sha256:"
            + hashlib.sha256(
                _canonical_bytes(self._content_payload())
            ).hexdigest()
        )
        supplied_ref = str(self.corpus_ref or "").strip().lower()
        if supplied_ref and supplied_ref != expected_ref:
            raise ValueError("quality corpus digest mismatch.")
        object.__setattr__(self, "corpus_ref", expected_ref)
        if len(canonical_quality_corpus_bytes(self)) > (
            CV_QUALITY_CORPUS_MAX_BYTES
        ):
            raise ValueError("quality corpus manifest exceeds its byte budget.")

    def _content_payload(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "dataset_revision_ref": self.dataset_revision_ref,
            "annotation_guide_ref": self.annotation_guide_ref,
            "license_refs": list(self.license_refs),
            "privacy_classification": self.privacy_classification.value,
            "cases": [item.to_dict() for item in self.cases],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._content_payload(),
            "corpus_ref": self.corpus_ref,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityCorpusManifest":
        payload = _exact_mapping(
            value,
            {
                "json_role",
                "schema_version",
                "corpus_ref",
                "dataset_revision_ref",
                "annotation_guide_ref",
                "license_refs",
                "privacy_classification",
                "cases",
            },
            "corpus manifest",
        )
        if not isinstance(payload["license_refs"], list) or not isinstance(
            payload["cases"],
            list,
        ):
            raise TypeError("corpus manifest refs/cases must be lists.")
        return cls(
            dataset_revision_ref=payload["dataset_revision_ref"],
            annotation_guide_ref=payload["annotation_guide_ref"],
            license_refs=tuple(payload["license_refs"]),
            privacy_classification=payload["privacy_classification"],
            cases=tuple(
                CVQualityCorpusCase.from_mapping(item)
                for item in payload["cases"]
            ),
            corpus_ref=payload["corpus_ref"],
            schema_version=payload["schema_version"],
            json_role=payload["json_role"],
        )


def canonical_quality_corpus_bytes(
    manifest: CVQualityCorpusManifest | Mapping[str, Any],
) -> bytes:
    normalized = (
        manifest
        if isinstance(manifest, CVQualityCorpusManifest)
        else CVQualityCorpusManifest.from_mapping(manifest)
    )
    return _canonical_bytes(normalized.to_dict())


def decode_quality_corpus_bytes(raw: bytes) -> CVQualityCorpusManifest:
    encoded = bytes(raw or b"")
    if not encoded or len(encoded) > CV_QUALITY_CORPUS_MAX_BYTES:
        raise ValueError("quality corpus bytes violate their bounded contract.")
    try:
        payload = json.loads(encoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("quality corpus bytes are not valid UTF-8 JSON.") from exc
    if not isinstance(payload, Mapping):
        raise TypeError("quality corpus JSON must contain an object.")
    return CVQualityCorpusManifest.from_mapping(payload)


@dataclass(frozen=True, slots=True)
class CVQualityCorpusReadResult:
    status: CVQualityCorpusReadStatus
    requested_ref: str
    manifest: CVQualityCorpusManifest | None = None
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, CVQualityCorpusReadStatus)
            else CVQualityCorpusReadStatus(str(self.status))
        )
        requested_ref = normalize_quality_corpus_ref(self.requested_ref)
        issues = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        if status is CVQualityCorpusReadStatus.AVAILABLE:
            if (
                not isinstance(self.manifest, CVQualityCorpusManifest)
                or self.manifest.corpus_ref != requested_ref
                or issues
            ):
                raise ValueError(
                    "available corpus read must contain the exact manifest."
                )
        elif self.manifest is not None or not issues:
            raise ValueError(
                "unavailable/failed corpus read requires issue_codes."
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "requested_ref", requested_ref)
        object.__setattr__(self, "issue_codes", issues)


class CVQualityCorpusReader(Protocol):
    def read_quality_corpus(
        self,
        corpus_ref: str,
    ) -> CVQualityCorpusReadResult: ...


@dataclass(frozen=True, slots=True)
class CVQualityCorpusArtifactVerification:
    status: CVQualityCorpusArtifactStatus
    artifact_ref: str
    expected_digest: str
    actual_digest: str = ""
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, CVQualityCorpusArtifactStatus)
            else CVQualityCorpusArtifactStatus(str(self.status))
        )
        artifact_ref = _text(self.artifact_ref, "artifact_ref")
        expected = _digest(self.expected_digest, "expected_digest")
        actual = str(self.actual_digest or "").strip().lower()
        if actual:
            actual = _digest(actual, "actual_digest")
        issues = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        if status is CVQualityCorpusArtifactStatus.AVAILABLE:
            if actual != expected or issues:
                raise ValueError(
                    "available artifact verification needs matching digest."
                )
        elif not issues:
            raise ValueError(
                "unavailable/failed artifact verification needs issues."
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "artifact_ref", artifact_ref)
        object.__setattr__(self, "expected_digest", expected)
        object.__setattr__(self, "actual_digest", actual)
        object.__setattr__(self, "issue_codes", issues)


class CVQualityCorpusArtifactVerifier(Protocol):
    def verify_quality_corpus_artifact(
        self,
        artifact_ref: str,
        expected_digest: str,
    ) -> CVQualityCorpusArtifactVerification: ...


@dataclass(frozen=True, slots=True)
class DirectoryQualityCorpusArtifactVerifier:
    """Streaming verifier bound to one explicit corpus artifact root."""

    root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root).resolve())

    def verify_quality_corpus_artifact(
        self,
        artifact_ref: str,
        expected_digest: str,
    ) -> CVQualityCorpusArtifactVerification:
        normalized_ref = _text(artifact_ref, "artifact_ref")
        expected = _digest(expected_digest, "expected_digest")
        raw_path = Path(normalized_ref)
        if raw_path.is_absolute() or ".." in raw_path.parts:
            return CVQualityCorpusArtifactVerification(
                status=CVQualityCorpusArtifactStatus.FAILED,
                artifact_ref=normalized_ref,
                expected_digest=expected,
                issue_codes=("quality.corpus_artifact_ref_invalid",),
            )
        try:
            path = (self.root / raw_path).resolve()
            path.relative_to(self.root)
        except (OSError, ValueError):
            return CVQualityCorpusArtifactVerification(
                status=CVQualityCorpusArtifactStatus.FAILED,
                artifact_ref=normalized_ref,
                expected_digest=expected,
                issue_codes=("quality.corpus_artifact_ref_invalid",),
            )
        try:
            if not path.exists():
                return CVQualityCorpusArtifactVerification(
                    status=CVQualityCorpusArtifactStatus.UNAVAILABLE,
                    artifact_ref=normalized_ref,
                    expected_digest=expected,
                    issue_codes=("quality.corpus_artifact_unavailable",),
                )
            if not path.is_file():
                return CVQualityCorpusArtifactVerification(
                    status=CVQualityCorpusArtifactStatus.FAILED,
                    artifact_ref=normalized_ref,
                    expected_digest=expected,
                    issue_codes=("quality.corpus_artifact_read_failed",),
                )
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
            actual = "sha256:" + digest.hexdigest()
            if actual != expected:
                return CVQualityCorpusArtifactVerification(
                    status=CVQualityCorpusArtifactStatus.FAILED,
                    artifact_ref=normalized_ref,
                    expected_digest=expected,
                    actual_digest=actual,
                    issue_codes=("quality.corpus_artifact_digest_mismatch",),
                )
            return CVQualityCorpusArtifactVerification(
                status=CVQualityCorpusArtifactStatus.AVAILABLE,
                artifact_ref=normalized_ref,
                expected_digest=expected,
                actual_digest=actual,
            )
        except OSError:
            return CVQualityCorpusArtifactVerification(
                status=CVQualityCorpusArtifactStatus.FAILED,
                artifact_ref=normalized_ref,
                expected_digest=expected,
                issue_codes=("quality.corpus_artifact_read_failed",),
            )


def read_quality_corpus_manifest_path(
    path: str | Path,
    *,
    expected_ref: str,
) -> CVQualityCorpusReadResult:
    requested_ref = normalize_quality_corpus_ref(expected_ref)
    target = Path(path)
    try:
        if not target.exists():
            return CVQualityCorpusReadResult(
                status=CVQualityCorpusReadStatus.UNAVAILABLE,
                requested_ref=requested_ref,
                issue_codes=("quality.corpus_manifest_unavailable",),
            )
        if not target.is_file() or target.stat().st_size > (
            CV_QUALITY_CORPUS_MAX_BYTES
        ):
            return CVQualityCorpusReadResult(
                status=CVQualityCorpusReadStatus.FAILED,
                requested_ref=requested_ref,
                issue_codes=("quality.corpus_manifest_integrity_failed",),
            )
        manifest = decode_quality_corpus_bytes(target.read_bytes())
        if manifest.corpus_ref != requested_ref:
            return CVQualityCorpusReadResult(
                status=CVQualityCorpusReadStatus.FAILED,
                requested_ref=requested_ref,
                issue_codes=("quality.corpus_ref_mismatch",),
            )
        return CVQualityCorpusReadResult(
            status=CVQualityCorpusReadStatus.AVAILABLE,
            requested_ref=requested_ref,
            manifest=manifest,
        )
    except OSError:
        return CVQualityCorpusReadResult(
            status=CVQualityCorpusReadStatus.FAILED,
            requested_ref=requested_ref,
            issue_codes=("quality.corpus_manifest_read_failed",),
        )
    except (TypeError, ValueError):
        return CVQualityCorpusReadResult(
            status=CVQualityCorpusReadStatus.FAILED,
            requested_ref=requested_ref,
            issue_codes=("quality.corpus_manifest_integrity_failed",),
        )


@dataclass(frozen=True, slots=True)
class SingleQualityCorpusManifestReader:
    corpus_ref: str
    path: Path

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "corpus_ref",
            normalize_quality_corpus_ref(self.corpus_ref),
        )
        object.__setattr__(self, "path", Path(self.path))

    def read_quality_corpus(
        self,
        corpus_ref: str,
    ) -> CVQualityCorpusReadResult:
        requested_ref = normalize_quality_corpus_ref(corpus_ref)
        if requested_ref != self.corpus_ref:
            return CVQualityCorpusReadResult(
                status=CVQualityCorpusReadStatus.UNAVAILABLE,
                requested_ref=requested_ref,
                issue_codes=("quality.corpus_not_bound",),
            )
        return read_quality_corpus_manifest_path(
            self.path,
            expected_ref=requested_ref,
        )


__all__ = [
    "CV_QUALITY_CORPUS_JSON_ROLE",
    "CV_QUALITY_CORPUS_MAX_BYTES",
    "CV_QUALITY_CORPUS_SCHEMA_VERSION",
    "CVQualityCorpusCase",
    "CVQualityCorpusArtifactStatus",
    "CVQualityCorpusArtifactVerification",
    "CVQualityCorpusArtifactVerifier",
    "CVQualityCorpusManifest",
    "CVQualityCorpusPrivacyClass",
    "CVQualityCorpusReadResult",
    "CVQualityCorpusReader",
    "CVQualityCorpusReadStatus",
    "SingleQualityCorpusManifestReader",
    "DirectoryQualityCorpusArtifactVerifier",
    "canonical_quality_corpus_bytes",
    "decode_quality_corpus_bytes",
    "normalize_quality_corpus_ref",
    "read_quality_corpus_manifest_path",
]
