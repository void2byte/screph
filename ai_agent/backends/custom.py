"""Existing Screph planning loop behind the backend port."""

from datetime import datetime, timezone

from .contracts import SCREPH_LOOP


class CustomBackend:
    descriptor = SCREPH_LOOP

    def run(self, request, *, runtime, context=None, **kwargs):
        from runtime.agent_skills import SkillError, SkillLibrary, task_kind_for_competence
        from ..chat.contracts import AgentChatResult
        from ..chat.llm_bridge import run_agent_llm_chat_request
        from .custom_skills import SkillDispatcher
        from .skill_scope import skill_project_path

        skills = None
        try:
            project = skill_project_path(request, context)
            skills = SkillLibrary(runtime.settings_manager, project_path=project,
                                  backend="custom", agent="assistant",
                                  task_kind=task_kind_for_competence(request.invocation_context.get("competence", ""))).prepare_turn(
                request.text, selected_paths=request.selected_skill_paths,
                should_stop=kwargs.get("should_stop"))
            dispatcher = SkillDispatcher(kwargs.pop("tool_dispatcher", None), skills)
            return run_agent_llm_chat_request(
                request, settings_manager=runtime.settings_manager,
                action_registry=runtime.action_router.registry,
                tool_dispatcher=dispatcher, skill_turn=skills, **kwargs)
        except SkillError as exc:
            return AgentChatResult(
                request_id=request.request_id, session_id=request.session_id,
                status="cancelled" if exc.code == "cancelled" else "blocked",
                answer=str(exc), diagnostics={"code": exc.code},
                created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        finally:
            if skills is not None:
                skills.close()
