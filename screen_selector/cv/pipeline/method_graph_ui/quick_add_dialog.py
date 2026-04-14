from __future__ import annotations

from typing import Iterable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class QuickAddNodeDialog(QDialog):
    def __init__(
        self,
        entries: Iterable[tuple[str, object]],
        *,
        title: str = "Быстро добавить узел",
        context_note: str = "",
        preferred_node_types: Iterable[str] = (),
        favorite_node_types: Iterable[str] = (),
        recent_node_types: Iterable[str] = (),
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(str(title or self.tr("Быстро добавить узел")))
        self.setModal(True)
        self.resize(520, 520)

        self._entries = list(entries or ())
        self._selected_node_type = ""
        self._context_note = str(context_note or "").strip()
        self._preferred_node_types = {
            str(item or "").strip()
            for item in (preferred_node_types or ())
            if str(item or "").strip()
        }
        self._favorite_node_types = {
            str(item or "").strip()
            for item in (favorite_node_types or ())
            if str(item or "").strip()
        }
        self._recent_node_types = [
            str(item or "").strip()
            for item in (recent_node_types or ())
            if str(item or "").strip()
        ]
        self._recent_rank = {value: index for index, value in enumerate(self._recent_node_types)}

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        if self._context_note:
            context_label = QLabel(self._context_note, self)
            context_label.setWordWrap(True)
            root.addWidget(context_label)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        root.addLayout(search_row)

        search_row.addWidget(QLabel(self.tr("Поиск"), self))
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(self.tr("Введите название узла, категорию или тип шага"))
        search_row.addWidget(self.search_edit, 1)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(6)
        root.addLayout(tools_row)

        self.toggle_favorite_btn = QPushButton(self.tr("В избранное / из избранного"), self)
        self.toggle_favorite_btn.setEnabled(False)
        tools_row.addWidget(self.toggle_favorite_btn)
        tools_row.addStretch()

        self.result_label = QLabel(self)
        self.result_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        tools_row.addWidget(self.result_label)

        self.list_widget = QListWidget(self)
        self.list_widget.setAlternatingRowColors(True)
        root.addWidget(self.list_widget, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        root.addWidget(buttons)

        self.search_edit.textChanged.connect(self._refilter)
        self.list_widget.itemDoubleClicked.connect(lambda *_: self.accept())
        self.list_widget.currentItemChanged.connect(lambda *_: self._update_result_label())
        self.toggle_favorite_btn.clicked.connect(self._toggle_current_favorite)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        self._refilter("")
        self.search_edit.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _entry_keywords(self, node_type: str, descriptor) -> str:
        return " ".join(
            chunk
            for chunk in (
                str(node_type or ""),
                str(getattr(descriptor, "title", "") or ""),
                str(getattr(descriptor, "category", "") or ""),
                str(getattr(descriptor, "runtime_note", "") or ""),
            )
            if chunk
        ).lower()

    def _refilter(self, text: str) -> None:
        query = str(text or "").strip().lower()
        self.list_widget.clear()
        visible_count = 0
        sorted_entries = sorted(
            self._entries,
            key=lambda item: (
                0 if str(item[0] or "").strip() in self._favorite_node_types else 1,
                0 if str(item[0] or "").strip() in self._preferred_node_types else 1,
                self._recent_rank.get(str(item[0] or "").strip(), 10_000),
                str(getattr(item[1], "category", "") or "general"),
                str(getattr(item[1], "title", "") or item[0]),
            ),
        )
        for node_type, descriptor in sorted_entries:
            haystack = self._entry_keywords(node_type, descriptor)
            if query and query not in haystack:
                continue
            label = str(getattr(descriptor, "title", "") or node_type)
            subtitle = str(getattr(descriptor, "category", "") or "general")
            is_favorite = str(node_type or "") in self._favorite_node_types
            is_preferred = str(node_type or "") in self._preferred_node_types
            is_recent = str(node_type or "") in self._recent_rank
            item_label = f"{label}  [{node_type}]"
            if is_favorite:
                item_label = f"Fav {item_label}"
            if is_preferred:
                item_label = f"* {item_label}"
            elif is_recent:
                item_label = f"Recent {item_label}"
            item = QListWidgetItem(item_label)
            item.setData(Qt.ItemDataRole.UserRole, str(node_type))
            tooltip_prefix = ""
            if is_favorite:
                tooltip_prefix += self.tr("Тип узла в избранном.\n")
            if is_preferred:
                tooltip_prefix += self.tr("Рекомендуемое исправление или следующий шаг.\n")
            elif is_recent:
                tooltip_prefix += self.tr("Недавно использовалось.\n")
            item.setToolTip(
                tooltip_prefix
                + self.tr("Категория: {category}\n").format(category=subtitle)
                + (
                    str(getattr(descriptor, "runtime_note", "") or "").strip()
                    or self.tr("Дополнительных runtime-подсказок нет.")
                )
            )
            self.list_widget.addItem(item)
            visible_count += 1
        if visible_count > 0:
            self.list_widget.setCurrentRow(0)
        self.result_label.setText(self.tr("{count} видно").format(count=visible_count))
        self._update_result_label()

    def _update_result_label(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            self._selected_node_type = ""
            self.toggle_favorite_btn.setEnabled(False)
            self.toggle_favorite_btn.setText(self.tr("В избранное / из избранного"))
            return
        self._selected_node_type = str(item.data(Qt.ItemDataRole.UserRole) or "")
        is_favorite = self._selected_node_type in self._favorite_node_types
        self.toggle_favorite_btn.setEnabled(bool(self._selected_node_type))
        self.toggle_favorite_btn.setText(
            self.tr("Убрать из избранного") if is_favorite else self.tr("Добавить в избранное")
        )

    def _toggle_current_favorite(self) -> None:
        self._update_result_label()
        node_type = str(self._selected_node_type or "").strip()
        if not node_type:
            return
        if node_type in self._favorite_node_types:
            self._favorite_node_types.remove(node_type)
        else:
            self._favorite_node_types.add(node_type)
        self._refilter(self.search_edit.text())
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if item is not None and str(item.data(Qt.ItemDataRole.UserRole) or "") == node_type:
                self.list_widget.setCurrentRow(index)
                break

    def selected_node_type(self) -> str:
        return str(self._selected_node_type or "")

    def favorite_node_types(self) -> list[str]:
        return sorted(self._favorite_node_types)

    def accept(self) -> None:
        self._update_result_label()
        if not self._selected_node_type:
            return
        super().accept()
