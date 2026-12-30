"""Compact, detached presentation of the retained request log."""

from html import escape

from PySide6.QtCore import QCoreApplication

from ai_agent.chat.history_frame_link import frame_label, frame_url, image_frame
from .changed_objects import KEY as CHANGED_OBJECTS, changed_link
from .workspace_records import _compact_json_event


def render_history_timeline(events, action_rows):
    """The text and what its links open: frames, and what an action has changed as an object of a message."""
    lines = []
    links = {}
    for event in events:
        metadata = event.get("metadata") or {}
        if event.get("kind") == "mcp_request":
            duration = QCoreApplication.translate("AgentWorkspaceViews", "{ms} мс").format(ms=metadata.get("elapsed_ms", 0))
            line = escape(" · ".join(str(part) for part in (event.get("created_at"), metadata.get("tool"),
                metadata.get("status"), metadata.get("error_code"), duration, metadata.get("image_id")) if part))
        else:
            details = (_compact_json_event(event), metadata.get("action_kind"),
                       metadata.get("decision"), metadata.get("status"), metadata.get("error_code"))
            line = escape(" · ".join(str(part) for part in details if part))
        frames = [(metadata.get("history_frame"), "")]
        frames.extend((item.get("frame"), item.get("id")) for item in metadata.get("delivered_frames", ()))
        if event.get("kind") == "agent_response":
            delivered = (metadata.get("diagnostics") or {}).get("delivered_images") or {}
            frames.extend((image_frame(item.get("source")), item.get("id")) for item in delivered.get("items", ()))
        for frame, image_id in frames:
            url = frame_url(frame)
            if url:
                links[url] = frame
                label = frame_label(frame)
                if metadata.get("frame_at_turn_start"):
                    label = QCoreApplication.translate("AgentWorkspaceViews", "В начале хода — {frame}").format(frame=label)
                if image_id:
                    label += f" ({image_id})"
                line += f' · <a href="{escape(url, quote=True)}">{escape(label)}</a>'
        if changed := changed_link(metadata.get(CHANGED_OBJECTS, ())):
            links[url := f"object:{len(links)}"] = changed
            line += f' · <a href="{url}">{escape(changed["label"])}</a>'
        lines.append(line)
    if action_rows:
        lines.append(
            QCoreApplication.translate(
                "AgentWorkspaceWindow", "История действий:"
            )
        )
        lines.extend(escape(_compact_json_event(row)) for row in action_rows)
    return "<br>".join(line for line in lines if line), links
