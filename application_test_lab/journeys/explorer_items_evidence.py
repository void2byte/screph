"""Evaluator-only evidence for Agent-authored Explorer item extraction.

This module supplies no detector. Only the main content reference is consulted;
nonempty, source-backed output is not a claim about precision or recall.
"""

from hashlib import sha256
import json
import math
from pathlib import Path

from .delegated_workflow_fixture import freeze_saved_cv_bindings, runtime_frame_digest, verify_fixture_image


class ItemObservationError(ValueError):
    def __init__(self, message, *, code, details):
        super().__init__(message)
        self.code, self.details = code, details


class ItemReplayError(ValueError):
    """Rejected replay with bounded actual evidence for the journey report."""
    def __init__(self, error, evidence):
        super().__init__(str(error))
        self.evidence = evidence


def freeze_linear_code_project(project_path, output):
    from screen_selector.cv.deferred_binding import PROPERTY_KEY, validate_binding
    from screen_selector.cv.programmable.contracts import validate_published_source
    from screen_selector.selector.persistence.project_location import read_project_document

    frozen = freeze_saved_cv_bindings(project_path, output)
    document, digest = read_project_document(Path(frozen["project_path"]))
    if digest != frozen["project_sha256"]:
        raise ValueError("Project changed while freezing its linear code recipe")
    authored = []
    for element in document["gui_elements"]:
        raw = (element.get("properties") or {}).get(PROPERTY_KEY)
        if raw is None:
            continue
        binding = validate_binding(raw)
        if binding["ui_mode"] != "pipeline_linear" or binding["mode"] != "Pipeline" or not binding["full_image"]:
            raise ValueError("Every item recipe must be a full-image linear pipeline")
        steps = binding["pipeline"].get("steps", [])
        blocks = [step for step in steps if step.get("type") == "python_code" and step.get("enabled", True)]
        if not blocks:
            raise ValueError("Saved linear recipe has no enabled Python code block")
        for step in blocks:
            params = step.get("params") or {}
            source = validate_published_source(params)
            if params.get("trusted_code") is not True:
                raise ValueError("Saved code block has no explicit trusted execution setting")
            authored.append({"subject_id": str(element["id"]), "step_id": step["id"],
                             "source_sha256": sha256(source.encode("utf-8")).hexdigest(),
                             "source_contract_digest": params["source_contract_digest"],
                             "revision": params["revision"], "source_bytes": len(source.encode("utf-8"))})
    frozen["code_blocks"] = authored
    return frozen


def actual_agent_cv_run(records):
    """An authored draft or submitted worker is not a completed owner run."""
    def outputs(kind):
        return [row.get("output_payload") or {} for row in records
                if row.get("event") == "action_apply" and row.get("action_kind") == kind
                and row.get("status") == "applied"]
    submitted = {row.get("job_id") for row in outputs("cv.run_current") if row.get("job_id")}
    # The owner admits read_run_result only after completion and verifies the
    # current source/frame itself. An additional run_status poll is optional.
    reads = [row for row in outputs("cv.read_run_result")
             if row.get("job_id") in submitted and row.get("runtime_job_id") and row.get("status") == "ok"]
    if not reads:
        raise ValueError("Agent did not read its actually completed CV run")
    return {"job_id": reads[-1]["job_id"], "runtime_job_id": reads[-1]["runtime_job_id"]}


