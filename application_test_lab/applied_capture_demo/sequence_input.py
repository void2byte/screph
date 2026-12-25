"""Navigate the real operation input towards its declared complete pair."""
from PySide6.QtCore import QCoreApplication

from ..demo_timing import emit_timing


def complete_pair(ex, workspace, frame_count):
    for _ in range(frame_count + 1):
        snapshot = workspace.command_snapshot()
        active = snapshot.active_input
        emit_timing(ex, "capture_sequence_input", provider_id=snapshot.selected_provider_id,
                    scope=snapshot.context.scope.to_dict() if snapshot.context.scope is not None else None,
                    complete=bool(active is not None and active.complete),
                    issue_codes=list(active.issue_codes) if active is not None else [],
                    previous_anchor=active.previous_anchor_frame if active is not None else None,
                    next_anchor=active.next_anchor_frame if active is not None else None)
        if active is not None and active.complete:
            return snapshot
        # Clearing an old narrowed range can retain anchor zero. TARGET pairs
        # then need the next valid anchor; REFERENCE pairs at the other end
        # need the previous one. The owner, rather than this demo, chooses it.
        button = next((button for button, anchor in (
            (workspace.input_previous_button, active.previous_anchor_frame if active is not None else None),
            (workspace.input_next_button, active.next_anchor_frame if active is not None else None),
        ) if anchor is not None and button.isEnabled()), None)
        if button is None:
            break
        yield from ex.presentation.click(button)
    raise RuntimeError(QCoreApplication.translate(
        "ApplicationTestLabCatalog", "У текущей операции нет доступной полной пары кадров"))
