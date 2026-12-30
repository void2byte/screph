"""Read-only execution of a saved Selector CV binding on a supplied image."""

from __future__ import annotations

import threading
import hashlib
import math
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Callable, Mapping

import numpy as np

from screph_client import framing
from screph_client.contracts import MAX_FRAME_PIXELS, valid_frame_shape


MAX_IMAGE_FILE_BYTES = 32 * 1024 * 1024
MAX_REGION_CANDIDATES = 256
MAX_SOURCE_REGIONS = 512


class ProjectCVError(ValueError):
    """The project, subject, or supplied frame cannot be evaluated as authored."""


@dataclass(frozen=True, slots=True)
class ProjectCVObservation:
    status: str
    issues: tuple[dict[str, str], ...]
    code_failures: tuple[dict[str, Any], ...]
    detections: tuple[dict[str, Any], ...]
    source_regions: tuple[dict[str, Any], ...]
    text: str
    target_bbox_xyxy: tuple[int, int, int, int] | None
    project_path: str
    project_id: str
    project_sha256: str
    subject_id: str
    subject_uuid: str
    binding_sha256: str
    authored_source_ref: str
    authored_source_sha256: str
    frame_sha256: str | None
    frame_size_px: tuple[int, int]
    input_roi_xyxy: tuple[int, int, int, int]
    input_scope: str
    detection_space: str
    coordinate_mapping: str
    method: str
    ui_mode: str
    metrics: dict[str, int | float | str | bool]
    values_present: bool
    values: Any
    values_projection: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        from screen_selector.cv.programmable.failure_evidence import validate_code_failures

        return {
            "status": self.status,
            "issues": list(self.issues),
            "code_failures": validate_code_failures(self.code_failures),
            "detections": list(self.detections),
            "source_regions": list(self.source_regions),
            "text": self.text,
            "target_bbox_xyxy": list(self.target_bbox_xyxy) if self.target_bbox_xyxy else None,
            "project_path": self.project_path,
            "project_id": self.project_id,
            "project_sha256": self.project_sha256,
            "subject_id": self.subject_id,
            "subject_uuid": self.subject_uuid,
            "binding_sha256": self.binding_sha256,
            "authored_source_ref": self.authored_source_ref,
            "authored_source_sha256": self.authored_source_sha256,
            "frame_sha256": self.frame_sha256,
            "frame_size_px": {"w": self.frame_size_px[0], "h": self.frame_size_px[1]},
            "input_roi_xyxy": list(self.input_roi_xyxy),
            "input_scope": self.input_scope,
            "detection_space": self.detection_space,
            "coordinate_mapping": self.coordinate_mapping,
            "method": self.method,
            "ui_mode": self.ui_mode,
            "metrics": dict(self.metrics),
            "values_present": self.values_present,
            "values": deepcopy(self.values),
            "values_projection": deepcopy(self.values_projection),
        }


@dataclass(frozen=True, slots=True)
class _FrameIdObservation(ProjectCVObservation):
    """The recognition service identifies these pixels by an opaque ID, not a digest."""
    frame_id: str

    def to_dict(self) -> dict[str, Any]:
        payload = ProjectCVObservation.to_dict(self)
        del payload["frame_sha256"]
        payload["frame_id"] = self.frame_id
        return payload


def freeze_frame(pixels: np.ndarray) -> np.ndarray:
    """Declare a captured frame immutable so it can be passed on by reference.

    A program that will not modify a frame freezes it once. Every later
    ``evaluate`` on that same array then reads it in place and reuses one
    SHA-256, instead of copying and hashing the whole frame per call. The array
    itself is returned for dense owned or pinned immutable storage. Otherwise a
    read-only C-contiguous copy is returned and the argument is left untouched.
    """
    if not isinstance(pixels, np.ndarray):
        raise ProjectCVError("frame_type_unsupported")
    return framing.freeze_frame(pixels)


def frame_sha256(pixels: np.ndarray) -> str:
    """SHA-256 of the array's C-order bytes, computed once per frozen frame object."""
    if not isinstance(pixels, np.ndarray):
        raise ProjectCVError("frame_type_unsupported")
    return framing.frame_digest(pixels)


