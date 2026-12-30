"""Selector-window integration for the built-in agent."""

from __future__ import annotations

from dataclasses import dataclass
import weakref
from typing import Any

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QShortcut

from ai_agent import AIAgentRuntime
from ai_agent.contracts import AgentContextSnapshot
from ai_agent.conversations.service import conversation_service
from ai_agent.conversations.subject import selection_context
from ai_agent.settings_access import AIAgentSettingsAccess, agent_refusal_text
from ai_agent.ui.agent_roster import agent_roster
from ai_agent.ui.proactive_popup import AgentProactiveHintPopup
from ai_agent.ui.workspace import open_agent_workspace, show_agent_workspace


@dataclass(frozen=True)
class SelectorVoiceTaskContext:
    context: AgentContextSnapshot
    canvas_ref: weakref.ReferenceType
    history_ref: weakref.ReferenceType
    project_generation: int
    history_entry: str | None
    source_revision: int
    source_token: str


def open_selector_agent_workspace(main_window: Any):
    """The window «Агенты»: the switch of the Screph agent has no say in it, the others work there too."""
    return open_agent_workspace(main_window, runtime=ensure_selector_agent_runtime(main_window),
                                context=build_selector_context(main_window))


def open_agent_conversation(main_window: Any, conversation_id: str):
    """Show the dialogue with a connected agent."""
    window = open_selector_agent_workspace(main_window)
    window.conversations.open(conversation_service().session_id(conversation_id))
    return window


def _require_agent_enabled(runtime: AIAgentRuntime) -> None:
    if not runtime.settings_access.load().enabled:
        raise RuntimeError(agent_refusal_text("agent.disabled"))


def prepare_selector_voice_task(main_window: Any) -> SelectorVoiceTaskContext:
    """Freeze the project and selected subject when microphone input starts."""
    runtime = ensure_selector_agent_runtime(main_window)
    _require_agent_enabled(runtime)
    canvas = main_window.canvas_controller
    history = main_window.project_undo_service
    return SelectorVoiceTaskContext(build_selector_context(main_window), weakref.ref(canvas), weakref.ref(history),
                                    history.project_generation, history.current_entry_id(), canvas.source_revision,
                                    canvas.geometry_source_revision_token())


def stage_selector_voice_task(main_window: Any, text: str, *, voice_context: SelectorVoiceTaskContext,
                              send: bool = False):
    """Only a checkmark for the same project sends. Salvaged words remain available for correction."""
    runtime = ensure_selector_agent_runtime(main_window)
    canvas, history = main_window.canvas_controller, main_window.project_undo_service
    same_project = (voice_context.canvas_ref() is canvas and voice_context.history_ref() is history
                    and voice_context.project_generation == history.project_generation)
    unchanged = same_project and (
        voice_context.history_entry, voice_context.source_revision, voice_context.source_token
    ) == (history.current_entry_id(), canvas.source_revision, canvas.geometry_source_revision_token())
    window = getattr(main_window, "ai_agent_workspace", None)
    if (window is not None and window.runtime is runtime
            and (window.has_live_task() or window.conversation_navigation_locked())):
        show_agent_workspace(window)  # A new context would cancel the running task and its prepared actions.
        window.keep_for_later(text, repeat=True)
    else:
        window = open_agent_workspace(main_window, runtime=runtime, context=(
            voice_context.context if unchanged else build_selector_context(main_window)))
        if send and unchanged:
            window.submit_initial_task(text)
        else:
            window.set_initial_task(text, repeat=True)
    if not same_project:
        notice = QCoreApplication.translate(
            "SelectorAgentIntegration", "Во время записи открылся другой проект. "
            "Текст сохранён в поле ввода, выбранные раньше рамки к нему не приложены.")
    elif not unchanged:
        notice = QCoreApplication.translate(
            "SelectorAgentIntegration", "Проект изменился во время записи. "
            "Текст сохранён в поле ввода: проверьте его перед отправкой.")
    else:
        return window
    window.views.status_label.setText(notice)
    return window


