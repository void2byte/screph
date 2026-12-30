"""Promote selected detections from one accepted CV publication to Canvas."""

from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionResult, ActionStatus



def _blocked(spec, code: str, message: str) -> ActionResult:
    return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                code=code, message=message)


def _canvas_for_panel(panel: object):
    for owner in (panel, getattr(panel, "mw", None), getattr(panel, "main_window", None)):
        for name in ("canvas_controller", "canvas"):
            canvas = getattr(owner, name, None)
            if canvas is not None:
                return canvas
    raise ValueError("CV panel has no Canvas controller")


def published_roi(request, token, frame, canvas) -> tuple[int, int, int, int]:
    from screen_selector.cv.methods.core.spatial import CVSpatialState

    if token.get("presentation_kind") != "source" or token.get("mapping_ref") != "identity":
        raise ValueError("Only canonical source-image ROI results can be added to Canvas")
    source = getattr(canvas, "image_source", None)
    if source is None or source.image.isNull():
        raise ValueError("Canvas has no current source image")
    recipe = request.execution_recipe()
    lineage = recipe.lineage
    if (str(source.source_ref or "") != str(lineage.canonical_source_ref)
            or int(getattr(canvas, "source_revision", -1)) != int(lineage.source_revision)):
        raise ValueError("CV result and Canvas source identity differ")
    expected_hash = str(token.get("canonical_source_sha256") or "").removeprefix("sha256:")
    actual_hash = str(getattr(source.context, "source_image_sha256", "") or "").removeprefix("sha256:")
    if not expected_hash or expected_hash != actual_hash:
        raise ValueError("CV result and Canvas source pixels differ")
    rect = tuple(float(value) for value in request.roi_rect)
    if len(rect) != 4 or any(not math.isfinite(value) for value in rect):
        raise ValueError("CV result ROI geometry is unavailable")
    x, y, width, height = rect
    if any(abs(value - round(value)) > 1e-6 for value in rect):
        raise ValueError("CV ROI does not map to whole source pixels")
    x, y, width, height = map(lambda value: int(round(value)), rect)
    if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > source.width or y + height > source.height:
        raise ValueError("CV ROI is outside the current Canvas source")
    data = getattr(frame, "data", None)
    spatial_payload = dict(data or {}).get("spatial") if isinstance(data, Mapping) else None
    if not isinstance(spatial_payload, Mapping):
        raise ValueError("CV result has no spatial provenance")
    state = CVSpatialState.from_data(dict(spatial_payload))
    identity = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    if (state.base_to_current != identity or state.current_to_base != identity
            or tuple(state.base_shape[:2]) != (height, width)
            or tuple(state.current_shape[:2]) != (height, width)):
        raise ValueError("CV result geometry is transformed; source mapping is not supported")
    frame_identity = dict(data.get("source_identity") or {})
    if (frame_identity.get("canonical_source_ref") != lineage.canonical_source_ref
            or int(frame_identity.get("source_revision", -1)) != int(lineage.source_revision)):
        raise ValueError("CV result frame lineage differs from the accepted request")
    return x, y, width, height


def _published_run(panel, runs, still_current, job_id):
    from screen_selector.cv.pipeline.result_identity import displayed_publication, project_binding

    run = runs.get(job_id)
    if run is None or run.state != "completed" or not still_current(run):
        raise ValueError("CV run is absent, unpublished or stale")
    frame = getattr(panel, "_last_result_frame", None)
    if frame is None or frame is not run.frame_owner:
        raise ValueError("CV result display changed after the accepted run")
    publication = displayed_publication(panel)
    if (publication is None or publication.run_id != run.runtime_job_id
            or publication.recipe_digest != run.request.execution_recipe_hash):
        raise ValueError("CV result has no matching accepted publication")
    project, generation = project_binding(panel.mw)
    if publication.project_id != project or publication.project_generation != generation:
        raise ValueError("CV result belongs to another project generation")
    return run, frame