def _frame_pixels(value: np.ndarray | str | Path) -> np.ndarray:
    if isinstance(value, (str, Path)):
        from PIL import Image

        path = Path(value).expanduser().resolve(strict=True)
        if not path.is_file() or path.stat().st_size > MAX_IMAGE_FILE_BYTES:
            raise ProjectCVError("frame_file_unavailable_or_too_large")
        with Image.open(path) as source:
            width, height = source.size
            if width <= 0 or height <= 0 or width * height > MAX_FRAME_PIXELS:
                raise ProjectCVError("frame_pixel_limit")
            if source.mode in {"1", "L"}:
                pixels = np.array(source.convert("L"), dtype=np.uint8)
            else:
                pixels = np.array(source.convert("RGB"), dtype=np.uint8)[:, :, ::-1].copy()
    elif isinstance(value, np.ndarray):
        pixels = value
    else:
        raise ProjectCVError("frame_type_unsupported")
    if not framing.frame_valid(pixels):
        raise ProjectCVError("frame_expired")
    if pixels.dtype != np.uint8 or not valid_frame_shape(pixels.shape):
        raise ProjectCVError("frame_requires_bgr_or_gray_uint8")
    # Freeze caller-owned pixels once; decoded images already belong to this call.
    # A frame the caller froze itself (freeze_frame) cannot change: no copy.
    if isinstance(value, np.ndarray) and not (pixels.flags.c_contiguous and framing.frozen_array(pixels)):
        return np.array(pixels, order="C", copy=True)
    return pixels


def _canonical_project(path_value: str | Path, *, persist_validation=True) -> tuple[Path, dict, str]:
    from schemas.project_validation import validate_canonical_project_schema
    from screen_selector.selector.persistence.project_geometry_validation import (
        validate_current_project_geometry_payloads,
    )
    from screen_selector.selector.persistence.project_location import (
        read_project_document, resolve_project_location, safe_project_path,
    )

    # Check the requested path before resolution can hide a symlink/junction.
    path = safe_project_path(path_value)
    payload, digest = read_project_document(path)
    if payload.get("json_role") == "result_project":
        # The descriptor in the result root only refers to the canonical project.
        path = resolve_project_location(path).canonical_path
        payload, digest = read_project_document(path)
    if payload.get("json_role") != "canonical_project":
        raise ProjectCVError("canonical_project_required")
    # Validation is a pure function of the document bytes and takes tens of seconds for a
    # large project on a slow computer. A digest that already passed in this process is not
    # validated twice; a changed document is validated in full.
    if digest not in _VALIDATED_DIGESTS and not (persist_validation and _validated_on_disk(digest)):
        errors = validate_canonical_project_schema(payload, max_errors=1)
        if errors:
            raise ProjectCVError("project_schema_invalid: " + errors[0][:240])
        errors = validate_current_project_geometry_payloads(payload, max_errors=1)
        if errors:
            raise ProjectCVError("project_geometry_invalid: " + errors[0][:240])
        if persist_validation:
            _remember_validated(digest)
    with _VALIDATED_LOCK:
        _VALIDATED_DIGESTS.add(digest)
    return path, payload, digest


_VALIDATED_DIGESTS: set = set()
_VALIDATED_LOCK = threading.Lock()
_VALIDATION_FINGERPRINT: str | None = None
# Digests that passed validation persist across processes, together with a fingerprint of
# the validating code and schemas: a changed validator or schema re-validates everything.
# The file is rebuildable convenience in the runtime data directory, never in the program
# directory; any failure to read or write it leaves validation as it was.
_VALIDATED_KEEP = 256


def _validated_file() -> Path:
    from utils.app_paths import get_runtime_file
    return get_runtime_file("automation_runtime", "cache", "validated-project-digests.txt")