def ensure_selector_agent_runtime(main_window: Any) -> AIAgentRuntime:
    from .application_integration import register_application_surface, attach_application_surfaces
    register_application_surface("selector", main_window)
    runtime = getattr(main_window, "ai_agent_runtime", None)
    if not isinstance(runtime, AIAgentRuntime):
        settings_manager = getattr(main_window, "settings_manager", None)
        runtime = AIAgentRuntime(settings_manager=settings_manager)
        setattr(main_window, "ai_agent_runtime", runtime)
    runtime.attach("selector_main_window", main_window)
    canvas = getattr(main_window, "canvas_controller", None)
    if canvas is not None:
        runtime.attach("selector_canvas", canvas)
    capture_widget = getattr(main_window, "screen_capture_widget", None)
    if capture_widget is not None:
        runtime.attach("screen_capture_widget", capture_widget)
    attach_application_surfaces(runtime)
    return runtime


def install_selector_proactive_hint_popup(
    main_window: Any,
) -> AgentProactiveHintPopup:
    existing = getattr(main_window, "agent_proactive_hint_popup", None)
    runtime = ensure_selector_agent_runtime(main_window)
    anchor = getattr(main_window, "agents_button", None) or getattr(main_window, "tools_panel", None)
    if isinstance(existing, AgentProactiveHintPopup):
        existing.bind_runtime(runtime)
        return existing
    popup = AgentProactiveHintPopup(
        parent=main_window,
        runtime=runtime,
        anchor_widget=anchor,
    )
    setattr(main_window, "agent_proactive_hint_popup", popup)
    return popup


def install_selector_agent_shortcut(main_window: Any) -> QShortcut:
    existing = getattr(main_window, "agents_shortcut", None)
    if isinstance(existing, QShortcut):
        return existing
    shortcut = QShortcut(main_window)
    shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    shortcut.activated.connect(main_window._open_agent_workspace_safe)
    main_window.tools_panel.shortcut_service.bind(shortcut, "selector.agent.open")
    setattr(main_window, "agents_shortcut", shortcut)
    apply_selector_agent_settings(main_window)
    return shortcut


def install_selector_agent_places(main_window: Any) -> None:
    """After the Canvas, the timeline and the project history of the window exist."""
    from .agent_place_view import AgentPlaceView
    from .agent_places import AgentPlaces
    from .agent_region_review import AgentRegionReview

    capture = main_window.screen_capture_widget
    main_window.agent_places = AgentPlaces(main_window)
    main_window.agent_place_view = AgentPlaceView(
        main_window, main_window.agent_places, capture.get_timeline_presentation_host())
    capture.timeline_presentation_host_changed.connect(main_window.agent_place_view.bind_timeline)
    main_window.agent_region_review = AgentRegionReview(main_window)


def apply_selector_agent_settings(main_window: Any) -> None:
    places = getattr(main_window, "agent_places", None)
    if places is not None:
        places.apply_settings()
    workspace = getattr(main_window, "ai_agent_workspace", None)
    cv_controls = getattr(getattr(main_window, "cv_panel_widget", None), "processing_agent_controls", None)
    if cv_controls is not None:
        cv_controls.sync_agent()
    presentation = getattr(workspace, "_action_presentation", None)
    if presentation is not None:
        presentation.apply_settings()
    enabled = AIAgentSettingsAccess(main_window.settings_manager).load().enabled
    voice_button = getattr(getattr(main_window, "tools_panel", None), "agent_voice_task_btn", None)
    if voice_button is not None:
        voice_button.setEnabled(enabled)
    agent_roster().schedule()
    runtime = getattr(main_window, "ai_agent_runtime", None)
    if runtime is not None and not enabled:
        runtime.clear_hints()
    popup = getattr(main_window, "agent_proactive_hint_popup", None)
    if popup is not None:
        if not enabled:
            popup.hide()
        popup.schedule_refresh()


def build_selector_context(main_window: Any) -> AgentContextSnapshot:
    return selection_context(getattr(main_window, "canvas_controller", None))
