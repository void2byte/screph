"""Composition-owned UI hooks for the optional Agent feature."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class AgentUiHooks:
    follow_selector_project: Callable[..., Any]
    agent_messages: Callable[[], Any]
    add_message_action: Callable[..., Any]
    chat_attachments: Callable[..., Any]
    install_agents_button: Callable[..., Any]
    install_selector_shortcut: Callable[..., Any]
    install_selector_chat_tab: Callable[[Any], Any]
    install_selector_agent_places: Callable[[Any], Any]
    install_selector_proactive_popup: Callable[..., Any]
    open_agents_window: Callable[..., Any]
    open_agent_conversation: Callable[[Any, str], Any]
    prepare_selector_voice_task: Callable[..., Any]
    stage_selector_voice_task: Callable[..., Any]
    install_cv_panel: Callable[..., Any]
    cv_agent_refusal: Callable[[Any], str]
    open_cv_workspace: Callable[..., Any]


_hooks: AgentUiHooks | None = None


def configure_agent_ui_hooks(hooks: AgentUiHooks) -> None:
    global _hooks
    if not isinstance(hooks, AgentUiHooks):
        raise TypeError("Agent UI hooks must use the typed composition contract.")
    _hooks = hooks


def add_message_action(menu: Any, widget: Any, references: Sequence[Mapping[str, Any]]) -> None:
    """Adds «Сообщить …» to the menu of objects: they are attached, whatever is selected.

    A reference names its object as the owner's tools do: ``{"object_kind": "element", "id": "7"}``,
    ``{"node_id": "canny-1"}``, ``{"start_frame": 2, "end_frame": 16}``. In a program without agents the
    menu stays as it is.
    """
    if _hooks is not None:
        _hooks.add_message_action(menu, widget, references)


def chat_attachments(source: Any, parent: Any) -> Any:
    """The attached objects and pictures for the field of a chat about ``source``, None when it gives no objects."""
    return _hooks.chat_attachments(source, parent) if _hooks is not None else None


def agent_ui_hooks() -> AgentUiHooks:
    if _hooks is None:
        raise RuntimeError(
            "Agent UI hooks are not configured by the desktop composition root."
        )
    return _hooks
