"""Versioned links from draft samples to immutable source evidence."""

from __future__ import annotations

from dataclasses import dataclass

from project_core import ArtifactStore, validate_artifact_ref, validate_sha256_digest

from .image_draft import MediaSourceKind, require_stable_id

SOURCE_EVIDENCE_LINK_PREFIX = "screph-source-evidence.v1|"


class SourceEvidenceError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class SourceEvidenceLink:
    artifact_ref: str
    content_sha256: str
    entry_id: str
    split_group_id: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "artifact_ref",
            validate_artifact_ref(self.artifact_ref),
        )
        object.__setattr__(
            self,
            "content_sha256",
            validate_sha256_digest(self.content_sha256),
        )
        object.__setattr__(
            self,
            "entry_id",
            require_stable_id(self.entry_id, "entry_id"),
        )
        object.__setattr__(
            self,
            "split_group_id",
            require_stable_id(self.split_group_id, "split_group_id"),
        )

    def encode(self) -> str:
        return SOURCE_EVIDENCE_LINK_PREFIX + "|".join(
            (
                self.artifact_ref,
                self.content_sha256,
                self.entry_id,
                self.split_group_id,
            )
        )


def encode_source_evidence_link(
    artifact_ref: str,
    content_sha256: str,
    entry_id: str,
    split_group_id: str,
) -> str:
    return SourceEvidenceLink(
        artifact_ref=artifact_ref,
        content_sha256=content_sha256,
        entry_id=entry_id,
        split_group_id=split_group_id,
    ).encode()


def parse_source_evidence_link(source_ref: object) -> SourceEvidenceLink | None:
    if type(source_ref) is not str:
        raise TypeError("source_ref must be a string")
    if not source_ref.startswith(SOURCE_EVIDENCE_LINK_PREFIX):
        return None
    fields = source_ref.removeprefix(SOURCE_EVIDENCE_LINK_PREFIX).split("|")
    if len(fields) != 4 or any(not field for field in fields):
        raise ValueError("source evidence link is malformed")
    return SourceEvidenceLink(
        artifact_ref=fields[0],
        content_sha256=fields[1],
        entry_id=fields[2],
        split_group_id=fields[3],
    )


def require_import_source_ref(source_ref: object, field_name: str = "source_ref") -> str:
    """Accept a compact producer ID or a verified immutable evidence link."""

    if type(source_ref) is not str:
        raise TypeError(f"{field_name} must be a string")
    if source_ref.startswith(SOURCE_EVIDENCE_LINK_PREFIX):
        parse_source_evidence_link(source_ref)
        return source_ref
    return require_stable_id(source_ref, field_name)


def source_provenance_entry(
    *,
    sample_id: str,
    source_kind: MediaSourceKind | str,
    source_ref: str,
) -> dict[str, object]:
    """Project a sample source and expose paired evidence refs when present."""

    payload: dict[str, object] = {
        "sample_id": require_stable_id(sample_id, "sample_id"),
        "source_kind": MediaSourceKind(source_kind).value,
        "source_ref": source_ref,
    }
    evidence = parse_source_evidence_link(source_ref)
    if evidence is not None:
        payload.update(
            {
                "source_evidence_ref": evidence.artifact_ref,
                "source_evidence_digest": evidence.content_sha256,
                "source_evidence_entry_id": evidence.entry_id,
                "source_split_group_id": evidence.split_group_id,
            }
        )
    return payload


def verified_source_provenance_entry(
    artifacts: ArtifactStore,
    *,
    sample_id: str,
    source_kind: MediaSourceKind | str,
    source_ref: str,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, object]:
    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be an ArtifactStore")
    payload = source_provenance_entry(
        sample_id=sample_id,
        source_kind=source_kind,
        source_ref=source_ref,
    )
    evidence = parse_source_evidence_link(source_ref)
    resolved_kind = MediaSourceKind(source_kind)
    if resolved_kind is MediaSourceKind.SELECTOR and evidence is None:
        raise SourceEvidenceError(
            f"Selector sample has no immutable source evidence: {sample_id}"
        )
    if evidence is not None:
        if artifacts.current_digest(evidence.artifact_ref) != evidence.content_sha256:
            raise SourceEvidenceError(
                f"Source evidence is missing or changed: {evidence.artifact_ref}"
            )
        manifest = artifacts.load_json(evidence.artifact_ref)
        if resolved_kind is MediaSourceKind.SELECTOR:
            _validate_selector_training_source(
                manifest,
                sample_id=sample_id,
                width=width,
                height=height,
                evidence=evidence,
            )
        manifest_payload = dict(manifest) if isinstance(manifest, dict) else {}
        evidence_provenance = dict(manifest_payload.get("provenance") or {})
        route = str(evidence_provenance.get("route") or "").strip()
        representation = str(
            evidence_provenance.get("representation") or ""
        ).strip()
        if route:
            payload["source_evidence_route"] = route
        if representation:
            payload["source_evidence_representation"] = representation
    return payload


