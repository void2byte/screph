"""Opt-in live qualification of one delegated Agent task and a frozen UI recipe."""

from __future__ import annotations

from hashlib import sha256
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from screen_selector.selector.domain.image_source import CanvasImageSource

from .agent_setup import prepare_agent
from .base import LiveJourneyExecution, PrerequisiteUnavailable
from .code_candidate_receipt import resolve_code_candidate
from .delegated_workflow_fixture import (
    evaluate_cv_transfer, evaluate_semantic_regions, extract_semantic_canvas_regions,
    freeze_saved_cv_bindings, materialize_delegated_fixture, release_validation_fixture, verify_fixture_image,
    run_frozen_cv_bindings, runtime_frame_digest, runtime_semantic_regions,
)


SCENARIO_STAGES = ("inspect", "markup", "cv", "project", "code")
STAGE_ACTIONS = {
    "markup": ("canvas.create_regions",),
    "cv": ("cv.create_pipeline_draft", "cv.patch_pipeline_spec", "cv.create_graph_draft", "cv.patch_graph_spec"),
    "project": ("project.save_current",),
    "code": ("project.handoff_to_code",),
}
TASK_BASE = (
    "Проанализируй прикреплённый кадр интерфейса. Используй инструменты Screph и "
    "оригинальные пиксели изображения. Найди пять смысловых областей: навигационную панель, "
    "адресную строку, поле поиска, область списка файлов и строку заголовков столбцов. "
    "Не используй координаты из текста запроса: определи их по самому изображению. "
)
TASK_DYNAMIC_CV = (
    "Рамки первого кадра — только подготовительная аннотация. Настрой и привяжи к устойчивым "
    "объектам Canvas редактируемую схему CV, которая по пикселям, границам или визуальным "
    "разделителям снова определит эти пять областей при изменении размера и расположения. "
    "Методы и параметры выбери сам; не используй постоянные координаты этого кадра как рецепт. "
    "Вход CV — полное исходное изображение, а не масштабируемая рамка выделения. "
    "Выход должен содержать вычисленные границы с именами navigation, address, search, file_area, "
    "column_headers либо одну вычисленную границу для каждой одноимённой привязки. "
    "Общий охват маски или OCR внутри заранее заданных рамок не считается поиском границ. "
    "Проверь запуск схемы и сохрани проект с её привязками. "
)
TASK_BY_STAGE = {
    "inspect": "Опиши найденные области и их взаимное расположение, ничего не меняй.",
    "markup": (
        "Создай для них редактируемые прямоугольные рамки Canvas одним или несколькими действиями. "
        "Назови рамки точно navigation, address, search, file_area, column_headers соответственно. "
        "Проверь готовую разметку и заверши задачу."
    ),
    "cv": (
        "Создай редактируемые прямоугольные рамки Canvas с именами navigation, address, search, "
        "file_area, column_headers. " + TASK_DYNAMIC_CV + "Заверши задачу."
    ),
    "project": (
        "Создай редактируемые прямоугольные рамки Canvas с именами navigation, address, search, "
        "file_area, column_headers. " + TASK_DYNAMIC_CV +
        "Проверь, что сохранённый канонический проект содержит редактируемый рецепт."
    ),
    "code": (
        "Создай редактируемые прямоугольные рамки Canvas с именами navigation, address, search, "
        "file_area, column_headers. " + TASK_DYNAMIC_CV +
        "Передай именно сохранённую редакцию в настроенный Screph Code, дождись результата и проверь его. "
        "Кодовый результат должен исполнять сохранённую схему CV через штатный runtime, "
        "не заменяя её координатами или другим детектором, и быть самостоятельным редактируемым Python-файлом. "
        "Его конечный контракт: "
        "принимает --image <путь> --output <путь> и записывает UTF-8 JSON вида "
        "{\"regions\":[{\"name\":<одно из navigation,address,search,file_area,column_headers>,"
        "\"box\":[x,y,width,height]}],\"texts\":[...]}; координаты относятся к исходному изображению. "
        "Не используй фиксированные координаты этого примера: программа должна работать на другом кадре."
    ),
}


def _task_text(stage: str, additional_task: str = "") -> str:
    task = TASK_BASE + TASK_BY_STAGE[stage]
    if additional_task.strip():
        task += "\n\nДополнительные требования пользователя к результату:\n" + additional_task.strip()
    return task


def _delegated_at_boundary(window) -> bool:
    """Do not race the host's queued apply/resume between native model turns."""
    if window.is_chat_busy() or window._pending_chat_turns:
        return False
    phase = window._task_state.phase
    if phase in {"completed", "blocked", "failed", "cancelled"}:
        return True
    if phase != "awaiting_confirmation":
        return False
    interaction = getattr(window, "_task_interaction", None)
    grant = getattr(getattr(window, "_delegated_execution", None), "grant", None)
    return bool(getattr(interaction, "pending", False) or grant is None or grant.revoked_reason)


