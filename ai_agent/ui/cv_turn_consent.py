"""Volatile, single-proposal authority from delegating a fresh ROI chat turn."""
from dataclasses import dataclass


def enabled(settings, key):
    return settings.get_setting(key, False) is True


@dataclass
class CVTurnConsent:
    session_id: str
    task_id: str
    job_id: str
    identity: dict
    consumed: bool = False

    def consume(self, window, record):
        runtime = window.runtime
        action = record.get("metadata", {}).get("action_request", {})
        if (self.consumed
                or window.store.session_id != self.session_id
                or window._task_state.task_id != self.task_id
                or window._task_state.phase != "awaiting_confirmation"
                or runtime.roi_adapter.request_id != self.job_id
                or dict(runtime.roi_target.identity) != self.identity
                or action.get("kind") != "cv.roi.propose"
                or action.get("request_id") not in window._task_state.pending_action_ids
                or record.get("id") not in window._pending_preview_tokens):
            return False
        runtime.roi_adapter.require_turn_revision(self.job_id)
        window._delegated_execution.require_current()
        self.consumed = True
        return True


def apply_current_proposal(window):
    """Use the ordinary preview/approval/publication path, never a task grant."""
    consent = window.runtime.roi_auto_apply_consent
    if consent is None or window._delegated_execution.grant is not None:
        return
    if window.queued_messages.withdrawal_unread:
        return  # The agent has not learnt that a message was taken back: the card asks the person.
    records = [row for row in window.store.load_actions(limit=50)
               if row.get("metadata", {}).get("action_request", {}).get("request_id")
               in window._task_state.pending_action_ids]
    if len(records) != 1:
        return
    try:
        if consent.consume(window, records[0]):
            window.store.append_timeline_event(kind="cv_roi_auto_apply_authorized",
                surface="cv", competence="cv", action_id=records[0]["id"],
                metadata={"authority": "explicit_roi_processing_request",
                          "task_id": consent.task_id, "element_uuid": consent.identity["element_uuid"]})
            window._approve_action_record(records[0])
    except (ValueError, RuntimeError) as error:
        consent.consumed = True
        window.views.status_label.setText(str(error))
