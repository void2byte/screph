"""Project status.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget
from ui_common.compact_icons import set_compact_icon
from ui_common.icon_artwork import colors
from screen_selector.selector.application.mode_feature_profiles import (
    selector_capability_allowed_for_owner,
)
from screen_selector.selector.application.project_state import (
    ProjectPhase,
    ProjectState,
    project_name,
    state_explanation,
    state_phrase,
)
from screen_selector.selector.application.selector_mode import SelectorCapability

if TYPE_CHECKING:
    from ..panel import ToolsPanel

from .presentation import _plain_tooltip_html


class StateDot(QWidget):
    """The colour of the project state; the words next to it carry the meaning."""

    SIZE = 7

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("ToolsPanelProjectStateDot")
        self.setFixedSize(self.SIZE, self.SIZE)
        self._semantic = "muted"

    def semantic(self) -> str:
        return self._semantic

    def set_semantic(self, semantic: str) -> None:
        if semantic != self._semantic:
            self._semantic = semantic
            self.update()

    def paintEvent(self, _event) -> None:
        ink, _accent = colors(self.palette(), QIcon.Mode.Normal, self._semantic)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(ink))
            painter.drawEllipse(self.rect())


class ProjectStateLine(QWidget):
    """A dot and one phrase about the project under its name."""

    hovered = Signal()

    def __init__(self, parent: QWidget, *, width: int, height: int) -> None:
        super().__init__(parent)
        self.setObjectName("ToolsPanelProjectState")
        self.setFixedSize(width, height)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 0, 0)
        layout.setSpacing(5)
        self.dot = StateDot(self)
        self.phrase = QLabel(self)
        self.phrase.setObjectName("ToolsPanelProjectStatePhrase")
        self.phrase.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.phrase, 1)

    def show_state(self, state: ProjectState) -> None:
        phrase = state_phrase(state)
        explanation = state_explanation(state)
        self.dot.set_semantic(state.semantic)
        room = self.width() - self.dot.SIZE - self.layout().spacing() - 2
        self.phrase.setText(self.phrase.fontMetrics().elidedText(
            phrase, Qt.TextElideMode.ElideRight, room))
        # The tooltip filter asks only the widget under the cursor.
        tooltip = _plain_tooltip_html("\n".join(filter(None, (phrase, explanation))))
        for widget in (self, self.dot, self.phrase):
            widget.setToolTip(tooltip)
        self.setAccessibleName(phrase)
        self.setAccessibleDescription(explanation)

    def enterEvent(self, event) -> None:
        # A background copy may be newer than the last reading of the state.
        self.hovered.emit()
        super().enterEvent(event)


class ModifiedBadge(QWidget):
    """A dot on the Save button while the project has unwritten work.

    It only projects the project state; clicks go to the button.
    """

    SIZE = 7

    def __init__(self, button: QWidget) -> None:
        super().__init__(button)
        self.setObjectName("ToolsPanelSaveModifiedBadge")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.move(2, 2)
        self.hide()

    def paintEvent(self, _event) -> None:
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.palette().highlight())
            painter.drawEllipse(self.rect())


def set_project_state(panel: ToolsPanel, state: ProjectState) -> None:
    panel._project_state = state
    panel._refresh_project_state()
    if state.phase is ProjectPhase.SAVING:
        # Writing holds the GUI thread: this row must say so before it starts.
        panel.project_bar.repaint()


def refresh_project_state(panel: ToolsPanel) -> None:
    """Name, phrase and the mark on the Save button."""
    if not hasattr(panel, "current_project_label"):
        return
    state = panel._project_state
    refresh_project_identity(panel)
    panel.project_state_line.show_state(state)
    refresh_save_action(panel)


def refresh_save_action(panel: ToolsPanel) -> None:
    """Save button caption, tooltip and the unsaved-changes mark."""
    if not hasattr(panel, "save_btn"):
        return
    summary = QCoreApplication.translate(
        "ToolsPanel",
        "Сохраняет проект с текущим профилем. В меню кнопки есть «Только сохранить» — без открытия Code и запуска агента.",
    )
    has_unwritten_work = panel._project_state.has_unwritten_work
    if has_unwritten_work:
        summary = (
            QCoreApplication.translate("ToolsPanel", "Есть несохранённые изменения.")
            + " "
            + summary
        )
    set_compact_icon(
        panel.save_btn,
        QCoreApplication.translate("ToolsPanel", "Сохранить"),
        glyph="save",
        tooltip=panel._tooltip_html(
            summary,
            panel._tooltip_width(),
            details=QCoreApplication.translate(
                "ToolsPanel",
                "В result JSON попадают элементы, простые признаки, аннотации, ссылки "
                "на крупные артефакты, CV-результаты и снимки-источники, если из них "
                "получены выделения.",
            ),
        ),
    )
    panel.save_modified_badge.setVisible(has_unwritten_work)
    panel.save_modified_badge.raise_()


def set_save_profile_view(
    panel: ToolsPanel,
    *,
    line1: str,
    line2: str,
    action_line: str,
    is_default: bool = False,
    prepares_environment: bool = False,
) -> None:
    panel._save_prepares_environment = bool(prepares_environment)
    panel._save_profile_line1 = str(line1 or "—")
    panel._save_profile_line2 = str(line2 or "—")
    panel._save_profile_action_line = str(
        action_line or QCoreApplication.translate("ToolsPanel", "Изменить...")
    )
    panel._save_profile_is_default = bool(is_default)
    panel._refresh_save_profile_widgets()


def set_code_tool_view(
    panel: ToolsPanel, *, editor_name: str, enabled: bool = True
) -> None:
    panel._code_tool_name = str(editor_name or "").strip() or "—"
    panel._code_tool_enabled = bool(enabled)
    panel._refresh_code_tool_widget()


def refresh_project_identity(panel: ToolsPanel) -> None:
    state = panel._project_state
    name = project_name(state)
    label = panel.current_project_label
    label.setText(label.fontMetrics().elidedText(
        name,
        Qt.TextElideMode.ElideMiddle,
        panel.BTN_WIDTH_L - (panel.BUTTON_SIDE_PADDING * 2),
    ))
    label.setToolTip(_plain_tooltip_html(
        "\n".join(filter(None, (name, state.path)))))
    label.setAccessibleName(
        QCoreApplication.translate("ToolsPanel", "Проект: {name}").format(name=name))


def refresh_save_note(panel: ToolsPanel) -> None:
    """What saving does besides the project itself; a click opens its settings."""
    note = panel.project_save_note
    text = QCoreApplication.translate("ToolsPanel", "+ среда Python")
    explanation = QCoreApplication.translate(
        "ToolsPanel",
        "При сохранении программа проверит среду Python для кода проекта и при "
        "необходимости подготовит её: без неё созданные скрипты не запустятся. "
        "Первая подготовка занимает несколько минут и может скачать недостающие "
        "компоненты. Щелчок открывает настройки сохранения.",
    )
    note.setText(text)
    note.setToolTip(panel._tooltip_html(explanation, panel._tooltip_width()))
    note.setAccessibleDescription(explanation)
    shown = panel._save_prepares_environment
    if note.isHidden() == shown:
        note.setVisible(shown)
        panel.refresh_scroll_content_size()


def refresh_save_profile_widgets(panel: ToolsPanel) -> None:
    if hasattr(panel, "save_profile_summary_btn"):
        panel.save_profile_summary_btn.setText(
            f"{panel._save_profile_line1}\n{panel._save_profile_line2}"
        )
    if hasattr(panel, "save_profile_change_btn"):
        panel.save_profile_change_btn.setText(
            panel._save_profile_action_line
            or QCoreApplication.translate("ToolsPanel", "Изменить...")
        )
    if hasattr(panel, "project_save_note"):
        refresh_save_note(panel)


def refresh_code_tool_widget(panel: ToolsPanel) -> None:
    if not hasattr(panel, "open_code_tool_btn"):
        return
    width = panel._tooltip_width()
    panel.open_code_tool_btn.setText(
        QCoreApplication.translate("ToolsPanel", "Передать в Code")
    )
    panel.open_code_tool_btn.setEnabled(panel._code_tool_enabled)
    if panel._code_tool_enabled:
        tooltip_summary = QCoreApplication.translate(
            "ToolsPanel",
            "Сохраняет проект и передаёт его в выбранный инструмент кода: {editor}.",
        ).format(editor=panel._code_tool_name)
        tooltip_details = QCoreApplication.translate(
            "ToolsPanel",
            "Передаются изображения, области, результаты обработки и аннотации проекта. "
            "Запуск агента задаётся отдельно в настройках сохранения. Во внешнем "
            "редакторе может потребоваться отправить подготовленную задачу вручную.",
        )
    else:
        tooltip_summary = QCoreApplication.translate(
            "ToolsPanel",
            "Редактор кода не выбран. Откройте настройки сохранения и выберите редактор.",
        )
        tooltip_details = QCoreApplication.translate(
            "ToolsPanel",
            "Кнопка станет активной после настройки editor target в профиле "
            "сохранения. Это связывает результат селектора с рабочим инструментом "
            "для кода.",
        )
    panel.open_code_tool_btn.setToolTip(
        panel._tooltip_html(tooltip_summary, width, details=tooltip_details)
    )
    refresh_recording_codegen_widget(panel)


def refresh_recording_codegen_widget(panel: ToolsPanel) -> None:
    if not hasattr(panel, "recording_codegen_btn"):
        return
    width = panel._tooltip_width()
    panel.recording_codegen_btn.setText(
        QCoreApplication.translate("ToolsPanel", "Код по записи")
    )
    windows_ui_allowed = selector_capability_allowed_for_owner(
        panel,
        SelectorCapability.WINDOWS_UI_AUTOMATION,
        context="ToolsPanel.recording_codegen",
    )
    panel.recording_codegen_btn.setVisible(windows_ui_allowed)
    panel.recording_codegen_btn.setEnabled(
        panel._code_tool_enabled and windows_ui_allowed
    )
    if not windows_ui_allowed:
        summary = QCoreApplication.translate(
            "ToolsPanel",
            "Код по записи с контекстом Windows UI недоступен для текущего режима селектора.",
        )
        details = QCoreApplication.translate(
            "ToolsPanel",
            "Доступно в общем режиме и режиме автоматизации GUI.",
        )
    elif panel._code_tool_enabled:
        summary = QCoreApplication.translate(
            "ToolsPanel",
            "Создать код для сохранённого проекта по выбранной записи действий.",
        )
        details = QCoreApplication.translate(
            "ToolsPanel",
            "Выберите папку завершённой записи и просмотрите её шаги. Можно проверить элементы в текущем интерфейсе и передать агенту действия с контекстом Windows UI; экспорт агенту должен быть разрешён в настройках записи.",
        )
    else:
        summary = QCoreApplication.translate(
            "ToolsPanel",
            "Редактор кода не выбран. Выберите его в настройках сохранения.",
        )
        details = QCoreApplication.translate(
            "ToolsPanel",
            "Выберите редактор в настройках сохранения проекта.",
        )
    panel.recording_codegen_btn.setToolTip(
        panel._tooltip_html(summary, width, details=details)
    )