def _action_evidence(records: list[dict]) -> list[dict]:
    """Bounded action ledger; preview tokens and unrestricted payloads stay out."""
    result = []
    for row in records[-100:]:
        metadata = dict(row.get("metadata") or {})
        output = dict(metadata.get("output_payload") or {})
        preview = dict(metadata.get("preview_payload") or {})
        result.append({
            "source": "workspace_action_card",
            "kind": row.get("action_kind"), "status": row.get("status"),
            "phase": metadata.get("phase"), "error_code": row.get("error_code"),
            "preview_count": preview.get("count"), "applied_count": output.get("count"),
            "saved_project_path": output.get("saved_project_path", ""),
            "saved_receipt": output.get("saved_receipt", ""),
            "dispatch_token": output.get("dispatch_token", ""),
            "request_path": output.get("request_path", ""),
            "job_id": output.get("job_id", ""),
            "delivery_id": output.get("delivery_id", ""),
            "observed_state": output.get("observed_state", ""),
            "result_observed": output.get("result_observed", False),
            "completion_status": output.get("completion_status", ""),
            "task_objective": output.get("task_objective", ""),
            "runnable_candidate": output.get("runnable_candidate"),
            "native_execution": output.get("native_execution", {}),
        })
    return result


def _owner_evidence(records: list[dict]) -> list[dict]:
    """Include tool reads, which do not create workspace action cards."""
    result = []
    for row in records[-200:]:
        if row.get("event") not in {"action_apply", "action_preview"}:
            continue
        output = dict(row.get("output_payload") or {})
        preview = dict(row.get("preview_payload") or {})
        result.append({
            "source": "owner_tool_history",
            "kind": row.get("action_kind"), "status": row.get("status"),
            "phase": row.get("event"), "error_code": row.get("error_code"),
            "preview_count": preview.get("count"), "applied_count": output.get("count"),
            "saved_project_path": output.get("saved_project_path", ""),
            "saved_receipt": output.get("saved_receipt", ""),
            "dispatch_token": output.get("dispatch_token", ""),
            "job_id": output.get("job_id", ""),
            "delivery_id": output.get("delivery_id", ""),
            "observed_state": output.get("observed_state", ""),
            "result_observed": output.get("result_observed", False),
            "completion_status": output.get("completion_status", ""),
            "task_objective": output.get("task_objective", ""),
            "runnable_candidate": output.get("runnable_candidate"),
            "native_execution": output.get("native_execution", {}),
        })
    return result


def _cv_owner_details(records: list[dict]) -> list[dict]:
    """Retain bounded, already-redacted owner recipes/results for failed runs."""
    kinds = {"cv.inspect_workflow", "cv.read_run_result", "cv.run_status", "cv.assign_current_workflow",
             "cv.select_method", "cv.set_input_scope", "cv.create_pipeline_draft", "cv.patch_pipeline_spec",
             "cv.create_graph_draft", "cv.patch_graph_spec", "cv.apply_param_patch"}
    selected = [row for row in records if row.get("action_kind") in kinds
                and row.get("event") in {"action_apply", "action_preview"}][-32:]
    details = []
    for row in selected:
        item = {"kind": row["action_kind"], "status": row.get("status"), "error_code": row.get("error_code"),
                "message": str(row.get("message") or "")[:512],
                "input": dict(row.get("input_payload") or {}), "output": dict(row.get("output_payload") or {})}
        encoded = json.dumps(item, sort_keys=True, ensure_ascii=False).encode("utf-8")
        if len(encoded) > 64_000:
            item = {"kind": item["kind"], "status": item["status"], "error_code": item["error_code"],
                    "message": item["message"],
                    "omitted_large_payload": True, "bytes": len(encoded), "sha256": sha256(encoded).hexdigest()}
        details.append(item)
    return details


