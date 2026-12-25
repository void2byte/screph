"""The OpenHands agent loop inside the existing Agent task/review lifecycle."""

from base64 import b64encode
from contextlib import ExitStack
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from uuid import UUID, uuid4

from llm.core.adapters.openhands import record_openhands_usage
from runtime.agent_hosts.openhands.conversation import native_storage_path, scoped_local_conversation_class
from runtime.agent_hosts.openhands.events import conversation_usage, stream_chunk_text, turn_usage
from runtime.agent_hosts.openhands.sdk import load_core_primitives

from ..contracts import OPENHANDS
from ...chat.contracts import AgentChatResult
from ...chat.image_payload import prepare_image_payload
from ...chat.transient_images import approved_image_refs
from ...chat.llm_handoff import build_llm_handoff_payload
from ...chat.application_guidance import MCP_DOMAIN_GUIDANCE
from ...conversations.native_history import require_image_history_access
from ...redaction import redact_context_payload
from ...tools.service import AgentApplicationToolService
from .errors import OpenHandsAgentError, error_answer
from .model import resolve_model


INSTRUCTIONS = "You are the embedded Screph application agent using OpenHands.\n" + MCP_DOMAIN_GUIDANCE + "\n" + (
    "Use task_tracker for multi-step plans; finish when done or when asking the user for missing information. "
    "Use only the provided tools. Filesystem, shell, web, external MCP and coding subagents are not available. "
    "Stop after preparing a proposal; Screph owns continuation under its captured policy."
)


