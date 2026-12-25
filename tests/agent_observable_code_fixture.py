"""Deterministic Code receiver; real bundle/mailbox/receipt, no model call."""
from pathlib import Path
import json

from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy
from tests.settings_test_double import MutableSettingsTestDouble


class _SavedFilePolicy(MutableSettingsTestDouble):
    """The user saved a file policy and asked not to be prompted before a handoff."""

    def __init__(self):
        self.values = {"agent_handoff.ask_project_file_policy": False,
                       "agent_handoff.project_file_policy": all_project_file_policy()}

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)


def _refuse_dialog(*_args, **_kwargs):
    raise AssertionError("A test must not open the handoff dialog")


class FixtureCodeReceiver:
    mode = "codegen"
    display_name = "Controlled Screph Code fixture"

    def __init__(self, root, monkeypatch):
        from ide_interaction.agent_handoff_v2.control_store import ControlStore
        self.store = ControlStore(root / "handoff-control.sqlite3")
        self.prepared = None
        self.mailbox = None
        self.context = None
        # The production choice function runs and answers without its modal dialog.
        self.settings_manager = _SavedFilePolicy()
        monkeypatch.setattr("ide_interaction.project_handoff_choice.ProjectHandoffChoiceDialog", _refuse_dialog)
        self.opened = []
        monkeypatch.setattr("ide_interaction.agent_handoff_v2.control_store.ControlStore", lambda *args: self.store)
        monkeypatch.setattr("ide_interaction.codegen.session_runtime.get_codegen_sessions_root", lambda: root / "code-mailboxes")

    def is_enabled(self):
        return True

    def open(self, workspace):
        self.opened.append(Path(workspace))
        return True

    def send_generation_request(self, *, workspace, project_json_path, guide_path=None,
                                objective=None, delivery_resources=(), auto_generate=None, project_file_policy=None):
        from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
        from ide_interaction.codegen.pro_agent_server import handle_codegen_send_task_v2
        self.prepared = prepare_agent_handoff(workspace=Path(workspace),
            canonical_project_path=Path(project_json_path), adapter_profile_id="screph_code",
            objective=objective, delivery_resources=delivery_resources, control_store=self.store,
            project_file_policy=project_file_policy)
        delivery = self.prepared.intent.delivery.delivery_id
        claimed = self.store.claim_delivery(delivery, lease_owner="screph-pro-agent")
        result = handle_codegen_send_task_v2({"contract_version": "2.0.0",
            "task": self.prepared.intent.task.to_dict(), "workspace": str(workspace),
            "transport_path": str(self.prepared.bundle.transport_path),
            "session_id": "controlled-code-session", "auto_generate": auto_generate})
        self.mailbox = Path(result["request_path"])
        self.context = json.loads(self.mailbox.read_text(encoding="utf-8"))
        self.store.add_evidence(claimed=claimed, kind="transport_accepted",
            producer="screph-pro-agent", strength="host",
            summary={"session_id": "controlled-code-session", "request_path": str(self.mailbox)})
        self.store.complete_attempt(claimed, delivery_state="adapter_accepted",
            transport_request_id="controlled-code-session")
        return self.mailbox

    def complete_fixture_program(self, source):
        """Inject only the deterministic native executor boundary, not a provider.

        Fixture thread/turn IDs are test-double identities, never live Codex
        evidence. The production Code worker validates and records the result.
        """
        from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
        from ide_interaction.codegen.gui.workers import CodegenChatWorker
        workspace = Path(self.context["output_dir"])
        task = self.prepared.intent.task
        primary = workspace / task.target["primary_file"]
        before_exists = primary.exists()
        before = primary.read_text(encoding="utf-8") if before_exists else ""
        primary.parent.mkdir(parents=True, exist_ok=True)
        primary.write_text(source, encoding="utf-8", newline="")
        self.request = CodegenChatRequest(system_prompt="", user_message=self.context["message"],
            workspace_root=workspace, output_dir=workspace, project_json=Path(self.context["project_json"]),
            attachment_paths=tuple(Path(path) for path in self.context["attachment_paths"]),
            project_handoff=self.context["project_handoff"], handoff_control_store_path=self.store.path,
            preferred_backend="codex", turn_id="controlled-fixture-request")
        result = {"success": True, "text": "Fixture program written; no model turn was run.",
            "request_id": self.request.turn_id, "runtime_backend": "codex",
            "handoff_delivery_id": self.prepared.intent.delivery.delivery_id,
            "recovery": {"native_thread_id": "controlled-fixture-thread", "native_turn_id": "controlled-fixture-turn"},
            "workspace_changes": [{"request_id": self.request.turn_id, "path": str(primary),
                "change_status": "applied", "before_exists": before_exists, "after_exists": True,
                "before_text": before, "after_text": source}]}
        self.worker = CodegenChatWorker(self.request)
        self.worker._record_handoff_terminal(success=True, result=result)
        return primary