def _validation_fingerprint() -> str | None:
    """Digest of the schemas and both validators; None when their sources cannot be read.

    Without readable sources (a compiled program) nothing ties a stored digest to the
    validator that accepted it, so nothing is stored or trusted across processes.
    """
    global _VALIDATION_FINGERPRINT
    if _VALIDATION_FINGERPRINT is None:
        try:
            import schemas
            from screen_selector.selector.persistence import project_geometry_validation
            files = sorted(item for item in Path(schemas.__file__).resolve().parent.glob("*")
                           if item.is_file())
            files.append(Path(project_geometry_validation.__file__).resolve())
            if not any(item.suffix == ".json" for item in files) or files[-1].suffix != ".py":
                return None
            digest = hashlib.sha256()
            for item in files:
                digest.update(item.name.encode("utf-8") + b"\x00" + item.read_bytes())
            _VALIDATION_FINGERPRINT = digest.hexdigest()[:32]
        except (ImportError, OSError, TypeError):
            return None
    return _VALIDATION_FINGERPRINT


def _validated_on_disk(digest) -> bool:
    fingerprint = _validation_fingerprint()
    if fingerprint is None:
        return False
    try:
        return f"{fingerprint} {digest}" in _validated_file().read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return False


def _remember_validated(digest) -> None:
    fingerprint = _validation_fingerprint()
    if fingerprint is None:
        return
    try:
        path = _validated_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            lines = []
        entry = f"{fingerprint} {digest}"
        if len(lines) < 2 * _VALIDATED_KEEP:
            with path.open("a", encoding="utf-8") as stream:
                stream.write(entry + chr(10))
            return
        # Every saved revision of a project is a new digest: keep the newest entries of
        # the current validator only. A concurrent writer can at worst lose an entry.
        kept = [line for line in lines if line.startswith(fingerprint + " ") and line != entry]
        temporary = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
        temporary.write_text(chr(10).join(kept[-(_VALIDATED_KEEP - 1):] + [entry]) + chr(10), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        pass  # in-process memory still holds it


def _subject(payload: Mapping[str, Any], identity: str) -> dict[str, Any]:
    if not isinstance(identity, str) or not identity.strip():
        raise ProjectCVError("subject_id_required")
    candidates = [row for row in payload.get("gui_elements", ())
                  if isinstance(row, dict)
                  and identity in (row.get("id"), row.get("uuid_val"))]
    if len(candidates) != 1:
        raise ProjectCVError("subject_missing_or_ambiguous")
    return candidates[0]


def _roi(subject: Mapping[str, Any], binding: Mapping[str, Any],
         width: int, height: int) -> tuple[int, int, int, int]:
    if binding["full_image"]:
        return (0, 0, width, height)
    from screen_selector.selector.domain.geometry import GeometryV1

    geometry = GeometryV1.from_payload(subject["geometry"])
    if geometry.coordinate_space != "screenshot_raw_px" or geometry.source_size is None:
        raise ProjectCVError("subject_roi_requires_raw_pixel_source_size")
    source_width, source_height = geometry.source_size
    bounds = geometry.bounds
    x1 = round(bounds.left * width / source_width)
    y1 = round(bounds.top * height / source_height)
    x2 = round(bounds.right * width / source_width)
    y2 = round(bounds.bottom * height / source_height)
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ProjectCVError("projected_subject_roi_outside_frame")
    return (x1, y1, x2, y2)


def _search_params(hint: Mapping[str, Any], binding: Mapping[str, Any], left: int, top: int) -> dict[str, Any]:
    """Frame-pixel search hint of a caller as Template-Match runtime parameters of its ROI."""
    if (binding.get("mode") != "Template-Match" or binding.get("ui_mode") != "single_method"
            or not isinstance(hint, Mapping) or not hint or set(hint) - {"point", "region"}):
        raise ProjectCVError("search_hint_unsupported")
    params: dict[str, Any] = {}
    for key, count in (("point", 2), ("region", 4)):
        value = hint.get(key)
        if value is None:
            continue
        if (not isinstance(value, (tuple, list)) or len(value) != count
                or any(type(item) is not int or abs(item) > MAX_FRAME_PIXELS for item in value)):
            raise ProjectCVError("search_hint_invalid")
        offsets = (left, top) * (count // 2)
        params["search_" + key] = tuple(item - offset for item, offset in zip(value, offsets))
    return params


def _finite_bbox(value: object) -> tuple[int, int, int, int] | None:
    if (not isinstance(value, (list, tuple)) or len(value) != 4
            or any(isinstance(item, bool) or not isinstance(item, (int, float))
                   or not math.isfinite(item) for item in value)):
        return None
    return tuple(int(round(item)) for item in value)


def _detections(value: object) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    result: list[dict[str, Any]] = []
    for item in value[:32]:
        if not isinstance(item, Mapping):
            continue
        record: dict[str, Any] = {}
        bbox = _finite_bbox(item.get("bbox"))
        if bbox is not None:
            record["bbox"] = list(bbox)
        for key in ("label", "text"):
            if isinstance(item.get(key), str):
                record[key] = item[key][:500]
        score = item.get("score")
        if isinstance(score, (int, float)) and not isinstance(score, bool) and math.isfinite(score):
            record["score"] = float(score)
        if record:
            result.append(record)
    return tuple(result)


def _source_regions(frame: Any, roi: tuple[int, int, int, int], frame_identity: str,
                    project_id: str, subject_id: str, *,
                    frame_key: str = "runtime_frame_sha256") -> tuple[tuple[dict[str, Any], ...], str]:
    """Project only owner payloads whose spatial lineage is exactly identity."""
    from screen_selector.cv.methods.core.spatial import CVSpatialState

    data = frame.data if isinstance(frame.data, Mapping) else {}
    spatial = data.get("spatial")
    if not isinstance(spatial, Mapping):
        return (), "unavailable"
    if any(spatial.get(key) is None for key in (
            "base_to_current", "current_to_base", "base_shape", "current_shape")):
        return (), "unavailable_spatial_state"
    try:
        state = CVSpatialState.from_data(dict(spatial))
    except (TypeError, ValueError, OverflowError):
        return (), "unavailable_spatial_state"
    identity = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    if state.pixel_mapping is not None:
        # An identity affine placeholder does not prove a generic mapping is
        # identity. This API admits only untransformed owner coordinates.
        return (), "unavailable_pixel_mapping"
    width, height = roi[2] - roi[0], roi[3] - roi[1]
    lineage = data.get("source_identity")
    if (state.base_to_current != identity or state.current_to_base != identity
            or tuple(state.base_shape[:2]) != (height, width)
            or tuple(state.current_shape[:2]) != (height, width)
            or not isinstance(lineage, Mapping)
            or lineage.get(frame_key) != frame_identity
            or lineage.get("project_id") != project_id
            or lineage.get("subject_id") != subject_id):
        return (), "unavailable_transformed_or_stale"

    regions: list[dict[str, Any]] = []
    provenance = {frame_key: frame_identity, "project_id": project_id,
                  "subject_id": subject_id, "input_roi_xyxy": list(roi)}

    def add_box(raw: object, origin: str, **extra: Any) -> None:
        if (not isinstance(raw, (list, tuple)) or len(raw) != 4
                or any(isinstance(item, bool) or not isinstance(item, (int, float))
                       or not math.isfinite(item) for item in raw)):
            return
        left, top, right, bottom = (float(item) for item in raw)
        if not (0 <= left < right <= width and 0 <= top < bottom <= height):
            return
        box = [roi[0] + math.floor(left), roi[1] + math.floor(top),
               roi[0] + math.ceil(right), roi[1] + math.ceil(bottom)]
        if len(regions) < MAX_SOURCE_REGIONS:
            regions.append({"origin": origin, "bbox_xyxy": box,
                            "coordinate_space": "screenshot_raw_px",
                            "provenance": dict(provenance), **extra})

    def add_candidate(item: Mapping[str, Any], origin: str, index: int) -> None:
        if item.get("bbox_format", "xyxy") != "xyxy":
            return
        # An explicit unfamiliar space must never be treated as ROI pixels.
        if item.get("coordinate_space", "current_px") not in ("current_px", "base_roi"):
            return
        metadata: dict[str, Any] = {f"{origin}_index": index}
        for key in ("id", "name", "label", "role", "source", "text", "orientation"):
            value = item.get(key)
            if isinstance(value, str):
                if key != "text" and len(value) > 160:
                    # Truncating an identity or semantic label can create a false
                    # match; omit this candidate instead of inventing one.
                    return
                metadata[key] = value[:500] if key == "text" else value
        for key in ("score", "length", "area", "extent", "vertices"):
            value = item.get(key)
            if (isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value)):
                metadata[key] = value
        add_box(item.get("bbox"), origin, **metadata)

    detections = frame.detections if isinstance(frame.detections, (list, tuple)) else ()
    for index, item in enumerate(detections[:MAX_REGION_CANDIDATES]):
        if isinstance(item, Mapping):
            add_candidate(item, "detection", index)

    elements = frame.elements if isinstance(frame.elements, (list, tuple)) else ()
    for index, item in enumerate(elements[:MAX_REGION_CANDIDATES]):
        if isinstance(item, Mapping):
            add_candidate(item, "element", index)

    # OCR's native line/word payloads already use current ROI pixels. Never
    # associate aggregate text with an unrelated contour by position or index.
    metrics = frame.metrics if isinstance(frame.metrics, Mapping) else {}
    for key, origin in (("ocr_line_data", "ocr_line"), ("ocr_data", "ocr_word")):
        records = metrics.get(key)
        if not isinstance(records, (list, tuple)):
            continue
        for index, item in enumerate(records[:MAX_REGION_CANDIDATES]):
            if not isinstance(item, Mapping):
                continue
            text, box, confidence = item.get("text"), item.get("box"), item.get("conf")
            if (not isinstance(text, str) or not text.strip() or len(text) > 4096
                    or not isinstance(box, (list, tuple)) or len(box) != 4
                    or any(isinstance(value, bool) or not isinstance(value, (int, float))
                           or not 0 <= value <= MAX_FRAME_PIXELS
                           or not math.isfinite(value) for value in box)
                    or isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                    or not 0 <= confidence <= 100 or not math.isfinite(confidence)):
                continue
            native_ids = {}
            for name in ("page_num", "block_num", "par_num", "line_num", "word_num"):
                value = item.get(name)
                if type(value) is int and value > 0:
                    native_ids[name] = value
            neural_line_id = item.get("native_line_id")
            neural_identity = (item.get("engine") == "rapidocr"
                               and type(neural_line_id) is int and neural_line_id >= 0)
            if neural_identity:
                native_ids.update(engine="rapidocr", native_line_id=neural_line_id)
            if origin == "ocr_line" and not neural_identity and not all(
                    name in native_ids for name in ("page_num", "block_num", "par_num", "line_num")):
                continue
            left, top, box_width, box_height = box
            if box_width <= 0 or box_height <= 0:
                continue
            add_box((left, top, left + box_width, top + box_height), origin,
                    text=text, confidence=float(confidence), score=float(confidence) / 100,
                    **{f"{origin}_index": index}, **native_ids)

    contours = frame.contours if isinstance(frame.contours, (list, tuple)) else ()
    for index, contour in enumerate(contours[:16]):
        try:
            points = np.asarray(contour)
        except (TypeError, ValueError):
            continue
        if points.size == 0 or points.size > 16_384 or points.size % 2:
            continue
        try:
            pairs = points.reshape(-1, 2).astype(np.float64)
        except (TypeError, ValueError):
            continue
        if not np.isfinite(pairs).all():
            continue
        add_box((float(pairs[:, 0].min()), float(pairs[:, 1].min()),
                 float(pairs[:, 0].max()) + 1, float(pairs[:, 1].max()) + 1),
                "contour", contour_index=index)

    mask = frame.mask
    if isinstance(mask, np.ndarray) and mask.ndim == 2 and mask.shape == (height, width):
        # Row/column reductions bound scratch memory by frame dimensions instead
        # of allocating two int64 coordinates for every foreground pixel.
        ys = np.flatnonzero(np.any(mask, axis=1))
        xs = np.flatnonzero(np.any(mask, axis=0))
        if xs.size:
            add_box((int(xs[0]), int(ys[0]), int(xs[-1]) + 1,
                     int(ys[-1]) + 1), "mask_extent")
    return tuple(regions), "identity"


def _metrics(value: object) -> dict[str, int | float | str | bool]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, int | float | str | bool] = {}
    for key, item in value.items():
        if len(result) >= 32:
            break
        if not isinstance(key, str) or len(key) > 80:
            continue
        if isinstance(item, str):
            result[key] = item[:500]
        elif isinstance(item, (bool, int)):
            result[key] = item
        elif isinstance(item, float) and math.isfinite(item):
            result[key] = item
    return result