def _validate_selector_training_source(
    manifest: object,
    *,
    sample_id: str,
    width: int | None,
    height: int | None,
    evidence: SourceEvidenceLink,
) -> None:
    payload = dict(manifest) if isinstance(manifest, dict) else {}
    if payload.get("format") != "screph.selector-dataset-import.v1":
        raise SourceEvidenceError(
            f"Selector sample evidence has an unsupported format: {sample_id}"
        )
    entry = dict(payload.get("entry") or {})
    if (
        str(entry.get("entry_id") or "") != evidence.entry_id
        or str(entry.get("split_group_id") or "") != evidence.split_group_id
    ):
        raise SourceEvidenceError(
            f"Selector source evidence link does not match its manifest: {sample_id}"
        )
    if width is not None and height is not None:
        try:
            dimensions_match = (
                int(entry.get("width", -1)) == int(width)
                and int(entry.get("height", -1)) == int(height)
            )
        except (TypeError, ValueError):
            dimensions_match = False
        if not dimensions_match:
            raise SourceEvidenceError(
                f"Selector source evidence dimensions changed: {sample_id}"
            )
    provenance = dict(payload.get("provenance") or {})
    route = str(provenance.get("route") or "")
    if route == "roi_result_to_dataset":
        return
    if route != "canvas_source":
        raise SourceEvidenceError(
            f"Selector sample evidence has an unsupported route: {sample_id}"
        )
    if width is None or height is None:
        return
    window = dict(payload.get("source_window_px") or {})
    transform = dict(payload.get("output_to_source_transform") or {})
    expected_size = [int(width), int(height)]
    matrix = transform.get("matrix")
    identity = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    safe = (
        int(window.get("x", -1)) == 0
        and int(window.get("y", -1)) == 0
        and int(window.get("w", -1)) == int(width)
        and int(window.get("h", -1)) == int(height)
        and list(transform.get("source_size") or ()) == expected_size
        and list(transform.get("target_size") or ()) == expected_size
        and matrix == identity
    )
    if not safe:
        raise SourceEvidenceError(
            "Selector canvas-source evidence does not describe the full "
            f"canonical image: {sample_id}"
        )


def verified_annotation_provenance_entry(
    artifacts: ArtifactStore,
    *,
    annotation_id: str,
    source_kind: object,
    source_ref: str | None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "annotation_id": require_stable_id(annotation_id, "annotation_id"),
        "source_kind": str(getattr(source_kind, "value", source_kind) or ""),
        "source_ref": source_ref,
    }
    if source_ref is None:
        return payload
    evidence = parse_source_evidence_link(source_ref)
    if evidence is None:
        return payload
    if artifacts.current_digest(evidence.artifact_ref) != evidence.content_sha256:
        raise SourceEvidenceError(
            f"Annotation evidence is missing or changed: {evidence.artifact_ref}"
        )
    payload.update(
        {
            "source_evidence_ref": evidence.artifact_ref,
            "source_evidence_digest": evidence.content_sha256,
            "source_evidence_entry_id": evidence.entry_id,
            "source_split_group_id": evidence.split_group_id,
        }
    )
    return payload


__all__ = [
    "SOURCE_EVIDENCE_LINK_PREFIX",
    "SourceEvidenceError",
    "SourceEvidenceLink",
    "encode_source_evidence_link",
    "parse_source_evidence_link",
    "require_import_source_ref",
    "source_provenance_entry",
    "verified_source_provenance_entry",
    "verified_annotation_provenance_entry",
]