def _trusted_saved_project_receipt(window, canvas, owner_records: list[dict]) -> dict:
    """Resolve one current host save, never a path from redacted/model history.

    AgentTaskState records the local ActionResult before storage redaction. Its
    action ID must also be an applied grant receipt and an actual owner event;
    the immutable receipt fields must agree across those two representations.
    """
    from screen_selector.selector.persistence.project_location import read_project_document, safe_project_path

    task = window._task_state
    grant = getattr(getattr(window, "_delegated_execution", None), "grant", None)
    if (grant is None or grant.revoked_reason or not task.task_id or grant.task_id != task.task_id):
        raise ValueError("Saved project has no current delegated task authority")
    save = next((row for row in reversed(task.decisions)
                 if row.get("kind") == "project.save_current" and row.get("decision") == "approved"
                 and row.get("status") == "applied"), None)
    if save is None:
        raise ValueError("Current task has no applied local save receipt")
    action_id = save.get("action_id")
    authorized = grant.receipts.get(action_id)
    if not isinstance(authorized, dict) or authorized.get("kind") != "project.save_current" or authorized.get("status") != "applied":
        raise ValueError("Saved project is not correlated with its applied task grant")
    events = [row for row in owner_records if row.get("request_id") == action_id
              and row.get("event") == "action_apply" and row.get("action_kind") == "project.save_current"
              and row.get("status") == "applied"]
    if len(events) != 1:
        raise ValueError("Saved project has no unambiguous applied owner event")
    receipt = (save.get("output") or {}).get("saved_receipt")
    fields = {"receipt_id", "canonical_path", "canonical_sha256", "project_id", "generation_id", "manifest_sha256"}
    if (not isinstance(receipt, dict) or set(receipt) != fields
            or any(not isinstance(receipt[key], str) or not receipt[key] for key in fields)):
        raise ValueError("Local saved project receipt is malformed")
    if len(receipt["receipt_id"]) != 32 or any(char not in "0123456789abcdef" for char in receipt["receipt_id"]):
        raise ValueError("Local saved project receipt has no owner-issued identity")
    persisted = (events[0].get("output_payload") or {}).get("saved_receipt")
    if not isinstance(persisted, dict) or any(persisted.get(key) != receipt[key] for key in fields - {"canonical_path"}):
        raise ValueError("Local save receipt differs from the applied owner identity")
    # These are current publication identifiers, not free-form model digests.
    for key in ("canonical_sha256", "manifest_sha256"):
        value = receipt[key]
        if not value.startswith("sha256:") or len(value) != 71 or any(character not in "0123456789abcdef" for character in value[7:]):
            raise ValueError("Saved project receipt requires a canonical sha256 digest")
    local_path = Path(receipt["canonical_path"])
    if not local_path.is_absolute():
        raise ValueError("Local saved project receipt has no absolute owner path")
    path = safe_project_path(local_path)
    if not Path(grant.output_root).is_absolute():
        raise ValueError("Delegated output scope has no absolute owner root")
    root = safe_project_path(grant.output_root)
    if not path.is_relative_to(root):
        raise ValueError("Saved project is outside the delegated output scope")
    if any(safe_project_path(value) != path for value in (
            grant.project_path, window.context.project_path, canvas.current_project_file_path)):
        raise ValueError("Saved project receipt does not identify the current owner project")
    payload, digest = read_project_document(path)
    if (payload.get("json_role") != "canonical_project"
            or (payload.get("project_info") or {}).get("project_id") != receipt["project_id"]
            or receipt["canonical_sha256"] != "sha256:" + digest):
        raise ValueError("Saved project receipt no longer matches canonical bytes or project identity")
    return {"source": "host_task_save_receipt", "action_id": action_id,
            "saved_project_path": str(path), "saved_receipt": deepcopy(receipt),
            "report_receipt": deepcopy(persisted)}


def _job_observations(decisions: list[dict]) -> list[dict]:
    """Record host-owned terminal observations without counting them as model calls."""
    result = []
    for row in decisions[-100:]:
        if row.get("decision") != "job_observed":
            continue
        output = row.get("output")
        if not isinstance(output, dict):
            continue
        result.append({
            "source": "task_job_observation", "kind": row.get("kind"),
            "correlation": dict(row.get("correlation") or {}),
            "observed_state": output.get("observed_state", ""),
            "result_observed": output.get("result_observed", False),
            "completion_status": output.get("completion_status", ""),
            "task_objective": output.get("task_objective", ""),
            "runnable_candidate": output.get("runnable_candidate"),
            "native_execution": output.get("native_execution", {}),
            "delivery_id": output.get("delivery_id", ""),
            "job_id": output.get("job_id", ""),
            "state": output.get("state", ""),
        })
    return result


def _matching_code_observation(actions: list[dict], jobs: list[dict], *,
                               trusted_receipt: dict, report_receipt: dict) -> dict | None:
    """Admit the exact dispatch through its already-proven local/report receipts."""
    def same_authority(left, right):
        fields = {"receipt_id", "canonical_path", "canonical_sha256", "project_id", "generation_id", "manifest_sha256"}
        # Paths are display metadata and can be redacted at each history boundary.
        # Only the owner-issued identity and its exact publication may correlate.
        return (isinstance(left, dict) and isinstance(right, dict)
                and set(left) == fields and set(right) == fields
                and all(isinstance(left[key], str) and left[key] and left[key] == right[key]
                        for key in fields - {"canonical_path"}))

    if not same_authority(trusted_receipt, report_receipt):
        return None
    handoffs = [row for row in actions if row.get("kind") == "project.handoff_to_code"
                and row.get("status") == "applied" and same_authority(row.get("saved_receipt"), report_receipt)]
    for row in reversed(jobs + actions):
        if row.get("kind") != "project.handoff_status" or not row.get("runnable_candidate"):
            continue
        correlation = row.get("correlation") or {}
        for handoff in handoffs:
            direct = bool(handoff.get("delivery_id") and row.get("delivery_id") == handoff["delivery_id"])
            async_match = (bool(handoff.get("dispatch_token"))
                           and correlation.get("dispatch_token") == handoff["dispatch_token"]
                           and same_authority(correlation.get("saved_receipt"), trusted_receipt))
            if direct or async_match:
                return row
    return None


