"""Build navigation rows and search the messages without opening or restoring a conversation."""
from PySide6.QtCore import QCoreApplication

from ..backends.contracts import SCREPH_BACKENDS
from ..chat.workspace_store import AgentWorkspaceStore, search_session_rows, session_title
from ..external.activity import client_title
from .roi_sessions import in_history
from .store import ConversationStore

_BACKEND_NAMES = {backend.id: backend.title for backend in SCREPH_BACKENDS}


def history_row(root, row):
    """``agent`` leads the dialogue, ``title`` is its own name; ``subtitle`` tells which engine answers."""
    if row.get("archived"):
        title, binding = row["title"], row
    else:
        store = AgentWorkspaceStore(sessions_root=root, session_id=row["session_id"], mirror_project_history=False)
        title = session_title(store.paths, row)
        binding = ConversationStore(store).read()
    connected = binding["backend_id"] == "external"
    subtitle = client_title(binding["agent"]) if connected else _BACKEND_NAMES[binding["backend_id"]]
    agent = subtitle if connected else QCoreApplication.translate("AgentMessages", "Агент Screph")
    if row.get("archived"):
        subtitle = QCoreApplication.translate("AgentWorkspaceWindow", "{agent} · в архиве").format(agent=subtitle)
    return {"id": row["session_id"],
            "conversation_id": binding.get("conversation_id", "") if connected else "",
            "agent": agent,
            # An own chat of the agent keeps its name here: the person knows it by this name in the other program.
            "title": (binding.get("chat", {}).get("name") or title
                      or QCoreApplication.translate("AgentWorkspaceWindow", "Новый диалог")),
            "named": bool(title),
            "category": row.get("metadata", {}).get("category", ""),
            "archived": bool(row.get("archived")),
            "subtitle": subtitle,
            "changed": str(row.get("updated_at") or row.get("created_at") or "")}


def search_history(root, scope, indexed, query, *, all_projects, token):
    """Off the GUI thread. Other projects can appear only in the read-only diagnostics."""
    def candidates():
        for row in indexed:
            if token.is_cancelled:
                return
            if all_projects or in_history(scope, row.get("metadata", {})):
                yield row

    words = query.lower().split()
    rows, records = [], []
    for row in search_session_rows(root, candidates(), query):
        text = row.pop("search_text")
        if len(records) < 100:
            records.append(row)
        if not in_history(scope, row.get("metadata", {})):
            continue
        if not row.get("archived"):
            store = AgentWorkspaceStore(sessions_root=root, session_id=row["session_id"], mirror_project_history=False)
            text = "\n".join(str(m.get("content") or "") for m in store.load_messages(limit=10_000)
                             if m.get("role") in {"user", "assistant"})
        folded = text.lower()
        if not all(word in folded for word in words):
            continue
        # Put the match near the left edge, even when only a few words fit beside the chat.
        hit = folded.index(words[0])
        line = text.rfind("\n", 0, hit) + 1
        start = line if hit - line <= 8 else hit
        # Do not present text from the next message as part of this speaker's response.
        excerpt = " ".join(text[start:start + 150].partition("\n")[0].split())
        rows.append(dict(history_row(root, row), excerpt=("…" if start > line else "") + excerpt))
        if len(rows) == 100:
            break
    return rows, records
