"""Read-only recovery of an explicitly selected, native-authored Lab checkpoint.

The previous blocked report remains blocked. This copies canonical authoring
data, not its conversations, old Handoff authority, or generated program.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import stat

from .delegated_workflow_fixture import verify_fixture_image
from .explorer_items_evidence import freeze_linear_code_project


MAX_FILES = 256
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_CLOSURE_BYTES = 64 * 1024 * 1024
REQUIRED_ACTIONS = frozenset({"cv.create_pipeline_draft", "cv.patch_pipeline_spec",
    "cv.review_pipeline_code", "cv.assign_current_workflow", "cv.run_current"})


def _path(value):
    from screen_selector.selector.persistence.project_location import safe_project_path
    return safe_project_path(value)


def _bytes(path):
    path = _path(path)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_FILE_BYTES:
        raise ValueError("Checkpoint requires bounded regular files")
    data = path.read_bytes()
    after = path.stat()
    if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
            (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
            or len(data) != before.st_size):
        raise ValueError("Checkpoint file changed while reading")
    return data


def _json_digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _relative_file(root, ref):
    if (not isinstance(ref, str) or not ref or Path(ref).is_absolute()
            or ".." in Path(ref).parts or "\\" in ref):
        raise ValueError("Checkpoint source reference must stay inside its canonical folder")
    path = _path(root / ref)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Checkpoint source reference leaves its canonical folder")
    return path


def _construction_sources(project, construction):
    """Owner PNG re-encoding is allowed; changing decoded pixels is not."""
    from PIL import Image
    from screen_selector.selector.persistence.project_location import read_project_document
    from screen_selector.cv.deferred_binding import PROPERTY_KEY, validate_binding
    verify_fixture_image(construction)
    if (type(construction.width) is not int or type(construction.height) is not int
            or construction.width <= 0 or construction.height <= 0
            or construction.width * construction.height > 16_777_216):
        raise ValueError("Checkpoint construction dimensions exceed the image budget")
    document, digest = read_project_document(project)
    images = document.get("source_images")
    if not isinstance(images, list) or not 1 <= len(images) <= 16:
        raise ValueError("Checkpoint must contain a bounded construction source inventory")
    # Save may retain an older encoded source alongside its new publication.
    # Every advertised source must still prove the same construction pixels.
    with Image.open(construction.path) as expected:
        if expected.format != "PNG" or expected.size != (construction.width, construction.height):
            raise ValueError("Checkpoint source pixels differ from construction")
        expected_pixels = expected.convert("RGBA").tobytes()
    sources = {}
    for row in images:
        path = _relative_file(project.parent, row.get("path"))
        image_sha = sha256(_bytes(path)).hexdigest()
        if (row.get("path") in sources or row.get("sha256") != image_sha or row.get("size_px") !=
                {"w": construction.width, "h": construction.height}):
            raise ValueError("Checkpoint published source hash or dimensions changed")
        with Image.open(path) as actual:
            if (actual.format != "PNG" or actual.size != (construction.width, construction.height)
                    or actual.convert("RGBA").tobytes() != expected_pixels):
                raise ValueError("Checkpoint source pixels differ from construction")
        sources[row["path"]] = (path, image_sha)
    for element in document.get("gui_elements", []):
        raw = (element.get("properties") or {}).get(PROPERTY_KEY)
        if raw is not None:
            binding = validate_binding(raw)
            source = sources.get(binding["source_ref"])
            if source is None or binding["source_sha256"] != "sha256:" + source[1]:
                raise ValueError("Checkpoint binding has stale construction provenance")
    verify_fixture_image(construction)
    return document, digest, frozenset(path for path, _digest in sources.values())


def _recipe(document):
    from screen_selector.cv.deferred_binding import PROPERTY_KEY, validate_binding
    rows = []
    for element in document["gui_elements"]:
        raw = (element.get("properties") or {}).get(PROPERTY_KEY)
        if raw is None:
            continue
        binding = validate_binding(raw)
        # Only publication references may change. Pipeline metadata, revision,
        # step IDs, scope, contracts, parameters and every source byte stay exact.
        del binding["source_ref"], binding["source_sha256"]
        rows.append({"subject_id": str(element["id"]),
            "subject_uuid": str(element.get("uuid_val") or ""), "binding": binding})
    return rows


def assert_same_recipe(baseline, resaved_project, construction):
    """Compare the original algorithm while checking rebased source publication."""
    document, digest, _ = _construction_sources(_path(resaved_project), construction)
    if (_json_digest(_recipe(document)) != baseline["recipe_sha256"] or
            str(document["project_info"]["project_id"]) != baseline["project_id"]):
        raise ValueError("Resaved checkpoint changed its frozen processing recipe")
    return {"recipe_sha256": baseline["recipe_sha256"], "project_sha256": digest,
            "publication_rebase_allowed": True, "construction_pixels_verified": True}


def _native_evidence(report, evidence):
    if (evidence.get("backend") != "codex" or evidence.get("model") != "gpt-6.1-sol"
            or evidence.get("oracle_transmitted") is not False
            or evidence.get("withheld_pixels_transmitted") is not False
            or evidence.get("artifact_consent_clicks") != 1
            or (evidence.get("fixture", {}).get("validation") or {}).get("file") != "withheld"
            or (evidence.get("task_request") or {}).get("submitted") is not True):
        raise ValueError("Checkpoint has missing native evidence or held-out/oracle exposure")
    usage = (report.get("model_usage") or {}).get("records")
    if not isinstance(usage, list) or not 1 <= len(usage) <= 40:
        raise ValueError("Checkpoint has no bounded native model usage journal")
    native = []
    for row in usage:
        if (row.get("feature") != "agent" or row.get("model") != "gpt-6.1-sol"
                or row.get("native_source") != "chatgpt" or not row.get("thread_id")
                or not row.get("turn_id") or row.get("usage_status") != "reported"
                or type(row.get("total_tokens")) is not int or row["total_tokens"] <= 0):
            raise ValueError("Checkpoint native authorship IDs or usage are missing")
        native.append({key: row[key] for key in ("thread_id", "turn_id", "model", "total_tokens")})
    if len({row["thread_id"] for row in native}) != 1:
        raise ValueError("Checkpoint native usage mixes unrelated authoring conversations")
    actions = evidence.get("agent_actions")
    if not isinstance(actions, list) or len(actions) > 1000:
        raise ValueError("Checkpoint action journal is missing or too large")
    applied = [row for row in actions if row.get("source") == "workspace_action_card"
               and row.get("status") == "applied"]
    if not REQUIRED_ACTIONS.issubset({row.get("kind") for row in applied}):
        raise ValueError("Checkpoint is missing native authoring, review or bind events")
    reads = [row for row in actions if row.get("source") == "owner_tool_history"
             and row.get("kind") == "cv.read_run_result" and row.get("status") == "applied"]
    submitted = {row.get("job_id") for row in applied
                 if row.get("kind") == "cv.run_current" and row.get("job_id")}
    completed = [row.get("job_id") for row in evidence.get("job_observations", [])
                 if row.get("source") == "task_job_observation"
                 and row.get("kind") == "cv.run_status" and row.get("state") == "completed"
                 and row.get("job_id") in submitted]
    if not reads or not completed:
        raise ValueError("Checkpoint has no completed native CV run and owner result read")
    saves = [row for row in applied if row.get("kind") == "project.save_current"]
    if not saves:
        raise ValueError("Checkpoint has no applied native save receipt")
    last_save = saves[-1]
    save_index = actions.index(last_save)
    bind_indices = [i for i, row in enumerate(actions) if row.get("source") == "workspace_action_card"
        and row.get("kind") == "cv.assign_current_workflow" and row.get("status") == "applied"]
    if max(bind_indices) >= save_index or any(row in applied and row.get("kind") in REQUIRED_ACTIONS
                                           for row in actions[save_index + 1:]):
        raise ValueError("Checkpoint recipe was not saved after its final bind")
    return last_save, {"native_turns": native, "completed_cv_job_ids": sorted(set(completed)),
        "owner_result_read_count": len(reads), "applied_authoring_kinds": sorted(REQUIRED_ACTIONS),
        "prior_runtime_receipt_lineage_qualified": False}


def prepare_explorer_checkpoint(report_path, output, construction):
    """Verify, then copy one explicit prior Lab checkpoint into new owned storage."""
    from screen_selector.selector.persistence.project_location import read_project_document, resolve_project_location
    from ide_interaction.agent_handoff_v2.snapshot.publisher import load_current_generation, validate_published_generation
    report_path, output = _path(report_path), _path(output)
    if report_path.parent.name != "reports" or output.exists():
        raise ValueError("Checkpoint requires a Lab report and new owned output directory")
    session = report_path.parent.parent
    report_bytes = _bytes(report_path)
    report = json.loads(report_bytes.decode("utf-8"))
    if (report.get("format") != "screph.application-test-run-report.v1"
            or report.get("status") != "blocked" or report.get("shutdown_status") != "passed"
            or report.get("process_exit_code") != 0 or report.get("model_shutdown_error")
            or report.get("cancelled") != 0 or report.get("failed") != 0):
        raise ValueError("Checkpoint report has no clean blocked shutdown")
    results = [row for row in report.get("results", []) if row.get("scenario_id") == "agent.explorer-items.external"]
    if len(results) != 1 or len(report["results"]) != 1 or results[0].get("status") != "blocked":
        raise ValueError("Checkpoint requires exactly one blocked native Explorer result")
    evidence = results[0]["evidence"]
    save, prior = _native_evidence(report, evidence)
    verify_fixture_image(construction)
    fixture = (evidence.get("fixture") or {}).get("construction") or {}
    if (construction.role != "construction" or fixture.get("sha256") != construction.sha256
            or fixture.get("size") != [construction.width, construction.height]):
        raise ValueError("Checkpoint construction fixture identity changed")
    attachments = [row for row in evidence.get("steps", [])
        if row.get("action") == "Only construction pixels attached" and row.get("status") == "passed"
        and row.get("actual") == [construction.width, construction.height]]
    if len(attachments) != 1:
        raise ValueError("Checkpoint construction-only attachment evidence is missing")
    original_fixture = _path(fixture.get("file", ""))
    if (not original_fixture.is_relative_to(session / "workspace" / "journeys")
            or sha256(_bytes(original_fixture)).hexdigest() != construction.sha256):
        raise ValueError("Checkpoint original construction fixture is not session owned")
    project = _path(save["saved_project_path"])
    if (not project.is_relative_to(session / "config" / "runtime" / "ai_assistant" / "projects")
            or project.parent.name != "SCREPH_SOURCE_PROJECT"
            or output.is_relative_to(project.parent) or project.parent.is_relative_to(output)):
        raise ValueError("Checkpoint canonical folder is not finite session-owned storage")
    receipt = save.get("saved_receipt")
    if not isinstance(receipt, dict) or _path(receipt.get("canonical_path", "")) != project:
        raise ValueError("Checkpoint native save receipt does not identify its canonical")
    location = resolve_project_location(project)
    if location.canonical_path != project:
        raise ValueError("Checkpoint is not a canonical source project")
    document, digest, sources = _construction_sources(project, construction)
    published = validate_published_generation(load_current_generation(project))
    if (receipt.get("canonical_sha256") != "sha256:" + digest
            or receipt.get("project_id") != document["project_info"]["project_id"]
            or receipt.get("generation_id") != published.manifest.generation_id
            or receipt.get("manifest_sha256") != published.manifest_sha256_bytes
            or published.manifest.canonical["sha256_bytes"] != "sha256:" + digest):
        raise ValueError("Checkpoint canonical hash or published save receipt changed")
    root = project.parent
    artifact_root = _path(root / document["artifact_root"])
    if (not artifact_root.is_relative_to(root) or artifact_root == root
            or any(not source.is_relative_to(artifact_root) for source in sources)):
        raise ValueError("Checkpoint artifact root escapes its canonical folder")
    files = [project, _relative_file(root, "SOURCE_PROJECT.json")]
    if (root / "cv_delivery.json").exists():
        files.append(_relative_file(root, "cv_delivery.json"))
    directory_count = 0
    for directory, subdirs, names in os.walk(artifact_root, followlinks=False):
        directory_count += 1
        if directory_count > MAX_FILES:
            raise ValueError("Checkpoint closure has too many directories")
        for name in [*subdirs, *names]:
            _path(Path(directory) / name)
        files.extend(Path(directory) / name for name in names)
        if len(files) > MAX_FILES:
            raise ValueError("Checkpoint closure has too many files")
    closure, total = [], 0
    withheld_sha = evidence["fixture"]["validation"].get("sha256")
    for path in files:
        data = _bytes(path)
        total += len(data)
        ref = path.relative_to(root).as_posix()
        if (total > MAX_CLOSURE_BYTES or "oracle" in ref.casefold()
                or sha256(data).hexdigest() == withheld_sha):
            raise ValueError("Checkpoint closure is oversized or exposes held-out/oracle data")
        if path.suffix.casefold() == ".png" and path not in sources:
            raise ValueError("Checkpoint closure contains pixels beyond construction")
        closure.append((ref, data))
    if read_project_document(project)[1] != digest or _bytes(report_path) != report_bytes:
        raise ValueError("Checkpoint changed during preparation")
    output.mkdir(parents=True, exist_ok=False)
    destination = output / "SCREPH_SOURCE_PROJECT"
    for ref, data in closure:
        target = destination / ref
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if _bytes(target) != data:
            raise ValueError("Checkpoint closure changed during copying")
    copied = destination / project.name
    baseline = freeze_linear_code_project(str(copied), output)
    baseline["recipe_sha256"] = _json_digest(_recipe(document))
    return {"project_path": str(copied), "baseline": baseline, "evidence": {
        "prior_report_path": str(report_path), "prior_report_sha256": sha256(report_bytes).hexdigest(),
        "prior_run_id": report["run_id"], "prior_report_status": "blocked",
        "prior_shutdown_status": "passed", "continuation_type": "native_explorer_checkpoint",
        "prior_saved_receipt": receipt, "construction_sha256": construction.sha256,
        "closure_files": [{"ref": ref, "sha256": sha256(data).hexdigest(), "bytes": len(data)}
                          for ref, data in closure], "closure_bytes": total,
        "withheld_pixels_transmitted": False, "oracle_transmitted": False,
        "old_receipt_reusable_as_live_authority": False, **prior}}