def _project_version(path):
    info = path.stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class PreparedProjectCV:
    """A content-pinned project and static assets, with per-call execution admission."""

    def __init__(self, project_path, subject_ids, *, project_files=None, persist_validation=True):
        from screen_selector.cv.deferred_binding import PROPERTY_KEY, binding_recipe_hash, validate_binding
        from screen_selector.cv.reference_assets import (
            freeze_references, project_store, reference_uris, with_reference_pixels,
        )
        from screen_selector.selector.persistence.project_location import safe_project_path
        from project_core.file_view import ProjectViewArtifactReader, require_view_project
        require_view_project(project_path, project_files)
        preliminary = safe_project_path(project_path)
        before = _project_version(preliminary)
        path, project, digest = _canonical_project(project_path, persist_validation=persist_validation)
        requested = tuple(subject_ids) if subject_ids is not None else tuple(
            str(row["id"]) for row in project.get("gui_elements", ())
            if (row.get("properties") or {}).get(PROPERTY_KEY) is not None)
        if (not requested or len(requested) > 256
                or any(type(value) is not str or not value.strip() for value in requested)
                or len(set(requested)) != len(requested)):
            raise ProjectCVError("prepared_subject_ids_required")
        self._path, self._digest = path, digest
        self._version = before
        self._project_id = str(project["project_info"]["project_id"])
        self._subjects = {}
        for identity in requested:
            subject = _subject(project, identity)
            raw = (subject.get("properties") or {}).get(PROPERTY_KEY)
            if raw is None:
                raise ProjectCVError("subject_has_no_saved_cv_binding")
            binding = validate_binding(raw)
            binding_digest = binding_recipe_hash(binding)
            replay_params = binding["params"]
            if reference_uris(replay_params):
                artifact_root = str(project.get("artifact_root") or "")
                store = (ProjectViewArtifactReader(project_files, artifact_root)
                         if project_files is not None
                         else project_store(str(path.parent), artifact_root))
                replay_params = with_reference_pixels(replay_params, freeze_references(replay_params, store))
            pipeline_spec = graph_spec = None
            if binding["ui_mode"] == "pipeline_linear":
                from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict
                pipeline_spec = deserialize_pipeline_spec_strict(binding["pipeline"])
            elif binding["ui_mode"] == "pipeline_graph":
                from screen_selector.cv.pipeline.method_graph_ui.models import deserialize_graph_spec_strict
                graph_spec = deserialize_graph_spec_strict(binding["graph"])
            self._subjects[identity] = (deepcopy(subject), deepcopy(binding), binding_digest,
                                       replay_params, pipeline_spec, graph_spec)
        self.validate_current()

    @property
    def project_sha256(self):
        return self._digest

    def validate_current(self):
        """Detect replacement or revision changes without reading frame-independent content."""
        if _project_version(self._path) != self._version:
            raise ProjectCVError("prepared_project_revision_changed")

    def evaluate(self, subject_id, frame, *, checkpoint=None,
                 allow_custom_execution=False, python_executable=None, search_hint=None,
                 frame_id: str | None = None, template_track=None):
        """Evaluate one prepared binding on ``frame``.

        The recognition service may supply a unique ``frame_id`` for the exact
        frame or crop to carry its identity without hashing runtime pixels.

        ``search_hint`` (Template-Match bindings only) tells the method where the target
        is expected, in frame pixels: ``{"point": (x, y)}`` is the expected centre - the
        method searches outwards from it and stops at the first match; ``{"region":
        (x1, y1, x2, y2)}`` limits the search. Both may be given. The program supplies the
        last known place; the search order is the method's own.
        """
        if checkpoint is not None:
            checkpoint()
        self.validate_current()
        result = _evaluate_prepared_project_cv(self, subject_id, frame, checkpoint=checkpoint,
            allow_custom_execution=allow_custom_execution, python_executable=python_executable,
            search_hint=search_hint, frame_id=frame_id, template_track=template_track)
        self.validate_current()
        if isinstance(frame, np.ndarray) and not framing.frame_valid(frame):
            raise ProjectCVError("frame_expired")
        return result

    def _execution_subject(self, identity):
        try:
            return deepcopy(self._subjects[identity])
        except KeyError:
            raise ProjectCVError("subject_not_prepared") from None


