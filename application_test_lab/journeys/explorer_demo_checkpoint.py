"""Replay exact native-authored demo artifacts, without another model turn.

The source report keeps its original outcome. Old save/Code receipts prove
authorship only; they are never reused to authorize another Handoff.
"""

from hashlib import sha256
import json
import os
from pathlib import Path

from .explorer_items_checkpoint import _bytes, _path, _relative_file
from .explorer_items_evidence import freeze_linear_code_project
from .explorer_items_program import freeze_candidate


def _native_authorship(report, evidence):
    if (evidence.get("backend") != "codex" or evidence.get("model") != "gpt-6.1-sol"
            or evidence.get("task_phase") != "completed"
            or evidence.get("task_request", {}).get("submitted") is not True
            or evidence.get("task_request", {}).get("oracle_transmitted") is not False):
        raise ValueError("Demo checkpoint has no completed native Agent task")
    actions = evidence.get("agent_actions")
    if not isinstance(actions, list) or not 1 <= len(actions) <= 1000:
        raise ValueError("Demo checkpoint has no bounded owner action journal")
    required = {"cv.create_pipeline_draft", "cv.patch_pipeline_spec", "cv.review_pipeline_code",
                "cv.assign_current_workflow", "project.save_current"}
    applied = {row.get("kind") for row in actions if row.get("status") == "applied"
               and row.get("source") in {"workspace_action_card", "owner_tool_history"}}
    if not required.issubset(applied):
        raise ValueError("Demo checkpoint lacks native authoring, review, binding or save")
    cv = evidence.get("actual_agent_cv_run") or {}
    if not cv.get("job_id") or not cv.get("runtime_job_id"):
        raise ValueError("Demo checkpoint has no completed and read native CV result")
    native = evidence.get("code_native_execution") or {}
    if (native.get("backend") != "codex" or native.get("model") != "gpt-6.1-sol"
            or not all(native.get(key) for key in ("request_id", "thread_id", "turn_id"))):
        raise ValueError("Demo checkpoint has no native Code authorship identity")
    records = (report.get("model_usage") or {}).get("records")
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        raise ValueError("Demo checkpoint has no bounded model usage journal")
    completed = [row for row in records if row.get("status") == "completed"
                 and row.get("model") == "gpt-6.1-sol" and row.get("native_source") == "chatgpt"
                 and row.get("usage_status") == "reported" and row.get("thread_id") and row.get("turn_id")]
    if not any(row.get("feature") == "agent" for row in completed) or not any(
            row.get("feature") == "codegen" and row["thread_id"] == native["thread_id"]
            and row["turn_id"] == native["turn_id"] for row in completed):
        raise ValueError("Demo checkpoint has no matching completed Agent and Code turns")
    return native


