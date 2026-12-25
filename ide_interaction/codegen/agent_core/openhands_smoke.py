from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from pydantic import SecretStr

from .openhands_probe import (
    VendoredOpenHandsLayout,
    load_openhands_runtime_primitives,
)
from .runtime_paths import (
    apply_openhands_runtime_environment,
    build_openhands_runtime_paths,
    codegen_temp_root,
)


@dataclass(frozen=True)
class OpenHandsLocalConversationSmokeResult:
    final_status: str
    assistant_text: str
    event_count: int
    workspace_root: str
    tool_names: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def run_openhands_local_conversation_smoke(
    *,
    layout: VendoredOpenHandsLayout | None = None,
) -> OpenHandsLocalConversationSmokeResult:
    primitives = load_openhands_runtime_primitives(layout=layout)
    from .openhands_screph_native_tools import (
        ScrephCommandTool,
        ScrephFileTool,
        ScrephSearchTool,
        ScrephWorkspaceTool,
    )
    from .openhands_screph_tools import ScrephContextTool

    temp_root = codegen_temp_root()

    class SmokeAgent(primitives["AgentBase"]):
        def __init__(self) -> None:
            llm = primitives["LLM"](
                model="gpt-4o-mini",
                api_key=SecretStr("test-key"),
                usage_id="screph-openhands-local-smoke",
            )
            super().__init__(llm=llm, tools=[])

        def init_state(self, state, on_event) -> None:
            on_event(
                primitives["SystemPromptEvent"](
                    source="agent",
                    system_prompt=primitives["TextContent"](
                        text="screph openhands smoke"
                    ),
                    tools=[],
                )
            )

        def step(self, conversation, on_event, on_token=None) -> None:
            conversation.state.execution_status = primitives[
                "ConversationExecutionStatus"
            ].FINISHED
            on_event(
                primitives["MessageEvent"](
                    source="agent",
                    llm_message=primitives["Message"](
                        role="assistant",
                        content=[
                            primitives["TextContent"](
                                text="openhands local smoke ok"
                            )
                        ],
                    ),
                )
            )

    tool_names = (
        ScrephWorkspaceTool.name,
        ScrephSearchTool.name,
        ScrephFileTool.name,
        ScrephCommandTool.name,
        ScrephContextTool.name,
        str(primitives["TaskTrackerTool"].name),
    )

    workspace_root = temp_root / "openhands_local_smoke_workspace"
    workspace_root.mkdir(parents=True, exist_ok=True)
    runtime_paths = build_openhands_runtime_paths(
        workspace_root=workspace_root,
        runtime_tag="smoke",
    )

    conversation = None
    try:
        with apply_openhands_runtime_environment(runtime_paths):
            conversation = primitives["LocalConversation"](
                agent=SmokeAgent(),
                workspace=runtime_paths.workspace_root,
                callbacks=[],
                visualizer=None,
            )
            conversation.send_message("Run local OpenHands smoke.")
            conversation.run()
            assistant_text = str(
                primitives["get_agent_final_response"](conversation.state.events) or ""
            )
            result = OpenHandsLocalConversationSmokeResult(
                final_status=str(conversation.state.execution_status.value),
                assistant_text=assistant_text,
                event_count=len(conversation.state.events),
                workspace_root=str(runtime_paths.workspace_root),
                tool_names=tool_names,
            )
    finally:
        if conversation is not None:
            conversation.close()

    return result