def prepare_project_cv(project_path, subject_ids=None, *, project_files=None, persist_validation=True):
    """Prepare exact subjects through the canonical project and reference owners.

    This snapshot freezes reviewed content. Each evaluate call must provide its
    own execution permission, selected runtime and cancellation checkpoint.

    ``project_files`` is the delivery owner's file view. It keeps partially
    copied image references bound to their chosen files without rewriting the
    canonical document. An unresolved reference is an error, never a fallback.
    With persist_validation=False, only the in-process validation cache is used.
    """
    return PreparedProjectCV(project_path, subject_ids, project_files=project_files,
                             persist_validation=persist_validation)


def evaluate_project_cv(project_path, subject_id, frame, *, checkpoint=None,
                        allow_custom_execution=False, python_executable=None,
                        project_files=None):
    """One-shot saved binding evaluation through the same prepared owner."""
    if checkpoint is not None:
        checkpoint()
    return prepare_project_cv(project_path, (subject_id,), project_files=project_files).evaluate(
        subject_id, frame, checkpoint=checkpoint, allow_custom_execution=allow_custom_execution,
        python_executable=python_executable)


def _evaluate_prepared_project_cv(
    prepared: PreparedProjectCV,
    subject_id: str,
    frame: np.ndarray | str | Path,
    *,
    checkpoint: Callable[[], None] | None = None,
    allow_custom_execution: bool = False,
    python_executable: str | None = None,
    search_hint: Mapping[str, Any] | None = None,
    frame_id: str | None = None,
    template_track=None,
) -> ProjectCVObservation:
    """Evaluate one saved element's CV binding without editing the project or sending input.

    ``frame`` is an 8-bit BGR/gray array or an image path. Raw detections retain
    owner coordinates. ``source_regions`` contains bounded source-frame xyxy
    boxes only when the CV spatial state proves identity mapping. Candidate rows
    retain their owner index and bounded semantic metadata; mask_extent is only
    diagnostic geometry. At most 256 detections and 256 elements are inspected,
    with 512 regions total. This does not establish detection generalization.

    Saved linear Python steps require an explicit execution opt-in and exact
    selected Python executable. All enabled code publications are preflighted
    before any step executes; persisted trust alone does not authorize replay.
    """
    if checkpoint is not None:
        checkpoint()
    path, project_digest = prepared._path, prepared._digest
    subject, binding, binding_digest, replay_params, pipeline_spec, graph_spec = prepared._execution_subject(subject_id)
    pixels = _frame_pixels(frame)
    height, width = pixels.shape[:2]
    if frame_id is None:
        frame_key = "runtime_frame_sha256"
        frame_identity = frame_sha256(pixels)
        observation = partial(ProjectCVObservation, frame_sha256=frame_identity)
    else:
        if type(frame_id) is not str or not frame_id.strip():
            raise ProjectCVError("frame_id_invalid")
        frame_key = "runtime_frame_id"
        frame_identity = frame_id
        observation = partial(_FrameIdObservation, frame_sha256=None, frame_id=frame_id)
    roi = _roi(subject, binding, width, height)
    x1, y1, x2, y2 = roi
    if search_hint is not None:
        replay_params = {**replay_params, **_search_params(search_hint, binding, x1, y1)}
    if (template_track is not None and binding["mode"] == "Template-Match"
            and binding["ui_mode"] == "single_method" and binding["full_image"]
            and not replay_params.get("use_edges")):
        replay_params = {**replay_params, "_template_track": template_track}
    execution_allowed = False
    resolved_python = None
    if pipeline_spec is not None:
        code_steps = [step for step in pipeline_spec.steps if step.enabled and step.type == "python_code"]
        if code_steps:
            if allow_custom_execution is not True:
                raise ProjectCVError("custom_execution_not_authorized")
            from screen_selector.cv.programmable.contracts import ContractError, validate_published_source
            for step in code_steps:
                if step.params.get("trusted_code") is not True:
                    raise ProjectCVError("saved_code_not_reviewed")
                try:
                    validate_published_source(step.params)
                except ContractError as exc:
                    raise ProjectCVError("saved_code_publication_invalid") from exc
            from screen_selector.cv.programmable.code_process import CodeExecutionError
            from screen_selector.cv.programmable.runtime_selection import selected_cv_python
            try:
                resolved_python = selected_cv_python(python_executable=python_executable)
            except CodeExecutionError as exc:
                raise ProjectCVError("saved_code_" + exc.code) from exc
            execution_allowed = True
    if checkpoint is not None:
        checkpoint()
    from screen_selector.cv.processing.algorithms_runner import run_explicit_mode_frame
    from screen_selector.cv.methods.core.preview_policy import without_previews
    # The observation carries no preview image: methods skip rendering one.
    with without_previews():
        result = run_explicit_mode_frame(
            mode=binding["mode"], ui_mode=binding["ui_mode"],
            roi_img=pixels[y1:y2, x1:x2], params=replay_params,
            pipeline_spec=pipeline_spec, method_flow_spec=graph_spec,
            pipeline_runtime=binding["ui_mode"], cv_app_mode=binding["cv_mode"],
            input_identity={frame_key: frame_identity,
                            "project_id": prepared._project_id,
                            "subject_id": str(subject["id"])},
            checkpoint=checkpoint,
            allow_custom_execution=execution_allowed,
            python_executable=resolved_python,
        )
    if checkpoint is not None:
        checkpoint()
    detections = _detections(result.detections)
    regions, coordinate_mapping = _source_regions(
        result, roi, frame_identity, prepared._project_id,
        str(subject["id"]), frame_key=frame_key,
    )
    anchors = [row for row in regions if row.get("origin") == "detection"
               and row.get("label") == "text_anchor_region"]
    target_bbox = (tuple(anchors[0]["bbox_xyxy"])
                   if len(anchors) == 1 else None)
    issues = tuple({"status": issue.normalized_status().value,
                    "code": str(issue.code or "")[:120],
                    "message": str(issue.message or "")[:500],
                    "source": str(issue.source or "")[:120]}
                   for issue in result.normalized_issues()[:16])
    from screen_selector.cv.programmable.failure_evidence import project_frame_code_failures
    from screen_selector.cv.programmable.values_projection import project_cv_values
    values = project_cv_values(result.values)

    authored = subject.get("properties") or {}
    authored_sha256 = str(authored.get("geometry_source_sha256") or "").removeprefix("sha256:")
    return observation(
        status=result.normalized_status().value, issues=issues,
        code_failures=tuple(project_frame_code_failures(result)),
        detections=detections, source_regions=regions,
        text=str(result.text or "")[:4096], target_bbox_xyxy=target_bbox,
        project_path=str(path), project_id=prepared._project_id,
        project_sha256=project_digest, subject_id=str(subject["id"]),
        subject_uuid=str(subject.get("uuid_val") or ""),
        binding_sha256=binding_digest,
        authored_source_ref=str(authored.get("geometry_source_ref") or ""),
        authored_source_sha256=("sha256:" + authored_sha256) if authored_sha256 else "",
        frame_size_px=(width, height), input_roi_xyxy=roi,
        input_scope="full_frame" if binding["full_image"] else "projected_authoring_roi",
        detection_space="cv_output_payload", coordinate_mapping=coordinate_mapping,
        method=binding["mode"],
        ui_mode=binding["ui_mode"], metrics=_metrics(result.metrics),
        values_present=values["values_present"], values=values["values"],
        values_projection=values["values_projection"],
    )


def replay_project_cv_sequence(manifest_path, *, result_store, cancellation=None):
    """Replay an owner-published offline sequence artifact without GUI or actuation."""
    from screen_selector.cv.temporal.replay import replay_temporal_artifact
    return replay_temporal_artifact(manifest_path, result_store=result_store, cancellation=cancellation)


__all__ = ["ProjectCVError", "ProjectCVObservation", "evaluate_project_cv", "frame_sha256", "freeze_frame",
           "replay_project_cv_sequence"]