def _candidate_bounds(candidate, kind, roi):
    x, y, width, height = roi
    if not isinstance(candidate, Mapping):
        raise ValueError("CV candidate has no canonical bbox")
    raw = candidate.get("bbox")
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError("CV candidate has no xyxy bbox")
    if candidate.get("bbox_format", "xyxy") != "xyxy":
        raise ValueError(f"CV {kind} bbox is not xyxy")
    try:
        numbers = [float(value) for value in raw]
    except (TypeError, ValueError) as exc:
        raise ValueError("CV candidate bbox is not numeric") from exc
    if any(not math.isfinite(value) for value in numbers):
        raise ValueError("CV candidate bbox is not finite")
    x1, y1, x2, y2 = numbers
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError("CV candidate bbox is outside the accepted ROI")
    return [x + math.floor(x1), y + math.floor(y1), x + math.ceil(x2), y + math.ceil(y2)]


def published_boxes(request, frame, canvas, kind):
    """Local display uses the same source, spatial and coordinate checks as markup."""
    roi = published_roi(request, request.roi_input_token(), frame, canvas)
    candidates = frame.detections if kind == "detection" else frame.elements
    if not isinstance(candidates, (list, tuple)) or len(candidates) > 100:
        return ()
    return tuple((str(item.get("label") or item.get("role") or "")[:80],
                  _candidate_bounds(item, kind, roi)) for item in candidates if isinstance(item, Mapping))


def _candidate_rows(run, frame, canvas, rows):
    roi = published_roi(run.request, run.input_token, frame, canvas)
    indices = [(row["candidate_kind"], row["candidate_index"]) for row in rows]
    if len(indices) != len(set(indices)):
        raise ValueError("CV candidate references must be unique")
    prepared = []
    for row in rows:
        kind = row["candidate_kind"]
        index = row["candidate_index"]
        candidates = getattr(frame, "detections" if kind == "detection" else "elements", None)
        if (kind not in {"detection", "element"} or not isinstance(candidates, (list, tuple))
                or type(index) is not int or index < 0 or index >= min(len(candidates), 16)):
            raise ValueError("Candidate index is outside the bounded published result")
        candidate = candidates[index]
        bounds = _candidate_bounds(candidate, kind, roi)
        name = row["name"].strip()
        if not name or len(name) > 160:
            raise ValueError("Region name is invalid")
        prepared.append({"candidate_kind": kind, "candidate_index": index,
                         "name": name, "bbox": bounds,
                         "label": str(candidate.get("label") or "")[:80],
                         "role": str(candidate.get("role") or "")[:80],
                         "source": str(candidate.get("source") or "")[:80],
                         "text": str(candidate.get("text") or "")[:500],
                         "score": float(candidate.get("score") or 0.0)})
        if not math.isfinite(prepared[-1]["score"]) or prepared[-1]["score"] < 0:
            raise ValueError("CV candidate score is invalid")
    return prepared


