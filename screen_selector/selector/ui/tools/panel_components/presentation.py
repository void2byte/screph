"""Presentation.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from copy import deepcopy
from html import escape
from typing import TYPE_CHECKING, Any, Mapping

from PySide6.QtCore import QCoreApplication, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QToolButton
from ui_common.icon_motion import register_icon_motion
from ui_common.icons import icon_label, themed_icon

from screen_selector.selector.application.creation_tools import (
    SHAPE_POINT,
    CreationIntent,
    CreationSpec,
    creation_spec,
    creation_spec_for_mode,
    parse_creation_intent,
)

from ...shell.settings_access import load_tooltip_settings
from ...shell.tooltip_manager import build_learning_tooltip_html

if TYPE_CHECKING:
    from ..panel import ToolsPanel

from .catalog import EDIT_TOOL_MODES, SHAPE_MODE_BY_SHAPE
from .shortcuts import command_display


def create_tool_row(panel: ToolsPanel) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    return row


def create_action_tool_button(panel: ToolsPanel, action: QAction) -> QToolButton:
    button = QToolButton(panel)
    button.setDefaultAction(action)
    button.setFixedSize(panel.BTN_WIDTH_S, panel.BTN_HEIGHT)
    button.setIconSize(QSize(16, 16))
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
    button.setAutoRaise(False)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setStyleSheet(
        "QToolButton { border:1px solid palette(mid); border-radius:4px; }"
        "QToolButton:hover { background:palette(alternate-base); }"
        "QToolButton:checked {"
        " border-color:palette(highlight);"
        " background:palette(alternate-base);"
        "}"
    )
    return button


def create_button(
    panel: ToolsPanel,
    *,
    text: str = "",
    width: int | None = None,
    height: int | None = None,
    checkable: bool = False,
    flat: bool = False,
    align_left: bool | None = None,
    on_click=None,
) -> QPushButton:
    button = QPushButton(text, panel)
    button.setCheckable(checkable)
    button.setFlat(flat)
    button.setFixedWidth(width or panel.BTN_WIDTH_L)
    button.setFixedHeight(height or panel.BTN_HEIGHT)
    if align_left is None:
        align_left = (width or panel.BTN_WIDTH_L) > panel.BTN_WIDTH_M
    if not flat:
        button.setStyleSheet(panel._button_style(align_left=bool(align_left)))
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if on_click is not None:
        button.clicked.connect(on_click)
    button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return button


def button_style(
    panel: ToolsPanel,
    *,
    align_left: bool = True,
    selected: bool = False,
    tight: bool = False,
) -> str:
    text_align = "left" if align_left else "center"
    horizontal_padding = panel.BUTTON_SIDE_PADDING if align_left and not tight else 2
    style_parts = [
        f"text-align:{text_align};",
        f"padding: 0 {horizontal_padding}px;",
    ]
    if selected:
        style_parts.extend(
            [
                "background-color: palette(highlight);",
                "color: palette(highlighted-text);",
                "border: 1px solid palette(dark);",
            ]
        )
    return " ".join(style_parts)


def fit_button_captions(panel: ToolsPanel) -> None:
    """Give a caption the side padding when its translation needs the room.

    The panel width is fixed, so a longer translated caption would otherwise
    lose its last letters. Buttons whose caption fits keep the usual padding.
    """
    for button in panel.findChildren(QPushButton):
        if button.isFlat() or not button.text() or button.width() <= panel.BTN_WIDTH_M:
            continue
        button.setStyleSheet(button_style(panel, align_left=True))
        if button.sizeHint().width() > button.width():
            button.setStyleSheet(button_style(panel, align_left=True, tight=True))


def tooltip_width(panel: ToolsPanel) -> int:
    return load_tooltip_settings(
        panel.settings_manager,
        context="ToolsPanel.tooltip_width",
    ).max_width_px


def tooltip_html(
    panel: ToolsPanel,
    summary: str,
    width: int,
    *,
    details: str | None = None,
) -> str:
    return build_learning_tooltip_html(summary, details=details, width=width)


def set_semantic_review_pending(
    panel: ToolsPanel,
    pending: bool,
    preview: Mapping[str, Any] | None = None,
) -> None:
    panel._semantic_review_pending = bool(pending)
    panel._semantic_review_preview = deepcopy(dict(preview or {})) if pending else {}
    panel.semantic_review_confirm_btn.setEnabled(panel._semantic_review_pending)
    panel.semantic_review_reject_btn.setEnabled(panel._semantic_review_pending)
    panel._update_semantic_review_tooltips(panel._tooltip_width())
    from .compact import refresh
    refresh(panel)


def semantic_review_pending(panel: ToolsPanel) -> bool:
    return panel._semantic_review_pending


def semantic_review_summary(panel: ToolsPanel) -> str:
    preview = panel._semantic_review_preview
    intent = preview.get("intent") if isinstance(preview, Mapping) else {}
    validation = preview.get("validation") if isinstance(preview, Mapping) else {}
    preview_payload = (
        validation.get("preview") if isinstance(validation, Mapping) else {}
    )
    action = str(intent.get("action") or preview_payload.get("action") or "")
    target_kind = str(
        preview_payload.get("target_kind") or intent.get("target_kind") or ""
    )
    target_id = str(preview_payload.get("target_id") or intent.get("target_id") or "")
    target = ":".join(part for part in (target_kind, target_id) if part)
    summary = f"{action} -> {target}" if action and target else action or target
    slots = preview_payload.get("slots") if isinstance(preview_payload, Mapping) else {}
    if isinstance(slots, Mapping):
        changes = "\n".join(
            f"{key}: {value}"
            for key, value in slots.items()
            if key
            not in {"priority", "specificity", "matched_phrases", "llm_tool_mode"}
        )
        if changes:
            summary = f"{summary}\n{changes}"
    explanation = preview.get("decision_explanation")
    if isinstance(explanation, Mapping):
        evidence = str(
            explanation.get("rationale") or explanation.get("matched_phrase") or ""
        )
        if evidence:
            summary += f"\n{evidence}"
        for reason in explanation.get("reasons") or []:
            summary += f"\n{reason}"
        for alternative in explanation.get("alternatives") or []:
            values = ", ".join(
                f"{key}: {value}" for key, value in alternative.items() if value
            )
            summary += "\n" + QCoreApplication.translate(
                "ToolsPanel", "Alternative: {summary}"
            ).format(summary=values)
    return summary


def update_semantic_review_tooltips(panel: ToolsPanel, width: int) -> None:
    if panel._semantic_review_pending:
        summary = panel._semantic_review_summary()
        details = QCoreApplication.translate(
            "ToolsPanel",
            "Подтверждает последнюю pending semantic-команду из очереди review.",
        )
        reject_details = QCoreApplication.translate(
            "ToolsPanel",
            "Отклоняет последнюю pending semantic-команду без изменения холста.",
        )
        if summary:
            details = (
                details
                + "\n"
                + QCoreApplication.translate(
                    "ToolsPanel", "Текущая команда: {summary}"
                ).format(summary=summary)
            )
            reject_details = (
                reject_details
                + "\n"
                + QCoreApplication.translate(
                    "ToolsPanel", "Текущая команда: {summary}"
                ).format(summary=summary)
            )
        confirm_summary = QCoreApplication.translate(
            "ToolsPanel", "Подтвердить semantic-команду."
        )
        reject_summary = QCoreApplication.translate(
            "ToolsPanel", "Отклонить semantic-команду."
        )
    else:
        confirm_summary = QCoreApplication.translate(
            "ToolsPanel", "Нет semantic-команды на подтверждение."
        )
        reject_summary = QCoreApplication.translate(
            "ToolsPanel", "Нет semantic-команды для отклонения."
        )
        details = QCoreApplication.translate(
            "ToolsPanel",
            "Кнопка станет активной, когда LLM или правила попросят review.",
        )
        reject_details = details
    panel.semantic_review_confirm_btn.setToolTip(
        panel._tooltip_html(confirm_summary, width, details=details)
    )
    panel.semantic_review_reject_btn.setToolTip(
        panel._tooltip_html(reject_summary, width, details=reject_details)
    )
    panel.semantic_review_confirm_btn.setAccessibleName(confirm_summary)
    panel.semantic_review_reject_btn.setAccessibleName(reject_summary)


def set_mode_button_content(
    panel: ToolsPanel,
    mode: str,
    *,
    text: str,
    summary: str,
    width: int,
    details: str | None = None,
) -> None:
    text = icon_label(text)
    if mode in EDIT_TOOL_MODES:
        shortcut = command_display(panel, f"canvas.tool.{mode}")
        text += f" ({shortcut})" if shortcut else ""
    tooltip = panel._tooltip_html(summary, width, details=details)
    panel._mode_texts[mode] = text
    panel._mode_tooltips[mode] = tooltip
    panel._mode_summaries[mode] = summary
    panel._mode_details[mode] = str(details or "")
    action = panel.mode_actions.get(mode)
    if action is not None:
        action.setText(text)
        descriptor = panel.mode_descriptor(mode)
        shape_glyph = {
            "rect": "rectangle", "ellipse": "ellipse", "polygon": "polygon",
            "path": "lasso", "magnetic_path": "magnet", "point": "activate",
        }.get(descriptor.shape)
        if shape_glyph:
            action.setIcon(
                register_icon_motion(
                    themed_icon(shape_glyph),
                    shape_glyph,
                    glyph=shape_glyph,
                )
            )
        action.setToolTip(
            panel._tooltip_html(
                "\n".join(part for part in (text, summary) if part),
                width,
                details=details,
            )
        )
    button = panel.mode_buttons.get(mode)
    if button is not None:
        button.setAccessibleName(text)
        button.setStatusTip(text)


def mode_tooltip(panel: ToolsPanel, mode: str) -> str:
    return panel._mode_tooltips.get(str(mode or ""), "")


def mode_text(panel: ToolsPanel, mode: str) -> str:
    return panel._mode_texts.get(str(mode or ""), "")


def mode_summary(panel: ToolsPanel, mode: str) -> str:
    return panel._mode_summaries.get(str(mode or ""), "")


def canvas_tool_palette_tooltip(panel: ToolsPanel, mode: str) -> str:
    mode_name = str(mode or "")
    title = panel.mode_text(mode_name)
    summary = panel.mode_summary(mode_name)
    heading = "\n".join(part for part in (title, summary) if part)
    return panel._tooltip_html(
        heading,
        panel._tooltip_width(),
        details=panel._mode_details.get(mode_name) or None,
    )


def sync_creation_controls(panel: ToolsPanel) -> None:
    panel.creation_intent_combo.setEnabled(True)
    for mode, action in panel.mode_actions.items():
        descriptor = panel.mode_descriptor(mode)
        action.setEnabled(panel._descriptor_allowed_by_app_mode(descriptor))
    intent = panel._creation_spec.intent
    index = panel.creation_intent_combo.findData(intent.value)
    if index < 0:
        raise RuntimeError(f"Creation intent is absent from combo: {intent.value}")
    blocker = QSignalBlocker(panel.creation_intent_combo)
    panel.creation_intent_combo.setCurrentIndex(index)
    del blocker

    active_spec = creation_spec_for_mode(panel._current_mode_name)
    assigned_spec = panel._creation_spec if panel._current_mode_name == "universal" else active_spec
    panel.creation_intent_combo.setAccessibleDescription(
        QCoreApplication.translate(
            "ToolsPanel",
            "Активное назначение создания.",
        )
        if assigned_spec is not None
        else QCoreApplication.translate(
            "ToolsPanel",
            "Назначение запомнено, но сейчас действует инструмент редактирования.",
        )
    )
    # QActionGroup is exclusive, so temporarily release exclusivity when an
    # edit tool takes over from the last creation intent. The spec remains a
    # remembered default, not a second active tool.
    panel.creation_intent_action_group.setExclusive(False)
    for action_intent, action in panel.creation_intent_actions.items():
        action.setChecked(assigned_spec is not None and action_intent is intent)
        mode = creation_spec(action_intent).mode.value
        descriptor = panel.mode_descriptor(mode)
        action.setEnabled(panel._descriptor_allowed_by_app_mode(descriptor))
    panel.creation_intent_action_group.setExclusive(True)

    for mode in EDIT_TOOL_MODES:
        panel.mode_actions[mode].setChecked(panel._current_mode_name == mode)

    allowed_shapes = set(panel._creation_spec.descriptor.allowed_shapes)
    for shape, action in panel.shape_actions.items():
        action.setEnabled(shape in allowed_shapes)
        action.setChecked(bool(assigned_spec is not None and assigned_spec.shape == shape))
    panel._refresh_shape_action_content()
    panel._sync_lasso_button_action()
    from .compact import refresh
    refresh(panel)


def creation_intent_labels(panel: ToolsPanel) -> dict[CreationIntent, str]:
    from ..shortcut_definitions import intent_labels
    return {CreationIntent(key): value for key, value in intent_labels().items()}


def creation_intent_text(panel: ToolsPanel, intent: object | None = None) -> str:
    normalized = (
        panel._creation_spec.intent if intent is None else parse_creation_intent(intent)
    )
    return panel._creation_intent_labels()[normalized]


def creation_intent_short_text(panel: ToolsPanel, intent: object | None = None) -> str:
    normalized = (
        panel._creation_spec.intent if intent is None else parse_creation_intent(intent)
    )
    return {
        CreationIntent.ELEMENT: QCoreApplication.translate("ToolsPanel", "Элемент"),
        CreationIntent.SELECTION_AREA: QCoreApplication.translate(
            "ToolsPanel", "Контейнер"
        ),
        CreationIntent.DATASET_AREA: QCoreApplication.translate(
            "ToolsPanel", "В датасет"
        ),
        CreationIntent.ROI_DATASET_AREA: QCoreApplication.translate(
            "ToolsPanel", "CV → датасет"
        ),
        CreationIntent.FEATURE_PIXEL: QCoreApplication.translate(
            "ToolsPanel", "Пиксель"
        ),
        CreationIntent.FEATURE_REGION: QCoreApplication.translate(
            "ToolsPanel", "Область"
        ),
        CreationIntent.FEATURE_PATTERN: QCoreApplication.translate(
            "ToolsPanel", "Шаблон"
        ),
        CreationIntent.FEATURE_REGION_GRID: QCoreApplication.translate(
            "ToolsPanel", "Сетка"
        ),
        CreationIntent.FEATURE_TARGET: QCoreApplication.translate("ToolsPanel", "Цель"),
    }[normalized]


def refresh_creation_intent_content(panel: ToolsPanel, width: int) -> None:
    labels = panel._creation_intent_labels()
    blocker = QSignalBlocker(panel.creation_intent_combo)
    from .intent_picker import COMPACT_LABEL_ROLE, GROUP_ROLE, group_label
    for index in range(panel.creation_intent_combo.count()):
        group = panel.creation_intent_combo.itemData(index, GROUP_ROLE)
        if group:
            panel.creation_intent_combo.setItemText(index, group_label(group))
            continue
        intent = parse_creation_intent(panel.creation_intent_combo.itemData(index))
        panel.creation_intent_combo.setItemData(index, panel.creation_intent_short_text(intent), COMPACT_LABEL_ROLE)
        default_spec = creation_spec(intent)
        tooltip = panel.mode_tooltip(default_spec.mode.value)
        panel.creation_intent_combo.setItemText(index, labels[intent])
        if tooltip:
            panel.creation_intent_combo.setItemData(
                index,
                tooltip,
                Qt.ItemDataRole.ToolTipRole,
            )
        action = panel.creation_intent_actions[intent]
        shortcut = command_display(panel, f"canvas.intent.{intent.value}")
        from .intent_picker import SHORTCUT_ROLE
        hint = (
            QCoreApplication.translate("ToolsPanel", "Один щелчок ЛКМ")
            if intent is CreationIntent.FEATURE_PIXEL
            else ""
        )
        panel.creation_intent_combo.setItemData(index, shortcut, SHORTCUT_ROLE)
        panel.creation_intent_combo.setItemData(
            index,
            ", ".join(part for part in (labels[intent], hint, shortcut) if part),
            Qt.ItemDataRole.AccessibleTextRole,
        )
        action.setText(labels[intent] + (f"\t{shortcut}" if shortcut else ""))
        action.setToolTip(tooltip)
    del blocker
    panel.creation_intent_combo.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel", "Что будет создано следующим действием на холсте."
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Список является единственным источником назначения разметки: "
                "элемент, контейнер, один из видов признака или "
                "целевая точка. После выбора сразу активируется допустимая "
                "последняя использованная форма этого назначения, а при первом "
                "выборе — форма по умолчанию. При переходе к инструменту "
            "редактирования назначение запоминается; в универсальном инструменте "
            "оно применяется при создании с пустого места.",
            ),
        )
    )
    panel.creation_intent_combo.setAccessibleName(
        QCoreApplication.translate("ToolsPanel", "Что создать")
    )
    combo_width = max(
        QFontMetrics(panel.creation_intent_combo.font()).horizontalAdvance(label + "    " + command_display(panel, f"canvas.intent.{intent.value}"))
        for intent, label in labels.items()
    )
    panel.creation_intent_combo.view().setMinimumWidth(combo_width + 48)


def refresh_shape_action_content(panel: ToolsPanel) -> None:
    allowed_shapes = set(panel._creation_spec.descriptor.allowed_shapes)
    for shape, action in panel.shape_actions.items():
        action.setIcon(panel.mode_actions[SHAPE_MODE_BY_SHAPE[shape]].icon())
        mode_name = SHAPE_MODE_BY_SHAPE[shape]
        if shape in allowed_shapes:
            spec = CreationSpec(panel._creation_spec.intent, shape)
            source_mode = spec.mode.value
            action.setText(panel.mode_text(source_mode))
            action.setToolTip(panel.canvas_tool_palette_tooltip(source_mode))
        else:
            action.setText(panel.mode_text(mode_name))
            action.setToolTip(
                panel._tooltip_html(
                    QCoreApplication.translate(
                        "ToolsPanel", "Форма недоступна для выбранного типа разметки."
                    ),
                    panel._tooltip_width(),
                    details=QCoreApplication.translate(
                        "ToolsPanel", "Сначала измените значение в списке «Создать»."
                    ),
                )
            )
        shortcut = command_display(panel, f"canvas.shape.{shape}")
        if shortcut:
            action.setText(action.text() + f" ({shortcut})")
        button = panel.mode_buttons.get(mode_name)
        if button is not None:
            button.setAccessibleName(action.text())
            button.setStatusTip(action.text())

    if panel._creation_spec.shape == SHAPE_POINT:
        panel.creation_shape_label.setText(
            QCoreApplication.translate("ToolsPanel", "Форма: точка")
        )
    elif len(panel._creation_spec.descriptor.allowed_shapes) == 1:
        panel.creation_shape_label.setText(
            QCoreApplication.translate("ToolsPanel", "Форма: прямоугольник")
        )
    else:
        panel.creation_shape_label.setText(
            QCoreApplication.translate("ToolsPanel", "Форма")
        )


def _plain_tooltip_html(text: str) -> str:
    safe_text = escape(str(text or ""), quote=False).replace("\n", "<br>")
    return f"<qt>{safe_text}</qt>"
