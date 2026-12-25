"""Explicit preparation only: fresh production Agent turn in the managed Lab.

Never import this module from a playback scenario. The parent registers this
execution as an authoring-only scenario and supplies normal Test Lab limits.
"""
from hashlib import sha256
import json
from pathlib import Path

from utils.app_paths import get_resource_file

from ..journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from .contracts import (FORMAT, MANIFEST_FORMAT, ORIGIN, MAX_BYTES, digest_text,
                        recording_entry, validate_recording)

USAGE_FIELDS = frozenset({"prompt_tokens", "completion_tokens", "total_tokens", "cache_read_tokens",
                          "cache_write_tokens", "usage_complete", "cost_usd", "source", "scope"})


def verified_inputs(entry, *, fixtures_root=None):
    root = Path(fixtures_root) if fixtures_root is not None else get_resource_file("application_test_lab", "fixtures")
    root = root.resolve()
    verified = []
    for row in entry["inputs"]:
        path = (root / row["file"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Материал запроса выходит за границы fixtures")
        data = path.read_bytes()
        if len(data) != row["size_bytes"] or sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("Материал запроса изменён: " + row["file"])
        verified.append((row, path, data))
    return verified


def capture_result_is_accepted(result, *, annotation_proposal=False):
    from ai_agent.chat.contracts import AgentChatResult
    if not isinstance(result, AgentChatResult) or not result.answer.strip():
        return False
    if annotation_proposal:
        return (result.status == "awaiting_confirmation"
            and result.diagnostics.get("code") == "agent.tool_action_prepared"
            and len(result.proposed_actions) == 1
            and result.proposed_actions[0].get("kind") == "canvas.create_regions")
    return result.status == "completed" and not result.proposed_actions


def project_result_document(result, *, recording_id, entry, document_format, backend=None):
    """Bounded origin projection; deliberately excludes actions and authority.

    This projection does not certify completion or publish anything. Each
    publisher validates its own result state and archive contract separately.
    """
    from ai_agent.chat.contracts import AgentChatResult
    if not isinstance(result, AgentChatResult) or not result.answer.strip():
        raise ValueError("Требуется настоящий AgentChatResult с ответом")
    diagnostics, metadata = dict(result.diagnostics), dict(result.metadata)
    observed_backend = str(metadata.get("backend") or diagnostics.get("backend") or "")
    if backend is not None and observed_backend and observed_backend != backend:
        raise ValueError("Фактический исполнитель не совпадает с выбранным")
    backend = observed_backend or str(backend or "")
    provider = str(metadata.get("connection") or diagnostics.get("profile_id") or "")
    model = str(metadata.get("model_id") or diagnostics.get("model") or "")
    usage = dict(result.usage.get("turn") or result.usage)
    document = {"format": document_format, "recording_id": recording_id, "prompt": entry["prompt"],
                "answer": result.answer, "prompt_sha256": digest_text(entry["prompt"]),
                "answer_sha256": digest_text(result.answer), "inputs": entry["inputs"],
                "provenance": {"backend": backend, "provider": provider, "model": model,
                               "recorded_at": result.created_at,
                               "usage": {key: value for key, value in usage.items() if key in USAGE_FIELDS}},
                "origin_receipt": {"origin": ORIGIN, "status": result.status,
                    "request_id": result.request_id, "session_id": result.session_id,
                    "native_thread_id": str(metadata.get("native_thread_id") or diagnostics.get("native_thread_id") or ""),
                    "native_turn_id": str(metadata.get("native_turn_id") or diagnostics.get("native_turn_id") or ""),
                    "prompt_sha256": digest_text(entry["prompt"]), "answer_sha256": digest_text(result.answer)}}
    return document


def production_result_document(result, *, recording_id, entry, backend=None):
    if not capture_result_is_accepted(result):
        raise ValueError("Требуется завершённый настоящий AgentChatResult без предложений действий")
    document = project_result_document(result, recording_id=recording_id, entry=entry,
                                       document_format=FORMAT, backend=backend)
    validate_recording(document, recording_id=recording_id, entry=entry)
    return document


def export_result(result, *, recording_id, entry, output, backend=None):
    """Publish only an exact successful production result, never a canned reply."""
    from utils.file_publication import write_text_atomic
    if getattr(result, "proposed_actions", ()):
        raise ValueError("Совет агента содержит действия; запись не восстанавливает их полномочия")
    document = production_result_document(result, recording_id=recording_id, entry=entry, backend=backend)
    text = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    data = text.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("Ответ агента превышает допустимый размер публикации")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    path = output / (recording_id + ".json")
    # The digest must also match a checkout, which stores the recording with LF.
    with path.open("xb") as stream:
        stream.write(data)
    data = path.read_bytes()
    if json.loads(data) != document or len(data) > MAX_BYTES:
        raise ValueError("Опубликованная запись не прошла read-back")
    published_entry = {**entry, "status": "recorded", "file": path.name,
                       "sha256": sha256(data).hexdigest(), "size_bytes": len(data)}
    manifest = {"format": MANIFEST_FORMAT, "recordings": {recording_id: published_entry}}
    write_text_atomic(output / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", overwrite=False)
    return {"recording_id": recording_id, "recording_file": str(path), "manifest_file": str(output / "manifest.json"),
            "sha256": published_entry["sha256"], "size_bytes": len(data),
            "origin_receipt": document["origin_receipt"], "provenance": document["provenance"]}


def capture_agent_reply(ex, *, entry, fixtures_root=None, capture_scope=None, annotation_proposal=False):
    """Single fresh request; preparation and model requests occur only here."""
    from ..journeys.agent_setup import prepare_agent
    entry = dict(entry)
    inputs = verified_inputs(entry, fixtures_root=fixtures_root)
    images = [(row, path) for row, path, _ in inputs if row["kind"] == "image"]
    if len(images) != 1:
        raise PrerequisiteUnavailable("Authoring требует ровно одно собственное изображение")
    # An explicit, integrity-bound saved CV contract can accompany Code's
    # image. These are demonstration assets, never ambient project histories.
    contexts = []
    for row, _path, data in inputs:
        if row["kind"] == "cv_context":
            if len(data) > 64_000:
                raise ValueError("Контекст сохранённого CV превышает 64 КБ")
            contexts.append("\n\n" + row["file"] + ":\n" + data.decode("utf-8"))
    entry["prompt"] += "".join(contexts)
    entry["prompt_sha256"] = digest_text(entry["prompt"])
    capture = ex.selector.screen_capture_widget
    if capture.get_frame_count() or capture.has_pending_media_import():
        raise PrerequisiteUnavailable("Запись требует пустой disposable Capture timeline")
    if capture_scope is None:
        ex.defer(capture.controller.clear_frames)
    accepted = (capture_scope.replace_photo(images[0][1]) if capture_scope is not None else
                capture.controller.source_controller.replace_media_sources([str(images[0][1])]))
    if not accepted:
        raise RuntimeError("Capture отклонил материал запроса")
    yield ex.wait(lambda: capture.get_frame_count() == 1 and not capture.has_pending_media_import(),
                  "Исходное изображение импортировано Capture", 35)
    capture.go_to_frame(0)
    yield ex.wait(lambda: ex.scene.canvas.image_source is not None
                  and bool(ex.scene.canvas.image_source.source_ref)
                  and bool(ex.scene.canvas.image_source.context.source_image_sha256),
                  "Canvas получил исходное изображение с идентичностью", 30)
    for key, value in (("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.context.attachment_retention_mode", "full_project_artifacts"),
                       ("codex_agent.permission_mode", "confirm")):
        ex.preserve_setting(key, value)
    window = yield from prepare_agent(ex, require_image=True)
    ex.annotation_window = window
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    attachment = window.views.frame_attachment
    from ..agent_composer import activate_composer_action
    yield from activate_composer_action(ex, window, attachment.capture_action)
    if attachment._error_code or len(attachment.frames) != 1:
        raise PrerequisiteUnavailable("Настоящий источник Canvas не прикреплён к запросу")
    # Sending clears the composer. Keep the exact immutable source that was
    # checked and consented for this turn, not its now-empty presentation.
    submitted_frame = attachment.frame
    from PySide6.QtGui import QImage
    image = QImage(str(images[0][1]))
    raw = image.convertToFormat(QImage.Format.Format_RGBA8888)
    if (submitted_frame is None or attachment.frames != (submitted_frame,)
            or image.isNull() or raw.width() != submitted_frame.width or raw.height() != submitted_frame.height
            or bytes(raw.constBits()) != submitted_frame.rgba):
        raise ValueError("Прикреплённые пиксели не совпадают с собственным материалом")
    results = []
    def completed(result):
        if result.session_id == window.store.session_id:
            results.append(result)
    connection = window._chat_execution.result.connect(completed)
    from PySide6.QtCore import QObject
    ex.defer(QObject.disconnect, connection)
    window.set_initial_task(entry["prompt"])
    if ex.cancel_requested:
        return
    from .authoring_consent import OwnedRecordingConsent
    with OwnedRecordingConsent(window, ex, submitted_frame) as consent:
        window.views.send_btn.click()
    ex.final_evidence["recording_consent_clicks"] = len(consent.clicks)
    yield ex.wait(lambda: bool(results) and not window.is_chat_busy(),
                  ("Агент подготовил предложение для подтверждения" if annotation_proposal else
                   "Настоящий запрос агента завершён"), ex.context.model_budget.limits.native_request_seconds + 30)
    result = results[-1]
    if not capture_result_is_accepted(result, annotation_proposal=annotation_proposal):
        ex.final_evidence["recording_result"] = {"status": result.status, "request_id": result.request_id,
            "error_code": result.diagnostics.get("code", ""), "published": False}
        raise PrerequisiteUnavailable("Ответ не опубликован: настоящий запрос завершился со статусом " + result.status)
    messages = window.store.load_messages(limit=20)
    if not any(message.get("role") == "user" and message.get("content") == entry["prompt"] for message in messages):
        raise RuntimeError("Владелец истории не подтвердил точный запрос")
    attached_ids = {submitted_frame.image_id}
    delivered = result.diagnostics.get("delivered_images") or {}
    # Custom and native adapters expose different bounded manifest shapes.
    # Their source owner was already checked at attachment and consent time.
    ex.final_evidence["recording_image_ids"] = sorted(attached_ids)
    ex.final_evidence["recording_delivered_images"] = delivered
    return result, entry, window, submitted_frame


def record_agent_reply(ex):
    recording_id = ex.parameters["recording_id"]
    _, entry = recording_entry(recording_id, root=ex.parameters.get("recording_directory") or None)
    result, entry, _window, _frame = yield from capture_agent_reply(ex, entry=entry)
    evidence = export_result(result, recording_id=recording_id, entry=entry, output=ex.output / "recorded-agent",
                             backend=ex.parameters["backend"])
    ex.final_evidence["recording_result"] = {**evidence, "published": True,
                                            "model_budget": ex.context.model_budget.snapshot()}


class RecordedAgentAuthoringExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None, scenario_id="authoring.recorded-agent"):
        super().__init__(context, scenario_id=scenario_id, parameters=parameters,
                         journey=record_agent_reply, parent=parent)
