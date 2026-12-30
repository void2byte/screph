"""Reusable agent action cards."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

import json
from datetime import datetime
from functools import lru_cache
from html import escape
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ai_agent.contracts import ActionResult, ActionStatus
from ai_agent.hints import AgentHintCandidate
from ai_agent.chat.history_frame_link import frame_label, frame_url, image_frame
from .message_captions import clock


class AgentActionSummaryCard(QFrame):
    """Generic compact card for typed agent action results."""

    revert_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agent_action_summary_card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._revert_token: dict[str, Any] = {}

        self.title_label = QLabel(self)
        self.kind_label = QLabel(self)
        self.target_label = QLabel(self)
        self.status_label = QLabel(self)
        self.details_label = QLabel(self)
        self.revert_btn = QPushButton(self)

        self.kind_label.setTextInteractionFlags(
            self.kind_label.textInteractionFlags()
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.status_label.setWordWrap(True)
        self.details_label.setWordWrap(True)
        self.details_label.setTextFormat(Qt.TextFormat.PlainText)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self.revert_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(5)
        layout.addWidget(self.title_label)
        layout.addWidget(self.kind_label)
        layout.addWidget(self.target_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.details_label)
        layout.addLayout(button_row)

        self.revert_btn.clicked.connect(self._emit_revert)
        self.retranslate_ui()
        self.clear()

    def retranslate_ui(self) -> None:
        self.revert_btn.setText(self.tr("Откатить"))

    def clear(self) -> None:
        self._revert_token = {}
        self.title_label.clear()
        self.kind_label.clear()
        self.target_label.clear()
        self.status_label.clear()
        self.details_label.clear()
        self.revert_btn.setEnabled(False)
        self.setVisible(False)

    def show_result(self, result: ActionResult) -> None:
        payload = _payload_for_result(result)
        self._revert_token = _revert_token_from_result(result)
        self.title_label.setText(_title_for_result(result))
        self.kind_label.setText(self.tr("Action: {kind}").format(kind=result.kind))
        target_id = str(payload.get("target_id") or "").strip()
        if target_id:
            self.target_label.setText(
                self.tr("Target: {target}").format(target=target_id)
            )
        else:
            self.target_label.setText(self.tr("Target: нет выбора"))
        self.status_label.setText(_status_text_for_result(result))
        self.details_label.setText(_details_for_result(result, payload))
        self.revert_btn.setEnabled(bool(self._revert_token))
        self.setVisible(True)

    def revert_token(self) -> dict[str, Any]:
        return dict(self._revert_token)

    def _emit_revert(self) -> None:
        if self._revert_token:
            self.revert_requested.emit(dict(self._revert_token))


class AgentActionRecordCard(QFrame):
    """Workspace card for persisted action records."""

    apply_requested = Signal(object)
    approve_requested = Signal(object)
    reject_requested = Signal(object)
    revert_requested = Signal(object)
    edit_requested = Signal(object)
    inspect_requested = Signal(object)
    frame_requested = Signal(object)
    explain_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None, *, in_chat: bool = False) -> None:
        """``in_chat``: only what the decision needs, the rest opens on demand."""
        super().__init__(parent)
        self._in_chat = in_chat
        self.explains = True  # there is a field for «Не так…»
        self.setObjectName("agent_workspace_action_record_card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._record: dict[str, Any] = {}

        self.title_label = QLabel(self)
        self.meta_label = QLabel(self)
        self.summary_label = QLabel(self)
        self.frame_link = QLabel(self)
        self.frame_link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.frame_link.setOpenExternalLinks(False)
        self.frame_link.linkActivated.connect(self._open_frame)
        self.error_label = QLabel(self)
        self.policy_label = QLabel(self)
        self.details_toggle = QPushButton(self)
        self.details_toggle.setCheckable(True)
        self.command_details = QPlainTextEdit(self)
        self.command_details.setObjectName("agent_element_command_details")
        self.command_details.setReadOnly(True)
        self.command_details.setMaximumHeight(200)
        self.command_details.hide()
        self.details_toggle.hide()
        self.details_toggle.toggled.connect(self.command_details.setVisible)
        self.details_toggle.toggled.connect(self._update_details_toggle)
        self.apply_btn = QPushButton(self)
        self.inspect_btn = QPushButton(self)
        self.inspect_btn.setObjectName("agentInspectRegions")
        self.edit_btn = QPushButton(self)
        self.picture_label = QLabel(self)
        self.picture_label.hide()
        self.explain_btn = QPushButton(self)
        self.explain_btn.setObjectName("agentExplainDecision")
        self.reject_btn = QPushButton(self)
        self.revert_btn = QPushButton(self)
        self._requires_approval = False
        self._requires_repreview = False

        self.title_label.setTextInteractionFlags(
            self.title_label.textInteractionFlags()
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.meta_label.setTextInteractionFlags(
            self.meta_label.textInteractionFlags()
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.title_label.setWordWrap(True)
        self.meta_label.setWordWrap(True)
        self.summary_label.setWordWrap(True)
        self.frame_link.setWordWrap(True)
        self.error_label.setWordWrap(True)
        self.policy_label.setWordWrap(True)
        for label in (self.title_label, self.meta_label, self.summary_label, self.error_label, self.policy_label):
            label.setTextFormat(Qt.TextFormat.PlainText)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self.edit_btn)
        button_row.addWidget(self.reject_btn)
        button_row.addWidget(self.explain_btn)
        button_row.addWidget(self.revert_btn)
        button_row.addWidget(self.apply_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(5)
        title_row = QHBoxLayout()
        title_row.setProperty("screph_keep_spread_row", True)
        title_row.addWidget(self.title_label, 1)
        title_row.addWidget(self.details_toggle)
        layout.addLayout(title_row)
        layout.addWidget(self.meta_label)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.picture_label)
        layout.addWidget(self.frame_link)
        layout.addWidget(self.error_label)
        layout.addWidget(self.policy_label)
        layout.addWidget(self.command_details, 1)
        layout.addWidget(self.inspect_btn, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(button_row)

        self.apply_btn.clicked.connect(self._emit_apply)
        self.inspect_btn.clicked.connect(lambda: self.inspect_requested.emit(dict(self._record)))
        self.edit_btn.clicked.connect(self._emit_edit)
        self.reject_btn.clicked.connect(self._emit_reject)
        self.explain_btn.clicked.connect(lambda: self.explain_requested.emit(dict(self._record)))
        self.revert_btn.clicked.connect(self._emit_revert)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.apply_btn.setText(self.tr("Применить"))
        self.inspect_btn.setText(self.tr("Просмотреть рамки"))
        set_compact_icon(self.edit_btn, self.tr("Редактировать действие агента"), glyph="edit")
        self.reject_btn.setText(self.tr("Отклонить"))
        self.explain_btn.setText(self.tr("Не так…"))
        self.explain_btn.setToolTip(self.tr("Отклонить и написать агенту, что исправить"))
        self.revert_btn.setText(self.tr("Откатить"))
        self._update_details_toggle()
        if self._record:
            self.show_record(self._record)

    def _update_details_toggle(self) -> None:
        expanded = self.details_toggle.isChecked()
        set_compact_icon(
            self.details_toggle,
            self.tr("Скрыть сведения о действии агента") if expanded
            else self.tr("Показать сведения о действии агента"),
            glyph="chevron-up" if expanded else "chevron-down",
        )

    def show_record(self, record: Mapping[str, Any]) -> None:
        self._record = dict(record or {})
        action_kind = str(record.get("action_kind") or "").strip()
        title = str(record.get("title") or "").strip() or _title_for_kind(
            action_kind
        )
        if action_kind.startswith(("canvas.", "cv.")):
            title = _title_for_kind(action_kind)
        self.title_label.setText(title)
        self.meta_label.setText(_action_record_meta(record))
        self.meta_label.setVisible(not self._in_chat)  # a card of the chat always waits for the person
        self.summary_label.setText(_clip_record_summary(record))
        metadata = _record_metadata_mapping(record)
        self._history_frame = metadata.get("history_frame") or image_frame(
            (metadata.get("preview_payload") or {}).get("source"))
        url = frame_url(self._history_frame)
        request = metadata.get("action_request") or {}
        image_id = (request.get("input_payload") or {}).get("image_id")
        if url:
            self.frame_link.setTextFormat(Qt.TextFormat.RichText)
            self.frame_link.setText(f'<a href="{escape(url, quote=True)}">{escape(frame_label(self._history_frame))}</a>')
        else:
            self.frame_link.setTextFormat(Qt.TextFormat.PlainText)
            # Keep the full transient frame ID in the tooltip, not in the minimum width of the dock.
            short_id = str(image_id)[:20] + "…" if len(str(image_id)) > 20 else image_id
            self.frame_link.setText(self.tr("Изображение {id}. Переход к кадру не сохранён.").format(id=short_id)
                                    if image_id else "")
        self.frame_link.setToolTip("\n".join(str(part) for part in (image_id, url) if part))
        self.frame_link.setVisible(bool(url or image_id))
        self._show_command_details(record)
        self.inspect_btn.setVisible(
            action_kind == "canvas.create_regions"
            and _action_record_requires_approval(record)
            and bool(metadata.get("preview_payload", {}).get("regions"))
        )
        error_code = str(record.get("error_code") or "").strip()
        if error_code and error_code != "agent.confirmation_required":
            self.error_label.setText(self.tr('Код: {0}').format(error_code))
            self.error_label.setVisible(True)
        else:
            self.error_label.clear()
            self.error_label.setVisible(False)
        policy_text = _policy_gate_message(record)
        self.policy_label.setText(policy_text)
        self.policy_label.setVisible(bool(policy_text))
        self._requires_repreview = _action_record_requires_repreview(record)
        self._requires_approval = _action_record_requires_approval(record)
        if self._requires_repreview:
            self.apply_btn.setText(self.tr("Подготовить заново"))
        elif action_kind == "cv.review_pipeline_code" and self._requires_approval:
            self.apply_btn.setText(self.tr("Разрешить этот код"))
        elif action_kind == "cv.open_practice":
            self.apply_btn.setText(self.tr("Открыть упражнение"))
        else:
            self.apply_btn.setText(self.tr("Применить"))
        self.apply_btn.setEnabled(
            _action_record_can_apply(record) or self._requires_approval
        )
        self.apply_btn.setVisible(self.apply_btn.isEnabled())
        self.edit_btn.setEnabled(_action_record_can_edit(record))
        self.edit_btn.setVisible(self.edit_btn.isEnabled())
        self.reject_btn.setEnabled(self._requires_approval)
        self.reject_btn.setVisible(self._requires_approval)
        self.explain_btn.setVisible(self._requires_approval and self.explains
                                    and action_kind != "agent.request_user_input")
        self.revert_btn.setEnabled(_action_record_can_revert(record))
        self.revert_btn.setVisible(self.revert_btn.isEnabled())

    def _show_command_details(self, record: Mapping[str, Any]) -> None:
        metadata = _record_metadata_mapping(record)
        preview = metadata.get("preview_payload")
        from .canvas_change_details import canvas_change_details

        if record.get("action_kind") == "cv.review_pipeline_code" and isinstance(preview, Mapping):
            target = (self.tr("Узел: {node}").format(node=preview["node_id"])
                      if "node_id" in preview else self.tr("Шаг: {step}").format(step=preview.get("step_id", "")))
            lines = [self.tr("Проверьте исходник перед разрешением локального выполнения."),
                     target,
                     "SHA-256: " + str(preview.get("source_digest", "")),
                     self.tr("Контракт данных: {digest}").format(digest=preview.get("source_contract_digest", "")),
                     json.dumps(preview.get("contract", {}), ensure_ascii=False, indent=2),
                     "", str(preview.get("source", ""))]
            self.command_details.setPlainText("\n".join(lines))
            self.details_toggle.show()
            self.details_toggle.setChecked(True)
            self.command_details.show()
            return
        kind = str(record.get("action_kind") or "")
        details = None
        if isinstance(preview, Mapping):
            details = (_support_message_details(preview) if kind == "support.open_with_bundle_context"
                       else canvas_change_details(kind, preview))
        if details is not None:
            self.command_details.setPlainText(details)
            self.details_toggle.show()
            self.details_toggle.setChecked(True)
            self.command_details.show()
            return
        if not isinstance(preview, Mapping) or "operation" not in preview or "element_ids" not in preview:
            self.details_toggle.hide()
            self.command_details.hide()
            self.command_details.clear()
            return
        operations = {
            "delete": self.tr("Удаление"), "rename": self.tr("Переименование"),
            "visibility": self.tr("Видимость"), "lock": self.tr("Блокировка"),
            "select": self.tr("Выделение"), "area": self.tr("Создание области"), "grid": self.tr("Создание сетки"),
        }
        metrics = {"width": self.tr("Ширина"), "height": self.tr("Высота"),
                   "diagonal": self.tr("Диагональ"), "area": self.tr("Площадь")}
        labels = {"visible": self.tr("Видимость"), "locked": self.tr("Блокировка"),
                  "mode": self.tr("Способ переименования"), "text": self.tr("Текст"),
                  "padding": self.tr("Отступ"), "rows": self.tr("Строки"), "columns": self.tr("Столбцы")}
        rename_modes = {"replace": self.tr("Заменить имя"), "prefix": self.tr("Добавить в начало"), "suffix": self.tr("Добавить в конец")}
        comparisons = {"lt": "<", "lte": "≤", "eq": "=", "gte": "≥", "gt": ">"}
        ids = list(preview["element_ids"])
        lines = [operations.get(preview["operation"], str(preview["operation"])),
                 self.tr("Количество элементов: {count}").format(count=len(ids))]
        for condition in dict(preview.get("filters") or {}).get("conditions", []):
            metric = condition["metric"]
            lines.append(f"{metrics.get(metric, metric)} {comparisons[condition['operator']]} {condition['value']}")
        lines.append(self.tr("Размеры указаны в пикселях исходного изображения; площадь — в квадратных пикселях."))
        for key, value in dict(preview.get("arguments") or {}).items():
            if isinstance(value, bool):
                value = self.tr("Да") if value else self.tr("Нет")
            elif key == "mode":
                value = rename_modes.get(value, value)
            lines.append(f"{labels.get(key, key)}: {value}")
        lines.append(self.tr("Полный список ID: {ids}").format(ids=", ".join(str(item) for item in ids)))
        for element in preview.get("elements", []):
            lines.append(f"{element['id']} · {element.get('name', '')} · {element['width']} × {element['height']}")
        if preview.get("display_truncated"):
            lines.append(self.tr("Показаны размеры первых элементов. Действие относится ко всему списку ID выше."))
        if preview["operation"] == "delete":
            lines.append(self.tr("Удалятся рамки, их собственные ресурсы и связанные отношения. Оставшиеся дочерние рамки будут отсоединены."))
        if preview.get("undo_available"):
            lines.append(self.tr("После применения доступна отмена в истории проекта (Undo)."))
        self.command_details.setPlainText("\n".join(lines))
        self.details_toggle.show()
        self.command_details.setVisible(self.details_toggle.isChecked())

    def record(self) -> dict[str, Any]:
        return dict(self._record)

    def show_picture(self, picture: QPixmap | None) -> None:
        """It says what changes: the exact numbers under it open on demand."""
        if picture is None or picture.cacheKey() == self.picture_label.pixmap().cacheKey():
            return
        self.picture_label.setPixmap(picture)
        self.picture_label.show()
        self.details_toggle.setChecked(False)

    def _open_frame(self, url):
        if url and url == frame_url(self._history_frame):
            self.frame_requested.emit(self._history_frame)

    def _emit_apply(self) -> None:
        if self._record:
            if self._requires_approval:
                self.approve_requested.emit(dict(self._record))
                return
            self.apply_requested.emit(dict(self._record))

    def _emit_edit(self) -> None:
        if self._record:
            self.edit_requested.emit(dict(self._record))

    def _emit_reject(self) -> None:
        if self._record:
            self.reject_requested.emit(dict(self._record))

    def _emit_revert(self) -> None:
        if self._record:
            self.revert_requested.emit(dict(self._record))


class AgentActionRecordList(QWidget):
    """Container that renders persisted action records as workspace cards."""

    apply_requested = Signal(object)
    approve_requested = Signal(object)
    reject_requested = Signal(object)
    revert_requested = Signal(object)
    edit_requested = Signal(object)
    inspect_requested = Signal(object)
    frame_requested = Signal(object)
    explain_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None, *, in_chat: bool = False) -> None:
        super().__init__(parent)
        self._in_chat = in_chat
        self._explains = True
        self.setObjectName("agent_workspace_action_record_list")
        self._empty_label = QLabel(self)
        self._empty_label.setWordWrap(True)
        self._cards: list[AgentActionRecordCard] = []

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        self._layout.addWidget(self._empty_label)
        self._layout.addStretch(1)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._empty_label.setText(
            self.tr(
                "Действия агента появятся здесь после подготовки или выполнения."
            )
        )
        for card in self._cards:
            card.retranslate_ui()

    def set_records(self, records: list[Mapping[str, Any]]) -> None:
        """Show the records, keeping the cards of records that did not change.

        A refresh costs the new and changed records, not the whole history:
        the list is refreshed several times per agent step.
        """
        rows = [dict(record) for record in records]
        reusable: dict[str, AgentActionRecordCard] = {}
        for card in self._cards:
            reusable.setdefault(str(card.record().get("id") or ""), card)
        reusable.pop("", None)
        cards: list[AgentActionRecordCard] = []
        for row in rows:
            card = reusable.pop(str(row.get("id") or ""), None)
            if card is None:
                card = self._new_card()
                card.show_record(row)
            elif card.record() != row:
                card.show_record(row)
            cards.append(card)
        kept = {id(card) for card in cards}
        for card in self._cards:
            if id(card) not in kept:
                self._layout.removeWidget(card)
                card.deleteLater()
        self._cards = cards
        # The layout holds the empty label, the cards in record order and a stretch.
        for position, card in enumerate(cards, start=1):
            if self._layout.itemAt(position).widget() is not card:
                self._layout.removeWidget(card)
                self._layout.insertWidget(position, card)
        self._empty_label.setVisible(not rows)

    def _new_card(self) -> AgentActionRecordCard:
        card = AgentActionRecordCard(self, in_chat=self._in_chat)
        card.explains = self._explains
        card.apply_requested.connect(self.apply_requested.emit)
        card.approve_requested.connect(self.approve_requested.emit)
        card.reject_requested.connect(self.reject_requested.emit)
        card.revert_requested.connect(self.revert_requested.emit)
        card.edit_requested.connect(self.edit_requested.emit)
        card.inspect_requested.connect(self.inspect_requested.emit)
        card.frame_requested.connect(self.frame_requested.emit)
        card.explain_requested.connect(self.explain_requested.emit)
        return card

    def set_explains(self, explains: bool) -> None:
        self._explains = explains
        for card in self._cards:
            card.explains = explains
            card.retranslate_ui()

    def card_count(self) -> int:
        return len(self._cards)

    def card_at(self, index: int) -> AgentActionRecordCard:
        return self._cards[index]


class AgentHintCard(QFrame):
    """Compact workspace card for pending proactive hints."""

    accept_requested = Signal(object)
    chat_requested = Signal(object)
    dismiss_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agent_workspace_hint_card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._hint: AgentHintCandidate | None = None

        self.title_label = QLabel(self)
        self.meta_label = QLabel(self)
        self.answer_label = QLabel(self)
        self.actions_label = QLabel(self)
        self.accept_btn = QPushButton(self)
        self.chat_btn = QPushButton(self)
        self.dismiss_btn = QPushButton(self)

        self.meta_label.setTextInteractionFlags(
            self.meta_label.textInteractionFlags()
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.answer_label.setWordWrap(True)
        self.actions_label.setWordWrap(True)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self.dismiss_btn)
        button_row.addWidget(self.chat_btn)
        button_row.addWidget(self.accept_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(5)
        layout.addWidget(self.title_label)
        layout.addWidget(self.meta_label)
        layout.addWidget(self.answer_label)
        layout.addWidget(self.actions_label)
        layout.addLayout(button_row)

        self.accept_btn.clicked.connect(self._emit_accept)
        self.chat_btn.clicked.connect(self._emit_chat)
        self.dismiss_btn.clicked.connect(self._emit_dismiss)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.accept_btn.setText(self.tr("К действиям"))
        self.chat_btn.setText(self.tr("В диалог"))
        self.dismiss_btn.setText(self.tr("Скрыть"))

    def show_hint(self, hint: AgentHintCandidate) -> None:
        self._hint = hint
        actions = tuple(hint.response.proposed_actions or ())
        count = max(1, int(hint.occurrence_count))
        title = self.tr("Подсказка агента")
        self.title_label.setText(title)
        self.meta_label.setText(
            self.tr("Event: {kind} | source={source} | category={category} | priority={priority} | count={count}").format(
                kind=hint.event_kind or hint.event_id,
                source=hint.source or "agent",
                category=hint.category or "general",
                priority=int(hint.priority),
                count=count,
            )
        )
        answer = (
            hint.response.answer
            or self.tr("Агент подготовил подсказку без текстового описания.")
        )
        if count > 1:
            answer = self.tr(
                "Повторяется {count} раз. {answer}"
            ).format(count=count, answer=answer)
        self.answer_label.setText(answer)
        if actions:
            names = ", ".join(str(action.kind or "") for action in actions)
            self.actions_label.setText(
                self.tr("Действия: {count} ({names})").format(
                    count=len(actions),
                    names=names,
                )
            )
            self.accept_btn.setEnabled(True)
        else:
            self.actions_label.setText(self.tr("Действий нет"))
            self.accept_btn.setEnabled(True)

    def hint(self) -> AgentHintCandidate | None:
        return self._hint

    def _emit_accept(self) -> None:
        if self._hint is not None:
            self.accept_requested.emit(self._hint)

    def _emit_chat(self) -> None:
        if self._hint is not None:
            self.chat_requested.emit(self._hint)

    def _emit_dismiss(self) -> None:
        if self._hint is not None:
            self.dismiss_requested.emit(self._hint)


class AgentHintList(QWidget):
    """Container that renders runtime pending hints."""

    accept_requested = Signal(object)
    chat_requested = Signal(object)
    dismiss_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agent_workspace_hint_list")
        self._empty_label = QLabel(self)
        self._empty_label.setWordWrap(True)
        self._cards: list[AgentHintCard] = []

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        self._layout.addWidget(self._empty_label)
        self._layout.addStretch(1)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._empty_label.setText(
            self.tr("Подсказки появятся здесь после событий программы.")
        )
        for card in self._cards:
            card.retranslate_ui()

    def set_hints(self, hints: tuple[AgentHintCandidate, ...]) -> None:
        self._clear_cards()
        self._empty_label.setVisible(not hints)
        for hint in hints:
            card = AgentHintCard(self)
            card.show_hint(hint)
            card.accept_requested.connect(self.accept_requested.emit)
            card.chat_requested.connect(self.chat_requested.emit)
            card.dismiss_requested.connect(self.dismiss_requested.emit)
            self._layout.insertWidget(self._layout.count() - 1, card)
            self._cards.append(card)

    def card_count(self) -> int:
        return len(self._cards)

    def card_at(self, index: int) -> AgentHintCard:
        return self._cards[index]

    def _clear_cards(self) -> None:
        for card in self._cards:
            self._layout.removeWidget(card)
            card.deleteLater()
        self._cards = []


def _summary_for_result(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    cells = payload.get("cells") if isinstance(payload, dict) else None
    created_ids = payload.get("created_ids") if isinstance(payload, dict) else None
    reverted_ids = payload.get("reverted_ids") if isinstance(payload, dict) else None
    if isinstance(cells, list):
        return f"Preview: {len(cells)} cells"
    if isinstance(created_ids, list):
        return f"Applied: {len(created_ids)} areas"
    if isinstance(reverted_ids, list):
        return f"Reverted: {len(reverted_ids)} areas"
    return result.message or result.error_code or result.status.value


def _payload_for_result(result: ActionResult) -> Mapping[str, Any]:
    payload = result.preview_payload or result.output_payload
    return payload if isinstance(payload, Mapping) else {}


def _revert_token_from_result(result: ActionResult) -> dict[str, Any]:
    if result.status is not ActionStatus.APPLIED:
        return {}
    payload = result.output_payload if isinstance(result.output_payload, Mapping) else {}
    token = payload.get("revert_token")
    return dict(token) if isinstance(token, Mapping) else {}


def _title_for_result(result: ActionResult) -> str:
    return _title_for_kind(result.kind)


def action_title(kind: str) -> str:
    """The name of an action for a person; "" when it has only a technical one."""
    title = _title_for_kind(kind)
    return "" if title == _title_for_kind("") else title


def _title_for_kind(kind: str) -> str:
    from .canvas_change_details import canvas_change_title

    if title := canvas_change_title(kind):
        return title
    generic = QCoreApplication.translate("AgentMessages", "Действие агента")
    title = {
        "canvas.activate_object": QCoreApplication.translate("AgentActionCard", "Активировать объект Canvas"),
        "cv.describe_operation": QCoreApplication.translate("AgentActionCard", "Описать операцию обработки"),
        "cv.list_available_methods": QCoreApplication.translate("AgentActionCard", "Показать доступные операции обработки"),
        "cv.inspect_workflow": QCoreApplication.translate("AgentActionCard", "Прочитать источник и схему обработки"),
        "cv.select_method": QCoreApplication.translate("AgentActionCard", "Выбрать операцию обработки"),
        "cv.run_current": QCoreApplication.translate("AgentActionCard", "Выполнить текущую схему обработки"),
        "cv.review_pipeline_code": QCoreApplication.translate("AgentActionCard", "Проверить код шага обработки"),
        "cv.run_status": QCoreApplication.translate("AgentActionCard", "Проверить состояние запуска обработки"),
        "cv.read_run_result": QCoreApplication.translate("AgentActionCard", "Прочитать результат обработки"),
        "cv.inspect_runs": QCoreApplication.translate("AgentActionCard", "Посмотреть последние запуски обработки"),
        "cv.inspect_run_image": QCoreApplication.translate("AgentActionCard", "Посмотреть изображение результата обработки"),
        "cv.set_input_scope": QCoreApplication.translate("AgentActionCard", "Выбрать область входного изображения"),
        "cv.apply_result_regions": QCoreApplication.translate("AgentActionCard", "Добавить найденные области на Canvas"),
        "cv.assign_current_workflow": QCoreApplication.translate("AgentActionCard", "Назначить схему обработки объекту Canvas"),
        "cv.sequence.inspect": QCoreApplication.translate("AgentActionCard", "Прочитать состояние последовательности кадров"),
        "cv.sequence.list_methods": QCoreApplication.translate("AgentActionCard", "Показать операции для последовательности кадров"),
        "cv.sequence.select_run": QCoreApplication.translate("AgentActionCard", "Выбрать запуск обработки кадров"),
        "cv.sequence.pin_baseline": QCoreApplication.translate("AgentActionCard", "Закрепить запуск для сравнения"),
        "cv.sequence.clear_baseline": QCoreApplication.translate("AgentActionCard", "Снять закреплённый запуск"),
        "cv.sequence.read_comparison": QCoreApplication.translate("AgentActionCard", "Прочитать сравнение запусков"),
        "cv.sequence.save_experiment": QCoreApplication.translate("AgentActionCard", "Сохранить эксперимент сравнения"),
        "cv.sequence.read_experiments": QCoreApplication.translate("AgentActionCard", "Показать сохранённые эксперименты"),
        "cv.sequence.read_qualification": QCoreApplication.translate("AgentActionCard", "Прочитать сохранённую оценку эксперимента"),
        "cv.sequence.inspect_frame": QCoreApplication.translate("AgentActionCard", "Посмотреть прикреплённый кадр"),
        "cv.sequence.verify_source": QCoreApplication.translate("AgentActionCard", "Проверить содержимое источника кадров"),
        "cv.sequence.source_verification_status": QCoreApplication.translate("AgentActionCard", "Проверить состояние проверки источника"),
        "cv.sequence.cancel_source_verification": QCoreApplication.translate("AgentActionCard", "Остановить проверку источника кадров"),
        "cv.sequence.select_method": QCoreApplication.translate("AgentActionCard", "Выбрать операцию для кадров"),
        "cv.sequence.configure": QCoreApplication.translate("AgentActionCard", "Настроить обработку последовательности кадров"),
        "cv.sequence.select_frame": QCoreApplication.translate("AgentActionCard", "Перейти к кадру последовательности"),
        "cv.sequence.select_range": QCoreApplication.translate("AgentActionCard", "Выбрать диапазон обработки кадров"),
        "cv.sequence.publish_recipe": QCoreApplication.translate("AgentActionCard", "Сохранить редактируемую схему обработки кадров"),
        "cv.sequence.run": QCoreApplication.translate("AgentActionCard", "Выполнить схему обработки кадров"),
        "cv.sequence.run_status": QCoreApplication.translate("AgentActionCard", "Проверить состояние обработки кадров"),
        "cv.sequence.prepare_replay_program": QCoreApplication.translate("AgentActionCard", "Подготовить программу повторного запуска"),
        "cv.sequence.replay_status": QCoreApplication.translate("AgentActionCard", "Проверить подготовку программы"),
        "cv.sequence.cancel_replay": QCoreApplication.translate("AgentActionCard", "Остановить подготовку программы"),
        "cv.sequence.read_observations": QCoreApplication.translate("AgentActionCard", "Прочитать наблюдения объекта по кадрам"),
        "cv.sequence.cancel": QCoreApplication.translate("AgentActionCard", "Остановить обработку кадров"),
        "project.save_current": QCoreApplication.translate("AgentActionCard", "Сохранить редактируемый проект"),
        "project.handoff_to_code": QCoreApplication.translate("AgentActionCard", "Передать сохранённый проект в Screph Code"),
        "project.handoff_status": QCoreApplication.translate("AgentActionCard", "Проверить передачу в Screph Code"),
        "agent.request_user_input": QCoreApplication.translate("AgentActionCard", "Запросить решение пользователя"),
        "capture.inspect_timeline": QCoreApplication.translate("AgentActionCard", "Прочитать структуру таймлайна"),
        "capture.read_frame": QCoreApplication.translate("AgentActionCard", "Посмотреть кадр таймлайна"),
        "capture.inspect_screen": QCoreApplication.translate("AgentActionCard", "Прочитать экран для снимка"),
        "capture.snip_screen": QCoreApplication.translate("AgentActionCard", "Сделать снимок экрана на таймлайн"),
        "capture.snip_status": QCoreApplication.translate("AgentActionCard", "Проверить состояние снимка экрана"),
        "capture.attach_image": QCoreApplication.translate("AgentActionCard", "Добавить изображение в сборный кадр"),
        "capture.frame_layout": QCoreApplication.translate("AgentActionCard", "Прочитать раскладку сборного кадра"),
        "capture.edit_frame_layout": QCoreApplication.translate("AgentActionCard", "Изменить раскладку сборного кадра"),
        "capture.author_timeline_selection": QCoreApplication.translate("AgentActionCard", "Изменить выделение таймлайна"),
        "canvas.read_query_page": QCoreApplication.translate("AgentSelectorCommands", "Прочитать следующую страницу рамок"),
        "canvas.inspect_objects": QCoreApplication.translate("AgentSelectorCommands", "Прочитать структуру Canvas"),
        "learning.describe_dataset_creation_target": QCoreApplication.translate("AgentLearningDatasets", "Подготовка нового датасета"),
        "learning.create_dataset": QCoreApplication.translate("AgentLearningDatasets", "Создать пустой датасет"),
        "learning.describe_annotation_target": QCoreApplication.translate("AgentLearningDatasets", "Датасет и модели для разметки"),
        "learning.annotate_images": QCoreApplication.translate("AgentLearningDatasets", "Найти объекты и подготовить разметку"),
        "learning.annotation_job_status": QCoreApplication.translate("AgentLearningDatasets", "Состояние разметки датасета"),
        "demonstrations.list": QCoreApplication.translate("AgentDemonstrations", "Показать список демонстраций"),
        "demonstrations.describe": QCoreApplication.translate("AgentDemonstrations", "Описать демонстрацию"),
        "demonstrations.launch": QCoreApplication.translate("AgentDemonstrations", "Запустить демонстрацию"),
        "cv.describe_auto_tune": QCoreApplication.translate("AgentCVAutoTune", "Объяснить автоподбор обработки"),
        "cv.start_auto_tune": QCoreApplication.translate("AgentCVAutoTune", "Запустить автоподбор"),
        "cv.auto_tune_job_status": QCoreApplication.translate("AgentCVAutoTune", "Показать состояние автоподбора"),
        "cv.apply_auto_tune_result": QCoreApplication.translate("AgentCVAutoTune", "Применить подобранные настройки"),
        "cv.cancel_auto_tune": QCoreApplication.translate("AgentCVAutoTune", "Остановить задание автоподбора"),
        "canvas.describe_region_tools": QCoreApplication.translate("AgentCanvasRegions", "Виды рамок и правила координат"),
        "canvas.create_regions": QCoreApplication.translate("AgentCanvasRegions", "Создать найденные рамки"),
        "canvas.query_elements": QCoreApplication.translate("AgentSelectorCommands", "Найти рамки"),
        "canvas.delete_elements": QCoreApplication.translate("AgentSelectorCommands", "Удалить найденные рамки"),
        "canvas.select_elements": QCoreApplication.translate("AgentSelectorCommands", "Выделить найденные рамки"),
        "canvas.set_elements_visibility": QCoreApplication.translate("AgentSelectorCommands", "Изменить видимость рамок"),
        "canvas.set_elements_locked": QCoreApplication.translate("AgentSelectorCommands", "Изменить блокировку рамок"),
        "canvas.rename_elements": QCoreApplication.translate("AgentSelectorCommands", "Переименовать рамки"),
        "canvas.create_selection_area": QCoreApplication.translate("AgentSelectorCommands", "Создать область вокруг рамок"),
        "canvas.split_element_grid": QCoreApplication.translate("AgentSelectorCommands", "Разделить рамку на сетку"),
        "cv.explain_current_state": QCoreApplication.translate("AgentCVActions", "Объяснить состояние обработки"),
        "cv.explain_method": QCoreApplication.translate("AgentCVActions", "Объяснить текущую операцию"),
        "cv.open_practice": QCoreApplication.translate("AgentCVPractice", "Открыть упражнение по обработке"),
        "cv.explain_pipeline": QCoreApplication.translate("AgentCVActions", "Объяснить текущую цепочку"),
        "cv.validate_pipeline": QCoreApplication.translate("AgentCVActions", "Проверить текущую цепочку"),
        "cv.explain_graph_validation": QCoreApplication.translate("AgentCVActions", "Проверить текущий граф"),
        "cv.summarize_runtime_trace": QCoreApplication.translate("AgentCVActions", "Показать сведения о запуске"),
        "cv.explain_node_payload": QCoreApplication.translate("AgentCVActions", "Показать данные узла"),
        "cv.explain_edge_payload": QCoreApplication.translate("AgentCVActions", "Показать данные соединения"),
        "cv.inspect_graph": QCoreApplication.translate("AgentCVActions", "Показать устройство графа обработки"),
        "cv.explain_result_artifacts": QCoreApplication.translate("AgentCVActions", "Показать материалы результата"),
        "cv.list_snippets": QCoreApplication.translate("AgentCVActions", "Показать фрагменты схем"),
        "cv.suggest_method": QCoreApplication.translate("AgentCVActions", "Подобрать операцию"),
        "cv.compare_methods": QCoreApplication.translate("AgentCVActions", "Сравнить операции"),
        "cv.preview_auto_tune": QCoreApplication.translate("AgentCVActions", "Показать предлагаемые параметры"),
        "cv.create_pipeline_draft": QCoreApplication.translate("AgentCVActions", "Создать черновик цепочки"),
        "cv.patch_pipeline_spec": QCoreApplication.translate("AgentCVActions", "Подготовить изменение цепочки"),
        "cv.repair_graph": QCoreApplication.translate("AgentCVActions", "Подготовить исправление графа"),
        "cv.create_graph_draft": QCoreApplication.translate("AgentCVActions", "Создать черновик графа"),
        "cv.patch_graph_spec": QCoreApplication.translate("AgentCVActions", "Подготовить изменение графа"),
        "cv.insert_snippet": QCoreApplication.translate("AgentCVActions", "Вставить фрагмент схемы"),
        "cv.save_snippet": QCoreApplication.translate("AgentCVActions", "Сохранить фрагмент схемы"),
        "cv.export_repro_bundle": QCoreApplication.translate("AgentCVActions", "Экспортировать данные для повторного запуска"),
        "cv.apply_param_patch": QCoreApplication.translate("AgentCVActions", "Изменить параметры операции"),
        "cv.apply_cross_mode_param_patch": QCoreApplication.translate("AgentCVActions", "Изменить параметры другой операции"),
        "cv.industrial.explain_context": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Industrial CV context",
        ),
        "cv.industrial.validate_plan": QCoreApplication.translate(
            "AgentMessages",
            "Проверить Industrial CV plan",
        ),
        "cv.industrial.explain_spatial_contract": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Industrial spatial contract",
        ),
        "cv.industrial.explain_measurement": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Industrial measurements",
        ),
        "cv.industrial.explain_tolerance_result": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Industrial tolerance",
        ),
        "cv.industrial.summarize_run": QCoreApplication.translate(
            "AgentMessages",
            "Суммировать Industrial CV run",
        ),
        "cv.industrial.list_presets": QCoreApplication.translate(
            "AgentMessages",
            "Показать Industrial CV presets",
        ),
        "cv.industrial.recommend_preset": QCoreApplication.translate(
            "AgentMessages",
            "Рекомендовать Industrial CV preset",
        ),
        "cv.industrial.create_plan_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать Industrial CV plan draft",
        ),
        "cv.industrial.create_preset_plan_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать Industrial CV plan draft из preset",
        ),
        "cv.industrial.patch_plan_draft": QCoreApplication.translate(
            "AgentMessages",
            "Изменить Industrial CV plan draft",
        ),
        "cv.industrial.create_review_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать Industrial review draft",
        ),
        "cv.industrial.prepare_markup_promotion_patch": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить применение Industrial к канонической разметке",
        ),
        "cv.industrial.prepare_export_draft": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить Industrial export draft",
        ),
        "cv.general.explain_context": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить General image CV context",
        ),
        "cv.general.explain_markup_links": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить General image markup links",
        ),
        "cv.general.create_markup_refs": QCoreApplication.translate(
            "AgentMessages",
            "Создать General image markup refs",
        ),
        "cv.general.create_review_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать General image review draft",
        ),
        "cv.general.prepare_markup_promotion_patch": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить General image markup promotion patch",
        ),
        "cv.gui_automation.explain_context": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить GUI automation CV context",
        ),
        "cv.gui_automation.explain_markup_links": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить GUI automation markup links",
        ),
        "cv.gui_automation.create_markup_refs": QCoreApplication.translate(
            "AgentMessages",
            "Создать GUI automation markup refs",
        ),
        "cv.gui_automation.create_review_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать GUI automation review draft",
        ),
        "cv.gui_automation.prepare_markup_promotion_patch": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить GUI automation markup promotion patch",
        ),
        "cv.ground_robotics.explain_context": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Ground robotics CV context",
        ),
        "cv.ground_robotics.explain_markup_links": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Ground robotics markup links",
        ),
        "cv.ground_robotics.summarize_run": QCoreApplication.translate(
            "AgentMessages",
            "Суммировать Ground robotics CV run",
        ),
        "cv.ground_robotics.validate_sensor_contracts": QCoreApplication.translate(
            "AgentMessages",
            "Проверить Ground robotics sensor contracts",
        ),
        "cv.ground_robotics.validate_transform_contract": QCoreApplication.translate(
            "AgentMessages",
            "Проверить Ground robotics transform contract",
        ),
        "cv.ground_robotics.explain_traversability": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Ground robotics traversability",
        ),
        "cv.ground_robotics.explain_localization": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Ground robotics localization",
        ),
        "cv.ground_robotics.explain_map": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Ground robotics map",
        ),
        "cv.ground_robotics.create_plan_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать Ground robotics CV plan draft",
        ),
        "cv.ground_robotics.patch_plan_draft": QCoreApplication.translate(
            "AgentMessages",
            "Изменить Ground robotics CV plan draft",
        ),
        "cv.ground_robotics.create_review_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать Ground robotics review draft",
        ),
        "cv.ground_robotics.prepare_markup_promotion_patch": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить Ground robotics markup promotion patch",
        ),
        "cv.ground_robotics.prepare_export_draft": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить Ground robotics export draft",
        ),
        "cv.uav.explain_context": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить UAV CV context",
        ),
        "cv.uav.validate_source_bundle": QCoreApplication.translate(
            "AgentMessages",
            "Проверить UAV source bundle",
        ),
        "cv.uav.validate_geospatial_contract": QCoreApplication.translate(
            "AgentMessages",
            "Проверить UAV geospatial contract",
        ),
        "cv.uav.preflight_inputs": QCoreApplication.translate(
            "AgentMessages",
            "Проверить UAV inputs",
        ),
        "cv.uav.explain_detection_or_track": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить UAV detection/track",
        ),
        "cv.uav.explain_change_result": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить UAV change result",
        ),
        "cv.uav.explain_markup_links": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить UAV markup links",
        ),
        "cv.uav.summarize_run": QCoreApplication.translate(
            "AgentMessages",
            "Суммировать UAV CV run",
        ),
        "cv.uav.list_presets": QCoreApplication.translate(
            "AgentMessages",
            "Показать UAV CV presets",
        ),
        "cv.uav.recommend_preset": QCoreApplication.translate(
            "AgentMessages",
            "Рекомендовать UAV CV preset",
        ),
        "cv.uav.create_plan_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать UAV CV plan draft",
        ),
        "cv.uav.create_preset_plan_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать UAV CV plan draft из preset",
        ),
        "cv.uav.patch_plan_draft": QCoreApplication.translate(
            "AgentMessages",
            "Изменить UAV CV plan draft",
        ),
        "cv.uav.create_review_draft": QCoreApplication.translate(
            "AgentMessages",
            "Создать UAV review draft",
        ),
        "cv.uav.prepare_markup_promotion_patch": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить UAV markup promotion patch",
        ),
        "cv.uav.prepare_export_draft": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить UAV export draft",
        ),
        "capture.explain_state": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить состояние capture",
        ),
        "capture.explain_source_error": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить ошибку source в capture",
        ),
        "capture.explain_export_options": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить экспорт capture",
        ),
        "capture.summarize_timeline_selection": QCoreApplication.translate(
            "AgentMessages",
            "Суммировать выделение capture timeline",
        ),
        "capture.explain_frame_statistics": QCoreApplication.translate(
            "AgentMessages",
            "Показать статистику capture",
        ),
        "capture.explain_automation_context": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить automation_context capture",
        ),
        "capture.explain_action_cv_artifacts": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Action CV artifacts capture",
        ),
        "capture.explain_action_cv_review_state": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить состояние Action CV review",
        ),
        "capture.explain_action_cv_llm_artifacts": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить Action CV LLM artifacts",
        ),
        "capture.open_preview": QCoreApplication.translate(
            "AgentMessages",
            "Открыть capture preview",
        ),
        "capture.open_source_manager": QCoreApplication.translate(
            "AgentMessages",
            "Открыть менеджер источников capture",
        ),
        "capture.open_automation_context_folder": QCoreApplication.translate(
            "AgentMessages",
            "Открыть папку automation_context",
        ),
        "capture.open_action_cv_artifacts_folder": QCoreApplication.translate(
            "AgentMessages",
            "Открыть папку Action CV artifacts",
        ),
        "capture.open_action_cv_exports_folder": QCoreApplication.translate(
            "AgentMessages",
            "Открыть папку Action CV exports",
        ),
        "capture.open_action_cv_diagnostics_folder": QCoreApplication.translate(
            "AgentMessages",
            "Открыть папку Action CV diagnostics",
        ),
        "capture.open_action_cv_llm_requests_folder": QCoreApplication.translate(
            "AgentMessages",
            "Открыть папку Action CV LLM requests",
        ),
        "capture.open_action_cv_llm_responses_folder": QCoreApplication.translate(
            "AgentMessages",
            "Открыть папку Action CV LLM responses",
        ),
        "capture.send_frames_to_cv": QCoreApplication.translate(
            "AgentMessages",
            "Передать кадр capture в CV",
        ),
        "capture.repair_source": QCoreApplication.translate(
            "AgentMessages",
            "Переподключить источник capture",
        ),
        "capture.export_repro_bundle": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить capture repro bundle",
        ),
        "capture.open_export_folder": QCoreApplication.translate(
            "AgentMessages",
            "Открыть папку capture export",
        ),
        "capture.open_capture_settings": QCoreApplication.translate(
            "AgentMessages",
            "Открыть настройки capture",
        ),
        "capture.open_action_cv_review": QCoreApplication.translate(
            "AgentMessages",
            "Открыть Action CV review",
        ),
        "capture.open_action_cv_llm_settings": QCoreApplication.translate(
            "AgentMessages",
            "Открыть Action CV LLM settings",
        ),
        "capture.export_frames_png": QCoreApplication.translate(
            "AgentMessages",
            "Экспортировать capture frames в PNG",
        ),
        "capture.clear_frames": QCoreApplication.translate(
            "AgentMessages",
            "Очистить кадры capture",
        ),
        "capture.set_fps": QCoreApplication.translate("AgentMessages", "Изменить FPS capture"),
        "capture.select_source_draft": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить источник capture",
        ),
        "capture.create_timeline_selection": QCoreApplication.translate(
            "AgentMessages",
            "Создать timeline selection",
        ),
        "capture.create_action_cv_consumer_request": QCoreApplication.translate(
            "AgentMessages",
            "Запустить Action CV consumer",
        ),
        "capture.import_action_cv_project_graph": QCoreApplication.translate(
            "AgentMessages",
            "Импортировать Action CV в canvas",
        ),
        "automation.explain_project_readiness": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить готовность automation project",
        ),
        "automation.validate_project": QCoreApplication.translate(
            "AgentMessages",
            "Проверить automation project",
        ),
        "automation.explain_coordinate_contract": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить automation coordinate contract",
        ),
        "automation.explain_input_backend": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить automation input backend",
        ),
        "automation.summarize_evt_trace": QCoreApplication.translate(
            "AgentMessages",
            "Суммировать automation EVT trace",
        ),
        "automation.create_script_draft": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить automation script draft",
        ),
        "automation.test_input_device": QCoreApplication.translate(
            "AgentMessages",
            "Проверить automation input device",
        ),
        "automation.explain_execution_readiness": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить готовность automation script",
        ),
        "automation.open_manager_with_project": QCoreApplication.translate(
            "AgentMessages",
            "Открыть Automation Manager",
        ),
        "automation.prepare_recorded_replay": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить automation recorded replay",
        ),
        "automation.export_repro_context": QCoreApplication.translate(
            "AgentMessages",
            "Экспортировать automation repro context",
        ),
        "automation.run_replay": QCoreApplication.translate(
            "AgentMessages",
            "Запустить automation replay",
        ),
        "codegen.explain_handoff": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить handoff в Screph Code",
        ),
        "codegen.prepare_context": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить контекст Screph Code",
        ),
        "codegen.list_sessions": QCoreApplication.translate(
            "AgentMessages",
            "Показать диалоги Screph Code",
        ),
        "codegen.open_workspace": QCoreApplication.translate(
            "AgentMessages",
            "Открыть workspace Screph Code",
        ),
        "codegen.send_context": QCoreApplication.translate(
            "AgentMessages",
            "Передать в Screph Code",
        ),
        "codegen.review_result": QCoreApplication.translate(
            "AgentMessages",
            "Проверить результат Screph Code",
        ),
        "gui.explain_current_page": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить текущую страницу интерфейса",
        ),
        "settings.explain_registry": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить registry настроек",
        ),
        "settings.explain_key": QCoreApplication.translate("AgentMessages", "Объяснить настройку"),
        "settings.explain_issue": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить settings issue",
        ),
        "settings.search_pages": QCoreApplication.translate(
            "AgentMessages",
            "Найти страницу настроек",
        ),
        "settings.open_page": QCoreApplication.translate(
            "AgentMessages",
            "Открыть страницу настроек",
        ),
        "runtime_dependency.explain_status": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить runtime dependencies",
        ),
        "runtime_dependency.explain_runtime_plan": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить runtime dependency plan",
        ),
        "dependencies.explain_runtime_plan": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить dependency runtime plan",
        ),
        "runtime_dependency.open_settings": QCoreApplication.translate(
            "AgentMessages",
            "Открыть runtime dependency settings",
        ),
        "runtime_dependency.open_log_path": QCoreApplication.translate(
            "AgentMessages",
            "Открыть runtime dependency log",
        ),
        "dependencies.open_log_path": QCoreApplication.translate(
            "AgentMessages",
            "Открыть dependency runtime log",
        ),
        "runtime_dependency.repair": QCoreApplication.translate(
            "AgentMessages",
            "Починить runtime dependency",
        ),
        "runtime_dependency.remove_local": QCoreApplication.translate(
            "AgentMessages",
            "Удалить локальную runtime dependency",
        ),
        "runtime_dependency.download_external_pack": QCoreApplication.translate(
            "AgentMessages",
            "Скачать runtime pack",
        ),
        "runtime_dependency.open_download_cache": QCoreApplication.translate(
            "AgentMessages",
            "Открыть runtime pack cache",
        ),
        "runtime_dependency.use_downloaded_pack": QCoreApplication.translate(
            "AgentMessages",
            "Выбрать скачанный runtime pack",
        ),
        "runtime_dependency.clear_download_cache": QCoreApplication.translate(
            "AgentMessages",
            "Очистить runtime pack cache",
        ),
        "dependencies.verify_external_pack": QCoreApplication.translate(
            "AgentMessages",
            "Проверить external runtime pack",
        ),
        "llm.explain_selected_profile": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить выбранный LLM profile",
        ),
        "llm.explain_role_selection": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить роли LLM",
        ),
        "llm.summarize_usage": QCoreApplication.translate(
            "AgentMessages",
            "Показать использование LLM",
        ),
        "llm.check_agent_readiness": QCoreApplication.translate(
            "AgentMessages",
            "Проверить готовность агента",
        ),
        "llm.open_settings": QCoreApplication.translate(
            "AgentMessages",
            "Открыть подключения к моделям",
        ),
        "llm.open_role_selector": QCoreApplication.translate(
            "AgentMessages",
            "Открыть назначения моделей",
        ),
        "llm.open_usage_panel": QCoreApplication.translate(
            "AgentMessages",
            "Открыть панель использования LLM",
        ),
        "llm.start_access_check": QCoreApplication.translate(
            "AgentMessages",
            "Запустить проверку доступа LLM",
        ),
        "llm.get_access_check": QCoreApplication.translate(
            "AgentMessages",
            "Показать статус проверки доступа LLM",
        ),
        "llm.assign_role_profile": QCoreApplication.translate(
            "AgentMessages",
            "Назначить profile для роли LLM",
        ),
        "llm.assign_role_model": QCoreApplication.translate(
            "AgentMessages",
            "Назначить model для роли LLM",
        ),
        "account.explain_state": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить состояние аккаунта",
        ),
        "account.explain_auth_error": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить ошибку авторизации",
        ),
        "account.open_page": QCoreApplication.translate(
            "AgentMessages",
            "Открыть страницу аккаунта",
        ),
        "updates.explain_check_result": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить состояние обновлений",
        ),
        "updates.open_settings": QCoreApplication.translate(
            "AgentMessages",
            "Открыть настройки обновлений",
        ),
        "crash.explain_latest_report": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить последний crash report",
        ),
        "crash.open_report_folder": QCoreApplication.translate(
            "AgentMessages",
            "Открыть папку crash report",
        ),
        "support.prepare_diagnostics_bundle": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить diagnostics bundle",
        ),
        "support.explain_local_bundle_requirements": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить требования diagnostics bundle",
        ),
        "support.open_chat": QCoreApplication.translate("AgentMessages", "Открыть чат поддержки"),
        "support.open_with_bundle_context": QCoreApplication.translate(
            "AgentMessages",
            "Подготовить сообщение разработчику",
        ),
        "voice.explain_state": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить состояние voice helper",
        ),
        "voice.open_agent_workspace": QCoreApplication.translate(
            "AgentMessages",
            "Открыть рабочее окно агента",
        ),
        "voice.open_llm_settings": QCoreApplication.translate(
            "AgentMessages",
            "Открыть подключения к моделям для распознавания речи",
        ),
        "i18n.explain_language_state": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить текущий язык интерфейса",
        ),
        "i18n.explain_untranslated_text": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить непереведенный текст",
        ),
        "docs.explain_current_page": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить текущую страницу документации",
        ),
        "docs.summarize_page": QCoreApplication.translate(
            "AgentMessages",
            "Суммировать страницу документации",
        ),
        "docs.search": QCoreApplication.translate("AgentMessages", "Найти в документации"),
        "docs.open_page": QCoreApplication.translate(
            "AgentMessages",
            "Открыть страницу документации",
        ),
        "settings.open_language_page": QCoreApplication.translate(
            "AgentMessages",
            "Открыть настройки языка",
        ),
        "i18n_docs.open_doc": QCoreApplication.translate(
            "AgentMessages",
            "Открыть встроенную документацию",
        ),
        "tree_module.explain_freshness": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить freshness tree module",
        ),
        "tree_module.refresh": QCoreApplication.translate("AgentMessages", "Обновить tree module"),
        "tree_module.create": QCoreApplication.translate("AgentMessages", "Создать tree module"),
        "tree_module.bulk_refresh_stale": QCoreApplication.translate(
            "AgentMessages",
            "Обновить stale tree modules",
        ),
        "tree_module.remove_registry_binding": QCoreApplication.translate(
            "AgentMessages",
            "Удалить привязку tree module",
        ),
        "tree_module.summarize_context": QCoreApplication.translate(
            "AgentMessages",
            "Суммировать контекст tree module",
        ),
        "tree_module.create_agent_task": QCoreApplication.translate(
            "AgentMessages",
            "Создать agent_task.md",
        ),
        "tree_module.copy_agent_context": QCoreApplication.translate(
            "AgentMessages",
            "Копировать agent context",
        ),
        "tree_module.send_to_screph_code": QCoreApplication.translate(
            "AgentMessages",
            "Передать tree module в Screph Code",
        ),
        "project.explain_schema_status": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить схему проекта",
        ),
        "project.explain_artifact_validation": QCoreApplication.translate(
            "AgentMessages",
            "Объяснить проверку артефактов проекта",
        ),
        "project.validate_artifacts": QCoreApplication.translate(
            "AgentMessages",
            "Проверить артефакты проекта",
        ),
        "project.audit_history_mirror": QCoreApplication.translate(
            "AgentMessages",
            "Проверить копию истории проекта",
        ),
        "project.export_for_ai_agent": QCoreApplication.translate(
            "AgentMessages",
            "Экспортировать проект для ИИ-агента",
        ),
        "project.export_for_automation": QCoreApplication.translate(
            "AgentMessages",
            "Экспортировать проект для automation",
        ),
        "settings.set_non_secret_value": QCoreApplication.translate(
            "AgentMessages",
            "Изменить настройку",
        ),
        "settings.reset_value_to_default": QCoreApplication.translate(
            "AgentMessages",
            "Сбросить настройку",
        ),
        "capture.edit_timeline_selection": QCoreApplication.translate(
            "AgentMessages",
            "Изменить timeline selection",
        ),
        "capture.remove_timeline_selection": QCoreApplication.translate(
            "AgentMessages",
            "Удалить timeline selection",
        ),
        "capture.focus_timeline_selection": QCoreApplication.translate(
            "AgentMessages",
            "Выбрать timeline selection",
        ),
    }.get(kind)
    return title or _registered_titles(generic).get(kind) or generic


@lru_cache(maxsize=4)
def _registered_titles(_language_marker: str) -> dict[str, str]:
    """Titles declared by the actions; building the registry is too slow for every card."""
    from ai_agent.action_registry import build_default_action_registry

    return {spec.kind: spec.title for spec in build_default_action_registry().specs()}


def _action_record_meta(record: Mapping[str, Any]) -> str:
    if _action_record_requires_repreview(record):
        status = QCoreApplication.translate("AgentActionRecordCard", "Нужна повторная проверка")
    elif _action_record_requires_approval(record):
        status = QCoreApplication.translate("AgentActionRecordCard", "Ожидает подтверждения")
    elif record.get("error_code") == "agent.confirmation_required":  # the record of the decision comes next
        status = QCoreApplication.translate("AgentActionRecordCard", "Подготовлено")
    else:
        status = {
            "preview": QCoreApplication.translate("AgentActionRecordCard", "Готово к применению"),
            "applied": QCoreApplication.translate("AgentActionRecordCard", "Выполнено"),
            "blocked": QCoreApplication.translate("AgentActionRecordCard", "Заблокировано"),
            "failed": QCoreApplication.translate("AgentActionRecordCard", "Не выполнено"),
            "rejected": QCoreApplication.translate("AgentActionRecordCard", "Отклонено"),
        }.get(_question_outcome(record) or str(record.get("status") or "").strip(), "")
    created = str(record.get("created_at") or "").strip()
    return " | ".join(filter(None, (clock(datetime.fromisoformat(created)) if created else "", status)))


def _clip_record_summary(record: Mapping[str, Any]) -> str:
    summary = str(record.get("summary") or "").strip()
    if not summary:
        metadata = record.get("metadata")
        if isinstance(metadata, Mapping):
            action_kind = str(record.get("action_kind") or "").strip()
            preview_payload = metadata.get("preview_payload")
            output_payload = metadata.get("output_payload")
            payload = preview_payload if isinstance(preview_payload, Mapping) else output_payload
            if action_kind == "cv.patch_graph_spec" and isinstance(payload, Mapping):
                summary = _cv_graph_patch_details(payload)
            if action_kind == "cv.preview_auto_tune" and isinstance(payload, Mapping):
                summary = _cv_auto_tune_details(payload)
            if action_kind.startswith("voice.") and isinstance(payload, Mapping):
                summary = _voice_details(action_kind, payload)
            diagnostics = metadata.get("diagnostics")
            if not summary and isinstance(diagnostics, Mapping):
                summary = str(diagnostics.get("code") or "").strip()
    if len(summary) > 700:
        return summary[:697].rstrip() + "..."
    return summary


def _question_outcome(record: Mapping[str, Any]) -> str:
    """How the person has closed a question of the agent; "" while it waits, and for any other action."""
    if record.get("action_kind") != "agent.request_user_input":
        return ""
    return str(_record_metadata_mapping(record).get("resolution_status") or "")


def _action_record_can_apply(record: Mapping[str, Any]) -> bool:
    if _action_record_requires_repreview(record):
        return True
    if _question_outcome(record):
        return False
    status = str(record.get("status") or "").strip().lower()
    if status != "preview":
        return False
    request = _record_metadata_mapping(record).get("action_request")
    return isinstance(request, Mapping) and bool(str(request.get("kind") or "").strip())


def _action_record_can_edit(record: Mapping[str, Any]) -> bool:
    action_kind = str(record.get("action_kind") or "").strip()
    return action_kind.startswith("voice.") and bool(action_record_edit_task(record))


def action_record_edit_task(record: Mapping[str, Any]) -> str:
    metadata = _record_metadata_mapping(record)
    request = metadata.get("action_request")
    if isinstance(request, Mapping):
        input_payload = request.get("input_payload")
        if isinstance(input_payload, Mapping):
            text = _first_non_empty_text(
                input_payload.get("text"),
                input_payload.get("command"),
                input_payload.get("recognized_text"),
            )
            if text:
                return text
    for key in ("preview_payload", "output_payload", "diagnostics"):
        payload = metadata.get(key)
        if not isinstance(payload, Mapping):
            continue
        text = _voice_payload_edit_text(payload)
        if text:
            return text
    return _first_non_empty_text(record.get("summary"))


def _voice_payload_edit_text(payload: Mapping[str, Any]) -> str:
    semantic = payload.get("semantic_intent")
    if isinstance(semantic, Mapping):
        text = _first_non_empty_text(
            semantic.get("raw_text"),
            semantic.get("recognized_text"),
            semantic.get("normalized_text"),
        )
        if text:
            return text
    return _first_non_empty_text(
        payload.get("recognized_text"),
        payload.get("text"),
        payload.get("command"),
    )


def _first_non_empty_text(*values: object) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _action_record_requires_approval(record: Mapping[str, Any]) -> bool:
    if _action_record_requires_repreview(record):
        return False
    status = str(record.get("status") or "").strip().lower()
    if status != "blocked":
        return False
    error_code = str(record.get("error_code") or "").strip()
    if error_code != "agent.confirmation_required":
        return False
    metadata = _record_metadata_mapping(record)
    if metadata.get("resolved_by_action_record_id"):
        return False
    request = metadata.get("action_request")
    if not isinstance(request, Mapping):
        return False
    return bool(str(request.get("kind") or "").strip())


def _action_record_requires_repreview(record: Mapping[str, Any]) -> bool:
    metadata = _record_metadata_mapping(record)
    return bool(metadata.get("preview_required_after_restart"))


def _policy_gate_message(record: Mapping[str, Any]) -> str:
    error_code = str(record.get("error_code") or "").strip()
    if error_code != "agent.policy_disabled":
        return ""
    metadata = _record_metadata_mapping(record)
    gate = str(metadata.get("policy_gate") or "").strip()
    if not gate:
        output_payload = metadata.get("output_payload")
        if isinstance(output_payload, Mapping):
            gate = str(output_payload.get("policy_gate") or "").strip()
    if not gate:
        diagnostics = metadata.get("diagnostics")
        if isinstance(diagnostics, Mapping):
            details = diagnostics.get("details")
            if isinstance(details, Mapping):
                gate = str(details.get("policy_gate") or "").strip()
    if gate:
        return QCoreApplication.translate(
            "AgentMessages",
            "Действие отключено политикой агента: {gate}",
        ).format(gate=gate)
    return QCoreApplication.translate("AgentMessages", "Действие отключено политикой агента.")


def _action_record_can_revert(record: Mapping[str, Any]) -> bool:
    status = str(record.get("status") or "").strip().lower()
    if status != "applied":
        return False
    token = _record_metadata_mapping(record).get("revert_token")
    if not isinstance(token, Mapping):
        return False
    adapter_key = str(token.get("adapter_key") or token.get("adapter") or "").strip()
    return bool(adapter_key)


def _record_metadata_mapping(record: Mapping[str, Any]) -> Mapping[str, Any]:
    metadata = record.get("metadata")
    return metadata if isinstance(metadata, Mapping) else {}


def _status_text_for_result(result: ActionResult) -> str:
    lines = [QCoreApplication.translate(
        "AgentMessages",
        "Статус: {value}",
    ).format(value=result.status.value)]
    if result.requires_confirmation:
        lines.append(QCoreApplication.translate("AgentMessages", "Требуется подтверждение"))
    if result.message:
        lines.append(result.message)
    if result.error_code:
        lines.append(QCoreApplication.translate(
            "AgentMessages",
            "Код: {error_code}",
        ).format(error_code=result.error_code))
    return "\n".join(lines)


def _details_for_result(
    result: ActionResult,
    payload: Mapping[str, Any],
) -> str:
    semantic_details = _semantic_intent_details(payload)
    base_details = ""
    if result.kind == "cv.open_practice":
        base_details = str(dict(payload.get("practice") or {}).get("title") or "")
    elif result.kind == "codegen.send_context":
        base_details = _codegen_send_context_details(payload)
    elif result.kind == "codegen.review_result":
        base_details = _codegen_review_details(payload)
    elif result.kind == "codegen.explain_handoff":
        base_details = _codegen_explain_handoff_details(payload)
    elif result.kind == "codegen.prepare_context":
        base_details = _codegen_prepare_context_details(payload)
    elif result.kind.startswith("capture."):
        base_details = _capture_details(result.kind, payload)
    elif result.kind.startswith("automation."):
        base_details = _automation_details(result.kind, payload)
    elif result.kind.startswith("project."):
        base_details = _project_details(result.kind, payload)
    elif result.kind.startswith("settings."):
        base_details = _settings_details(result.kind, payload)
    elif result.kind.startswith("runtime_dependency.") or result.kind.startswith(
        "dependencies."
    ):
        base_details = _runtime_dependency_details(result.kind, payload)
    elif result.kind.startswith("llm."):
        base_details = _llm_details(result.kind, payload)
    elif result.kind.startswith(
        ("account.", "updates.", "crash.", "support.", "docs.", "i18n.", "i18n_docs.")
    ):
        base_details = _desktop_support_details(result.kind, payload)
    elif result.kind.startswith("voice."):
        base_details = _voice_details(result.kind, payload)
    elif result.kind == "cv.patch_graph_spec":
        base_details = _cv_graph_patch_details(payload)
    elif result.kind == "cv.preview_auto_tune":
        base_details = _cv_auto_tune_details(payload)
    elif result.kind in {
        "tree_module.create",
        "tree_module.bulk_refresh_stale",
        "tree_module.remove_registry_binding",
        "tree_module.explain_freshness",
        "tree_module.summarize_context",
        "tree_module.refresh",
        "tree_module.create_agent_task",
        "tree_module.copy_agent_context",
        "tree_module.send_to_screph_code",
    }:
        base_details = _tree_module_details(payload)
    else:
        base_details = _generic_payload_details(payload)
    if semantic_details:
        return "\n".join(part for part in (base_details, semantic_details) if part)
    return base_details


def _semantic_intent_details(payload: Mapping[str, Any]) -> str:
    semantic = payload.get("semantic_intent")
    if not isinstance(semantic, Mapping):
        return ""
    raw_text = str(semantic.get("raw_text") or "").strip()
    action_kind = str(semantic.get("candidate_action_kind") or "").strip()
    target = str(semantic.get("target_feature") or "").strip()
    confidence = float(semantic.get("confidence") or 0.0)
    slots = semantic.get("extracted_slots")
    slot_keys = []
    if isinstance(slots, Mapping):
        slot_keys = [str(key) for key in slots.keys() if str(key).strip()]
    lines = [
        "Voice intent:",
        f"Text: {raw_text[:160] or 'empty'}",
        f"Action: {action_kind or 'unknown'}",
        f"Target: {target or 'unknown'}; confidence={confidence:.2f}",
    ]
    if slot_keys:
        lines.append("Slots: " + ", ".join(slot_keys[:12]))
    if bool(semantic.get("requires_confirmation")):
        lines.append("Requires confirmation")
    return "\n".join(lines)


def _voice_details(kind: str, payload: Mapping[str, Any]) -> str:
    lines: list[str] = []
    if kind == "voice.explain_state":
        settings = payload.get("settings")
        summary = settings.get("summary") if isinstance(settings, Mapping) else {}
        if isinstance(summary, Mapping):
            lines.append("Voice state:")
            recognizer = str(summary.get("recognizer_type") or "").strip()
            if recognizer:
                lines.append(f"Recognizer: {recognizer}")
            chunk_ms = summary.get("streaming_target_chunk_ms")
            if chunk_ms not in (None, "", 0):
                lines.append(f"Streaming chunk: {chunk_ms} ms")
            audio_quality = str(summary.get("audio_quality") or "").strip()
            if audio_quality:
                lines.append(f"Audio quality: {audio_quality}")
    if kind == "voice.ask_followup":
        followup = payload.get("followup")
        if isinstance(followup, Mapping):
            question = str(followup.get("question") or "").strip()
            reason = str(followup.get("reason") or "").strip()
            options = [
                str(item).strip()
                for item in list(followup.get("options") or [])
                if str(item).strip()
            ]
            lines.append("Voice follow-up:")
            if question:
                lines.append("Question: " + question[:240])
            if reason:
                lines.append(f"Reason: {reason}")
            if options:
                lines.append("Options: " + ", ".join(options[:8]))
    if not lines:
        semantic_details = _semantic_intent_details(payload)
        return semantic_details or _generic_payload_details(payload)
    semantic_details = _semantic_intent_details(payload)
    if semantic_details:
        lines.append(semantic_details)
    return "\n".join(lines)


def _cv_auto_tune_details(payload: Mapping[str, Any]) -> str:
    context = payload.get("context_summary")
    context = context if isinstance(context, Mapping) else {}
    changed_keys = list(context.get("changed_keys") or payload.get("changed_keys") or [])
    lines = [
        "CV AutoTune preview:",
        f"Mode: {context.get('mode') or payload.get('mode') or 'unknown'}",
        f"Suggested: {context.get('suggested_mode') or payload.get('suggested_mode') or 'unknown'}",
        f"Changed: {int(context.get('changed_count') or len(changed_keys))}",
        f"Confidence: {float(context.get('confidence') or payload.get('confidence') or 0.0):.2f}",
    ]
    if bool(context.get("delegate_algorithm")):
        lines.append("Delegate algorithm: yes")
    if changed_keys:
        lines.append("Keys: " + ", ".join(str(item) for item in changed_keys[:12]))
    explanation = str(payload.get("explanation") or "").strip()
    if explanation:
        lines.append("Explanation: " + explanation[:240])
    return "\n".join(lines)


def _cv_graph_patch_details(payload: Mapping[str, Any]) -> str:
    digest = payload.get("operation_digest")
    if not isinstance(digest, list) or not digest:
        return _generic_payload_details(payload)
    lines = ["CV graph patch:"]
    for item in digest[:8]:
        if not isinstance(item, Mapping):
            continue
        index = int(item.get("index") or len(lines))
        summary = str(item.get("summary") or item.get("op") or "operation").strip()
        alias = str(item.get("as") or "").strip()
        suffix = f" as {alias}" if alias else ""
        lines.append(f"{index}. {summary}{suffix}")
    if len(digest) > 8:
        lines.append(QCoreApplication.translate(
            "AgentMessages",
            "... еще {value}",
        ).format(value=len(digest) - 8))
    context = payload.get("context_summary")
    if isinstance(context, Mapping):
        nodes_before = context.get("nodes_before")
        nodes_after = context.get("nodes_after")
        edges_before = context.get("edges_before")
        edges_after = context.get("edges_after")
        lines.append(
            f"Nodes: {nodes_before} -> {nodes_after}; edges: {edges_before} -> {edges_after}"
        )
    diff = payload.get("structural_diff")
    if isinstance(diff, Mapping):
        added = list(diff.get("added_node_types") or [])
        removed = list(diff.get("removed_node_types") or [])
        edge_delta = int(diff.get("edge_count_delta") or 0)
        fragments = []
        if added:
            fragments.append("added " + ", ".join(str(item) for item in added))
        if removed:
            fragments.append("removed " + ", ".join(str(item) for item in removed))
        if edge_delta:
            fragments.append(f"edge_delta {edge_delta:+d}")
        if fragments:
            lines.append("; ".join(fragments))
    return "\n".join(lines)


def _codegen_send_context_details(payload: Mapping[str, Any]) -> str:
    summary = payload.get("context_summary")
    if not isinstance(summary, Mapping):
        return _generic_payload_details(payload)
    workspace = str(summary.get("workspace") or "").strip()
    project_json_path = str(summary.get("project_json_path") or "").strip()
    artifact_count = int(summary.get("artifact_ref_count") or 0)
    parts = []
    if project_json_path:
        parts.append(project_json_path)
    if workspace:
        parts.append(f"workspace={workspace}")
    if artifact_count > 0:
        parts.append(f"artifacts={artifact_count}")
    return " | ".join(parts)


def _codegen_explain_handoff_details(payload: Mapping[str, Any]) -> str:
    summary = payload.get("context_summary")
    capability = payload.get("capability")
    parts = []
    if isinstance(summary, Mapping):
        project_json_path = str(summary.get("project_json_path") or "").strip()
        artifact_count = int(summary.get("artifact_ref_count") or 0)
        if project_json_path:
            parts.append(project_json_path)
        if artifact_count > 0:
            parts.append(f"artifacts={artifact_count}")
    if isinstance(capability, Mapping):
        parts.append(str(capability.get("status_message") or "").strip())
    return " | ".join(part for part in parts if part)


def _codegen_prepare_context_details(payload: Mapping[str, Any]) -> str:
    prepared = payload.get("prepared_context")
    if not isinstance(prepared, Mapping):
        return _generic_payload_details(payload)
    workspace = str(prepared.get("workspace") or "").strip()
    guide_path = str(prepared.get("guide_path") or "").strip()
    artifact_count = int(prepared.get("artifact_ref_count") or 0)
    parts = []
    if workspace:
        parts.append(f"workspace={workspace}")
    if guide_path:
        parts.append(f"guide={guide_path}")
    if artifact_count > 0:
        parts.append(f"artifacts={artifact_count}")
    return " | ".join(parts)


def _capture_details(kind: str, payload: Mapping[str, Any]) -> str:
    if kind == "capture.export_frames_png":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            path = str(summary.get("path") or "").strip()
            if path:
                parts.append(path)
            frame_count = summary.get("frame_count")
            if frame_count not in (None, ""):
                parts.append(f"frames={frame_count}")
            selection_frames = summary.get("selection_frame_count")
            if selection_frames not in (None, "", 0):
                parts.append(f"selection_frames={selection_frames}")
            return " | ".join(parts)
    if kind == "capture.create_action_cv_consumer_request":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            recording_dir = str(summary.get("recording_dir") or "").strip()
            if recording_dir:
                parts.append(recording_dir)
            source_type = str(summary.get("source_type") or "").strip()
            if source_type:
                parts.append(f"source={source_type}")
            strategy = str(summary.get("recording_strategy") or "").strip()
            if strategy:
                parts.append(f"strategy={strategy}")
            return " | ".join(parts)
    if kind in {
        "capture.open_action_cv_review",
        "capture.import_action_cv_project_graph",
    }:
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            recording_dir = str(summary.get("recording_dir") or "").strip()
            if recording_dir:
                parts.append(recording_dir)
            action_id = str(summary.get("action_id") or "").strip()
            if action_id:
                parts.append(f"action={action_id}")
            import_result = payload.get("import_result")
            if isinstance(import_result, Mapping):
                parts.append(f"imported={import_result.get('imported_total', 0)}")
            return " | ".join(parts)
    if kind == "capture.open_action_cv_llm_settings":
        page = str(payload.get("page") or "").strip()
        if page:
            return f"page={page}"
    if kind == "capture.open_source_manager":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            source_type = str(summary.get("source_type") or "").strip()
            if source_type:
                return f"source={source_type}"
    if kind == "capture.send_frames_to_cv":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            focus_frame = summary.get("focus_frame")
            if focus_frame not in (None, ""):
                parts.append(f"frame={focus_frame}")
            selection_frames = summary.get("selection_frame_count")
            if selection_frames not in (None, "", 0):
                parts.append(f"selection_frames={selection_frames}")
            selection_count = summary.get("selection_count")
            if selection_count not in (None, "", 0):
                parts.append(f"ranges={selection_count}")
            return " | ".join(parts)
    if kind == "capture.repair_source":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            source_type = str(summary.get("source_type") or "").strip()
            if source_type:
                parts.append(f"source={source_type}")
            strategy = str(summary.get("strategy") or "").strip()
            if strategy:
                parts.append(f"strategy={strategy}")
            source_label = str(summary.get("source_label") or "").strip()
            if source_label:
                parts.append(source_label)
            return " | ".join(parts)
    if kind == "capture.explain_automation_context":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            step_count = summary.get("step_count")
            if step_count not in (None, ""):
                parts.append(f"steps={step_count}")
            event_count = summary.get("event_count")
            if event_count not in (None, ""):
                parts.append(f"events={event_count}")
            return " | ".join(parts)
    if kind == "capture.explain_action_cv_artifacts":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            if bool(summary.get("review_dir_present")):
                parts.append("review")
            if bool(summary.get("exports_dir_present")):
                parts.append("exports")
            if bool(summary.get("diagnostics_dir_present")):
                parts.append("diagnostics")
            path = str(summary.get("path") or "").strip()
            if path:
                parts.append(path)
            return " | ".join(parts)
    if kind == "capture.explain_action_cv_review_state":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            session_status = str(summary.get("session_status") or "").strip()
            if session_status:
                parts.append(f"session={session_status}")
            review_total = summary.get("review_total")
            if review_total not in (None, ""):
                parts.append(f"review={review_total}")
            accepted_total = summary.get("accepted_total")
            if accepted_total not in (None, ""):
                parts.append(f"accepted={accepted_total}")
            failed_total = summary.get("failed_total")
            if failed_total not in (None, ""):
                parts.append(f"failed={failed_total}")
            selected_action_id = str(summary.get("selected_action_id") or "").strip()
            selected_action_status = str(summary.get("selected_action_status") or "").strip()
            if selected_action_id:
                if selected_action_status:
                    parts.append(f"{selected_action_id}:{selected_action_status}")
                else:
                    parts.append(selected_action_id)
            return " | ".join(parts)
    if kind == "capture.explain_action_cv_llm_artifacts":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            request_count = summary.get("request_count")
            if request_count not in (None, ""):
                parts.append(f"requests={request_count}")
            response_count = summary.get("response_count")
            if response_count not in (None, ""):
                parts.append(f"responses={response_count}")
            queue_item_count = summary.get("queue_item_count")
            if queue_item_count not in (None, ""):
                parts.append(f"queue={queue_item_count}")
            diagnostics_file_count = summary.get("diagnostics_file_count")
            if diagnostics_file_count not in (None, ""):
                parts.append(f"diagnostics={diagnostics_file_count}")
            selected_action_id = str(summary.get("selected_action_id") or "").strip()
            selected_status = str(
                summary.get("selected_action_queue_status") or ""
            ).strip()
            if selected_action_id:
                if selected_status:
                    parts.append(f"{selected_action_id}:{selected_status}")
                else:
                    parts.append(selected_action_id)
            return " | ".join(parts)
    if kind in {
        "capture.open_automation_context_folder",
        "capture.open_action_cv_artifacts_folder",
        "capture.open_action_cv_exports_folder",
        "capture.open_action_cv_diagnostics_folder",
        "capture.open_action_cv_llm_requests_folder",
        "capture.open_action_cv_llm_responses_folder",
    }:
        path = str(payload.get("path") or "").strip()
        if path:
            return path
    if kind == "capture.export_repro_bundle":
        summary = payload.get("context_summary")
        if isinstance(summary, Mapping):
            parts = []
            recording_dir = str(summary.get("recording_dir") or "").strip()
            if recording_dir:
                parts.append(recording_dir)
            artifact_count = summary.get("artifact_count")
            if artifact_count not in (None, ""):
                parts.append(f"artifacts={artifact_count}")
            if bool(summary.get("action_cv_present")):
                parts.append("action_cv")
            if bool(summary.get("automation_context_present")):
                parts.append("automation_context")
            return " | ".join(parts)
    if kind == "capture.summarize_timeline_selection":
        summary = payload.get("selection_summary")
        if isinstance(summary, Mapping):
            return (
                f"ranges={summary.get('selection_count', 0)} | "
                f"frames={summary.get('selected_frame_count', 0)}"
            )
    if kind == "capture.explain_source_error":
        source_error = payload.get("source_error")
        if isinstance(source_error, Mapping):
            return str(source_error.get("summary") or "").strip()
    state = payload.get("capture_state")
    if isinstance(state, Mapping):
        return (
            f"{state.get('source_type', 'unknown')} | "
            f"frames={state.get('frame_count', 0)} | "
            f"storage={state.get('storage_mode', 'unknown')}"
        )
    path = str(payload.get("path") or "").strip()
    if path:
        return path
    return _generic_payload_details(payload)


def _codegen_review_details(payload: Mapping[str, Any]) -> str:
    review = payload.get("review")
    if not isinstance(review, Mapping):
        return _generic_payload_details(payload)
    outcome = str(review.get("outcome") or "").strip()
    runtime_backend = str(review.get("runtime_backend") or "").strip()
    code_blocks = int(review.get("code_block_count") or 0)
    parts = [part for part in (outcome, runtime_backend) if part]
    if code_blocks > 0:
        parts.append(f"code_blocks={code_blocks}")
    signals = payload.get("signals")
    if isinstance(signals, list) and signals:
        parts.append(", ".join(str(item) for item in signals[:3]))
    return " | ".join(parts)


def _tree_module_details(payload: Mapping[str, Any]) -> str:
    summary = payload.get("context_summary")
    if not isinstance(summary, Mapping):
        return _generic_payload_details(payload)
    parts = []
    module_id = str(summary.get("module_id") or "").strip()
    freshness = str(summary.get("freshness") or "").strip()
    module_json_path = str(summary.get("module_json_path") or "").strip()
    request_path = str(payload.get("request_path") or "").strip()
    if module_id:
        parts.append(module_id)
    if freshness:
        parts.append(f"freshness={freshness}")
    if module_json_path:
        parts.append(module_json_path)
    if request_path:
        parts.append(f"request={request_path}")
    return " | ".join(parts) if parts else _generic_payload_details(payload)


def _automation_details(kind: str, payload: Mapping[str, Any]) -> str:
    summary = payload.get("context_summary")
    if not isinstance(summary, Mapping):
        return _generic_payload_details(payload)
    parts = []
    if kind == "automation.explain_input_backend":
        port = str(summary.get("port") or "").strip()
        if port:
            parts.append(f"port={port}")
        active_monitor = str(summary.get("active_monitor") or "").strip()
        if active_monitor:
            parts.append(f"monitor={active_monitor}")
        baud_rate = summary.get("baud_rate")
        if baud_rate not in (None, "", 0):
            parts.append(f"baud={baud_rate}")
        if bool(summary.get("avrdude_exists")):
            parts.append("avrdude")
        if bool(summary.get("hex_exists")):
            parts.append("hex")
        mouse_settings_error = str(summary.get("mouse_settings_error") or "").strip()
        if mouse_settings_error:
            parts.append("mouse_diag_error")
        return " | ".join(parts)
    if kind == "automation.summarize_evt_trace":
        status_text = str(summary.get("status_text") or "").strip()
        if status_text:
            parts.append(status_text)
        progress_value = summary.get("progress_value")
        if progress_value not in (None, ""):
            parts.append(f"progress={progress_value}")
        action_count = summary.get("action_count")
        if action_count not in (None, ""):
            parts.append(f"actions={action_count}")
        last_action = str(summary.get("last_action") or "").strip()
        if last_action:
            parts.append(last_action)
        return " | ".join(parts)
    project_path = str(summary.get("project_path") or "").strip()
    if project_path:
        parts.append(project_path)
    if kind == "automation.explain_coordinate_contract":
        coordinate_space = str(summary.get("coordinate_space") or "").strip()
        if coordinate_space:
            parts.append(f"space={coordinate_space}")
        capture_target_kind = str(summary.get("capture_target_kind") or "").strip()
        if capture_target_kind:
            parts.append(f"target={capture_target_kind}")
        raw_width = summary.get("raw_width")
        raw_height = summary.get("raw_height")
        if raw_width not in (None, "", 0) and raw_height not in (None, "", 0):
            parts.append(f"raw={raw_width}x{raw_height}")
        return " | ".join(parts)
    script_path = str(summary.get("script_path") or "").strip()
    if script_path:
        parts.append(f"script={script_path}")
    if kind == "automation.prepare_recorded_replay":
        recording_path = str(summary.get("recording_path") or "").strip()
        if recording_path:
            parts.append(f"recording={recording_path}")
        recording_source_kind = str(summary.get("recording_source_kind") or "").strip()
        if recording_source_kind:
            parts.append(f"source={recording_source_kind}")
        recording_frame_count = summary.get("recording_frame_count")
        if recording_frame_count not in (None, "", 0):
            parts.append(f"frames={recording_frame_count}")
        if bool(summary.get("recorded_replay_prepared")):
            parts.append("prepared")
        return " | ".join(parts)
    if kind == "automation.create_script_draft":
        draft_path = str(summary.get("draft_path") or "").strip()
        if draft_path:
            parts.append(f"draft={draft_path}")
        draft_line_count = summary.get("draft_line_count")
        if draft_line_count not in (None, "", 0):
            parts.append(f"lines={draft_line_count}")
        if bool(summary.get("has_recording_context")):
            parts.append("recording")
        if bool(summary.get("draft_written")):
            parts.append("written")
        return " | ".join(parts)
    if kind == "automation.test_input_device":
        port = str(summary.get("port") or "").strip()
        if port:
            parts.append(f"port={port}")
        probe_mode = str(summary.get("probe_mode") or "").strip()
        if probe_mode:
            parts.append(f"mode={probe_mode}")
        available_port_count = summary.get("available_port_count")
        if available_port_count not in (None, ""):
            parts.append(f"ports={available_port_count}")
        issue_count = summary.get("issue_count")
        if issue_count not in (None, "", 0):
            parts.append(f"issues={issue_count}")
        serial_probe_ok = summary.get("serial_probe_ok")
        if isinstance(serial_probe_ok, bool):
            parts.append("serial_ok" if serial_probe_ok else "serial_failed")
        return " | ".join(parts)
    if kind == "automation.explain_execution_readiness":
        script_runtime_status = str(summary.get("script_runtime_status") or "").strip()
        if script_runtime_status:
            parts.append(f"runtime={script_runtime_status}")
        if bool(summary.get("script_exists")):
            parts.append("script")
        project_valid = summary.get("project_valid")
        if isinstance(project_valid, bool):
            parts.append("project_valid" if project_valid else "project_invalid")
        issue_count = summary.get("issue_count")
        if issue_count not in (None, "", 0):
            parts.append(f"issues={issue_count}")
        if bool(summary.get("execution_started")):
            parts.append("started")
        return " | ".join(parts)
    if kind == "automation.export_repro_context":
        export_root = str(summary.get("export_root") or "").strip()
        if export_root:
            parts.append(f"root={export_root}")
        bundle_dir = str(summary.get("bundle_dir") or "").strip()
        if bundle_dir:
            parts.append(f"bundle={bundle_dir}")
        if bool(summary.get("has_recording_context")):
            parts.append("recording")
        if bool(summary.get("has_evt_trace")):
            parts.append("evt")
        if bool(summary.get("has_input_backend")):
            parts.append("input")
        created_file_count = summary.get("created_file_count")
        if created_file_count not in (None, "", 0):
            parts.append(f"files={created_file_count}")
        return " | ".join(parts)
    is_valid = summary.get("is_valid")
    if isinstance(is_valid, bool):
        parts.append("valid" if is_valid else "invalid")
    error_count = summary.get("error_count")
    if error_count not in (None, "", 0):
        parts.append(f"errors={error_count}")
    element_count = summary.get("element_count")
    if element_count not in (None, ""):
        parts.append(f"elements={element_count}")
    if bool(summary.get("manager_opened")):
        parts.append("manager_opened")
    if bool(summary.get("replay_started")):
        parts.append("replay_started")
    return " | ".join(parts)


def _project_details(kind: str, payload: Mapping[str, Any]) -> str:
    summary = payload.get("context_summary")
    if not isinstance(summary, Mapping):
        return _generic_payload_details(payload)
    parts = []
    project_path = str(summary.get("project_path") or payload.get("project_path") or "").strip()
    if project_path:
        parts.append(project_path)
    if kind in {"project.explain_schema_status", "project.explain_artifact_validation"}:
        status = str(summary.get("status") or "").strip()
        if status:
            parts.append(f"status={status}")
        issue_count = summary.get("issue_count")
        if issue_count not in (None, "", 0):
            parts.append(f"issues={issue_count}")
        artifact_count = summary.get("artifact_count")
        if artifact_count not in (None, "", 0):
            parts.append(f"artifacts={artifact_count}")
        return " | ".join(parts)
    if kind == "project.validate_artifacts":
        error_count = summary.get("error_count")
        if error_count not in (None, "", 0):
            parts.append(f"errors={error_count}")
        validated_count = summary.get("validated_count")
        if validated_count not in (None, "", 0):
            parts.append(f"validated={validated_count}")
        return " | ".join(parts)
    if kind == "project.audit_history_mirror":
        stream_count = summary.get("stream_count")
        if stream_count not in (None, "", 0):
            parts.append(f"streams={stream_count}")
        missing_count = summary.get("missing_count")
        if missing_count not in (None, "", 0):
            parts.append(f"missing={missing_count}")
        mismatch_count = summary.get("mismatch_count")
        if mismatch_count not in (None, "", 0):
            parts.append(f"mismatch={mismatch_count}")
        return " | ".join(parts)
    output_path = str(
        payload.get("output_path") or summary.get("output_path") or summary.get("export_path") or ""
    ).strip()
    if output_path:
        parts.append(output_path)
    exported_count = summary.get("exported_count")
    if exported_count not in (None, "", 0):
        parts.append(f"exported={exported_count}")
    return " | ".join(parts)


def _settings_details(kind: str, payload: Mapping[str, Any]) -> str:
    if payload.get("settings_history_id"):
        return QCoreApplication.translate("AgentActionCard", "История настроек: {}. Контрольная точка: {}.").format(
            payload["settings_history_id"], payload.get("settings_checkpoint_id", ""))
    summary = payload.get("context_summary")
    if not isinstance(summary, Mapping):
        return _generic_payload_details(payload)
    parts = []
    if kind == "settings.explain_registry":
        provider_count = summary.get("provider_count")
        if provider_count not in (None, ""):
            parts.append(f"providers={provider_count}")
        spec_count = summary.get("spec_count")
        if spec_count not in (None, ""):
            parts.append(f"specs={spec_count}")
        issue_count = summary.get("issue_count")
        if issue_count not in (None, ""):
            parts.append(f"issues={issue_count}")
        return " | ".join(parts)
    if kind == "settings.explain_issue":
        key = str(summary.get("key") or "").strip()
        if key:
            parts.append(key)
        owner = str(summary.get("owner") or "").strip()
        if owner:
            parts.append(f"owner={owner}")
        severity = str(summary.get("severity") or "").strip()
        if severity:
            parts.append(f"severity={severity}")
        issue_count = summary.get("issue_count")
        if issue_count not in (None, ""):
            parts.append(f"issues={issue_count}")
        latest_reason = str(summary.get("latest_issue_reason") or "").strip()
        if latest_reason:
            parts.append(f"reason={latest_reason}")
        return " | ".join(parts)
    if kind == "settings.search_pages":
        query = str(summary.get("query") or "").strip()
        if query:
            parts.append(query)
        match_count = summary.get("match_count")
        if match_count not in (None, ""):
            parts.append(f"matches={match_count}")
        top_display_page = str(summary.get("top_display_page") or "").strip()
        if top_display_page:
            parts.append(top_display_page)
        return " | ".join(parts)
    if kind == "settings.open_page":
        display_page = str(summary.get("display_page") or "").strip()
        if display_page:
            parts.append(display_page)
        page_index = summary.get("page_index")
        if page_index not in (None, ""):
            parts.append(f"page={page_index}")
        component_id = str(summary.get("component_id") or "").strip()
        if component_id:
            parts.append(f"component={component_id}")
        return " | ".join(parts)
    key = str(summary.get("key") or "").strip()
    if key:
        parts.append(key)
    owner = str(summary.get("owner") or "").strip()
    if owner:
        parts.append(f"owner={owner}")
    validation_status = str(summary.get("validation_status") or "").strip()
    if validation_status:
        parts.append(f"status={validation_status}")
    issue_count = summary.get("issue_count")
    if issue_count not in (None, "", 0):
        parts.append(f"issues={issue_count}")
    return " | ".join(parts)


def _runtime_dependency_details(kind: str, payload: Mapping[str, Any]) -> str:
    summary = payload.get("context_summary")
    if not isinstance(summary, Mapping):
        return _generic_payload_details(payload)
    parts = []
    component_id = str(summary.get("component_id") or "").strip()
    if component_id:
        parts.append(component_id)
    if kind == "runtime_dependency.open_settings":
        return " | ".join(parts) if parts else "runtime dependencies"
    if kind in {"runtime_dependency.open_log_path", "dependencies.open_log_path"}:
        path = str(summary.get("path") or "").strip()
        if path:
            parts.append(path)
        return " | ".join(parts) if parts else "runtime dependency logs"
    if kind == "runtime_dependency.open_download_cache":
        path = str(summary.get("path") or "").strip()
        if path:
            parts.append(path)
        file_count = summary.get("file_count")
        if file_count not in (None, ""):
            parts.append(f"files={file_count}")
        return " | ".join(parts) if parts else "runtime pack cache"
    if kind in {
        "runtime_dependency.explain_runtime_plan",
        "dependencies.explain_runtime_plan",
    }:
        component_count = summary.get("component_count")
        if component_count not in (None, ""):
            parts.append(f"components={component_count}")
        repair_ready_count = summary.get("repair_ready_count")
        if repair_ready_count not in (None, ""):
            parts.append(f"repair={repair_ready_count}")
        remove_ready_count = summary.get("remove_ready_count")
        if remove_ready_count not in (None, ""):
            parts.append(f"remove={remove_ready_count}")
        download_ready_count = summary.get("download_ready_count")
        if download_ready_count not in (None, ""):
            parts.append(f"download={download_ready_count}")
        return " | ".join(parts)
    if kind == "dependencies.verify_external_pack":
        target_count = summary.get("target_count")
        if target_count not in (None, ""):
            parts.append(f"targets={target_count}")
        payload_issue_count = summary.get("payload_issue_count")
        if payload_issue_count not in (None, "", 0):
            parts.append(f"payload_issues={payload_issue_count}")
        return " | ".join(parts)
    if kind == "runtime_dependency.repair":
        target_count = summary.get("target_count")
        if target_count not in (None, ""):
            parts.append(f"targets={target_count}")
        payload_issue_count = summary.get("payload_issue_count")
        if payload_issue_count not in (None, "", 0):
            parts.append(f"payload_issues={payload_issue_count}")
        return " | ".join(parts)
    if kind == "runtime_dependency.remove_local":
        target_count = summary.get("target_count")
        if target_count not in (None, ""):
            parts.append(f"targets={target_count}")
        remove_issue_count = summary.get("remove_issue_count")
        if remove_issue_count not in (None, "", 0):
            parts.append(f"remove_issues={remove_issue_count}")
        return " | ".join(parts)
    if kind == "runtime_dependency.download_external_pack":
        publication_version = str(summary.get("publication_version") or "").strip()
        if publication_version:
            parts.append(f"version={publication_version}")
        cache_archive_count = summary.get("cache_archive_count")
        if cache_archive_count not in (None, ""):
            parts.append(f"cache_archives={cache_archive_count}")
        has_expected_signer = summary.get("has_expected_signer")
        if isinstance(has_expected_signer, bool) and has_expected_signer:
            parts.append("signer_pin")
        if bool(summary.get("require_trusted_chain")):
            parts.append("trusted_chain")
        return " | ".join(parts)
    if kind == "runtime_dependency.use_downloaded_pack":
        latest_archive_path = str(summary.get("latest_archive_path") or "").strip()
        if latest_archive_path:
            parts.append(latest_archive_path)
        active_external_payload_path = str(
            summary.get("active_external_payload_path") or ""
        ).strip()
        if active_external_payload_path:
            parts.append(f"active={active_external_payload_path}")
        return " | ".join(parts)
    if kind == "runtime_dependency.clear_download_cache":
        file_count = summary.get("file_count")
        if file_count not in (None, ""):
            parts.append(f"files={file_count}")
        total_size_bytes = summary.get("total_size_bytes")
        if total_size_bytes not in (None, ""):
            parts.append(f"bytes={total_size_bytes}")
        if bool(summary.get("cleared_external_payload")):
            parts.append("active_payload_reset")
        return " | ".join(parts)
    component_count = summary.get("component_count")
    if component_count not in (None, ""):
        parts.append(f"components={component_count}")
    not_ready_count = summary.get("not_ready_count")
    if not_ready_count not in (None, ""):
        parts.append(f"not_ready={not_ready_count}")
    status_counts = summary.get("status_counts")
    if isinstance(status_counts, Mapping) and status_counts:
        compact = ", ".join(
            f"{key}:{value}" for key, value in list(status_counts.items())[:4]
        )
        parts.append(compact)
    return " | ".join(parts)


def _llm_details(kind: str, payload: Mapping[str, Any]) -> str:
    parts = []
    role = str(payload.get("role") or "").strip()
    if role:
        parts.append(f"role={role}")
    if kind in {
        "llm.explain_selected_profile",
        "llm.explain_role_selection",
        "llm.check_agent_readiness",
    }:
        selection = payload.get("selection")
        if isinstance(selection, Mapping):
            profile_id = str(selection.get("profile_id") or "").strip()
            effective_model = str(selection.get("effective_model") or "").strip()
            reason = str(selection.get("reason") or "").strip()
            if profile_id:
                parts.append(f"profile={profile_id}")
            if effective_model:
                parts.append(f"model={effective_model}")
            if reason:
                parts.append(reason)
        ready = payload.get("ready")
        if isinstance(ready, bool):
            parts.append("ready" if ready else "not_ready")
        return " | ".join(parts)
    if kind == "llm.summarize_usage":
        summary = payload.get("summary")
        if isinstance(summary, Mapping):
            event_count = summary.get("event_count")
            total_tokens = summary.get("total_tokens")
            error_count = summary.get("error_count")
            cost_usd = summary.get("cost_usd")
            if event_count not in (None, ""):
                parts.append(f"events={event_count}")
            if total_tokens not in (None, ""):
                parts.append(f"tokens={total_tokens}")
            if error_count not in (None, ""):
                parts.append(f"errors={error_count}")
            if cost_usd not in (None, ""):
                parts.append(f"cost={cost_usd}")
        return " | ".join(parts)
    if kind in {"llm.open_settings", "llm.open_role_selector", "llm.open_usage_panel"}:
        section = str(payload.get("section") or "").strip()
        if section:
            parts.append(f"section={section}")
        return " | ".join(parts)
    if kind in {"llm.start_access_check", "llm.get_access_check"}:
        job_id = str(payload.get("job_id") or "").strip()
        if job_id:
            parts.append(job_id)
        job_status = str(payload.get("job_status") or payload.get("status") or "").strip()
        if job_status:
            parts.append(f"status={job_status}")
        result = payload.get("result")
        if isinstance(result, Mapping):
            authenticated = result.get("authenticated")
            if isinstance(authenticated, bool):
                parts.append("authenticated" if authenticated else "auth_failed")
        return " | ".join(parts)
    if kind in {"llm.assign_role_profile", "llm.assign_role_model"}:
        before = payload.get("before")
        after = payload.get("after")
        if isinstance(before, Mapping):
            parts.append(
                f"before={before.get('profile_id') or ''}:{before.get('model_id') or ''}".rstrip(":")
            )
        if isinstance(after, Mapping):
            parts.append(
                f"after={after.get('profile_id') or ''}:{after.get('model_id') or ''}".rstrip(":")
            )
        return " | ".join(parts)
    return _generic_payload_details(payload)


def _support_message_details(payload: Mapping[str, Any]) -> str:
    """Everything the person approves: the exact text and what the diagnostics bundle would hold."""
    lines = [QCoreApplication.translate("AgentMessages", "Текст, который появится в сообщении:"),
             str(payload.get("message_text") or "")]
    if payload.get("keeps_typed_text"):
        lines += ["", QCoreApplication.translate("AgentMessages", "Уже набранный вами текст останется на месте.")]
    files = payload.get("bundle_files") or []
    if files:
        lines += ["", QCoreApplication.translate(
            "AgentMessages", "Отчёт о сбое на сервере: {number}").format(number=f"D-{payload['report_number']}")
            if payload.get("report_number") else QCoreApplication.translate(
                "AgentMessages",
                "Отчёт о сбое не отправляется. Отправить его можно в разделе «Логирование». Его файлы:")]
        lines += [f"{item.get('archive_path', '')} ({item.get('size_bytes', 0) / 1024:.1f} KB)" for item in files]
    if payload.get("truncated_bundle_files"):
        lines.append(QCoreApplication.translate("AgentMessages", "Ещё файлов: {count}").format(
            count=payload["truncated_bundle_files"]))
    return "\n".join(lines)


def _desktop_support_details(kind: str, payload: Mapping[str, Any]) -> str:
    if kind == "support.open_with_bundle_context":
        return _support_message_details(payload)
    summary = payload.get("context_summary")
    if not isinstance(summary, Mapping):
        return _generic_payload_details(payload)
    parts = []
    if kind == "account.explain_state":
        logged_in = summary.get("logged_in")
        if isinstance(logged_in, bool):
            parts.append("logged_in" if logged_in else "logged_out")
        status = str(summary.get("status") or "").strip()
        if status:
            parts.append(f"status={status}")
        remaining_minutes = summary.get("remaining_minutes")
        if remaining_minutes not in (None, "", 0):
            parts.append(f"minutes={remaining_minutes}")
        return " | ".join(parts)
    if kind == "account.explain_auth_error":
        status = str(summary.get("status") or "").strip()
        if status:
            parts.append(f"status={status}")
        api_status = str(summary.get("api_status") or "").strip()
        if api_status:
            parts.append(api_status)
        usage_info = str(summary.get("usage_info") or "").strip()
        if usage_info:
            parts.append(usage_info)
        return " | ".join(parts)
    if kind == "updates.explain_check_result":
        current_version = str(summary.get("current_version") or "").strip()
        if current_version:
            parts.append(f"version={current_version}")
        channel = str(summary.get("channel") or "").strip()
        if channel:
            parts.append(f"channel={channel}")
        update_available = summary.get("update_available")
        if isinstance(update_available, bool):
            parts.append("update_available" if update_available else "up_to_date")
        error_message = str(summary.get("error_message") or "").strip()
        if error_message:
            parts.append(error_message)
        return " | ".join(parts)
    if kind == "crash.explain_latest_report":
        latest_session_id = str(summary.get("latest_session_id") or "").strip()
        if latest_session_id:
            parts.append(latest_session_id)
        latest_state = str(summary.get("latest_state") or "").strip()
        if latest_state:
            parts.append(f"state={latest_state}")
        saved_report_count = summary.get("saved_report_count")
        if saved_report_count not in (None, "", 0):
            parts.append(f"saved={saved_report_count}")
        return " | ".join(parts)
    if kind in {
        "account.open_page",
        "updates.open_settings",
        "support.open_chat",
        "settings.open_language_page",
    }:
        page_name = str(payload.get("page_name") or summary.get("page_name") or "").strip()
        target_group = str(payload.get("target_group") or summary.get("target_group") or "").strip()
        if page_name:
            parts.append(page_name)
        if target_group:
            parts.append(f"group={target_group}")
        return " | ".join(parts)
    if kind == "crash.open_report_folder":
        path = str(payload.get("path") or summary.get("path") or "").strip()
        if path:
            parts.append(path)
        session_id = str(summary.get("session_id") or "").strip()
        if session_id:
            parts.append(session_id)
        return " | ".join(parts)
    if kind in {
        "support.prepare_diagnostics_bundle",
        "support.explain_local_bundle_requirements",
    }:
        manifest_count = summary.get("manifest_count")
        if manifest_count not in (None, ""):
            parts.append(f"manifest={manifest_count}")
        bundle_path = str(payload.get("bundle_path") or summary.get("bundle_path") or "").strip()
        if bundle_path:
            parts.append(bundle_path)
        policy_gate = str(payload.get("policy_gate") or "").strip()
        if policy_gate:
            parts.append(f"gate={policy_gate}")
        return " | ".join(parts)
    if kind == "i18n.explain_language_state":
        language = str(summary.get("language") or "").strip()
        if language:
            parts.append(language)
        available_count = summary.get("available_count")
        if available_count not in (None, ""):
            parts.append(f"available={available_count}")
        return " | ".join(parts)
    if kind == "i18n.explain_untranslated_text":
        query = str(summary.get("query") or "").strip()
        if query:
            parts.append(query)
        runtime_collector = summary.get("runtime_collector_available")
        if isinstance(runtime_collector, bool):
            parts.append("collector" if runtime_collector else "no_collector")
        return " | ".join(parts)
    if kind == "docs.explain_current_page":
        page_key = str(summary.get("page_key") or "").strip()
        title = str(summary.get("title") or "").strip()
        if page_key:
            parts.append(page_key)
        if title:
            parts.append(title)
        return " | ".join(parts)
    if kind == "docs.summarize_page":
        page_key = str(summary.get("page_key") or "").strip()
        title = str(summary.get("title") or "").strip()
        if page_key:
            parts.append(page_key)
        if title:
            parts.append(title)
        return " | ".join(parts)
    if kind == "docs.search":
        query = str(summary.get("query") or "").strip()
        if query:
            parts.append(query)
        result_count = summary.get("result_count") or summary.get("match_count")
        if result_count not in (None, ""):
            parts.append(f"matches={result_count}")
        top_page_key = str(summary.get("top_page_key") or "").strip()
        if top_page_key:
            parts.append(top_page_key)
        return " | ".join(parts)
    if kind in {"docs.open_page", "i18n_docs.open_doc"}:
        page_key = str(summary.get("page_key") or payload.get("page_key") or "").strip()
        anchor = str(summary.get("anchor") or payload.get("anchor") or "").strip()
        title = str(summary.get("title") or payload.get("title") or "").strip()
        if page_key:
            parts.append(page_key)
        if anchor:
            parts.append(f"anchor={anchor}")
        if title:
            parts.append(title)
        return " | ".join(parts)
    return _generic_payload_details(payload)


def _generic_payload_details(payload: Mapping[str, Any]) -> str:
    cells = payload.get("cells")
    created_ids = payload.get("created_ids")
    reverted_ids = payload.get("reverted_ids")
    if isinstance(cells, list):
        return QCoreApplication.translate(
            "AgentMessages",
            "Ячеек: {count}",
        ).format(count=len(cells))
    if isinstance(created_ids, list):
        return QCoreApplication.translate(
            "AgentMessages",
            "Создано: {count}",
        ).format(count=len(created_ids))
    if isinstance(reverted_ids, list):
        return QCoreApplication.translate(
            "AgentMessages",
            "Откат: {count}",
        ).format(count=len(reverted_ids))
    target_id = str(payload.get("target_id") or "").strip()
    return f"Target: {target_id}" if target_id else ""