class OpenHandsBackend:
    descriptor = OPENHANDS

    def run(self, request, *, runtime, context=None, progress_callback=None,
            stream_delta_callback=None, usage_callback=None, should_stop=None, tool_dispatcher=None):
        from llm.core.execution_policy import require_metered_execution

        require_metered_execution("agent.openhands")
        binding = request.backend_context
        if binding is None or binding.conversation is None:
            raise ValueError("OpenHands requires an application conversation binding")
        handoff = build_llm_handoff_payload(request)
        started = time.monotonic()
        stopped = lambda: bool(should_stop and should_stop())
        service = AgentApplicationToolService(tool_dispatcher, policy=handoff.policy, should_stop=stopped)
        result = dict(status="failed", answer="", proposed_actions=(), diagnostics={}, usage={}, metadata={"backend": "openhands"})
        conversation, before, route = None, {}, {}
        try:
            if stopped():
                raise OpenHandsAgentError("cancelled")
            with binding.conversation.lock(), ExitStack() as resources:
                try:
                    primitives = load_core_primitives()
                    from openhands.sdk.context.condenser import LLMSummarizingCondenser
                    from openhands.sdk.llm import ImageContent
                    from openhands.sdk.security import NeverConfirm
                    from openhands.tools.task_tracker.definition import TaskTrackerTool
                    from runtime.agent_hosts.openhands.agent import ExplicitToolsAgent
                    from .tools import application_tool_lease, CatalogTool, CallTool
                    from runtime.agent_skills import SkillLibrary
                    from runtime.agent_skills.openhands_tools import SkillTool, skill_tool_lease
                except ImportError as exc:
                    raise OpenHandsAgentError("runtime_unavailable") from exc
                llm, route, scope = resolve_model(request, runtime.settings_manager, primitives["LLM"], context=context)
                row = binding.conversation.read()
                if row["scope"] and row["scope"] != scope:
                    raise OpenHandsAgentError("conversation_scope_changed")
                require_image_history_access(row, request, handoff.policy, vision=llm.vision_is_active())
                if request.transient_images:
                    service.validate_images()
                image_path, manifest = resources.enter_context(prepare_image_payload(request, should_stop=stopped))
                image_refs = approved_image_refs(request.as_dict()["attachment_context"]) if image_path else ()
                require_image_history_access(row, request, handoff.policy,
                                             vision=llm.vision_is_active(), new_images=bool(image_path))
                manifest = redact_context_payload(manifest, policy=handoff.policy).payload
                prompt = {key: value for key, value in handoff.payload.items()
                          if key not in {"recent_messages", "session_summary", "task_memory"}}
                prompt["application_receipts"] = handoff.payload.get("task_memory", {}).get("decisions", [])
                if manifest:
                    prompt["delivered_images"] = manifest
                native_id = UUID(row["native_thread_id"]) if row["native_thread_id"] else uuid4()
                from ..skill_scope import skill_project_path

                project_path = skill_project_path(request, context)
                binding.conversation.project_scope_path(project_path)
                from runtime.agent_skills import task_kind_for_competence
                skills = SkillLibrary(runtime.settings_manager, project_path=project_path, backend="openhands", agent="assistant",
                                      task_kind=task_kind_for_competence(request.invocation_context.get("competence", ""))).prepare_turn(
                    request.text, selected_paths=request.selected_skill_paths,
                    should_stop=lambda: stopped() or bool(service.proposals))
                resources.enter_context(skill_tool_lease(native_id, skills))
                service.skills = skills
                # The SDK retains its original SystemPromptEvent on resume.
                # Current availability must travel with this user turn too.
                prompt["available_skills"] = skills.prompt_catalog()
                prompt["selected_skill_instructions"] = skills.selected_text()
                resources.enter_context(application_tool_lease(native_id, service))
                condenser_llm = llm.model_copy(update={"usage_id": "screph-agent-condenser"})
                condenser_llm.reset_metrics()
                agent = ExplicitToolsAgent(
                    llm=llm, system_prompt=INSTRUCTIONS,
                    agent_context=primitives["AgentContext"](load_user_skills=False, load_public_skills=False, load_project_skills=False),
                    tools=[primitives["Tool"](name=tool.name) for tool in (CatalogTool, CallTool, TaskTrackerTool, SkillTool)],
                    include_default_tools=["FinishTool", "ThinkTool"],
                    condenser=LLMSummarizingCondenser(llm=condenser_llm),
                    tool_concurrency_limit=1,
                )
                events = []

                def on_event(event):
                    events.append(event)
                    if conversation is not None and usage_callback:
                        usage_callback(turn_usage(before, conversation_usage(conversation)))
                    if conversation is not None and (stopped() or service.proposals
                                                     or request.messages is not None and request.messages.news):
                        conversation.pause()  # between steps; ``run`` goes on after ``send_message``
                    if progress_callback and isinstance(event, primitives["ActionEvent"]) and not stopped():
                        progress_callback(f"OpenHands · {event.tool_name}")

                def on_token(chunk):
                    if stopped() or service.proposals:
                        return
                    text = stream_chunk_text(chunk)
                    if text and stream_delta_callback:
                        stream_delta_callback(text)

                session_dir = native_storage_path(binding.conversation.workspace.paths.session_dir / "openhands")
                if row["native_thread_id"]:
                    from openhands.sdk.conversation.state import BASE_STATE

                    history_dir = Path(primitives["LocalConversation"].get_persistence_dir(session_dir / "history", native_id))
                    if not (history_dir / BASE_STATE).is_file():
                        raise OpenHandsAgentError("native_history_missing")
                conversation = scoped_local_conversation_class(primitives["LocalConversation"])(
                    agent=agent, workspace=session_dir / "work", persistence_dir=session_dir / "history",
                    profile_store_dir=session_dir / "profiles",
                    conversation_id=native_id, callbacks=[on_event], token_callbacks=[on_token],
                    visualizer=None, delete_on_close=True,
                    tags={"host": "screph", "surface": "agent"},
                )
                resources.callback(conversation.close)
                # Only application proposals need confirmation. No SDK shell or
                # editor tools are registered, including after native resume.
                conversation.set_confirmation_policy(NeverConfirm())
                binding.conversation.bind_native(str(native_id), scope, images=image_refs,
                    project_path=project_path)
                before = conversation_usage(conversation)
                if primitives["ConversationState"].get_unmatched_actions(conversation.state.events):
                    conversation.reject_pending_actions("A previous application tool lease ended. Read current state for this turn.")
                result["metadata"].update(native_thread_id=str(native_id), model_route=route,
                                           model_id=route["model_id"], profile_id=route["profile_id"])
                content = [primitives["TextContent"](text=json.dumps(prompt, ensure_ascii=False))]
                if image_path:
                    content.append(ImageContent(image_urls=["data:image/png;base64," + b64encode(Path(image_path).read_bytes()).decode("ascii")]))
                if stopped():
                    raise OpenHandsAgentError("cancelled")
                # Native startup/resume can outlive a program-mode or preference
                # change. Recheck the same lease before delivering its text.
                skills.native_inputs()
                conversation.send_message(primitives["Message"](role="user", content=content))
                messages, status = request.messages, primitives["ConversationExecutionStatus"]
                if messages is not None:
                    messages.accepted()
                while True:
                    conversation.run()
                    if messages is None or stopped() or service.proposals:
                        break
                    if written := messages.take(handoff.policy):
                        conversation.send_message(primitives["Message"](
                            role="user", content=[primitives["TextContent"](text=written)]))
                        messages.accepted()
                    elif conversation.state.execution_status != status.PAUSED:
                        break
                if should_stop and should_stop():
                    raise OpenHandsAgentError("cancelled")
                if service.proposals:
                    result.update(status="awaiting_confirmation", answer=service.proposal_message,
                                  proposed_actions=service.proposals, diagnostics={"code": "agent.tool_action_prepared"})
                else:
                    if any(isinstance(event, primitives["AgentErrorEvent"]) for event in events):
                        raise OpenHandsAgentError("native_turn_failed")
                    if conversation.state.execution_status != status.FINISHED:
                        raise OpenHandsAgentError("native_turn_failed")
                    # Search this turn's callback events, never return an old answer
                    # from a restored conversation after a failed/empty new turn.
                    answer = primitives["get_agent_final_response"](events)
                    result.update(status="completed", answer=answer)
                result["diagnostics"]["delivered_images"] = manifest
        except Exception as exc:
            code = "cancelled" if should_stop and should_stop() else getattr(exc, "code", "native_turn_failed")
            from runtime.agent_skills import SkillError
            result.update(status="cancelled" if code == "cancelled" else "blocked" if isinstance(exc, SkillError) or code in {
                "model_required", "credentials_required", "chatgpt_unsupported", "runtime_unavailable",
                "native_image_retention_required", "unsupported_modality", "conversation_scope_changed",
                "native_image_consent_required", "native_history_policy_unknown",
            } else "failed", answer=error_answer(code), proposed_actions=(), diagnostics={"code": code})
        finally:
            service.close()
            if conversation is not None:
                try:
                    conversation.close()
                except Exception:
                    result.update(status="failed", answer=error_answer("native_cleanup_failed"), proposed_actions=(),
                                  diagnostics={"code": "native_cleanup_failed"})
                try:
                    result["usage"] = turn_usage(before, conversation_usage(conversation))
                except Exception:
                    result["usage"] = {"source": "openhands", "scope": "turn", "total_tokens": None, "cost_usd": None}
                if usage_callback:
                    usage_callback(result["usage"])
            result["metadata"].update(tool_calls=service.calls, observations=tuple(service.observations))
            try:
                record_openhands_usage(route, result["usage"], latency_ms=int((time.monotonic() - started) * 1000),
                                        status=result["status"], error_code=result["diagnostics"].get("code", ""))
            except Exception:
                result["diagnostics"]["usage_journal_unavailable"] = True
        return AgentChatResult(request_id=request.request_id, session_id=request.session_id,
                                   created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), **result)
