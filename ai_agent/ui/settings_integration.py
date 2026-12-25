"""Main settings-window integration for the built-in agent."""

from __future__ import annotations

from typing import Any

from ai_agent.context_builder import build_context_snapshot
from ai_agent.runtime import AIAgentRuntime
from ai_agent.ui.agent_roster import agent_roster, install_agents_button
from ai_agent.ui.selector_integration import apply_selector_agent_settings
from ai_agent.ui.workspace import open_agent_workspace
from ui_common.agents_button import AgentsButton
from ui_common.application_surfaces import application_surface_registry


def ensure_settings_agent_runtime(main_window: Any) -> AIAgentRuntime:
    from .application_integration import register_application_surface, attach_application_surfaces
    register_application_surface("settings", main_window)
    runtime = getattr(main_window, "ai_agent_runtime", None)
    if not isinstance(runtime, AIAgentRuntime):
        settings_manager = getattr(main_window, "settings_manager", None)
        if settings_manager is None:
            raise RuntimeError(
                "Settings agent runtime requires injected settings_manager"
            )
        runtime = AIAgentRuntime(settings_manager=settings_manager)
        setattr(main_window, "ai_agent_runtime", runtime)
    runtime.attach("settings_main_window", main_window)
    attach_application_surfaces(runtime)
    return runtime


def install_settings_agents_button(main_window: Any) -> AgentsButton:
    ensure_settings_agent_runtime(main_window)
    button = install_agents_button(main_window)
    main_window.status_bar.addPermanentWidget(button)
    main_window.settings_committed.connect(lambda _payload=None: _apply_agent_settings(main_window))
    return button


def _apply_agent_settings(main_window: Any) -> None:
    presentation = getattr(getattr(main_window, "ai_agent_workspace", None), "_action_presentation", None)
    if presentation is not None:
        presentation.apply_settings()
    for selector in application_surface_registry().windows("selector"):
        apply_selector_agent_settings(selector)
    agent_roster().schedule()


def open_settings_agent_workspace(main_window: Any):
    """The window «Агенты» while no Selector is on the screen."""
    context = build_context_snapshot(
        source="settings",
        competence="settings_dependencies",
        subject_type="settings_window",
        subject_id="main",
        metadata={
            "surface": "settings_status_bar",
            "active_page": _active_settings_page(main_window),
        },
    )
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore, default_workspace_state_path
    return open_agent_workspace(
        main_window,
        runtime=ensure_settings_agent_runtime(main_window),
        context=context,
        # That of a Selector may be open too, and a dialogue has one window.
        state_store=AgentWorkspaceStateStore(
            default_workspace_state_path().with_name("settings_workspace_state.json")),
    )


def _active_settings_page(main_window: Any) -> int:
    pages = getattr(main_window, "pages", None)
    current_index = getattr(pages, "currentIndex", None)
    if not callable(current_index):
        return -1
    return int(current_index())
