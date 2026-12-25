"""
Settings search widget.

A self-contained QWidget. Neither imports nor modifies project components.
Communication with the settings window goes through the ``navigate_to_target(SearchEntry)``
signal.
"""

from __future__ import annotations

import logging
from html import escape
from typing import Optional

from PySide6.QtCore import QCoreApplication, QEvent, QRect, QSize, Qt, Signal, QTimer
from PySide6.QtGui import QFont, QFontMetrics, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QLabel,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from gui.search.index import SettingsSearchIndex

logger = logging.getLogger(__name__)


# A result row: the setting on the first line, where it lives on the second.
PAGE_ROLE = Qt.ItemDataRole.UserRole + 3
MAX_VISIBLE_RESULTS = 6
RESULT_LIMIT = 30


def _plain_tooltip_html(text: str) -> str:
    safe_text = escape(str(text or ""), quote=False).replace("\n", "<br>")
    return f"<qt>{safe_text}</qt>"


class _ResultDelegate(QStyledItemDelegate):
    """Two elided lines per result.

    The search field lives in the narrow navigation column. One line of the
    form ``[page]  setting`` showed only the beginning of the page name there,
    so every result of a page looked the same.
    """

    PADDING = 4

    @staticmethod
    def _page_font(option) -> QFont:
        font = QFont(option.font)
        if font.pointSizeF() > 0:
            font.setPointSizeF(max(font.pointSizeF() - 1.0, 7.0))
        return font

    def sizeHint(self, option, index):
        title = QFontMetrics(option.font).height()
        page = QFontMetrics(self._page_font(option)).height()
        return QSize(0, title + page + 2 * self.PADDING + 1)

    def paint(self, painter, option, index):
        row = QStyleOptionViewItem(option)
        self.initStyleOption(row, index)
        title_text, row.text = row.text, ""
        widget = row.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, row, painter, widget)

        selected = bool(row.state & QStyle.StateFlag.State_Selected)
        palette = row.palette
        if selected:
            title_color = page_color = palette.color(QPalette.ColorRole.HighlightedText)
        else:
            brush = index.data(Qt.ItemDataRole.ForegroundRole)
            title_color = brush.color() if brush is not None else palette.color(QPalette.ColorRole.Text)
            page_color = palette.color(QPalette.ColorRole.PlaceholderText)
        area = row.rect.adjusted(self.PADDING + 2, self.PADDING, -self.PADDING - 2, -self.PADDING)
        title_metrics = QFontMetrics(row.font)
        page_font = self._page_font(row)
        page_metrics = QFontMetrics(page_font)
        title_rect = QRect(area.left(), area.top(), area.width(), title_metrics.height())
        page_rect = QRect(area.left(), title_rect.bottom() + 2, area.width(), page_metrics.height())

        painter.save()
        painter.setFont(row.font)
        painter.setPen(title_color)
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         title_metrics.elidedText(title_text, Qt.TextElideMode.ElideRight, area.width()))
        painter.setFont(page_font)
        painter.setPen(page_color)
        # A long path keeps both ends: the page and the section inside it.
        painter.drawText(page_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         page_metrics.elidedText(str(index.data(PAGE_ROLE) or ""),
                                                 Qt.TextElideMode.ElideMiddle, area.width()))
        painter.restore()


