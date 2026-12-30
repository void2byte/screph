"""Desktop composition for agent-owned Selector and CV surfaces."""

from __future__ import annotations

from ai_agent.ui.agent_messages import agent_messages
from ai_agent.ui.agent_roster import install_agents_button
from ai_agent.ui.chat_tab import install_selector_chat_tab
from ai_agent.ui.cv_integration import (
    cv_agent_refusal,
    install_cv_agent_panel,
    open_cv_agent_workspace,
)
from ai_agent.ui.screph_dialogues import open_agents_window
from ai_agent.ui.selector_integration import (
    install_selector_agent_places,
    install_selector_agent_shortcut,
    install_selector_proactive_hint_popup,
    open_agent_conversation,
    prepare_selector_voice_task,
    stage_selector_voice_task,
)
from ai_agent.ui.selector_project import SelectorProjectFollower
from gui.feedback.chat_attachments import chat_attachments
from gui.feedback.message_action import add_message_action
from ui_common.agent_ui_hooks import (
    AgentUiHooks,
    configure_agent_ui_hooks,
)


def configure_builtin_agent_ui() -> None:
    configure_agent_ui_hooks(
        AgentUiHooks(
            follow_selector_project=SelectorProjectFollower,
            agent_messages=agent_messages,
            add_message_action=add_message_action,
            chat_attachments=chat_attachments,
            install_agents_button=install_agents_button,
            install_selector_shortcut=install_selector_agent_shortcut,
            install_selector_chat_tab=install_selector_chat_tab,
            install_selector_agent_places=install_selector_agent_places,
            install_selector_proactive_popup=install_selector_proactive_hint_popup,
            open_agents_window=open_agents_window,
            open_agent_conversation=open_agent_conversation,
            prepare_selector_voice_task=prepare_selector_voice_task,
            stage_selector_voice_task=stage_selector_voice_task,
            install_cv_panel=install_cv_agent_panel,
            cv_agent_refusal=cv_agent_refusal,
            open_cv_workspace=open_cv_agent_workspace,
        )
    )
