from ide_interaction.codegen.gui.workspace_change_presenter import (
    CodegenWorkspaceChangePresenter,
)


def test_workspace_change_presenter_records_applied_and_recovery_changes():
    state = {"changes": [], "history": [], "saved": 0, "chat": []}

    def add_change(**kwargs):
        state["changes"].append(kwargs)

    def record_edit(**kwargs):
        state["history"].append(kwargs)

    def save():
        state["saved"] += 1

    def append_chat(role, text, **kwargs):
        state["chat"].append((role, text, kwargs))

    presenter = CodegenWorkspaceChangePresenter(
        translate=lambda text: text,
        add_change_entry=add_change,
        record_edit=record_edit,
        save_state=save,
        append_chat=append_chat,
    )
    presenter.present(
        {
            "request_id": "turn-1",
            "workspace_changes": [
                {
                    "path": "src/main.py",
                    "change_kind": "updated",
                    "change_status": "applied",
                    "before_text": "old",
                    "after_text": "new",
                    "before_exists": True,
                    "after_exists": True,
                },
                {
                    "path": "src/other.py",
                    "change_kind": "updated",
                    "change_status": "rollback_conflict",
                    "before_text": "before",
                    "after_text": "after",
                    "recovery_error": "changed externally",
                },
            ],
        }
    )

    assert len(state["changes"]) == 2
    assert state["changes"][0]["title"] == "Screph Code: updated — main.py"
    assert state["changes"][1]["reveal"] is True
    assert state["history"][0]["request_id"] == "turn-1"
    assert len(state["history"]) == 1
    assert state["saved"] == 1
    assert [role for role, _, _ in state["chat"]] == ["Changes", "Error"]


def test_real_discontinuous_history_is_visible_but_cannot_become_edit_history(tmp_path):
    from types import SimpleNamespace
    from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService
    from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
    from ide_interaction.codegen.gui.edit_history import EditHistory

    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    path = tmp_path / "main.py"

    def execute(**request):
        result = service.execute({"tool": "file", "path": path.name, **request})
        assert not result.is_error
        journal.record_observation(tool_name="screph_file",
            observation=SimpleNamespace(is_error=result.is_error, **result.data))

    execute(command="create", file_text="agent=1\r\nuser=0\r\n")
    path.write_bytes(b"agent=1\r\nuser=1\r\n")
    execute(command="str_replace", old_str="agent=1", new_str="agent=2")
    history = EditHistory()
    changes, chat = [], []
    presenter = CodegenWorkspaceChangePresenter(
        translate=lambda text: text, add_change_entry=lambda **kwargs: changes.append(kwargs),
        record_edit=history.record_edit, save_state=lambda: None,
        append_chat=lambda role, text: chat.append((role, text)),
    )
    presenter.present({"workspace_changes": journal.applied_payload()})
    assert changes[0]["change_status"] == "history_conflict"
    assert changes[0]["reveal"]
    assert changes[0]["recovery_reason"] == "history_discontinuous"
    assert changes[0]["recovery_error"] == ""
    assert history.entries == []
    assert chat[0][0] == "Error" and "заблокирован" in chat[0][1]
    assert path.read_bytes() == b"agent=2\r\nuser=1\r\n"