def runtime_items(observations, frozen, image):
    """Accept exact public-runtime lineage before checking the private main field."""
    expected = {row["subject_id"]: row for row in frozen["bindings"]}
    digest = runtime_frame_digest(image.path)
    items, seen = [], set()
    for observation in observations:
        subject = expected.get(observation.get("subject_id"))
        if subject is None or observation["subject_id"] in seen:
            raise ItemObservationError("Item observation has incorrect runtime provenance: subject_id",
                code="runtime_provenance_mismatch", details={"fields": ["subject_id"],
                    "reason": "unknown_subject" if subject is None else "duplicate_subject"})
        required = {"project_sha256": frozen["project_sha256"], "project_id": frozen["project_id"],
            "binding_sha256": subject["binding_sha256"], "frame_sha256": digest,
            "frame_size_px": {"w": image.width, "h": image.height}, "coordinate_mapping": "identity",
            "input_scope": "full_frame", "input_roi_xyxy": [0, 0, image.width, image.height]}
        mismatches = [key for key, value in required.items() if observation.get(key) != value]
        if mismatches:
            raise ItemObservationError("Item observation has incorrect runtime provenance: " + ", ".join(mismatches),
                code="runtime_provenance_mismatch", details={"fields": mismatches})
        status = observation.get("status")
        if status != "ok":
            raise ItemObservationError(f"Item observation status={status!s}: " +
                ("empty runtime result" if status == "ok_empty" else "runtime status rejected"),
                code="empty_runtime_result" if status == "ok_empty" else "runtime_status_rejected",
                details={"status": _diagnostic_value(status), "provenance_verified": True})
        seen.add(observation["subject_id"])
        for row in observation.get("source_regions", []):
            if row.get("origin") not in {"detection", "element"}:
                continue
            kind = str(row.get("label") or row.get("role") or "").casefold()
            if kind not in {"file", "folder"}:
                raise ValueError("Item recipe returned an unlabeled/non-item source candidate")
            provenance = row.get("provenance") or {}
            required_region = {"runtime_frame_sha256": digest, "project_id": frozen["project_id"],
                "subject_id": subject["subject_id"], "input_roi_xyxy": [0, 0, image.width, image.height]}
            mismatches = ["source_regions.provenance." + key for key, value in required_region.items()
                          if provenance.get(key) != value]
            if row.get("coordinate_space") != "screenshot_raw_px":
                mismatches.append("source_regions.coordinate_space")
            if mismatches:
                raise ItemObservationError("Source candidate has incorrect spatial provenance: " + ", ".join(mismatches),
                    code="spatial_provenance_mismatch", details={"fields": mismatches})
            box = _box_xyxy(row.get("bbox_xyxy"), image)
            item = {"kind": kind, "bbox_xyxy": box}
            if item in items:
                raise ValueError("Item recipe returned duplicate source candidates")
            items.append(item)
    if seen != set(expected):
        raise ItemObservationError("Item replay needs all exact bindings", code="missing_runtime_bindings",
            details={"missing_subject_ids": sorted(set(expected) - seen)[:20]})
    if not items:
        raise ItemObservationError("Item replay needs nonempty item output", code="empty_item_output",
            details={"provenance_verified": True})
    return items


def _box_xyxy(raw, image):
    if (not isinstance(raw, (list, tuple)) or len(raw) != 4
            or any(type(value) not in (int, float) or not math.isfinite(value) or int(value) != value for value in raw)):
        raise ValueError("Item box must contain four finite integer coordinates")
    left, top, right, bottom = map(int, raw)
    field = image.references["file_area"]
    if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
        raise ItemObservationError("Item box leaves the source image", code="item_outside_frame",
            details={"bbox_xyxy": [left, top, right, bottom], "frame_size_px": [image.width, image.height]})
    if not (field[0] <= left < right <= field[2] and field[1] <= top < bottom <= field[3]):
        # Keep the rejected candidate even when it falls beyond the eight-region
        # diagnostic sample. The private reference coordinates stay evaluator-only.
        sides = [name for name, rejected in (("left", left < field[0]), ("top", top < field[1]),
                                             ("right", right > field[2]), ("bottom", bottom > field[3])) if rejected]
        raise ItemObservationError("Item box leaves the main content field", code="item_outside_content_field",
            details={"bbox_xyxy": [left, top, right, bottom], "violated_sides": sides})
    return [left, top, right, bottom]


def validate_found_items(payload, image, output_root, supported_items):
    """Check CLI coordinates, source-backed geometry, and exact decoded crops."""
    from PIL import Image
    rows = payload.get("found_items") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 256:
        raise ValueError("CLI output requires a bounded nonempty found_items list")
    verify_fixture_image(image)
    root = Path(output_root).resolve(strict=True)
    parsed, crop_paths = [], set()
    with Image.open(image.path) as opened:
        source = opened.convert("RGB")
        for row in rows:
            if not isinstance(row, dict) or row.get("kind") not in {"file", "folder"}:
                raise ValueError("CLI item requires file or folder kind")
            box = row.get("box")
            if (not isinstance(box, list) or len(box) != 4
                    or any(type(value) is not int for value in box)):
                raise ValueError("CLI box requires integer source x,y,width,height")
            left, top, width, height = box
            xyxy = _box_xyxy([left, top, left + width, top + height], image)
            name = row.get("crop")
            if not isinstance(name, str) or not name or Path(name).is_absolute():
                raise ValueError("CLI crop path must be relative to the output JSON directory")
            unresolved = root / name
            path = unresolved.resolve(strict=True)
            if (unresolved.is_symlink() or not path.is_relative_to(root) or path in crop_paths
                    or path.suffix.casefold() != ".png" or path.stat().st_size > 16 * 1024 * 1024):
                raise ValueError("CLI crop must be a unique bounded PNG inside the output directory")
            crop_paths.add(path)
            with Image.open(path) as crop:
                actual = crop.convert("RGB")
            expected = source.crop(xyxy)
            if actual.size != expected.size or actual.tobytes() != expected.tobytes():
                raise ValueError("CLI crop pixels differ from their claimed source coordinates")
            item = {"kind": row["kind"], "bbox_xyxy": xyxy}
            if item in parsed or item not in supported_items:
                raise ValueError("CLI item is duplicate or not backed by the exact saved CV runtime")
            parsed.append(item)
    if len(parsed) != len(supported_items):
        raise ValueError("CLI output omitted saved-runtime items")
    return {"passed": True, "count": len(parsed), "items": parsed,
            "crop_paths": sorted(str(path) for path in crop_paths),
            "claim": "nonempty_exact_source_crops_inside_main_content",
            "precision_recall": "not_evaluated"}