class CVResultRegionActions:
    def __init__(self, panel, previews, runs, still_current):
        self.panel = panel
        self.previews = previews
        self.runs = runs
        self.still_current = still_current

    def dispatch(self, request, spec, status):
        from screen_selector.selector.application.element_commands import ElementCommandService

        inputs = dict(request.input_payload)
        try:
            canvas = _canvas_for_panel(self.panel)
            if canvas._project_mutation_gateway() is None:
                raise ValueError("Canvas project history is unavailable")
            run, frame = _published_run(self.panel, self.runs, self.still_current,
                                        inputs["job_id"])
            revision = ElementCommandService(canvas).capture_turn_revision()
            if revision.digest != inputs["expected_canvas_revision"]:
                raise ValueError("Canvas revision changed; inspect objects again")
            regions = _candidate_rows(run, frame, canvas, inputs["regions"])
            from screen_selector.cv.markup_types import active_markup_type_catalog_for_owner
            catalog = active_markup_type_catalog_for_owner(canvas.main_window_logic)
            catalog.require_type("REGION")
        except (AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            return _blocked(spec, "agent.cv.result_regions_unavailable", str(exc))
        payload, error, token = self.previews.resolve(
            request, spec, status,
            lambda: ({"job_id": inputs["job_id"], "runtime_job_id": run.runtime_job_id,
                      "recipe_hash": run.request.execution_recipe_hash,
                      "canvas_revision": revision.digest, "canvas_owner_id": id(canvas),
                      "catalog_id": catalog.catalog_id, "regions": deepcopy(regions),
                      "undo_available": True}, None), owner=self.panel)
        if error is not None:
            return error
        assert payload is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                                message=QCoreApplication.translate('AgentCVResultRegions', "Add {count} published CV regions to Canvas.").format(count=len(regions)),
                                preview_payload=payload, preview_token=token,
                                requires_confirmation=True)
        if (payload["canvas_owner_id"] != id(canvas) or payload["canvas_revision"] != revision.digest
                or payload["runtime_job_id"] != run.runtime_job_id
                or payload["recipe_hash"] != run.request.execution_recipe_hash
                or payload["regions"] != regions or payload["catalog_id"] != catalog.catalog_id):
            return _blocked(spec, "agent.cv.result_regions_stale", QCoreApplication.translate('AgentCVResultRegions', "CV result or Canvas changed after preview."))
        try:
            from screen_selector.cv.markup_types import resolve_markup_type_ref
            from screen_selector.selector.application.canvas.source_identity import source_properties
            from screen_selector.selector.domain.geometry import GeometryBounds, GeometryKind, GeometryV1
            from screen_selector.selector.domain.models import ScreenElement

            markup_type = resolve_markup_type_ref(catalog_id=catalog.catalog_id, type_value="REGION")
            source = canvas.image_source
            created = []
            expected = []
            with canvas.canonical_markup_apply_transaction(label=QCoreApplication.translate('AgentCVResultRegions', "Add CV result regions")):
                for row in regions:
                    x1, y1, x2, y2 = row["bbox"]
                    props = source_properties(canvas)
                    props.update(markup_type.to_dict())
                    props["cv_result_region"] = {
                        "schema": "screph.cv-result-region.v1", "run_id": run.runtime_job_id,
                        "recipe_hash": run.request.execution_recipe_hash,
                        "candidate_kind": row["candidate_kind"],
                        "candidate_index": row["candidate_index"],
                        "review_state": "candidate", "label": row["label"],
                        "role": row["role"], "source": row["source"],
                    }
                    element = ScreenElement(x1, y1, x2, y2, name=row["name"],
                                            element_type=markup_type.legacy_element_type,
                                            type_namespace=markup_type.type_namespace,
                                            type_catalog_id=markup_type.type_catalog_id,
                                            type_id=markup_type.type_id, properties=props,
                                            ocr_text=row["text"], ocr_confidence=row["score"])
                    element.geometry_v1 = GeometryV1(GeometryKind.RECT,
                        box=GeometryBounds(x1, y1, x2, y2),
                        source_size=(source.width, source.height),
                        source_revision=canvas.geometry_source_revision_token())
                    identity = canvas.create_element(element, skip_signal=True)
                    created.append(identity)
                    expected.append((row, element))
                for identity, (row, element) in zip(created, expected):
                    actual = canvas.elements_cache.get(identity)
                    if (actual is None or actual is not element or actual.name != row["name"]
                            or actual.geometry_v1.bounds.as_tuple() != tuple(row["bbox"])
                            or actual.properties.get("cv_result_region") != element.properties["cv_result_region"]):
                        raise RuntimeError("Canvas did not preserve the reviewed CV region")
                canvas.mark_canonical_markup_dirty()
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            return _blocked(spec, "agent.cv.result_regions_apply_failed", str(exc))
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
                            message=QCoreApplication.translate('AgentCVResultRegions', "Published CV regions added to Canvas."),
                            output_payload={"created_ids": created, "count": len(created),
                                            "undo_available": True})