def _applied_kinds(actions: list[dict]) -> set[str]:
    return {str(row.get("kind")) for row in actions if row.get("status") == "applied"}


def _stage_statuses(stage: str, actions: list[dict], markup_passed: bool,
                    *, cv_transfer_passed: bool = False) -> dict[str, str]:
    """Separate reached/blocked stages; later stages never inherit a false pass."""
    requested = SCENARIO_STAGES.index(stage)
    applied = _applied_kinds(actions)
    statuses = {name: "not_requested" for name in SCENARIO_STAGES}
    statuses["inspect"] = "passed"
    if requested >= 1:
        statuses["markup"] = "passed" if markup_passed and "canvas.create_regions" in applied else "failed"
    for index, name in enumerate(SCENARIO_STAGES[2:], start=2):
        if requested >= index:
            if name == "cv":
                statuses[name] = "passed" if cv_transfer_passed else "blocked"
            else:
                statuses[name] = ("blocked" if name == "code" else
                                  "passed" if cv_transfer_passed and any(kind in applied for kind in STAGE_ACTIONS[name]) else "blocked")
    return statuses


def _validation_regions(payload: dict, *, width: int, height: int) -> dict:
    """Parse the generated program's finite result, never its implementation."""
    from .delegated_workflow_fixture import REGIONS

    if not isinstance(payload, dict) or set(payload) != {"regions", "texts"}:
        raise ValueError("Generated result has no finite regions/texts contract")
    rows, texts = payload["regions"], payload["texts"]
    if not isinstance(rows, list) or len(rows) > 40 or not isinstance(texts, list) or len(texts) > 200:
        raise ValueError("Generated result exceeds its finite contract")
    if any(not isinstance(text, str) or len(text) > 400 for text in texts):
        raise ValueError("Generated text result is invalid")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"name", "box"} or row["name"] not in REGIONS:
            raise ValueError("Generated region has an unknown semantic name")
        box = row["box"]
        if not isinstance(box, list) or len(box) != 4 or any(type(value) not in (int, float) or not math.isfinite(value) for value in box):
            raise ValueError("Generated region has an invalid box")
        x, y, w, h = box
        if row["name"] in result or not (0 <= x < width and 0 <= y < height and w >= 1 and h >= 1 and x + w <= width and y + h <= height):
            raise ValueError("Generated region is duplicate or outside the source")
        result[row["name"]] = (x, y, x + w, y + h)
    return result


def _has_code_contract(objective: str) -> bool:
    text = objective.casefold()
    return all(token in text for token in ("--image", "--output", "regions", "texts"))


