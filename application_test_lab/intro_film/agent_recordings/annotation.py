"""Apply one fresh model proposal through existing revision-aware review UI."""
from hashlib import sha256
import json
from types import SimpleNamespace
from shiboken6 import isValid

from ai_agent.ui.action_card import AgentActionRecordCard
from screen_selector.selector.persistence.serialization.elements import screen_element_to_dict
from application_test_lab.recorded_agent_demo.authoring import capture_result_is_accepted, project_result_document
from utils.file_publication import write_text_atomic
from .annotation_contract import (FORMAT, MANIFEST_FORMAT, RECORDING_ID, REPLY_FORMAT, inert_regions,
                                 validate_regions, validate_annotation_reply, verify_document)
from .annotation_save import AnnotationProjectSave


def prepared_annotation_reply(result, *, entry, backend="codex"):
    if not capture_result_is_accepted(result, annotation_proposal=True):
        raise ValueError("Annotation requires one genuine canvas proposal awaiting confirmation")
    reply = project_result_document(result, recording_id=RECORDING_ID, entry=entry,
                                    document_format=REPLY_FORMAT, backend=backend)
    return validate_annotation_reply(reply, entry=entry)


def annotation_apply_record(records, proposal_id):
    """Follow this proposal's approval to its separately persisted apply result."""
    approvals = {row["id"] for row in records
        if row.get("action_kind") == "canvas.create_regions" and row.get("status") == "approved"
        and row.get("metadata", {}).get("phase") == "approval"
        and row.get("metadata", {}).get("source_action_record_id") == proposal_id}
    results = [row for row in records
        if row.get("action_kind") == "canvas.create_regions"
        and row.get("metadata", {}).get("phase") in {"apply", "approve_apply"}
        and row.get("metadata", {}).get("source_action_record_id") in {proposal_id, *approvals}]
    if len(results) > 1:
        raise ValueError("More than one owner result for the reviewed proposal")
    return results[0] if results else None


def apply_and_publish_annotation(ex, result, entry, window, output, *, frame):
    reply = prepared_annotation_reply(result, entry=entry)
    proposals = [row for row in result.proposed_actions if row.get("kind") == "canvas.create_regions"]
    if len(proposals) != 1 or len(result.proposed_actions) != 1:
        raise ValueError("Exact banana request needs one genuine canvas.create_regions proposal")
    cards = [card for card in window.findChildren(AgentActionRecordCard)
             if card.record().get("action_kind") == "canvas.create_regions" and card.apply_btn.isEnabled()]
    if len(cards) != 1:
        raise ValueError("No unique current owner proposal card")
    card = cards[0]
    proposal_id = card.record()["id"]
    preview = card.record().get("metadata", {}).get("preview_payload", {})
    if preview.get("image_id") != frame.image_id or preview.get("source", {}).get("revision") != frame.source["revision"]:
        raise ValueError("Proposal is stale or targets a different attached image")
    proposed_rows = [{"id": str(index), "name": row["name"],
        "geometry": {key: value for key, value in row["geometry"].items() if key != "source"},
        "purpose": row["properties"]["agent_region"]["purpose"],
        "class_label": row["properties"]["agent_region"]["class_label"]}
        for index, row in enumerate(preview["regions"])]
    validate_regions(proposed_rows, [frame.width, frame.height])
    window.views.tabs.setCurrentWidget(window.views.actions_scroll)
    ex.set_host(window)
    yield from ex.presentation.click(card.inspect_btn)
    yield ex.wait(lambda: window._region_review is not None and window._region_review.isVisible(),
                  "Реальный просмотр рамок открыт на исходных пикселях", 10)
    review = window._region_review
    ex.defer(lambda: review.close() if isValid(review) else None)
    review.showMaximized()
    yield ex.wait(review.isMaximized, "Просмотр рамок развёрнут", 10)
    ex.set_host(review)
    yield from ex.presentation.point(review.view)
    yield from ex.presentation.point(review.names)
    yield ex.settle(ex.presentation.timing.result_hold)
    screenshot = ex.output / "banana-people-review.png"
    if not review.grab().save(str(screenshot)):
        raise ValueError("Actual annotation review screenshot could not be saved")
    ex.final_evidence["annotation_review_screenshot"] = str(screenshot)
    ex.set_host(window)
    review.close()
    yield from ex.presentation.click(card.apply_btn)
    owner_result = lambda: annotation_apply_record(window.store.load_actions(limit=100), proposal_id)
    yield ex.wait(lambda: owner_result() is not None,
                  "Владелец проверил текущую ревизию и применил рамки", 20)
    record = owner_result()
    applied = record.get("metadata", {}).get("output_payload", {})
    ids = [str(value) for value in applied.get("created_ids", [])]
    ex.final_evidence["annotation_apply"] = {"proposal_record_id": proposal_id,
        "apply_record_id": record["id"], "status": record.get("status"),
        "error_code": record.get("error_code", ""), "created_ids": ids,
        "image_id": applied.get("image_id", "")}
    if record.get("status") != "applied" or applied.get("image_id") != frame.image_id or len(ids) != len(proposed_rows):
        raise ValueError("Owner did not apply the exact reviewed region batch: "
                         + str(record.get("error_code") or record.get("status")))
    # Stop revokes the fresh task's remaining authority. Recorded data never
    # resumes a task or reconstructs its preview token, image ID, or grants.
    window.stop_task()
    yield ex.wait(lambda: not window.is_chat_busy() and not window._pending_chat_turns,
                  "Задача агента остановлена перед сохранением", 35)
    serialized = [screen_element_to_dict(ex.canvas.elements_map[identity]) for identity in ids]
    regions = inert_regions(serialized)
    if [{**row, "id": str(index)} for index, row in enumerate(regions)] != proposed_rows:
        raise ValueError("Applied owner geometry differs from the reviewed proposal")
    validate_regions(regions, [frame.width, frame.height])
    ex.set_host(ex.selector)
    save = AnnotationProjectSave(SimpleNamespace(ex=ex))
    project = yield from save.run(output=output, ids=ids, expected_regions=regions)
    document = {"format": FORMAT,
        "reply": reply,
        "source_size": [frame.width, frame.height], "regions": regions,
        "owner_receipt": {"kind": "canvas.create_regions", "status": "applied",
                          "created_ids": ids, "count": len(ids), "reviewed": True}, "project": project}
    verify_document(document, output)
    text = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    from application_test_lab.recorded_agent_demo.contracts import MAX_BYTES
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Annotation publication exceeds its bound")
    path = output / "film-banana-people.json"
    write_text_atomic(path, text, overwrite=False)
    data = path.read_bytes()
    if json.loads(data) != document:
        raise ValueError("Annotation publication failed read-back")
    manifest = {"format": MANIFEST_FORMAT, "file": path.name,
                "sha256": sha256(data).hexdigest(), "size_bytes": len(data)}
    write_text_atomic(output / "manifest.json", json.dumps(manifest, indent=2) + "\n", overwrite=False)
    return {"recording_id": RECORDING_ID, "recording_file": str(path), "manifest_file": str(output / "manifest.json"),
        "sha256": manifest["sha256"], "owner_receipt": document["owner_receipt"],
        "origin_receipt": document["reply"]["origin_receipt"], "provenance": document["reply"]["provenance"],
        "project": project, "authority_replayed": False, "dataset_imported": False}
