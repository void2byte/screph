from __future__ import annotations

from typing import Iterable, Optional

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .snippets import MethodFlowSnippet
from .control_presentation import control_title, control_text
from .text_formatting import plain_tooltip_html


class MethodFlowSnippetDialog(QDialog):
    def __init__(
        self,
        snippets: Iterable[MethodFlowSnippet],
        *,
        recent_snippet_ids: Iterable[str] | None = None,
        title: str = "Вставить фрагмент графа обработки",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(str(title or self.tr("Вставить фрагмент графа обработки")))
        self.setModal(True)
        self.resize(620, 520)

        self._snippets = list(snippets or ())
        self._selected_snippet_id = ""
        self._recent_snippet_ids = [
            str(item or "").strip()
            for item in (recent_snippet_ids or ())
            if str(item or "").strip()
        ]
        self._recent_snippet_rank = {
            snippet_id: index for index, snippet_id in enumerate(self._recent_snippet_ids)
        }

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        root.addLayout(search_row)

        search_row.addWidget(QLabel(self.tr("Поиск"), self))
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(self.tr("Введите название, категорию или ключевое слово"))
        search_row.addWidget(self.search_edit, 1)

        self.result_label = QLabel(self)
        self.result_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self.result_label)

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
        self.list_widget.currentItemChanged.connect(lambda *_: self._update_selection())
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        self._refilter("")
        self.search_edit.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    @staticmethod
    def _keywords(snippet: MethodFlowSnippet) -> str:
        return " ".join(
            chunk
            for chunk in (
                str(snippet.snippet_id or ""),
                str(snippet.title or ""),
                control_title(snippet.snippet_id, snippet.title),
                str(snippet.category or ""),
                str(snippet.description or ""),
                " ".join(str(keyword or "") for keyword in (snippet.keywords or ())),
                str(getattr(snippet, "export_policy", "") or ""),
                str(getattr(snippet, "output_kind", "") or ""),
            )
            if chunk
        ).lower()

    def _refilter(self, text: str) -> None:
        query = str(text or "").strip().lower()
        self.list_widget.clear()
        visible_count = 0
        for snippet in sorted(
            self._snippets,
            key=lambda item: (
                0 if str(item.snippet_id or "").strip() in self._recent_snippet_rank else 1,
                self._recent_snippet_rank.get(str(item.snippet_id or "").strip(), 999),
                str(item.category or ""),
                str(item.title or item.snippet_id or ""),
            ),
        ):
            if query and query not in self._keywords(snippet):
                continue
            label = control_title(snippet.snippet_id, str(snippet.title or snippet.snippet_id or "Snippet"))
            if str(snippet.snippet_id or "").strip() in self._recent_snippet_rank:
                label = f"{label}  [Recent]"
            category = self.tr("Условия и выбор") if snippet.category == "control" else snippet.category
            item = QListWidgetItem(f"{label}  [{category}]")
            item.setData(Qt.ItemDataRole.UserRole, str(snippet.snippet_id or ""))
            tooltip_parts = [self.tr("Категория: {category}").format(category=category or "general")]
            if str(snippet.snippet_id or "").strip() in self._recent_snippet_rank:
                tooltip_parts.append(self.tr("Повышено в списке, потому что вы недавно использовали этот фрагмент."))
            tooltip_parts.append(control_text(str(snippet.description or "").strip()) or self.tr("Без описания."))
            item.setToolTip(
                plain_tooltip_html("\n".join(tooltip_parts))
            )
            self.list_widget.addItem(item)
            visible_count += 1
        if visible_count > 0:
            self.list_widget.setCurrentRow(0)
        self.result_label.setText(self.tr("{count} видно").format(count=visible_count))
        self._update_selection()

    def _update_selection(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            self._selected_snippet_id = ""
            return
        self._selected_snippet_id = str(item.data(Qt.ItemDataRole.UserRole) or "")

    def selected_snippet_id(self) -> str:
        return str(self._selected_snippet_id or "")

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "list_widget"):
            selected = self._selected_snippet_id
            self._refilter(self.search_edit.text())
            for index in range(self.list_widget.count()):
                item = self.list_widget.item(index)
                if item.data(Qt.ItemDataRole.UserRole) == selected:
                    self.list_widget.setCurrentItem(item)
                    break

    def accept(self) -> None:
        self._update_selection()
        if not self._selected_snippet_id:
            return
        super().accept()