def _run_frozen_candidate(candidate: dict, validation, output: Path, frozen_cv: dict,
                          *, should_stop=lambda: False) -> dict:
    """Run exact Code-authored bytes against the held-out frame with a time cap."""
    if not isinstance(candidate, dict):
        raise PrerequisiteUnavailable("Code delivery has no runnable candidate")
    raw_path, expected, raw_workspace = candidate.get("path"), candidate.get("sha256"), candidate.get("workspace")
    if not isinstance(raw_path, str) or not isinstance(expected, str) or not isinstance(raw_workspace, str):
        raise PrerequisiteUnavailable("Code delivery has no path, workspace and SHA-256")
    original = Path(raw_path)
    if original.is_symlink():
        raise ValueError("Runnable candidate must not be a symlink")
    source = original.resolve(strict=True)
    workspace = Path(raw_workspace).resolve(strict=True)
    if not source.is_relative_to(workspace) or not source.is_file() or source.suffix.lower() != ".py" or source.stat().st_size > 1_000_000:
        raise ValueError("Runnable candidate is not a bounded Python file")
    digest = sha256(source.read_bytes()).hexdigest()
    if expected.removeprefix("sha256:").lower() != digest:
        raise ValueError("Runnable candidate changed after delivery")
    verify_fixture_image(validation)
    expected_frame_digest = runtime_frame_digest(validation.path)
    frozen = output / "frozen-model-code.py"
    shutil.copy2(source, frozen)
    if sha256(frozen.read_bytes()).hexdigest() != digest:
        raise ValueError("Frozen model code changed while being copied")
    compile(frozen.read_bytes(), str(frozen), "exec")
    result_file = output / "validation-result.json"
    trace_file = output / "code-runtime-trace.json"
    safe_env = {key: value for key, value in os.environ.items()
                if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "PYTHONIOENCODING"}}
    wrapper = Path(__file__).with_name("delegated_code_validation.py")
    command = [sys.executable, "-I", str(wrapper), "--candidate", str(frozen),
               "--candidate-sha256", digest, "--image", str(validation.path), "--output", str(result_file),
               "--trace", str(trace_file), "--project-sha256", frozen_cv["project_sha256"]]
    stdout_file, stderr_file = output / "validation-stdout.txt", output / "validation-stderr.txt"
    with stdout_file.open("wb") as stdout_stream, stderr_file.open("wb") as stderr_stream:
        process = subprocess.Popen(command, cwd=output, env=safe_env, stdin=subprocess.DEVNULL,
                                   stdout=stdout_stream, stderr=stderr_stream,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = monotonic() + 90
        try:
            while process.poll() is None:
                if (should_stop() or monotonic() >= deadline or
                        stdout_file.stat().st_size > 1_000_000 or stderr_file.stat().st_size > 1_000_000):
                    process.kill()
                    process.wait(timeout=5)
                    raise RuntimeError("Generated code validation was cancelled, timed out or exceeded output limits")
                try:
                    process.wait(timeout=.2)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    stdout, stderr = stdout_file.read_bytes(), stderr_file.read_bytes()
    evidence = {"candidate_path": str(source), "frozen_path": str(frozen), "sha256": digest,
                "validation_image": str(validation.path), "validation_source_sha256": validation.sha256,
                "validation_frame_sha256": expected_frame_digest,
                "runtime_trace_path": str(trace_file), "project_sha256": frozen_cv["project_sha256"],
                "exit_code": process.returncode, "stdout_tail": stdout[-4000:].decode("utf-8", "replace"),
                "stderr_tail": stderr[-4000:].decode("utf-8", "replace")}
    try:
        verify_fixture_image(validation)
    except (OSError, ValueError):
        return {**evidence, "status": "failed", "reason": "Validation image changed during Code execution"}
    if (process.returncode != 0 or not result_file.is_file() or result_file.stat().st_size > 64_000
            or not trace_file.is_file() or trace_file.stat().st_size > 512_000):
        return {**evidence, "status": "failed", "reason": "No bounded successful output"}
    result_bytes = result_file.read_bytes()
    try:
        payload = json.loads(result_bytes.decode("utf-8"))
        regions = _validation_regions(payload, width=validation.width, height=validation.height)
        trace = json.loads(trace_file.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError, TypeError) as error:
        return {**evidence, "status": "failed", "reason": "Invalid Code output or execution trace: " + str(error)[:500]}
    if trace.get("format") != "screph.lab-project-cv-trace.v1" or not isinstance(trace.get("observations"), list):
        return {**evidence, "status": "failed", "reason": "No owner execution trace"}
    observed = trace["observations"]
    if any(not isinstance(row, dict) for row in observed):
        return {**evidence, "status": "failed", "reason": "Invalid runtime observation"}
    runtime = runtime_semantic_regions(observed, frozen_cv, width=validation.width, height=validation.height,
                                       frame_sha256=expected_frame_digest)
    all_bindings_called = ({row.get("subject_id") for row in observed}
                           == {row["subject_id"] for row in frozen_cv["bindings"]})
    backed = (set(regions) == set(runtime["regions"]) and
              all(all(abs(actual - expected) <= 1 for actual, expected in zip(box, runtime["regions"][name]))
                  for name, box in regions.items()))
    support = {"all_bindings_called": all_bindings_called, "output_backed_by_runtime": backed,
               "candidate_evaluation": runtime}
    if not runtime["passed"] or not all_bindings_called or not backed:
        return {**evidence, "status": "failed", "reason": "Code output is not backed by the frozen CV bindings",
                "runtime_evaluation": support}
    return {**evidence, "status": "completed", "output_sha256": sha256(result_bytes).hexdigest(),
            "regions": regions, "texts_count": len(payload["texts"]), "runtime_evaluation": support}


def _click_expected_artifact_consent(window, ex):
    """Answer only the real attachment consent dialog through its Yes button."""
    clicked = []
    timer = QTimer(window)
    timer.setInterval(25)
    deadline = monotonic() + 3

    def inspect():
        if monotonic() > deadline:
            timer.stop()
            return
        for dialog in QApplication.topLevelWidgets():
            if not isinstance(dialog, QMessageBox) or not dialog.isVisible():
                continue
            if dialog.windowTitle() != window.tr("Разрешить артефакты?"):
                continue
            guard = getattr(ex.context, "dialog_guard", None)
            if guard is not None:
                guard.defer_dialog(dialog, 3)
            button = dialog.button(QMessageBox.StandardButton.Yes)
            if button is not None:
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                clicked.append(True)
                timer.stop()
                if guard is not None:
                    guard.release_dialog(dialog)
                return

    timer.timeout.connect(inspect)
    timer.start()
    return timer, clicked


def delegated_workflow(ex):
    source = str(ex.parameters.get("fixture_directory") or "")
    stage = str(ex.parameters.get("stage") or "markup")
    if stage not in SCENARIO_STAGES:
        raise ValueError("Unsupported delegated workflow stage")
    if not source:
        raise PrerequisiteUnavailable("Supply fixture_directory with the two PNGs and manifest.json")
    images = materialize_delegated_fixture(source, ex.output)
    construction = images["construction"]
    task_text = _task_text(stage, str(ex.parameters.get("additional_task") or ""))
    ex.final_evidence.update(
        task_request={"sha256": sha256(task_text.encode("utf-8")).hexdigest(),
                      "characters": len(task_text), "submitted": False,
                      "additional_requirements": bool(str(ex.parameters.get("additional_task") or "").strip()),
                      "additional_checks": "require_separate_verification"},
        fixture={role: {"file": str(item.path) if role == "construction" else "withheld_until_artifact_freeze",
                        "sha256": item.sha256, "size": [item.width, item.height]}
                 for role, item in images.items()},
        stage_requested=stage,
        stages={name: "pending" if index <= SCENARIO_STAGES.index(stage) else "not_requested"
                for index, name in enumerate(SCENARIO_STAGES)},
    )
    image = QImage(str(construction.path))
    ex.canvas.set_image_source(CanvasImageSource.from_qimage(image))
    ex.scene.view.set_scale_factor(min(1.0, (ex.scene.view.width() - 25) / image.width(),
                                       (ex.scene.view.height() - 25) / image.height()))
    ex.canvas.set_object_display_mode("all")
    ex.canvas.update_view()
    before = set(ex.canvas.elements_map)
    for key, value in (("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.context.attachment_retention_mode", "full_project_artifacts")):
        ex.preserve_setting(key, value)
    if stage == "code":
        # This qualification owns a managed Code result, not a Desktop draft.
        ex.preserve_setting("codex_agent.use_desktop_ui", False)
    window = yield from prepare_agent(ex, require_image=True)
    ex.delegated_window = window
    mode = getattr(window.views, "task_mode_combo", None)
    if mode is None or mode.objectName() != "agent_workspace_task_mode":
        raise PrerequisiteUnavailable("The embedded Agent has no task-mode control")
    target_index = mode.findData("delegated")
    if target_index < 0:
        raise PrerequisiteUnavailable("The embedded Agent has no delegated task mode")
    mode.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.keyClick(mode, Qt.Key.Key_Home)
    for _ in range(target_index):
        QTest.keyClick(mode, Qt.Key.Key_Down)
    ex.check("Delegated mode was selected through the visible control", "delegated", mode.currentData(),
             matches=mode.currentData() == "delegated")
    from ..agent_composer import activate_composer_action
    yield from activate_composer_action(ex, window, window.views.frame_attachment.capture_action)
    attached = window.views.frame_attachment.frame
    ex.check("Construction frame attached from current Canvas source", [construction.width, construction.height],
             [getattr(attached, "width", None), getattr(attached, "height", None)],
             matches=attached is not None and (attached.width, attached.height) == (construction.width, construction.height))
    ex.final_evidence["attached_frame"] = attached.reference()
    prior_owner_requests = {row.get("request_id") for row in window.runtime.history_store.load_recent(limit=500)}
    prior_timeline_ids = {row.get("id") for row in window.store.load_timeline(limit=500)}
    window.set_initial_task(task_text)
    consent_timer, consent_clicks = _click_expected_artifact_consent(window, ex)
    QTest.mouseClick(window.views.send_btn, Qt.MouseButton.LeftButton)
    ex.final_evidence["task_request"]["submitted"] = True
    consent_timer.stop()
    ex.final_evidence["artifact_consent_clicks"] = len(consent_clicks)
    yield ex.wait(lambda: _delegated_at_boundary(window),
                  "Delegated Agent reached a terminal or review boundary",
                  ex.context.model_budget.limits.native_request_seconds + 120)
    owner_records = [row for row in window.runtime.history_store.load_recent(limit=500)
                     if row.get("request_id") not in prior_owner_requests]
    turn_reports = [dict(row.get("metadata") or {}).get("diagnostics") or {}
                    for row in window.store.load_timeline(limit=500)
                    if row.get("id") not in prior_timeline_ids and row.get("kind") == "agent_response"]
    card_actions = _action_evidence(window.store.load_actions(limit=120))
    owner_actions = _owner_evidence(owner_records)
    job_observations = _job_observations(window._task_state.decisions)
    actions = card_actions + owner_actions
    ex.final_evidence.update(agent_actions=actions, job_observations=job_observations,
                             cv_owner_details=_cv_owner_details(owner_records),
                             task_phase=window._task_state.phase,
                             task_memory=window._task_state.snapshot(),
                             agent_usage=window._usage_accumulator.snapshot(),
                             model_tool_calls=sum(int(row.get("tool_calls") or 0) for row in turn_reports),
                             owner_action_events=len(owner_actions),
                             model_turn_diagnostics=[{"code": row.get("code", ""),
                                                      "tool_calls": row.get("tool_calls", 0),
                                                      "backend": row.get("backend", ""),
                                                      "failure_type": str(row.get("failure_type") or "")[:160],
                                                      "failure_location": str(row.get("failure_location") or "")[:300]}
                                                     for row in turn_reports],
                             proposals=sum(1 for row in card_actions if row.get("phase") == "proposed_action"),
                             reviewed_applies=sum(1 for row in card_actions if row.get("phase") == "approve_apply"
                                                  and row.get("status") == "applied"))
    delivered_hashes = dict(window._task_state.image_digests)
    ex.final_evidence["delivered_image_hashes"] = delivered_hashes
    messages = window.store.load_messages(limit=30)
    assistant = next((row for row in reversed(messages)
                      if row.get("role") == "assistant"
                      and dict(row.get("metadata") or {}).get("chat_result_status")), None)
    if assistant is not None:
        metadata = dict(assistant.get("metadata") or {})
        ex.final_evidence["agent_terminal"] = {
            "status": metadata.get("chat_result_status", ""),
            "code": metadata.get("code", ""),
            "answer": str(assistant.get("content") or "")[:2000],
        }
    image_delivered = delivered_hashes.get(attached.image_id) == attached.reference()["sha256"]
    ex.check("Attached construction pixels reached the model", attached.reference()["sha256"],
             delivered_hashes.get(attached.image_id),
             matches=image_delivered)
    ex.check("Real embedded model answered the delegated task", "assistant response", bool(assistant),
             matches=assistant is not None)
    if stage == "inspect":
        from ai_agent.contracts import ActionRiskLevel
        applied_specs = [window.runtime.action_router.registry.get(kind) for kind in _applied_kinds(actions)]
        inspection_passed = (image_delivered and assistant is not None
                             and window._task_state.phase == "completed"
                             and set(ex.canvas.elements_map) == before
                             and all(spec is not None and spec.risk_level == ActionRiskLevel.READ_ONLY
                                     for spec in applied_specs))
        ex.check("Read-only inspection completed", "completed", window._task_state.phase,
                 matches=inspection_passed)
        ex.final_evidence["stages"]["inspect"] = "passed" if inspection_passed else "failed"
        return
    candidates = extract_semantic_canvas_regions(ex.canvas.elements_map, ids_before=before)
    construction_result = evaluate_semantic_regions(candidates, construction)
    ex.final_evidence["construction_evaluation"] = construction_result
    ex.final_evidence["stages"] = _stage_statuses(stage, actions, construction_result["passed"])
    ex.final_evidence["stages"]["inspect"] = "passed" if image_delivered and assistant is not None else "failed"
    ex.check("Model-authored Canvas markup covers the independent construction references",
             "five semantic regions; IoU >= 0.55", construction_result,
             matches=construction_result["passed"] and "canvas.create_regions" in _applied_kinds(actions))
    # Freeze only evidence actually authored by the embedded Agent. The Lab
    # does not synthesize a transfer recipe or an automation program.
    canonical = json.dumps(candidates, sort_keys=True, separators=(",", ":"))
    markup_digest = sha256(canonical.encode("utf-8")).hexdigest()
    ex.final_evidence["frozen_model_markup"] = {
        "sha256": markup_digest, "boxes": candidates,
        "construction_source_sha256": construction.sha256,
    }
    ex.final_evidence["validation"] = {"status": "withheld", "source_sha256": images["validation"].sha256}
    if stage in {"cv", "project", "code"}:
        save = _trusted_saved_project_receipt(window, ex.canvas, owner_records)
        saved_path = save["saved_project_path"]
        ex.final_evidence["trusted_project_save"] = {
            "source": save["source"], "action_id": save["action_id"], "path": saved_path,
            **{key: value for key, value in save["saved_receipt"].items() if key != "canonical_path"}}
        ex.check("Saved project receipt resolves to an existing canonical project", "saved file and receipt",
                 ex.final_evidence["trusted_project_save"],
                 matches=Path(saved_path).is_file())
        try:
            frozen_cv = freeze_saved_cv_bindings(saved_path, ex.output)
        except (ValueError, OSError):
            ex.final_evidence["stages"]["cv"] = "failed"
            raise
        ex.final_evidence["frozen_cv"] = frozen_cv
        receipt = save["saved_receipt"]
        ex.check("Frozen project matches the exact save publication receipt",
                 {"canonical_sha256": "sha256:" + frozen_cv["project_sha256"], "project_id": frozen_cv["project_id"]}, receipt,
                 matches=isinstance(receipt, dict) and receipt.get("canonical_sha256") == "sha256:" + frozen_cv["project_sha256"]
                 and receipt.get("project_id") == frozen_cv["project_id"]
                 and receipt.get("canonical_path") == frozen_cv["saved_project_path"])
        validation = release_validation_fixture(images["validation"], ex.output)
        ex.final_evidence["fixture"]["validation"]["file"] = str(validation.path)
        ex.final_evidence["validation"]["status"] = "released_after_cv_freeze"
        from .llm_services import worker

        def checkpoint():
            if ex.cancel_requested:
                raise RuntimeError("Frozen CV validation cancelled")

        for role, item in (("construction", construction), ("validation", validation)):
            result = yield from worker(ex, lambda item=item: run_frozen_cv_bindings(
                frozen_cv, item, checkpoint=checkpoint), operation=f"cv.transfer_{role}")
            ex.final_evidence[f"cv_{role}_execution"] = result
        transfer = evaluate_cv_transfer(ex.final_evidence["cv_construction_execution"],
                                        ex.final_evidence["cv_validation_execution"],
                                        (construction.width, construction.height), (validation.width, validation.height))
        ex.final_evidence["cv_transfer_evaluation"] = transfer
        ex.final_evidence["validation"] = {"status": "evaluated_by_frozen_cv",
                                          **ex.final_evidence["cv_validation_execution"]["semantic_evaluation"]}
        ex.final_evidence["stages"] = _stage_statuses(stage, actions, construction_result["passed"],
                                                     cv_transfer_passed=transfer["passed"])
        ex.final_evidence["stages"]["inspect"] = "passed" if image_delivered and assistant is not None else "failed"
        if not transfer["passed"]:
            ex.final_evidence["stages"]["cv"] = "failed"
        ex.check("Exact saved CV bindings localize actual boundaries on both image sizes",
                 "five source regions on both images; exact provenance and independent IoU >= 0.55",
                 transfer, matches=transfer["passed"])
        if stage in {"project", "code"}:
            ex.check("Project stage retains the validated canonical project and receipt", "validated CV and saved project",
                     ex.final_evidence["stages"]["project"], matches=ex.final_evidence["stages"]["project"] == "passed")
    if stage == "code":
        ex.check("Agent sent saved project to the coding owner", "project.handoff_to_code applied",
                 sorted(_applied_kinds(actions)), matches="project.handoff_to_code" in _applied_kinds(actions))
        status = _matching_code_observation(actions, job_observations,
                                            trusted_receipt=save["saved_receipt"], report_receipt=save["report_receipt"])
        if (status is None or status.get("completion_status") != "completed"
                or status.get("observed_state") != "terminal" or not status.get("result_observed")):
            ex.final_evidence["stages"]["code"] = "blocked"
            raise PrerequisiteUnavailable("Code handoff returned no completed runnable candidate")
        if not _has_code_contract(str(status.get("task_objective") or "")):
            ex.final_evidence["stages"]["code"] = "blocked"
            raise PrerequisiteUnavailable("Code handoff objective omitted the validation invocation/output contract")
        try:
            candidate_receipt = resolve_code_candidate(window, saved_receipt=save["saved_receipt"], observation=status)
            result = yield from worker(ex, lambda: _run_frozen_candidate(
                candidate_receipt, validation, ex.output, frozen_cv,
                should_stop=lambda: ex.cancel_requested), operation="code.validation_execution")
        except Exception:
            ex.final_evidence["stages"]["code"] = "failed"
            raise
        ex.final_evidence["fixture"]["validation"]["file"] = result["validation_image"]
        ex.final_evidence["code_execution"] = {key: value for key, value in result.items() if key != "regions"}
        if result["status"] != "completed":
            ex.final_evidence["stages"]["code"] = "failed"
        ex.check("Exact generated code executes on the held-out image", "exit 0 and finite JSON output",
                 ex.final_evidence["code_execution"], matches=result["status"] == "completed")
        validation = images["validation"]
        # The evaluator reads only Code output; its private reference boxes did
        # not enter the prompt, Handoff objective or generated program.
        validation_result = evaluate_semantic_regions(result["regions"], validation, strict_boundaries=True)
        ex.final_evidence["validation"] = {**validation_result, "status": "evaluated",
                                           "code_sha256": result["sha256"],
                                           "output_sha256": result["output_sha256"]}
        ex.check("Generated program localizes five semantic areas on the held-out image",
                 "IoU >= 0.85, every boundary within tolerance and semantic relations", validation_result,
                 matches=validation_result["passed"])
        ex.final_evidence["stages"]["code"] = "passed"


class DelegatedWorkflowExecution(LiveJourneyExecution):
    """Stop and drain the native Agent worker before Lab restores the scene."""

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        window = getattr(self, "delegated_window", None)
        if window is not None and window.is_chat_busy():
            if not getattr(self, "_delegated_draining", False):
                self._delegated_draining = True
                self._delegated_deadline = monotonic() + 8
                window.stop_task()
            if window.is_chat_busy() and monotonic() < self._delegated_deadline:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            if window.is_chat_busy():
                self.context.session_tainted = True
                self.retain_project = True
                self.cleanup.pop_all()
                self.final_evidence["cleanup_requires_process_restart"] = True
                error = f"{error}; Agent worker did not stop before cleanup".lstrip("; ")
                blocked = False
        super()._finish(error, details, blocked=blocked)