class SettingsSearchWidget(QWidget):
    """
    Search widget: input field + list of results.

    Signals:
        navigate_to_target(SearchEntry)  — on double click or Enter → address of the result
    """

    navigate_to_target = Signal(object)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._index: Optional[SettingsSearchIndex] = None
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(200)
        self._debounce.timeout.connect(self._do_search)
        self._setup_ui()
        self._build_index()

    # ── UI ──────────────────────────────────────────────────────────────

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # Input field
        self.search_input = QLineEdit()
        self.search_input.setObjectName("settings_search_input")
        self.search_input.setPlaceholderText(self.tr("Поиск настроек…"))
        self.search_input.setAccessibleName(self.tr("Поиск настроек"))
        self.search_input.setClearButtonEnabled(True)
        self.search_input.installEventFilter(self)
        self.search_input.textChanged.connect(self._on_text_changed)
        layout.addWidget(self.search_input)

        # List of results (hidden by default)
        self.results_list = QListWidget()
        self.results_list.setObjectName("settings_search_results")
        self.results_list.setAlternatingRowColors(True)
        self.results_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.results_list.setUniformItemSizes(True)
        self.results_list.setItemDelegate(_ResultDelegate(self.results_list))
        self.results_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results_list.installEventFilter(self)
        self.results_list.itemActivated.connect(self._on_item_activated)
        self.results_list.hide()
        layout.addWidget(self.results_list)

        # Hint (hidden by default)
        self._hint_label = QLabel()
        self._hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self._hint_label.setWordWrap(True)
        self._hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_font = QFont()
        hint_font.setPointSize(8)
        self._hint_label.setFont(hint_font)
        self._hint_label.hide()
        layout.addWidget(self._hint_label)

        self._retranslate_ui()
        self._apply_palette_styles()

    # ── Index ───────────────────────────────────────────────────────────

    def _build_index(self):
        """Builds the search index from the built-in data."""
        try:
            self._index = SettingsSearchIndex()
            logger.info("Search index: %d entries", self._index.entry_count)
        except Exception as exc:
            logger.error("Error creating the index: %s", exc)
            self._show_hint(
                self.tr("Ошибка загрузки: {error}").format(error=exc)
            )

    # ── Search ───────────────────────────────────────────────────────────

    def _on_text_changed(self, text: str):
        # Old results must not remain actionable while the new query waits.
        self.results_list.clear()
        self.results_list.hide()
        self._hint_label.hide()
        if text.strip():
            self._debounce.start()
        else:
            self._debounce.stop()

    def _do_search(self):
        self._debounce.stop()
        query = self.search_input.text().strip()
        self.results_list.clear()

        if not query:
            self.results_list.hide()
            self._hint_label.hide()
            return

        if self._index is None:
            self._show_hint(self.tr("Индекс не загружен"))
            return

        # One more than is shown tells whether the list was cut.
        results = self._index.search(query, max_results=RESULT_LIMIT + 1, shown=self._shown_text)
        cut = len(results) > RESULT_LIMIT
        results = results[:RESULT_LIMIT]

        if not results:
            self.results_list.hide()
            self._show_hint(self.tr("Ничего не найдено"))
            return

        self._hint_label.hide()
        self.results_list.show()

        for res in results:
            entry = res.entry
            display_text = " ".join(self._shown_text(entry).split())
            if len(display_text) > 80:
                display_text = display_text[:77] + "…"

            item = QListWidgetItem()
            item.setText(display_text)
            item.setData(PAGE_ROLE, entry.display_page)
            item.setData(Qt.ItemDataRole.AccessibleTextRole,
                         f"{display_text}. {entry.display_page}")
            item.setData(Qt.ItemDataRole.UserRole, entry.page_index)
            item.setData(Qt.ItemDataRole.UserRole + 1, res.score)
            item.setData(Qt.ItemDataRole.UserRole + 2, entry)

            # Hover hint
            tooltip_parts = [
                self.tr("Страница: {page}").format(page=entry.display_page),
                self.tr("Текст: {text}").format(text=entry.source_text),
            ]
            if entry.translation:
                tooltip_parts.append(f"EN: {entry.translation}")
            item.setToolTip(_plain_tooltip_html("\n".join(tooltip_parts)))

            self.results_list.addItem(item)

        self._apply_result_colors()
        self._fit_results_height()
        # Enter in the field opens the best match; arrows choose another one.
        self.results_list.setCurrentRow(0)
        self._hint_label.setText(
            self.tr("Показаны первые {count}. Уточните запрос.").format(count=len(results))
            if cut else self.tr("Найдено: {count}").format(count=len(results))
        )
        self._hint_label.show()

    @staticmethod
    def _shown_text(entry) -> str:
        """The text of the entry in the language of the interface."""
        contexts = entry.target_contexts
        return (QCoreApplication.translate(contexts[0], entry.source_text)
                if contexts else entry.source_text)

    def _fit_results_height(self) -> None:
        """Short lists stay short: the navigation below remains in view."""
        rows = min(self.results_list.count(), MAX_VISIBLE_RESULTS)
        row_height = self.results_list.sizeHintForRow(0)
        if rows <= 0 or row_height <= 0:
            return
        self.results_list.setFixedHeight(rows * row_height + 2 * self.results_list.frameWidth())

    # ── Navigation ──────────────────────────────────────────────────────

    def _on_item_activated(self, item: QListWidgetItem):
        page_index = item.data(Qt.ItemDataRole.UserRole)
        if page_index is not None and page_index >= 0:
            self.navigate_to_target.emit(item.data(Qt.ItemDataRole.UserRole + 2))

    # ── Utilities ───────────────────────────────────────────────────────

    def show_target_unavailable(self):
        self._show_hint(self.tr("Не удалось однозначно найти доступное поле в этом разделе."))

    def _show_hint(self, text: str):
        self._hint_label.setText(text)
        self._hint_label.show()

    def _retranslate_ui(self) -> None:
        self.search_input.setPlaceholderText(self.tr("Поиск настроек…"))
        self.search_input.setAccessibleName(self.tr("Поиск настроек"))
        self.results_list.setAccessibleName(self.tr("Результаты поиска настроек"))

    def _apply_palette_styles(self) -> None:
        hint_palette = self._hint_label.palette()
        hint_palette.setColor(
            self._hint_label.foregroundRole(),
            self.palette().color(QPalette.ColorRole.PlaceholderText),
        )
        self._hint_label.setPalette(hint_palette)
        self._apply_result_colors()

    def _apply_result_colors(self) -> None:
        # A label that equals or starts with the query stands out; the page
        # line of every row is drawn muted by the delegate.
        accent_color = self.palette().color(QPalette.ColorRole.Link)
        default_color = self.palette().color(QPalette.ColorRole.Text)
        score_role = Qt.ItemDataRole.UserRole + 1

        for row in range(self.results_list.count()):
            item = self.results_list.item(row)
            score = int(item.data(score_role) or 0)
            item.setForeground(accent_color if score >= 80 else default_color)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()

            if watched is self.search_input:
                if key in (Qt.Key.Key_Down, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if self._debounce.isActive():
                        self._do_search()
                if (
                    key == Qt.Key.Key_Down
                    and self.results_list.isVisible()
                    and self.results_list.count() > 0
                ):
                    if self.results_list.currentRow() < 0:
                        self.results_list.setCurrentRow(0)
                    self.results_list.setFocus()
                    return True

                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if self.results_list.isVisible() and self.results_list.count() > 0:
                        item = self.results_list.currentItem() or self.results_list.item(0)
                        if item is not None:
                            self._on_item_activated(item)
                            return True

            if watched is self.results_list:
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    item = self.results_list.currentItem()
                    if item is not None:
                        self._on_item_activated(item)
                        return True
                if key == Qt.Key.Key_Escape:
                    self.focus_search()
                    return True

        return super().eventFilter(watched, event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()
            if self.search_input.text().strip():
                self._do_search()
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
        ):
            self._apply_palette_styles()

    def focus_search(self):
        """Set focus to the input field (for a keyboard shortcut)."""
        self.search_input.setFocus()
        self.search_input.selectAll()
