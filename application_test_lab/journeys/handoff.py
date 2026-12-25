"""Opt-in real Pro Agent RPC acknowledgment of two immutable project revisions."""

import json

from .base import PrerequisiteUnavailable
from . import cv
from .delivery import save_delivery


def code_handoff(ex):
    from optional_features.pro_agent import (get_pro_agent_status, ProAgentCodegenBackend,
        list_pro_agent_codegen_instances, terminate_pro_agent_codegen_instances)
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    status = get_pro_agent_status()
    if not status.available:
        raise PrerequisiteUnavailable(status.reason or "Screph Pro Agent is not configured")
    baseline = {item.instance_id for item in list_pro_agent_codegen_instances()}
    backend = ProAgentCodegenBackend(settings_manager=ex.selector.settings_manager)

    def close_owned():
        owned = [item for item in list_pro_agent_codegen_instances()
                 if item.instance_id not in baseline and item.session_id == backend._session_id]
        if owned:
            terminate_pro_agent_codegen_instances(owned)

    ex.defer(close_owned)
    yield from cv.configure(ex)
    cv.source(ex)
    subject = ex.scene.add("ordinary", (10, 10, 620, 340), name="Delivery revision 1")
    ex.scene.click(300, 170)
    yield ex.settle()
    yield from cv.apply(ex, subject)
    receipts = []
    for revision in (1, 2):
        ex.scene.frame(subject).name = f"Delivery revision {revision}"
        descriptor = save_delivery(ex, ex.output / "p")
        from screen_selector.selector.persistence.result_project_adapter import resolve_result_project_source
        canonical = resolve_result_project_source(descriptor, json.loads(descriptor.read_text(encoding="utf-8")))
        # Normal context delivery requests inspection only; this profile qualifies receipt,
        # while generated-code correctness belongs to authoring-to-detection.synthetic.
        request = backend.send_context(workspace=descriptor.parent, project_json_path=canonical, guide_path=None)
        ex.check("Configured Pro Agent accepted the transport", True, str(request), matches=request is not None)
        document = json.loads(request.read_text(encoding="utf-8"))
        handoff = document["project_handoff"]
        task, transport = handoff["task"], handoff["transport"]
        delivery_id = transport["delivery_id"]
        snapshot = ControlStore().delivery_snapshot(delivery_id)
        evidence = snapshot["evidence"]
        ex.check("Acknowledgment belongs to the external host", "transport_accepted", [e["kind"] for e in evidence],
                 matches=any(e["kind"] == "transport_accepted" and e["producer"] == "screph-pro-agent" for e in evidence))
        ex.check("Acknowledgment identifies this session", backend._session_id,
                 snapshot["attempts"][-1]["transport_request_id"],
                 matches=snapshot["attempts"][-1]["transport_request_id"] == backend._session_id)
        receipts.append({"revision": revision, "task": task, "delivery_id": delivery_id,
                         "request_path": str(request), "delivery": snapshot})
        yield ex.settle()
    ex.check("Changed project receives a new immutable task", "distinct tasks", [r["task"]["task_id"] for r in receipts],
             matches=receipts[0]["task"]["task_id"] != receipts[1]["task"]["task_id"])
    ex.final_evidence.update(receipts=receipts, coverage="external host acknowledgment; no claim of completed model generation")
