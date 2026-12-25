from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codegen.agent_core.openhands_probe import (
    VendoredOpenHandsLayout,
    load_openhands_runtime_primitives,
)


@contextmanager
def _yield_layout(layout):
    yield layout


def test_load_openhands_runtime_primitives_imports_tool_symbol_from_sdk_package(
    monkeypatch,
):
    layout = VendoredOpenHandsLayout(
        repo_root=Path("C:/tmp/openhands"),
        source_roots=(Path("C:/tmp/openhands/openhands-sdk"),),
        present=True,
    )
    imported_names: list[str] = []
    modules = {
        "openhands.sdk.llm.llm": SimpleNamespace(LLM=object()),
        "openhands.sdk.llm": SimpleNamespace(
            Message=object(),
            TextContent=object(),
        ),
        "openhands.sdk.agent.agent": SimpleNamespace(Agent=object()),
        "openhands.sdk.agent.base": SimpleNamespace(AgentBase=object()),
        "openhands.sdk.context.agent_context": SimpleNamespace(
            AgentContext=object()
        ),
        "openhands.sdk.skills": SimpleNamespace(
            Skill=object(),
            load_project_skills=object(),
        ),
        "openhands.sdk.subagent.schema": SimpleNamespace(
            AgentDefinition=object()
        ),
        "openhands.sdk.subagent.registry": SimpleNamespace(
            register_plugin_agents=object(),
            get_registered_agent_definitions=object(),
        ),
        "openhands.sdk.subagent.load": SimpleNamespace(
            load_project_agents=object(),
        ),
        "openhands.sdk.conversation.conversation": SimpleNamespace(
            Conversation=object()
        ),
        "openhands.sdk.conversation.impl.local_conversation": SimpleNamespace(
            LocalConversation=object()
        ),
        "openhands.sdk.conversation.impl.remote_conversation": SimpleNamespace(
            RemoteConversation=object()
        ),
        "openhands.sdk.conversation.response_utils": SimpleNamespace(
            get_agent_final_response=object()
        ),
        "openhands.sdk.conversation.state": SimpleNamespace(
            ConversationExecutionStatus=SimpleNamespace(FINISHED="finished"),
            ConversationState=object(),
        ),
        "openhands.sdk.security": SimpleNamespace(
            ConfirmRisky=object(),
            NeverConfirm=object(),
            SecurityRisk=object(),
            PatternSecurityAnalyzer=object(),
            PolicyRailSecurityAnalyzer=object(),
            EnsembleSecurityAnalyzer=object(),
        ),
        "openhands.sdk.tool": SimpleNamespace(Tool=object()),
        "openhands.sdk.event": SimpleNamespace(
            ActionEvent=object(),
            AgentErrorEvent=object(),
            MessageEvent=object(),
            ObservationEvent=object(),
            SystemPromptEvent=object(),
        ),
        "openhands.sdk.workspace.workspace": SimpleNamespace(Workspace=object()),
        "openhands.sdk.workspace.remote.base": SimpleNamespace(
            RemoteWorkspace=object()
        ),
        "openhands.tools.task_tracker.definition": SimpleNamespace(
            TaskTrackerTool=SimpleNamespace(name="TaskTrackerTool")
        ),
        "openhands.tools.task.definition": SimpleNamespace(
            TaskToolSet=SimpleNamespace(name="TaskToolSet")
        ),
    }

    def fake_import_module(name: str):
        imported_names.append(name)
        return modules[name]

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_probe.prepend_openhands_source_roots",
        lambda layout=None: _yield_layout(layout or layout),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_probe.importlib.import_module",
        fake_import_module,
    )

    primitives = load_openhands_runtime_primitives(layout=layout)

    assert primitives["Tool"] is modules["openhands.sdk.tool"].Tool
    assert primitives["TaskTrackerTool"] is modules["openhands.tools.task_tracker.definition"].TaskTrackerTool
    assert primitives["ConfirmRisky"] is modules["openhands.sdk.security"].ConfirmRisky
    assert primitives["ConversationState"] is modules[
        "openhands.sdk.conversation.state"
    ].ConversationState
    assert primitives["RemoteConversation"] is modules[
        "openhands.sdk.conversation.impl.remote_conversation"
    ].RemoteConversation
    assert primitives["RemoteWorkspace"] is modules[
        "openhands.sdk.workspace.remote.base"
    ].RemoteWorkspace
    assert primitives["AgentContext"] is modules[
        "openhands.sdk.context.agent_context"
    ].AgentContext
    assert primitives["TaskToolSet"] is modules[
        "openhands.tools.task.definition"
    ].TaskToolSet
    assert "openhands.sdk.tool" in imported_names
    assert "openhands.sdk.tool.tool" not in imported_names
    assert "openhands.tools.terminal.definition" not in imported_names
    assert "openhands.tools.file_editor.definition" not in imported_names
