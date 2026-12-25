"""Layout contracts for compact Code, Agent, connection and runtime controls."""

from types import SimpleNamespace

from PySide6.QtCore import QObject, QPoint, Signal
from PySide6.QtWidgets import QWidget


def _rect(control, owner):
    return control.rect().translated(control.mapTo(owner, QPoint()))


def _same_row(owner, *controls):
    rectangles = [_rect(control, owner) for control in controls]
    assert max(rect.center().y() for rect in rectangles) - min(
        rect.center().y() for rect in rectangles
    ) <= 1
    for left, right in zip(rectangles, rectangles[1:]):
        assert left.right() < right.left()
    for rectangle in rectangles:
        assert owner.rect().contains(rectangle)


def _show(qtbot, widget, width, height):
    qtbot.addWidget(widget)
    widget.resize(width, height)
    widget.show()
    qtbot.waitExposed(widget)


def test_object_footer_uses_one_row_at_narrow_sidebar_width(qtbot):
    from ide_interaction.codegen.gui.navigation_widgets import ObjectsPanel

    panel = ObjectsPanel()
    _show(qtbot, panel, 240, 420)
    _same_row(panel, panel.code_button, panel.reveal_button, panel.link_selection_button)
    assert panel.width() == 240
    assert panel.tree.height() > panel.height() / 2


def test_action_details_toggle_shares_title_and_leaves_room_for_details(qtbot):
    from ai_agent.ui.action_card import AgentActionRecordCard

    card = AgentActionRecordCard()
    card.title_label.setText("Изменение объекта")
    card.details_toggle.show()
    card.details_toggle.setChecked(True)
    card.command_details.setPlainText("Объект: кнопка\nОперация: изменить описание")
    for control in (card.inspect_btn, card.reject_btn, card.revert_btn):
        control.hide()
    _show(qtbot, card, 400, 300)
    _same_row(card, card.title_label, card.details_toggle)
    assert card.command_details.height() >= 120


def test_playback_controls_share_frame_context_in_one_row(qtbot):
    from automation_runtime.manager_gui.automation_manager.widgets.playback_controls import PlaybackControlsWidget

    widget = PlaybackControlsWidget()
    widget.set_frame_info(125, 1000)
    _show(qtbot, widget, 340, 100)
    _same_row(widget, widget.speed_label, widget.speed_spin, widget.frame_label, widget.pause_btn)
    assert widget.minimumSizeHint().height() < widget.pause_btn.sizeHint().height() * 3


def test_hint_filter_uses_space_between_count_and_compact_actions(qtbot, monkeypatch):
    from ai_agent.ui.workspace_views import AgentWorkspaceViews
    from llm.core.connections import LLMConnectionService
    from test_ai_agent_workspace_actions_ui import _FakeWorkspaceActionRuntime

    monkeypatch.setattr(LLMConnectionService, "list_available_models", lambda *args, **kwargs: [])
    runtime = _FakeWorkspaceActionRuntime()
    view = AgentWorkspaceViews(runtime=runtime, settings_manager=runtime.settings_manager,
        role="agent", session_id="layout-test", allow_frame_attachment=False)
    view.retranslate_ui()
    view.history_panel.hide()
    view.tabs.setCurrentIndex(1)
    view.hints_count_label.setText("Подсказки: 3")
    _show(qtbot, view, 720, 540)
    _same_row(view, view.hints_filter_edit, view.hints_filter_clear_btn,
              view.hints_refresh_btn, view.hints_clear_btn)
    assert view.hints_filter_edit.width() > view.width() / 2
    assert view.hints_refresh_btn.x() - view.hints_filter_clear_btn.geometry().right() <= 12


class _Jobs(QObject):
    idle = Signal()
    is_running = False


class _Controller(QObject):
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.jobs = _Jobs(self)
        self.discovery = SimpleNamespace(installation=SimpleNamespace(executable="fixture"))


class _Runtime(QWidget):
    selection_changed = Signal()

    def __init__(self):
        super().__init__()
        self.controller = _Controller(self)


def test_account_actions_follow_limits_and_device_code_in_narrow_card(qtbot):
    from llm.core.chatgpt import ChatGPTState
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard
    from test_codex_windows import Settings

    service = SimpleNamespace(
        snapshot=ChatGPTState(status="login_pending", login_url="https://example.test", user_code="ABCD-1234"),
        executable="fixture", runtime_error="",
    )
    runtime = _Runtime()
    qtbot.addWidget(runtime)
    card = ChatGPTConnectionCard(Settings(), account_service=service, runtime_card=runtime)
    _show(qtbot, card, 520, 560)
    _same_row(card, card.open_button, card.copy_button, card.cancel_button)
    _same_row(card, card.limits_label, card.refresh_button, card.usage_button)
    assert card.copy_button.x() - card.open_button.geometry().right() <= 12
    assert card.width() == 520
    actions = [card.refresh_button, card.usage_button, card.login_button,
               card.device_button, card.logout_button, card.open_button,
               card.copy_button, card.cancel_button]
    for previous, following in zip(actions, actions[1:]):
        assert previous.nextInFocusChain() is following


def test_opencodex_save_and_refresh_remain_a_compact_group(qtbot):
    from llm.ui.opencodex_connection import OpenCodexConnectionPanel
    from test_codex_windows import Settings

    panel = OpenCodexConnectionPanel(Settings())
    _show(qtbot, panel, 640, 380)
    _same_row(panel, panel.save_button, panel.refresh_button)
    assert panel.save_button.width() <= panel.save_button.sizeHint().width() + 2
    assert panel.refresh_button.x() - panel.save_button.geometry().right() <= 12


def test_llm_response_clear_belongs_to_output_and_output_gets_working_height(qtbot, monkeypatch):
    from llm.ui.llm_test_window import LLMTestWindow

    for method in ("_bind_settings_signals", "_load_system_prompt_presets",
                   "_refresh_selected_model_line", "_refresh_test_model_combo"):
        monkeypatch.setattr(LLMTestWindow, method, lambda self: None)
    settings = QWidget()
    qtbot.addWidget(settings)
    window = LLMTestWindow(settings)
    _show(qtbot, window, 640, 900)
    assert window.clear_btn.y() > window.send_btn.geometry().bottom()
    assert window.clear_btn.geometry().bottom() < window.output_edit.y()
    assert window.output_edit.height() >= window.user_edit.height()


def test_ros_topic_actions_share_one_footer_without_reparenting(qtbot):
    from ros_integration.settings_schema import RosConfig
    from test_ros_integration_ui import make_dialog

    dialog, _service = make_dialog(qtbot, RosConfig(mode="exchange"))
    dialog.resize(700, 760)
    qtbot.waitExposed(dialog)
    _same_row(dialog, dialog.graph_button, dialog.topic_button)
    assert dialog.graph_button.parentWidget() is dialog.graph_group
    assert dialog.topic_button.parentWidget() is dialog.graph_group
    assert dialog.graph.height() > dialog.graph_button.height() * 4