def replay_items(frozen, image, *, python_executable, checkpoint=None):
    from automation_runtime.project_cv import evaluate_project_cv
    from screen_selector.selector.persistence.project_location import read_project_document
    observations = []
    try:
        verify_fixture_image(image)
        for binding in frozen["bindings"]:
            if checkpoint:
                checkpoint()
            if read_project_document(Path(frozen["project_path"]))[1] != frozen["project_sha256"]:
                raise ValueError("Frozen item project changed before replay")
            observations.append(evaluate_project_cv(frozen["project_path"], binding["subject_id"], image.path,
                                                   allow_custom_execution=True, python_executable=python_executable,
                                                   checkpoint=checkpoint).to_dict())
        if read_project_document(Path(frozen["project_path"]))[1] != frozen["project_sha256"]:
            raise ValueError("Frozen item project changed during replay")
        verify_fixture_image(image)
        items = runtime_items(observations, frozen, image)
    except ValueError as error:
        raise ItemReplayError(error, _rejected_replay_evidence(error, observations, image)) from error
    return {"passed": True, "role": image.role, "items": items, "observations": observations,
            "precision_recall": "not_evaluated"}


def _diagnostic_value(value, depth=0):
    if isinstance(value, str):
        return value[:160]
    if value is None or type(value) in {bool, int}:
        return value
    if type(value) is float:
        return value if math.isfinite(value) else None
    if depth >= 3:
        return None
    if isinstance(value, (list, tuple)):
        return [_diagnostic_value(item, depth + 1) for item in value[:4]]
    if isinstance(value, dict):
        return {key: _diagnostic_value(value[key], depth + 1) for key in ("w", "h") if key in value}
    return None


def _rejected_replay_evidence(error, observations, image):
    """Finite public metadata only; omit text, custom payloads, source and pixels."""
    rows = []
    for observation in observations[:20]:
        fields = ("status", "subject_id", "project_id", "project_sha256", "binding_sha256", "frame_sha256",
                  "frame_size_px", "coordinate_mapping", "input_scope", "input_roi_xyxy")
        row = {key: _diagnostic_value(observation.get(key)) for key in fields}
        issues = observation.get("issues") or []
        regions = observation.get("source_regions") or []
        detections = observation.get("detections") or []
        row.update(issue_count=len(issues), source_region_count=len(regions), detection_count=len(detections),
            issues=[{key: _diagnostic_value(issue.get(key)) for key in ("status", "code")}
                    for issue in issues[:16] if isinstance(issue, dict)],
            issue_messages_omitted=True, issues_truncated=len(issues) > 16, source_regions=[],
            metrics={key: _diagnostic_value((observation.get("metrics") or {}).get(key)) for key in
                ("compiled_plan_digest", "compiled_authoring_semantic_digest", "cv_status", "runtime")})
        for region in regions[:8]:
            provenance = region.get("provenance") or {}
            row["source_regions"].append({**{key: _diagnostic_value(region.get(key))
                for key in ("origin", "label", "role", "bbox_xyxy", "coordinate_space")},
                "provenance": {key: _diagnostic_value(provenance.get(key)) for key in
                    ("runtime_frame_sha256", "project_id", "subject_id", "input_roi_xyxy")}})
        row["source_regions_truncated"] = len(regions) > len(row["source_regions"])
        rows.append(row)
    failure = {"code": getattr(error, "code", "replay_validation_rejected"), "error_type": type(error).__name__}
    if isinstance(error, ItemObservationError):
        failure["details"] = {key: ([_diagnostic_value(item) for item in value[:20]] if isinstance(value, list)
                                    else _diagnostic_value(value)) for key, value in error.details.items()}
    evidence = {"passed": False, "role": image.role, "failure": failure, "observations": rows,
                "observation_count": len(observations), "observations_truncated": len(observations) > len(rows),
                "precision_recall": "not_evaluated"}
    # Keep summaries/status for all bounded bindings even with oversized output.
    if len(json.dumps(evidence, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 131_072:
        for row in rows:
            row["source_regions"] = []
            row["source_regions_truncated"] = row["source_region_count"] > 0
            row["issues"] = row["issues"][:2]
            row["issues_truncated"] = row["issue_count"] > len(row["issues"])
        while len(json.dumps(evidence, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 131_072:
            rows.pop()
            evidence["observations_truncated"] = True
    return evidence