def prepare_demo_checkpoint(report_path, output):
    from ide_interaction.agent_handoff_v2.snapshot.publisher import load_current_generation, validate_published_generation
    from screen_selector.selector.persistence.project_location import read_project_document

    report_path, output = _path(report_path), _path(output)
    if report_path.parent.name != "reports" or output.exists():
        raise ValueError("Demo checkpoint requires an explicit Lab report and new output")
    data = _bytes(report_path)
    report = json.loads(data.decode("utf-8"))
    if (report.get("format") != "screph.application-test-run-report.v1"
            or report.get("shutdown_status") != "passed" or report.get("process_exit_code") != 0
            or report.get("model_shutdown_error") or report.get("cancelled")):
        raise ValueError("Demo checkpoint requires a cleanly shut down source process")
    results = report.get("results")
    if (not isinstance(results, list) or len(results) != 1
            or results[0].get("scenario_id") != "demo.explorer-agent"):
        raise ValueError("Demo checkpoint requires exactly one Explorer demo result")
    result = results[0]
    if result.get("status") != "passed" and not (
            result.get("status") == "failed"
            and result.get("summary") == "cleanup failed: Owned detached Code instances did not stop"):
        raise ValueError("Demo checkpoint did not finish authoring and Runtime checks")
    evidence = result["evidence"]
    native = _native_authorship(report, evidence)
    cases = evidence.get("runtime_cases")
    if (not isinstance(cases, list) or [row.get("stage") for row in cases] != ["runtime", "resize", "scroll"]
            or any(row.get("evaluation", {}).get("passed") is not True for row in cases)):
        raise ValueError("Demo checkpoint has no three independently verified Runtime cases")
    session = report_path.parent.parent
    prior_cv, prior_code = evidence["frozen_cv"], evidence["frozen_code"]
    save = evidence["trusted_project_save"]
    project = _path(save["saved_project_path"])
    if (not project.is_relative_to(session / "config/runtime/ai_assistant/projects")
            or project.parent.name != "SCREPH_SOURCE_PROJECT"):
        raise ValueError("Demo checkpoint project is not source-session owned")
    document, digest = read_project_document(project)
    published = validate_published_generation(load_current_generation(project))
    receipt = save["saved_receipt"]
    if (digest != prior_cv["project_sha256"] or receipt.get("canonical_sha256") != "sha256:" + digest
            or _path(receipt.get("canonical_path", "")) != project
            or receipt.get("project_id") != prior_cv["project_id"]
            or receipt.get("generation_id") != published.manifest.generation_id
            or receipt.get("manifest_sha256") != published.manifest_sha256_bytes
            or published.manifest.canonical["sha256_bytes"] != "sha256:" + digest):
        raise ValueError("Demo checkpoint differs from the native published save receipt")
    root = project.parent
    artifact_root = _path(root / document["artifact_root"])
    if artifact_root == root or not artifact_root.is_relative_to(root):
        raise ValueError("Demo checkpoint artifacts leave the source project")
    sources = document.get("source_images")
    if not isinstance(sources, list) or not 1 <= len(sources) <= 16:
        raise ValueError("Demo checkpoint has no bounded source image inventory")
    from PIL import Image
    for source in sources:
        path = _relative_file(root, source.get("path"))
        if not path.is_relative_to(artifact_root) or sha256(_bytes(path)).hexdigest() != source.get("sha256"):
            raise ValueError("Demo checkpoint source image changed after native authoring")
        with Image.open(path) as image:
            if (image.format != "PNG" or image.width * image.height > 16_777_216
                    or source.get("size_px") != {"w": image.width, "h": image.height}):
                raise ValueError("Demo checkpoint source image identity changed")
    files = [project, _relative_file(root, "SOURCE_PROJECT.json")]
    if (root / "cv_delivery.json").exists():
        files.append(_relative_file(root, "cv_delivery.json"))
    directories = 0
    for directory, subdirs, names in os.walk(artifact_root, followlinks=False):
        directories += 1
        if directories > 256:
            raise ValueError("Demo checkpoint artifact inventory is too large")
        for name in [*subdirs, *names]:
            _path(Path(directory) / name)
        files.extend(Path(directory) / name for name in names)
        if len(files) > 256:
            raise ValueError("Demo checkpoint artifact inventory is too large")
    closure, total = [], 0
    for path in files:
        payload = _bytes(path)
        total += len(payload)
        if total > 64 * 1024 * 1024:
            raise ValueError("Demo checkpoint exceeds its artifact byte budget")
        closure.append((path.relative_to(root).as_posix(), payload))
    code_path = _path(prior_code["path"])
    if not code_path.is_relative_to(session / "workspace/journeys"):
        raise ValueError("Demo checkpoint program is not source-session owned")
    if sha256(_bytes(code_path)).hexdigest() != prior_code["sha256"]:
        raise ValueError("Demo checkpoint program changed after native authorship")
    output.mkdir(parents=True, exist_ok=False)
    destination = output / "SCREPH_SOURCE_PROJECT"
    for ref, payload in closure:
        target = destination / ref
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    copied = destination / project.name
    frozen = freeze_linear_code_project(str(copied), output)
    if any(frozen[key] != prior_cv[key] for key in ("project_sha256", "project_id", "bindings", "code_blocks")):
        raise ValueError("Demo checkpoint changed the frozen native processing recipe")
    candidate = freeze_candidate({"path": str(code_path), "workspace": str(code_path.parent),
                                  "sha256": prior_code["sha256"]}, output / "frozen-code")
    return {"frozen": frozen, "candidate": candidate, "project_path": str(copied),
        "save": save, "evidence": {"continuation_type": "exact_native_artifacts_runtime_replay",
            "prior_report_path": str(report_path), "prior_report_sha256": sha256(data).hexdigest(),
            "prior_report_status": report["status"], "prior_run_id": report["run_id"],
            "code_native_execution": native, "old_receipt_reusable_as_live_authority": False,
            "model_called_on_replay": False, "closure_bytes": total}}
