"""Neutral export adapters over authoritative temporal run queries."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping

import cv2

from .execution_recipe import temporal_recipe_to_codegen_ir
from .output_schema import TemporalOutputSchema


TEMPORAL_EVIDENCE_HANDOFF_JSON_ROLE = (
    "screph_temporal_evidence_handoff"
)
TEMPORAL_EVIDENCE_HANDOFF_SCHEMA_VERSION = 1
TEMPORAL_EVIDENCE_HANDOFF_MAX_FRAMES = 512
TEMPORAL_EVIDENCE_HANDOFF_MAX_OBSERVATIONS = 10_000
TEMPORAL_EVIDENCE_HANDOFF_MAX_PRESENTATION_BYTES = 2 * 1024 * 1024
TEMPORAL_EVIDENCE_HANDOFF_MAX_BYTES = 8 * 1024 * 1024
_TEMPORAL_EVIDENCE_CATALOG_PAGE_SIZE = 200
_TEMPORAL_EVIDENCE_CATALOG_PAGE_BUDGET = 8


class TemporalEvidenceHandoffError(RuntimeError):
    """The selected run cannot produce a verified evidence handoff."""


@dataclass(frozen=True, slots=True)
class TemporalEvidenceHandoffRequest:
    """Exact Sequence selection and persisted lineage expected by export."""

    run_id: str
    processor_id: str
    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    input_snapshot_hash: str
    config_hash: str
    recipe_hash: str
    implementation_id: str
    runtime_id: str
    selection_kind: str
    start_frame: int
    end_frame: int
    anchor_frame: int
    output_kind: str
    output_schema_version: str
    output_schema_digest: str
    alignment: str
    coordinate_space: str
    clock_domain: str
    view_kind: str
    typed_presentation: Mapping[str, Any]

    def __post_init__(self) -> None:
        for name in (
            "run_id",
            "processor_id",
            "project_ref",
            "timeline_id",
            "implementation_id",
            "runtime_id",
            "output_kind",
            "output_schema_version",
            "alignment",
            "coordinate_space",
            "clock_domain",
            "view_kind",
        ):
            normalized = str(getattr(self, name) or "").strip()
            if not normalized:
                raise ValueError(
                    f"Temporal evidence {name} must not be empty."
                )
            object.__setattr__(self, name, normalized)
        for name in (
            "input_snapshot_hash",
            "config_hash",
            "recipe_hash",
            "output_schema_digest",
        ):
            object.__setattr__(
                self,
                name,
                _require_sha256(name, getattr(self, name)),
            )
        for name in ("project_revision", "timeline_revision"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(
                    f"Temporal evidence {name} must be an integer."
                )
            if value < 0:
                raise ValueError(
                    f"Temporal evidence {name} must be non-negative."
                )
        selection_kind = str(self.selection_kind or "").strip()
        if selection_kind not in {"pair", "window"}:
            raise ValueError(
                "Temporal evidence selection must be a pair or window."
            )
        object.__setattr__(self, "selection_kind", selection_kind)
        for name in ("start_frame", "end_frame", "anchor_frame"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(
                    f"Temporal evidence {name} must be an integer."
                )
        if (
            self.start_frame < 0
            or self.end_frame < self.start_frame
            or not self.start_frame
            <= self.anchor_frame
            <= self.end_frame
        ):
            raise ValueError(
                "Temporal evidence selection bounds are invalid."
            )
        if selection_kind == "pair" and self.end_frame == self.start_frame:
            raise ValueError(
                "Temporal evidence pair must contain two distinct frames."
            )
        if (
            self.end_frame - self.start_frame + 1
            > TEMPORAL_EVIDENCE_HANDOFF_MAX_FRAMES
        ):
            raise ValueError(
                "Temporal evidence selection exceeds the frame budget."
            )
        if self.alignment != selection_kind:
            raise ValueError(
                "Temporal evidence selection/output alignment mismatch."
            )
        if self.view_kind not in {"table", "plot", "trajectory"}:
            raise ValueError(
                "Temporal evidence view kind is not supported."
            )
        presentation = _plain_json_mapping(
            "typed_presentation",
            self.typed_presentation,
        )
        if (
            len(_canonical_json_bytes(presentation))
            > TEMPORAL_EVIDENCE_HANDOFF_MAX_PRESENTATION_BYTES
        ):
            raise ValueError(
                "Temporal evidence typed presentation exceeds its budget."
            )
        object.__setattr__(self, "typed_presentation", presentation)


@dataclass(frozen=True, slots=True)
class TemporalEvidenceHandoffReceipt:
    path: Path
    file_sha256: str
    content_digest: str
    byte_size: int
    run_id: str
    output_kind: str
    selected_frame_count: int
    observation_count: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path))
        object.__setattr__(
            self,
            "file_sha256",
            _require_sha256("file_sha256", self.file_sha256),
        )
        object.__setattr__(
            self,
            "content_digest",
            _require_sha256("content_digest", self.content_digest),
        )
        for name in (
            "byte_size",
            "selected_frame_count",
            "observation_count",
        ):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(
                    f"Temporal evidence receipt {name} must be an integer."
                )
        if self.byte_size <= 0:
            raise ValueError(
                "Temporal evidence receipt byte_size must be positive."
            )
        if self.selected_frame_count <= 0 or self.observation_count <= 0:
            raise ValueError(
                "Temporal evidence receipt counts must be positive."
            )


class TemporalArtifactExportService:
    def __init__(self, query_service) -> None:
        self._query = query_service

    def export_neutral_json(self, run_id: str, path: str | Path) -> Path:
        record = self._query.get_run(run_id)
        observations = self._query.query_run_observations(run_id)
        config = dict(self._query.get_run_config(run_id))
        recipe = config.get("execution_recipe")
        codegen_ir = (
            temporal_recipe_to_codegen_ir(recipe)
            if isinstance(recipe, dict)
            else None
        )
        payload = {
            "json_role": "screph_temporal_cv_neutral_export",
            "schema_version": 1,
            "run": {
                "run_id": record.run_id,
                "processor_id": record.processor_id,
                "status": record.status.value,
                "input_snapshot_hash": record.input_snapshot_hash,
                "config_hash": record.config_hash,
                "coverage": {
                    key: getattr(record.coverage, key)
                    for key in record.coverage.__dataclass_fields__
                },
                "provenance": dict(self._query.get_run_provenance(run_id)),
                "config": config,
                "codegen_ir": codegen_ir,
            },
            "observations": [
                {
                    "sequence_number": item.sequence_number,
                    "source_frame_ref": item.source_frame_ref.to_dict(),
                    "output_kind": item.output_kind,
                    "payload": dict(item.payload),
                    "empty": item.empty,
                }
                for item in observations
            ],
        }
        destination = Path(path)
        _write_json_atomic(destination, payload)
        return destination

    def resolve_codegen_ir(self, run_id: str) -> dict[str, Any]:
        """Resolve executable temporal lifecycle only from the persisted run recipe."""

        config = dict(self._query.get_run_config(run_id))
        recipe = config.get("execution_recipe")
        if not isinstance(recipe, dict):
            raise ValueError("Temporal run has no persisted execution recipe")
        declared = str(config.get("execution_recipe_hash") or "")
        if not declared or declared != str(recipe.get("recipe_hash") or ""):
            raise ValueError("Temporal config/recipe hash mismatch")
        return temporal_recipe_to_codegen_ir(recipe)

    def export_evidence_handoff(
        self,
        request: TemporalEvidenceHandoffRequest,
        path: str | Path,
    ) -> TemporalEvidenceHandoffReceipt:
        """Publish one verified, bounded typed result/evidence artifact."""

        if not isinstance(request, TemporalEvidenceHandoffRequest):
            raise TypeError(
                "request must be a TemporalEvidenceHandoffRequest."
            )
        record = self._query.get_run(request.run_id)
        status = str(
            getattr(
                getattr(record, "status", ""),
                "value",
                getattr(record, "status", ""),
            )
            or ""
        )
        if status != "completed" or bool(getattr(record, "stale", False)):
            raise TemporalEvidenceHandoffError(
                "Evidence handoff requires a completed non-stale run."
            )
        if (
            str(getattr(record, "processor_id", "") or "")
            != request.processor_id
            or str(getattr(record, "input_snapshot_hash", "") or "")
            != request.input_snapshot_hash
            or str(getattr(record, "config_hash", "") or "")
            != request.config_hash
        ):
            raise TemporalEvidenceHandoffError(
                "Temporal run identity changed before evidence export."
            )

        input_snapshot = _plain_json_mapping(
            "input_snapshot",
            self._query.get_run_input_snapshot(request.run_id),
        )
        config = _plain_json_mapping(
            "config",
            self._query.get_run_config(request.run_id),
        )
        provenance = _plain_json_mapping(
            "provenance",
            self._query.get_run_provenance(request.run_id),
        )
        _validate_evidence_context(request, input_snapshot)
        codegen_ir = self.resolve_codegen_ir(request.run_id)
        recipe = config.get("execution_recipe")
        if not isinstance(recipe, Mapping):
            raise TemporalEvidenceHandoffError(
                "Temporal evidence run has no persisted execution recipe."
            )
        _validate_evidence_lineage(
            request,
            input_snapshot=input_snapshot,
            config=config,
            provenance=provenance,
            recipe=recipe,
            codegen_ir=codegen_ir,
        )
        output_schema = _resolve_persisted_output_schema(
            request,
            provenance,
        )
        _validate_typed_presentation(request, output_schema)
        catalog_summary = self._resolve_output_catalog_summary(request)
        (
            selected_entries,
            selected_frame_count,
        ) = _selected_input_entries(request, input_snapshot)
        (
            observation_digest,
            observation_count,
            first_sequence,
            last_sequence,
        ) = self._bounded_observation_digest(request)

        schema_payload = output_schema.to_dict()
        presentation_payload = dict(request.typed_presentation)
        body = {
            "json_role": TEMPORAL_EVIDENCE_HANDOFF_JSON_ROLE,
            "schema_version": TEMPORAL_EVIDENCE_HANDOFF_SCHEMA_VERSION,
            "artifact_kind": "typed_temporal_result_evidence",
            "classification": "exploratory",
            "qualification_status": "not_evaluated",
            "context": {
                "project_ref": request.project_ref,
                "project_revision": request.project_revision,
                "run_project_generation": input_snapshot.get(
                    "project_generation"
                ),
                "timeline_id": request.timeline_id,
                "timeline_revision": request.timeline_revision,
            },
            "run": {
                "run_id": request.run_id,
                "processor_id": request.processor_id,
                "status": status,
                "input_snapshot_hash": request.input_snapshot_hash,
                "config_hash": request.config_hash,
                "recipe_hash": request.recipe_hash,
                "implementation_id": request.implementation_id,
                "runtime_id": request.runtime_id,
                "coverage": {
                    key: getattr(record.coverage, key)
                    for key in record.coverage.__dataclass_fields__
                },
                "config": config,
                "provenance": provenance,
                "codegen_ir": codegen_ir,
            },
            "selection": {
                "kind": request.selection_kind,
                "start_frame": request.start_frame,
                "end_frame": request.end_frame,
                "anchor_frame": request.anchor_frame,
                "selected_frame_count": selected_frame_count,
                "source_entries": selected_entries,
                "source_entries_digest": _sha256_json(selected_entries),
            },
            "output_contract": {
                "output_kind": request.output_kind,
                "schema": schema_payload,
                "schema_digest": request.output_schema_digest,
                "view_kind": request.view_kind,
                "catalog_summary": catalog_summary,
            },
            "evidence": {
                "typed_presentation": presentation_payload,
                "typed_presentation_digest": _sha256_json(
                    presentation_payload
                ),
                "observation_digest": observation_digest,
                "observation_count": observation_count,
                "first_sequence": first_sequence,
                "last_sequence": last_sequence,
                "raw_payloads_included": False,
            },
        }
        content_digest = _sha256_json(body)
        payload = {
            **body,
            "integrity": {
                "algorithm": "sha256",
                "content_digest": content_digest,
            },
        }
        encoded_size = len(_canonical_json_bytes(payload))
        if encoded_size > TEMPORAL_EVIDENCE_HANDOFF_MAX_BYTES:
            raise TemporalEvidenceHandoffError(
                "Temporal evidence artifact exceeds its publication budget."
            )

        destination = Path(path)
        pretty_size = len(_pretty_json_bytes(payload))
        if pretty_size > TEMPORAL_EVIDENCE_HANDOFF_MAX_BYTES:
            raise TemporalEvidenceHandoffError(
                "Temporal evidence artifact exceeds its publication budget."
            )
        _write_json_atomic(destination, payload)
        try:
            read_back = json.loads(destination.read_text(encoding="utf-8"))
        except Exception as exc:
            destination.unlink(missing_ok=True)
            raise TemporalEvidenceHandoffError(
                "Temporal evidence artifact read-back failed."
            ) from exc
        if read_back != payload or _sha256_json(body) != content_digest:
            destination.unlink(missing_ok=True)
            raise TemporalEvidenceHandoffError(
                "Temporal evidence artifact strict read-back mismatch."
            )
        raw_file = destination.read_bytes()
        if len(raw_file) > TEMPORAL_EVIDENCE_HANDOFF_MAX_BYTES:
            destination.unlink(missing_ok=True)
            raise TemporalEvidenceHandoffError(
                "Temporal evidence artifact exceeds its publication budget."
            )
        return TemporalEvidenceHandoffReceipt(
            path=destination,
            file_sha256=hashlib.sha256(raw_file).hexdigest(),
            content_digest=content_digest,
            byte_size=len(raw_file),
            run_id=request.run_id,
            output_kind=request.output_kind,
            selected_frame_count=selected_frame_count,
            observation_count=observation_count,
        )

    def _resolve_output_catalog_summary(
        self,
        request: TemporalEvidenceHandoffRequest,
    ) -> dict[str, Any]:
        getter = getattr(self._query, "query_output_channel_page", None)
        if not callable(getter):
            raise TemporalEvidenceHandoffError(
                "Temporal result catalog query is unavailable."
            )
        cursor = ""
        seen_cursors: set[str] = set()
        for _page_number in range(
            _TEMPORAL_EVIDENCE_CATALOG_PAGE_BUDGET
        ):
            page = getter(
                request.run_id,
                cursor=cursor,
                limit=_TEMPORAL_EVIDENCE_CATALOG_PAGE_SIZE,
            )
            for item in tuple(getattr(page, "items", ()) or ()):
                if (
                    str(getattr(item, "output_kind", "") or "")
                    == request.output_kind
                ):
                    return {
                        key: getattr(item, key)
                        for key in item.__dataclass_fields__
                    }
            next_cursor = str(
                getattr(page, "next_cursor", "") or ""
            )
            if not next_cursor:
                break
            if next_cursor in seen_cursors:
                raise TemporalEvidenceHandoffError(
                    "Temporal result catalog cursor repeated."
                )
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        else:
            raise TemporalEvidenceHandoffError(
                "Temporal result catalog page budget was exhausted."
            )
        raise TemporalEvidenceHandoffError(
            "Selected output is absent from the committed result catalog."
        )

    def _bounded_observation_digest(
        self,
        request: TemporalEvidenceHandoffRequest,
    ) -> tuple[str, int, int, int]:
        projector = getattr(self._query, "project_to_timeline", None)
        if not callable(projector):
            raise TemporalEvidenceHandoffError(
                "Indexed bounded Timeline projection is unavailable."
            )
        projections = tuple(
            projector(
                request.run_id,
                timeline_id=request.timeline_id,
                timeline_revision=request.timeline_revision,
                start_frame=request.start_frame,
                end_frame=request.end_frame,
                max_points=None,
                require_indexed=True,
            )
        )
        if (
            not projections
            or len(projections)
            > TEMPORAL_EVIDENCE_HANDOFF_MAX_FRAMES
        ):
            raise TemporalEvidenceHandoffError(
                "Selected evidence projection is empty or exceeds its budget."
            )
        observations: list[dict[str, Any]] = []
        anchor_has_output = False
        for projection in projections:
            frame_index = _evidence_non_negative_int(
                "projection.timeline_frame_index",
                getattr(projection, "timeline_frame_index", None),
            )
            if not request.start_frame <= frame_index <= request.end_frame:
                raise TemporalEvidenceHandoffError(
                    "Bounded projection escaped the selected evidence range."
                )
            for observation in tuple(
                getattr(projection, "observations", ()) or ()
            ):
                if (
                    str(getattr(observation, "output_kind", "") or "")
                    != request.output_kind
                ):
                    continue
                if frame_index == request.anchor_frame:
                    anchor_has_output = True
                source_ref = getattr(observation, "source_frame_ref", None)
                if source_ref is None or not callable(
                    getattr(source_ref, "to_dict", None)
                ):
                    raise TemporalEvidenceHandoffError(
                        "Selected evidence source frame identity is invalid."
                    )
                try:
                    source_ref_payload = _plain_json_mapping(
                        "observation.source_frame_ref",
                        source_ref.to_dict(),
                    )
                except (TypeError, ValueError, OverflowError) as exc:
                    raise TemporalEvidenceHandoffError(
                        "Selected evidence source frame identity is invalid."
                    ) from exc
                observations.append(
                    {
                        "timeline_frame_index": frame_index,
                        "sequence_number": _evidence_non_negative_int(
                            "observation.sequence_number",
                            getattr(observation, "sequence_number", None),
                        ),
                        "source_frame_ref": source_ref_payload,
                        "output_kind": request.output_kind,
                        "payload": _plain_json_mapping(
                            "observation.payload",
                            getattr(observation, "payload", {}),
                        ),
                        "empty": bool(
                            getattr(observation, "empty", False)
                        ),
                    }
                )
                if (
                    len(observations)
                    > TEMPORAL_EVIDENCE_HANDOFF_MAX_OBSERVATIONS
                ):
                    raise TemporalEvidenceHandoffError(
                        "Selected evidence observations exceed their budget."
                    )
        if not observations or not anchor_has_output:
            raise TemporalEvidenceHandoffError(
                "Selected output has no exact anchor evidence."
            )
        sequences = tuple(
            int(item["sequence_number"]) for item in observations
        )
        if any(item < 0 for item in sequences):
            raise TemporalEvidenceHandoffError(
                "Selected evidence contains an invalid sequence identity."
            )
        return (
            _sha256_json(observations),
            len(observations),
            min(sequences),
            max(sequences),
        )

    def export_annotated_preview(
        self,
        run_id: str,
        path: str | Path,
        *,
        mapping_service,
        frame_getter,
        start_frame: int,
        end_frame: int,
        fps: float,
    ) -> Path:
        if fps <= 0:
            raise ValueError("Annotated preview FPS must be positive.")
        projections = {
            item.timeline_frame_index: item
            for item in self._query.reproject_to_timeline(
                run_id, mapping_service=mapping_service,
                start_frame=start_frame, end_frame=end_frame,
            )
        }
        first = frame_getter(int(start_frame), "bgr")
        if first is None:
            raise RuntimeError("Annotated preview first frame is unavailable.")
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.with_name(f"{destination.stem}.tmp{destination.suffix}")
        writer = cv2.VideoWriter(
            str(temp), cv2.VideoWriter_fourcc(*"MJPG"), float(fps),
            (int(first.shape[1]), int(first.shape[0])),
        )
        if not writer.isOpened():
            raise RuntimeError(f"Annotated preview video writer could not open: {temp}")
        try:
            for frame_index in range(int(start_frame), int(end_frame) + 1):
                image = first.copy() if frame_index == int(start_frame) else frame_getter(frame_index, "bgr")
                if image is None:
                    raise RuntimeError(f"Annotated preview frame is unavailable: {frame_index}")
                projection = projections.get(frame_index)
                for observation in tuple(getattr(projection, "observations", ()) or ()):
                    for bbox, label in _observation_boxes(observation):
                        x, y, width, height = (round(float(value)) for value in bbox)
                        cv2.rectangle(image, (x, y), (x + width, y + height), (0, 200, 255), 2)
                        if label:
                            cv2.putText(image, label, (x, max(12, y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 200, 255), 1)
                writer.write(image)
        except Exception:
            writer.release()
            temp.unlink(missing_ok=True)
            raise
        writer.release()
        temp.replace(destination)
        return destination


def _observation_boxes(observation):
    if observation.output_kind == "track_observation":
        bbox = observation.payload.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            yield bbox, str(observation.payload.get("track_id") or "track")
    elif observation.output_kind == "motion_regions":
        for region in observation.payload.get("regions") or ():
            bbox = region.get("bbox") if isinstance(region, dict) else None
            if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                yield bbox, "motion"


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def _validate_evidence_context(
    request: TemporalEvidenceHandoffRequest,
    input_snapshot: Mapping[str, Any],
) -> None:
    timeline_revision = _evidence_non_negative_int(
        "input_snapshot.timeline_revision",
        input_snapshot.get("timeline_revision"),
    )
    if (
        str(input_snapshot.get("project_ref") or "")
        != request.project_ref
        or str(input_snapshot.get("timeline_id") or "")
        != request.timeline_id
        or timeline_revision != request.timeline_revision
    ):
        raise TemporalEvidenceHandoffError(
            "Temporal run belongs to another project/Timeline context."
        )


def _validate_evidence_lineage(
    request: TemporalEvidenceHandoffRequest,
    *,
    input_snapshot: Mapping[str, Any],
    config: Mapping[str, Any],
    provenance: Mapping[str, Any],
    recipe: Mapping[str, Any],
    codegen_ir: Mapping[str, Any],
) -> None:
    if (
        str(config.get("processor_id") or "") != request.processor_id
        or str(config.get("execution_recipe_hash") or "")
        != request.recipe_hash
        or str(recipe.get("recipe_hash") or "") != request.recipe_hash
        or str(recipe.get("processor_id") or "") != request.processor_id
        or str(codegen_ir.get("recipe_hash") or "")
        != request.recipe_hash
    ):
        raise TemporalEvidenceHandoffError(
            "Temporal config/recipe identity mismatch."
        )
    source = recipe.get("source")
    implementation = recipe.get("implementation_provenance")
    project_binding = config.get("project_binding")
    if not isinstance(source, Mapping) or not isinstance(
        implementation,
        Mapping,
    ) or not isinstance(project_binding, Mapping):
        raise TemporalEvidenceHandoffError(
            "Temporal execution recipe lineage is incomplete."
        )
    recipe_timeline_revision = _evidence_non_negative_int(
        "recipe.source.timeline_revision",
        source.get("timeline_revision"),
    )
    snapshot_project_generation = _evidence_non_negative_int(
        "input_snapshot.project_generation",
        input_snapshot.get("project_generation"),
    )
    config_project_generation = _evidence_non_negative_int(
        "config.project_binding.project_generation",
        project_binding.get("project_generation"),
    )
    recipe_project_generation = _evidence_non_negative_int(
        "recipe.source.project_generation",
        source.get("project_generation"),
    )
    recipe_frame_count = _evidence_non_negative_int(
        "recipe.source.frame_count",
        source.get("frame_count"),
    )
    snapshot_entries = input_snapshot.get("entries")
    if not isinstance(snapshot_entries, list):
        raise TemporalEvidenceHandoffError(
            "Temporal input snapshot entries are invalid."
        )
    if (
        snapshot_project_generation < 0
        or snapshot_project_generation != config_project_generation
        or snapshot_project_generation != recipe_project_generation
        or str(project_binding.get("project_ref") or "")
        != request.project_ref
        or str(source.get("project_ref") or "") != request.project_ref
        or str(source.get("timeline_id") or "") != request.timeline_id
        or recipe_timeline_revision != request.timeline_revision
        or str(source.get("input_snapshot_id") or "")
        != str(input_snapshot.get("snapshot_id") or "")
        or str(source.get("input_snapshot_hash") or "")
        != request.input_snapshot_hash
        or recipe_frame_count != len(snapshot_entries)
        or str(implementation.get("implementation_id") or "")
        != request.implementation_id
        or str(provenance.get("implementation_id") or "")
        != request.implementation_id
        or str(provenance.get("runtime_id") or "")
        != request.runtime_id
    ):
        raise TemporalEvidenceHandoffError(
            "Temporal recipe/provenance changed before evidence export."
        )


def _resolve_persisted_output_schema(
    request: TemporalEvidenceHandoffRequest,
    provenance: Mapping[str, Any],
) -> TemporalOutputSchema:
    raw_schemas = provenance.get("output_schemas")
    if not isinstance(raw_schemas, (tuple, list)) or not raw_schemas:
        raise TemporalEvidenceHandoffError(
            "Temporal run has no persisted output schemas."
        )
    schemas: list[TemporalOutputSchema] = []
    try:
        for raw_schema in raw_schemas:
            if not isinstance(raw_schema, Mapping):
                raise TypeError
            schemas.append(TemporalOutputSchema.from_mapping(raw_schema))
    except (TypeError, ValueError) as exc:
        raise TemporalEvidenceHandoffError(
            "Temporal run output schema is invalid."
        ) from exc
    if len({item.output_kind for item in schemas}) != len(schemas):
        raise TemporalEvidenceHandoffError(
            "Temporal run contains duplicate output schemas."
        )
    schema = next(
        (
            item
            for item in schemas
            if item.output_kind == request.output_kind
        ),
        None,
    )
    if schema is None:
        raise TemporalEvidenceHandoffError(
            "Selected persisted output schema is unavailable."
        )
    digest = _sha256_json(schema.to_dict())
    if (
        digest != request.output_schema_digest
        or schema.schema_version != request.output_schema_version
        or schema.alignment.value != request.alignment
        or schema.coordinate_space != request.coordinate_space
        or schema.clock_domain != request.clock_domain
        or schema.preferred_presentation.value != request.view_kind
        or request.view_kind
        not in {
            item.value for item in schema.presentation_kinds
        }
    ):
        raise TemporalEvidenceHandoffError(
            "Persisted output schema/capability changed before export."
        )
    return schema


def _validate_typed_presentation(
    request: TemporalEvidenceHandoffRequest,
    schema: TemporalOutputSchema,
) -> None:
    presentation = request.typed_presentation
    exact = {
        "status": "ready",
        "view_kind": request.view_kind,
        "output_kind": request.output_kind,
        "schema_version": request.output_schema_version,
        "alignment": request.alignment,
        "coordinate_space": request.coordinate_space,
        "clock_domain": request.clock_domain,
        "input_kind": request.selection_kind,
        "input_start_frame": request.start_frame,
        "input_end_frame": request.end_frame,
        "anchor_frame": request.anchor_frame,
    }
    for name, expected in exact.items():
        if presentation.get(name) != expected:
            raise TemporalEvidenceHandoffError(
                f"Typed evidence presentation {name} mismatch."
            )
    if tuple(presentation.get("issue_codes") or ()):
        raise TemporalEvidenceHandoffError(
            "Typed evidence presentation contains unresolved issues."
        )
    raw_columns = presentation.get("columns")
    if not isinstance(raw_columns, list):
        raise TemporalEvidenceHandoffError(
            "Typed evidence presentation has no column contract."
        )
    expected_columns = [
        {
            "path": item.path,
            "label": item.label,
            "value_kind": item.value_kind.value,
            "unit": item.unit,
        }
        for item in schema.fields
    ]
    if raw_columns != expected_columns:
        raise TemporalEvidenceHandoffError(
            "Typed evidence columns do not match the persisted schema."
        )
    has_table_values = bool(presentation.get("rows"))
    has_plot_values = any(
        item.get("points")
        for item in presentation.get("series") or ()
        if isinstance(item, Mapping)
    )
    has_trajectory_values = bool(
        presentation.get("trajectory_points")
    )
    required_values = {
        "table": has_table_values,
        "plot": has_plot_values,
        "trajectory": has_trajectory_values,
    }[request.view_kind]
    if not required_values:
        raise TemporalEvidenceHandoffError(
            "Typed evidence presentation contains no selected values."
        )


def _selected_input_entries(
    request: TemporalEvidenceHandoffRequest,
    input_snapshot: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], int]:
    raw_entries = input_snapshot.get("entries")
    if not isinstance(raw_entries, list):
        raise TemporalEvidenceHandoffError(
            "Temporal input snapshot entries are invalid."
        )
    selected: list[dict[str, Any]] = []
    selected_frames: set[int] = set()
    anchor_present = False
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, Mapping):
            raise TemporalEvidenceHandoffError(
                "Temporal input snapshot entry is invalid."
            )
        placement = raw_entry.get("timeline_placement")
        if not isinstance(placement, Mapping):
            continue
        frame_index = _evidence_non_negative_int(
            "input_snapshot.timeline_frame_index",
            placement.get("timeline_frame_index"),
        )
        sequence_number = _evidence_non_negative_int(
            "input_snapshot.sequence_number",
            raw_entry.get("sequence_number"),
        )
        if not request.start_frame <= frame_index <= request.end_frame:
            continue
        source_ref = raw_entry.get("source_frame_ref")
        if (
            sequence_number < 0
            or not isinstance(source_ref, Mapping)
        ):
            raise TemporalEvidenceHandoffError(
                "Temporal selected input ref is invalid."
            )
        selected.append(
            {
                "sequence_number": sequence_number,
                "source_frame_ref": _plain_json_mapping(
                    "source_frame_ref",
                    source_ref,
                ),
                "timeline_placement": _plain_json_mapping(
                    "timeline_placement",
                    placement,
                ),
            }
        )
        selected_frames.add(frame_index)
        anchor_present = anchor_present or (
            frame_index == request.anchor_frame
        )
        if len(selected_frames) > TEMPORAL_EVIDENCE_HANDOFF_MAX_FRAMES:
            raise TemporalEvidenceHandoffError(
                "Temporal selected input exceeds its frame budget."
            )
    if not selected or not anchor_present:
        raise TemporalEvidenceHandoffError(
            "Temporal selected input has no exact anchor ref."
        )
    return selected, len(selected_frames)


def _plain_json_mapping(
    name: str,
    value: object,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping.")
    try:
        encoded = _canonical_json_bytes(dict(value))
        decoded = json.loads(encoded)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must contain finite JSON values.") from exc
    if not isinstance(decoded, dict):
        raise TypeError(f"{name} must encode a JSON object.")
    return decoded


def _evidence_non_negative_int(name: str, value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise TemporalEvidenceHandoffError(
            f"Temporal evidence {name} must be a non-negative integer."
        )
    return value


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _pretty_json_bytes(value: object) -> bytes:
    """Return the exact encoding used by the atomic JSON writer."""

    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")


def _sha256_json(value: object) -> str:
    return hashlib.sha256(_canonical_json_bytes(value)).hexdigest()


def _require_sha256(name: str, value: object) -> str:
    normalized = str(value or "").strip().lower()
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef"
        for character in normalized
    ):
        raise ValueError(f"{name} must be a lowercase sha256 digest.")
    return normalized


__all__ = [
    "TEMPORAL_EVIDENCE_HANDOFF_JSON_ROLE",
    "TEMPORAL_EVIDENCE_HANDOFF_MAX_BYTES",
    "TEMPORAL_EVIDENCE_HANDOFF_MAX_FRAMES",
    "TEMPORAL_EVIDENCE_HANDOFF_MAX_OBSERVATIONS",
    "TEMPORAL_EVIDENCE_HANDOFF_SCHEMA_VERSION",
    "TemporalArtifactExportService",
    "TemporalEvidenceHandoffError",
    "TemporalEvidenceHandoffReceipt",
    "TemporalEvidenceHandoffRequest",
]
