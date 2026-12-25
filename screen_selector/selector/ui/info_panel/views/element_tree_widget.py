"""Qt element tree in InfoPanel.

The widget shows the element hierarchy and supports selection with Ctrl/Shift,
a context menu and a built-in visibility indicator. The eye icon is drawn by a delegate in
the right part of the name column: it takes no separate column, stays available when
the first column is narrow and passes the whole subtree set of ids to the controller.
"""

import logging
from ui_common.icon_artwork import paint as paint_icon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
)
from PySide6.QtCore import QEvent, QModelIndex, QPoint, QRect, QRectF, Signal, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPalette, QIcon
from typing import Dict, Optional, Any
from screen_selector.selector.domain.models import ScreenElement
from ui_common.keyboard_keys import command_key
from ..dataset_references import connection_label, dataset_icon, dataset_label

logger = logging.getLogger(__name__)


class _VisibilityEyeDelegate(QStyledItemDelegate):
    ICON_SIZE = 16
    HIT_SIZE = 22
    RIGHT_PADDING = 4

    def sizeHint(self, option, index: QModelIndex):
        size = super().sizeHint(option, index)
        if index.data(ElementTreeWidget.ROLE_ITEM_TYPE) != "dataset":
            subject_id = str(index.data(Qt.ItemDataRole.UserRole) or "")
            module_entry = self.parent()._module_entry_for_element(subject_id)
            size.setWidth(size.width() + self.HIT_SIZE + self.RIGHT_PADDING
                          + (18 if module_entry else 0))
        return size

    def eye_rect(self, option_rect: QRect) -> QRect:
        size = self.ICON_SIZE
        return QRect(
            option_rect.right() - self.RIGHT_PADDING - size,
            option_rect.center().y() - size // 2,
            size,
            size,
        )

    def hit_rect(self, option_rect: QRect) -> QRect:
        size = self.HIT_SIZE
        return QRect(
            option_rect.right() - self.RIGHT_PADDING - size,
            option_rect.center().y() - size // 2,
            size,
            size,
        )

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        if index.column() != ElementTreeWidget.COL_NAME:
            super().paint(painter, option, index)
            return
        if index.data(ElementTreeWidget.ROLE_ITEM_TYPE) == "dataset":
            super().paint(painter, option, index)
            return
        if option.rect.width() < self.HIT_SIZE + 4:
            super().paint(painter, option, index)
            return

        tree = self.parent()
        element_id = str(index.data(Qt.ItemDataRole.UserRole) or "")
        hidden = bool(
            element_id
            and getattr(tree, "_is_subject_hidden", lambda _id: False)(element_id)
        )
        hover_id = str(getattr(tree, "_hover_eye_element_id", "") or "")
        hovered = bool(element_id and element_id == hover_id)
        module_entry = (
            getattr(tree, "_module_entry_for_element", lambda _id: None)(element_id)
            if element_id
            else None
        )
        # Keep the full row background/focus, but reserve text space for the
        # controls instead of painting the eye over the last characters.
        paint_option = QStyleOptionViewItem(option)
        self.initStyleOption(paint_option, index)
        style = paint_option.widget.style() if paint_option.widget else QApplication.style()
        text_rect = style.subElementRect(
            QStyle.SubElement.SE_ItemViewItemText, paint_option, paint_option.widget
        )
        reserved = self.HIT_SIZE + self.RIGHT_PADDING + (18 if module_entry else 0)
        paint_option.text = paint_option.fontMetrics.elidedText(
            paint_option.text, Qt.TextElideMode.ElideRight,
            max(0, text_rect.width() - reserved),
        )
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, paint_option, painter, paint_option.widget)
        if module_entry:
            self._draw_module_badge(
                painter,
                self._module_badge_rect(option.rect),
                option.palette,
                freshness=str(module_entry.get("freshness") or ""),
                selected=bool(option.state & QStyle.StateFlag.State_Selected),
                enabled=bool(option.state & QStyle.StateFlag.State_Enabled),
            )

        self._draw_eye(
            painter,
            self.eye_rect(option.rect),
            option.palette,
            visible=not hidden,
            hovered=hovered,
            selected=bool(option.state & QStyle.StateFlag.State_Selected),
            enabled=bool(option.state & QStyle.StateFlag.State_Enabled),
        )

    def _module_badge_rect(self, option_rect: QRect) -> QRect:
        eye = self.eye_rect(option_rect)
        size = 14
        return QRect(
            eye.left() - size - 4,
            option_rect.center().y() - size // 2,
            size,
            size,
        )

    def _draw_module_badge(
        self,
        painter: QPainter,
        rect: QRect,
        palette: QPalette,
        *,
        freshness: str,
        selected: bool,
        enabled: bool = True,
    ) -> None:
        status = str(freshness or "").lower()
        if status == "fresh":
            glyph, semantic = "module_ok", "success"
        elif status == "stale":
            glyph, semantic = "module_stale", "warning"
        elif status in {"missing_file", "invalid_json", "schema_invalid", "orphaned"}:
            glyph, semantic = "module_error", "danger"
        else:
            glyph, semantic = "module", ""
        mode = (QIcon.Mode.Disabled if not enabled else
                QIcon.Mode.Selected if selected else QIcon.Mode.Normal)
        paint_icon(painter, QRectF(rect), glyph, palette, mode, semantic)

    def _draw_eye(
        self,
        painter: QPainter,
        rect: QRect,
        palette: QPalette,
        *,
        visible: bool,
        hovered: bool,
        selected: bool,
        enabled: bool = True,
    ) -> None:
        mode = (QIcon.Mode.Disabled if not enabled else
                QIcon.Mode.Selected if selected else
                QIcon.Mode.Active if hovered else QIcon.Mode.Normal)
        paint_icon(painter, QRectF(rect), "eye" if visible else "eye_off", palette, mode)


class ElementTreeWidget(QTreeWidget):
    filter_counts_changed = Signal(int, int)
    dataset_selected = Signal(str)
    item_selected = Signal(str)
    feature_clicked = Signal(str)
    selection_set_requested = Signal(object)
    element_visibility_toggled = Signal(str, bool)
    feature_visibility_toggled = Signal(str, bool)
    context_menu_requested = Signal(str, object, object)

    COL_NAME = 0
    COL_ID = 1
    ROLE_ITEM_TYPE = Qt.ItemDataRole.UserRole + 1
    ROLE_SEARCH_TEXT = Qt.ItemDataRole.UserRole + 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.element_item_map: Dict[str, QTreeWidgetItem] = {}
        self._hidden_element_ids: set[str] = set()
        self._hidden_feature_ids: set[str] = set()
        self._tree_module_statuses: Dict[str, Dict[str, Any]] = {}
        self._hover_eye_element_id: str | None = None
        self._pressed_eye_element_id: str | None = None
        self._stored_expanded_element_ids: set[str] | None = None
        self._filter_text = ""
        self._filter_expanded_ids: set[str] | None = None
        self._filter_counts = (0, 0)
        self._has_sized_columns = False
        self._user_sized_columns = False
        # What the rows currently display; equal input skips a rebuild.
        self._shown_content_signature = None
        self._default_name_width = 150
        self._eye_delegate = _VisibilityEyeDelegate(self)
        self._init_ui()

    def _init_ui(self):
        self.setObjectName("info_panel_element_tree")
        self.setColumnCount(2)
        self.retranslate_ui()
        self.setColumnWidth(self.COL_NAME, 150)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(self.COL_ID, QHeaderView.ResizeMode.Interactive)
        self.setSortingEnabled(True)
        self.sortByColumn(self.COL_NAME, Qt.SortOrder.AscendingOrder)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setItemDelegateForColumn(self.COL_NAME, self._eye_delegate)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.viewport().installEventFilter(self)
        self.itemClicked.connect(self._on_item_clicked)
        self.customContextMenuRequested.connect(self._on_context_menu_requested)
        header.sectionResized.connect(self._on_header_section_resized)

    def retranslate_ui(self) -> None:
        self.setHeaderLabels([self.tr("Имя элемента"), "ID"])
        self.setAccessibleName(self.tr("Дерево элементов и признаков"))
        self.setAccessibleDescription(self.tr(
            "Стрелки выбирают объект. Ctrl и Shift изменяют групповой выбор. "
            "Alt+V скрывает или показывает текущий объект."
        ))
        self.setToolTip(self.accessibleDescription())
        for item, reference, connection in getattr(self, "_dataset_rows", ()):
            item.setText(self.COL_NAME, dataset_label(reference))
            item.setText(self.COL_ID, connection_label(connection))
            item.setToolTip(self.COL_NAME, f"{dataset_label(reference)}\n{connection_label(connection)}")

    def clear(self) -> None:
        self._dataset_rows = []
        # Rows are gone; the next update_tree must build them again.
        self._shown_content_signature = None
        super().clear()

    def _on_item_clicked(self, item: QTreeWidgetItem, column: int):
        self._request_item_selection(item, QApplication.keyboardModifiers())

    def _request_item_selection(self, item: QTreeWidgetItem, modifiers) -> None:
        item_type = item.data(self.COL_NAME, self.ROLE_ITEM_TYPE)
        if item_type == "dataset":
            self.dataset_selected.emit(item.data(self.COL_NAME, Qt.ItemDataRole.UserRole))
            return
        item_id = self._subject_id_for_item(item)
        if item_id:
            extended = bool(
                modifiers
                & (
                    Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.ShiftModifier
                )
            )
            self.selection_set_requested.emit(
                {
                    "element_ids": (
                        self.selected_subject_ids("element") if extended else []
                    ),
                    "feature_ids": (
                        self.selected_subject_ids("feature") if extended else []
                    ),
                    "subjects": self.selected_subject_refs() if extended else [],
                    "anchor_kind": (
                        "feature" if item_type == "feature" else "element"
                    ),
                    "anchor_id": item_id,
                }
            )
            if extended:
                return   # opening the frame of the last row would leave only that row selected
            if item_type == "feature":
                logger.debug(f"ElementTreeWidget: Click on feature ID {item_id}")
                self.feature_clicked.emit(item_id)
            else:
                logger.debug(f"ElementTreeWidget: Click on element ID {item_id}")
                self.item_selected.emit(item_id)
        else:
            logger.warning("ElementTreeWidget: Click on a tree element without an ID.")

    def keyPressEvent(self, event) -> None:
        key, modifiers = command_key(event), event.modifiers()
        if key == Qt.Key.Key_V and modifiers == Qt.KeyboardModifier.AltModifier:
            subject_id = self._subject_id_for_item(self.currentItem())
            if subject_id:
                self._toggle_visibility_for_element_id(subject_id)
            event.accept()
            return
        super().keyPressEvent(event)
        if key in {Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home,
                   Qt.Key.Key_End, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
                   Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            # Ctrl+arrows move the focus only, just as Qt's view does.
            focus_only = bool(modifiers & Qt.KeyboardModifier.ControlModifier) and key not in {
                Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter,
            }
            if self.currentItem() is not None and not focus_only:
                self._request_item_selection(self.currentItem(), modifiers)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.viewport():
            if event.type() == QEvent.Type.Resize:
                self._fill_default_name_column()
            elif event.type() == QEvent.Type.MouseMove:
                self._set_hover_eye_element_id(
                    self._eye_element_id_at(event.position().toPoint())
                )
            elif event.type() == QEvent.Type.Leave:
                self._set_hover_eye_element_id(None)
                self._pressed_eye_element_id = None
            elif event.type() == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    element_id = self._eye_element_id_at(event.position().toPoint())
                    if element_id:
                        self._pressed_eye_element_id = element_id
                        event.accept()
                        return True
            elif event.type() == QEvent.Type.MouseButtonRelease:
                if event.button() == Qt.MouseButton.LeftButton:
                    element_id = self._eye_element_id_at(event.position().toPoint())
                    if element_id and element_id == self._pressed_eye_element_id:
                        self._pressed_eye_element_id = None
                        self._toggle_visibility_for_element_id(element_id)
                        event.accept()
                        return True
                    self._pressed_eye_element_id = None
        return super().eventFilter(obj, event)

    def _eye_element_id_at(self, viewport_pos: QPoint) -> str | None:
        index = self.indexAt(viewport_pos)
        if not index.isValid() or index.column() != self.COL_NAME:
            return None
        if index.data(self.ROLE_ITEM_TYPE) == "dataset":
            return None
        rect = self.visualRect(index)
        if not self._eye_delegate.hit_rect(rect).contains(viewport_pos):
            return None
        element_id = str(index.data(Qt.ItemDataRole.UserRole) or "")
        return element_id or None

    def _set_hover_eye_element_id(self, element_id: str | None) -> None:
        if element_id == self._hover_eye_element_id:
            return
        previous_id = self._hover_eye_element_id
        self._hover_eye_element_id = element_id
        for changed_id in (previous_id, element_id):
            if changed_id and changed_id in self.element_item_map:
                self.viewport().update(
                    self.visualItemRect(self.element_item_map[changed_id])
                )

    def _is_subject_hidden(self, subject_id: str) -> bool:
        resolved_id = str(subject_id or "")
        item = self.element_item_map.get(resolved_id)
        if item is not None and item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) == "feature":
            return resolved_id in self._hidden_feature_ids
        return resolved_id in self._hidden_element_ids

    def _module_entry_for_element(self, element_id: str) -> Dict[str, Any] | None:
        entry = self._tree_module_statuses.get(str(element_id or ""))
        return dict(entry) if isinstance(entry, dict) else None

    def _toggle_visibility_for_element_id(self, element_id: str) -> None:
        item = self.element_item_map.get(str(element_id or ""))
        if item is None:
            logger.error(
                "ElementTreeWidget: cannot toggle visibility; item is missing: %s",
                element_id,
            )
            return
        if item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) == "feature":
            next_visible = element_id in self._hidden_feature_ids
            logger.debug(
                "ElementTreeWidget: toggle visibility for feature %s -> %s",
                element_id,
                next_visible,
            )
            self.feature_visibility_toggled.emit(element_id, next_visible)
            return
        next_visible = element_id in self._hidden_element_ids
        logger.debug(
            "ElementTreeWidget: toggle visibility for element %s -> %s",
            element_id,
            next_visible,
        )
        self.element_visibility_toggled.emit(element_id, next_visible)

    def _on_context_menu_requested(self, pos: QPoint) -> None:
        item = self.itemAt(pos)
        if item is None or item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) == "dataset":
            return
        item_id = self._subject_id_for_item(item)
        if not item_id:
            logger.error(
                "ElementTreeWidget: context menu requested for item without ID."
            )
            return
        if not item.isSelected():
            self.clearSelection()
            item.setSelected(True)
            self.setCurrentItem(item)

        selected_ids = [subject["id"] for subject in self.selected_subject_refs()]
        if item_id not in selected_ids:
            selected_ids = [item_id]

        self.context_menu_requested.emit(
            item_id, selected_ids, self.mapToGlobal(pos)
        )

    def selected_element_ids(self) -> list[str]:
        return self.selected_subject_ids("element")

    def selected_subject_ids(self, item_type: str) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for item in self._selected_items():
            current_type = str(
                item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) or "element"
            )
            if current_type != str(item_type or "element"):
                continue
            element_id = self._subject_id_for_item(item)
            if element_id and element_id not in seen:
                seen.add(element_id)
                result.append(element_id)
        return result

    def _selected_items(self) -> list[QTreeWidgetItem]:
        # selectedItems() excludes hidden rows. Filtering must keep the shared
        # SelectionSet projection, including subjects outside the search result.
        return [self.itemFromIndex(index) for index in self.selectionModel().selectedRows(self.COL_NAME)]

    def set_filter_text(self, text: str) -> None:
        """Filter this presentation without issuing a Selector selection intent."""
        next_text = str(text or "").strip().casefold()
        if next_text == self._filter_text:
            return
        if next_text and not self._filter_text:
            self._filter_expanded_ids = set(self.expanded_element_ids())
        self._filter_text = next_text
        self._apply_filter()

    def filter_counts(self) -> tuple[int, int]:
        return self._filter_counts

    def _all_items(self) -> list[QTreeWidgetItem]:
        result = []
        stack = [self.topLevelItem(index) for index in range(self.topLevelItemCount() - 1, -1, -1)]
        while stack:
            item = stack.pop()
            result.append(item)
            stack.extend(item.child(index) for index in range(item.childCount() - 1, -1, -1))
        return result

    def _apply_filter(self) -> None:
        items = self._all_items()
        was_blocked = self.blockSignals(True)
        try:
            matched = 0
            included: set[int] = set()
            terms = self._filter_text.split()
            for item in items:
                text = " ".join((item.text(self.COL_NAME), item.text(self.COL_ID),
                                 str(item.data(self.COL_NAME, Qt.ItemDataRole.UserRole) or ""),
                                 str(item.data(self.COL_NAME, self.ROLE_SEARCH_TEXT) or ""))).casefold()
                matches = all(term in text for term in terms)
                if matches:
                    matched += 1
                    ancestor = item
                    while ancestor is not None and id(ancestor) not in included:
                        included.add(id(ancestor))
                        ancestor = ancestor.parent()
            for item in items:
                item.setHidden(bool(terms) and id(item) not in included)
            if terms:
                for item in items:
                    if id(item) in included and item.childCount():
                        item.setExpanded(True)
            elif self._filter_expanded_ids is not None:
                for subject_id, item in self.element_item_map.items():
                    item.setExpanded(subject_id in self._filter_expanded_ids)
                self._filter_expanded_ids = None
            self._filter_counts = (matched, len(items))
        finally:
            self.blockSignals(was_blocked)
        self.filter_counts_changed.emit(*self._filter_counts)

    def update_tree(
        self,
        elements_data: Dict[str, Any],
        current_selected_id: Optional[str],
        hidden_element_ids: Optional[set[str]] = None,
        hidden_feature_ids: Optional[set[str]] = None,
        tree_module_statuses: Optional[Dict[str, Dict[str, Any]]] = None,
        features_data: Optional[Dict[str, Any]] = None,
        feature_statuses: Optional[Dict[str, Any]] = None,
        datasets: dict | None = None,
        dataset_connections: tuple = (),
    ):
        """Updates the element tree and builds the hierarchy by parent_id/children_ids.
        elements_data: Dictionary where the key is the element ID and the value is a ScreenElement object or a dict.
        """
        rows = [
            self._element_row(element_id, element_obj)
            for element_id, element_obj in elements_data.items()
        ]
        signature = self._content_signature(
            rows,
            hidden_element_ids,
            hidden_feature_ids,
            tree_module_statuses,
            features_data,
            feature_statuses,
            datasets,
            dataset_connections,
        )
        if self.element_item_map and signature == self._shown_content_signature:
            # Nothing the rows show has changed (a geometry edit, a refresh of
            # an unchanged document): rebuilding thousands of items would only
            # restore the same tree. Follow the active subject only.
            self._follow_current_subject(current_selected_id)
            return
        expanded_ids = set(self.expanded_element_ids())
        if not self.element_item_map and self._stored_expanded_element_ids is not None:
            expanded_ids = set(self._stored_expanded_element_ids)
        previous_current_id = self._subject_id_for_item(self.currentItem())
        selected_ids = [self._subject_id_for_item(item) for item in self._selected_items()]
        scroll_position = (self.horizontalScrollBar().value(), self.verticalScrollBar().value())
        self._hidden_element_ids = {str(item) for item in (hidden_element_ids or set())}
        self._hidden_feature_ids = {
            str(item) for item in (hidden_feature_ids or set())
        }
        self._tree_module_statuses = {
            str(element_id): dict(entry)
            for element_id, entry in (tree_module_statuses or {}).items()
            if element_id and isinstance(entry, dict)
        }
        was_blocked = self.blockSignals(True)
        was_sorting = self.isSortingEnabled()
        self.setSortingEnabled(False)
        self.clear()
        self.element_item_map.clear()
        self._shown_content_signature = signature

        # First phase: create a QTreeWidgetItem for each element without adding it to the tree
        temp_items: Dict[str, QTreeWidgetItem] = {}
        parents_map: Dict[str, Optional[str]] = {}

        for actual_id, label_text, parent_id, search_text in rows:
            hidden = actual_id in self._hidden_element_ids
            module_entry = self._tree_module_statuses.get(actual_id)
            item = QTreeWidgetItem([label_text, actual_id])
            item.setData(self.COL_NAME, self.ROLE_SEARCH_TEXT, search_text)
            item.setData(self.COL_NAME, Qt.ItemDataRole.UserRole, actual_id)
            item.setData(self.COL_NAME, Qt.ItemDataRole.AccessibleTextRole, label_text)
            item.setData(
                self.COL_NAME,
                Qt.ItemDataRole.AccessibleDescriptionRole,
                (
                    self.tr(
                        "Элемент скрыт на canvas. Глазик справа показывает элемент и его дерево."
                    )
                    if hidden
                    else self.tr(
                        "Элемент виден на canvas. Глазик справа скрывает элемент и его дерево."
                    )
                ),
            )
            item.setToolTip(
                self.COL_NAME,
                f"{label_text}\n{actual_id}\n" + self._item_tooltip(hidden=hidden, module_entry=module_entry),
            )
            item.setToolTip(self.COL_ID, actual_id)
            if hidden:
                dim_brush = QBrush(QColor("#8A93A3"))
                item.setForeground(self.COL_NAME, dim_brush)
                item.setForeground(self.COL_ID, dim_brush)
            temp_items[actual_id] = item
            parents_map[actual_id] = str(parent_id) if parent_id else None

        # Second phase: attach to parents or add as top-level items
        for actual_id, item in temp_items.items():
            parent_id = parents_map.get(actual_id)
            if parent_id and parent_id in temp_items:
                temp_items[parent_id].addChild(item)
            else:
                self.addTopLevelItem(item)
            self.element_item_map[actual_id] = item
            if actual_id in expanded_ids:
                item.setExpanded(True)

        # Third phase: add features
        if features_data:
            statuses = dict(feature_statuses or {})
            for feature_id, feature_obj in features_data.items():
                owner_id = str(getattr(feature_obj, "owner_element_id", "") or "")
                feature_key = str(feature_id)
                display_name = self._feature_display_name(feature_key, feature_obj)
                label_text = f"🌟 {display_name}"
                visible_id = self._feature_visible_id(feature_key, feature_obj)
                if owner_id and owner_id in self.element_item_map:
                    feature_item = self._feature_item(
                        feature_id=feature_key,
                        label_text=label_text,
                        visible_id=visible_id,
                        hidden=feature_key in self._hidden_feature_ids,
                        status=statuses.get(feature_key),
                    )
                    self.element_item_map[owner_id].addChild(feature_item)
                    self.element_item_map[feature_key] = feature_item

                else:
                    feature_item = self._feature_item(
                        feature_id=feature_key,
                        label_text=label_text,
                        visible_id=visible_id,
                        hidden=feature_key in self._hidden_feature_ids,
                        status=statuses.get(feature_key),
                    )
                    self.addTopLevelItem(feature_item)
                    self.element_item_map[feature_key] = feature_item
                feature_item.setData(self.COL_NAME, self.ROLE_SEARCH_TEXT,
                                     _element_value(feature_obj, "description_human"))

        for connection in dataset_connections:
            parent = self.element_item_map.get(connection.subject_id)
            if parent is None:
                continue
            reference = datasets[connection.dataset_key]
            item = QTreeWidgetItem([dataset_label(reference), connection_label(connection)])
            item.setData(self.COL_NAME, self.ROLE_ITEM_TYPE, "dataset")
            item.setData(self.COL_NAME, Qt.ItemDataRole.UserRole, reference.key)
            item.setIcon(self.COL_NAME, dataset_icon(reference.dataset_id or reference.key))
            item.setToolTip(self.COL_NAME, f"{dataset_label(reference)}\n{connection_label(connection)}")
            parent.addChild(item)
            self._dataset_rows.append((item, reference, connection))
        self.setSortingEnabled(was_sorting)
        for subject_id, item in self.element_item_map.items():
            item.setExpanded(subject_id in expanded_ids)

        # Keep the active subject and the group projection distinct. The owner
        # can replace this display afterward with its current SelectionSet.
        if current_selected_id and current_selected_id in self.element_item_map:
            self.setCurrentItem(self.element_item_map[current_selected_id])
        if selected_ids:
            self.clearSelection()
            for subject_id in selected_ids:
                item = self.element_item_map.get(subject_id)
                if item is not None:
                    item.setSelected(True)
        self._apply_filter()
        if not self._has_sized_columns and self.topLevelItemCount():
            header = self.header()
            header_was_blocked = header.blockSignals(True)
            try:
                self.resizeColumnToContents(self.COL_NAME)
                self.resizeColumnToContents(self.COL_ID)
                self._default_name_width = self.columnWidth(self.COL_NAME)
            finally:
                header.blockSignals(header_was_blocked)
            self._has_sized_columns = True
        self._fill_default_name_column()
        self.doItemsLayout()
        if (current_selected_id in self.element_item_map
                and current_selected_id != previous_current_id):
            self.scrollToItem(self.element_item_map[current_selected_id], QTreeWidget.ScrollHint.EnsureVisible)
        else:
            self.horizontalScrollBar().setValue(scroll_position[0])
            self.verticalScrollBar().setValue(scroll_position[1])
        self.blockSignals(was_blocked)
        self._apply_frame_markup_highlight()
        self.filter_counts_changed.emit(*self._filter_counts)

        logger.debug(
            f"ElementTreeWidget: Tree updated, {len(elements_data)} elements (hierarchy built)."
        )

    def _element_row(self, element_id: str, element_obj: Any) -> tuple:
        """(id, label, parent id, search text) of one element row."""
        if isinstance(element_obj, ScreenElement):
            label_text = (
                element_obj.name
                if element_obj.name
                else self.tr("Элемент (ID: {id}...)").format(
                    id=element_id[:4]
                )
            )
            actual_id = element_obj.id or element_id
            parent_id = element_obj.parent_id
        elif isinstance(element_obj, dict):
            label_text = (
                element_obj.get("name")
                or self.tr("Элемент (ID: {id}...)").format(id=element_id[:4])
            )
            actual_id = element_obj.get("id", element_id)
            parent_id = element_obj.get("parent_id")
        else:
            label_text = self.tr("Элемент (ID: {id}...)").format(
                id=element_id[:4]
            )
            actual_id = element_id
            parent_id = None
        type_label = _element_type_label(element_obj)
        if type_label and type_label != "generic":
            label_text = f"{label_text} · {type_label}"
        search_text = " ".join(
            _element_value(element_obj, key) for key in ("description_human", "annotation")
        )
        return str(actual_id), label_text, parent_id, search_text

    def _content_signature(
        self,
        rows,
        hidden_element_ids,
        hidden_feature_ids,
        tree_module_statuses,
        features_data,
        feature_statuses,
        datasets,
        dataset_connections,
    ) -> tuple:
        """Everything the rows display, in display order; geometry is not shown."""
        statuses = dict(feature_statuses or {})
        features = []
        for feature_id, feature_obj in (features_data or {}).items():
            feature_key = str(feature_id)
            status = statuses.get(feature_key)
            features.append((
                feature_key,
                str(getattr(feature_obj, "owner_element_id", "") or ""),
                self._feature_display_name(feature_key, feature_obj),
                self._feature_visible_id(feature_key, feature_obj),
                _element_value(feature_obj, "description_human"),
                str(getattr(status, "status", "") or (status.get("status", "") if isinstance(status, dict) else "")),
                getattr(status, "issue_count", 0) or (status.get("issue_count", 0) if isinstance(status, dict) else 0),
                str(getattr(status, "top_issue_code", "") or (status.get("top_issue_code", "") if isinstance(status, dict) else "")),
            ))
        connections = []
        for connection in dataset_connections or ():
            reference = (datasets or {}).get(connection.dataset_key)
            connections.append((
                str(connection.subject_id),
                str(connection.dataset_key),
                dataset_label(reference) if reference is not None else "",
                connection_label(connection),
                str(getattr(reference, "dataset_id", "") or ""),
            ))
        return (
            tuple((actual_id, label, str(parent_id or ""), search) for actual_id, label, parent_id, search in rows),
            frozenset(str(item) for item in (hidden_element_ids or ())),
            frozenset(str(item) for item in (hidden_feature_ids or ())),
            tuple(sorted(
                (str(key), tuple(sorted((str(k), str(v)) for k, v in dict(entry).items())))
                for key, entry in (tree_module_statuses or {}).items()
                if key and isinstance(entry, dict)
            )),
            tuple(features),
            tuple(connections),
        )

    def _follow_current_subject(self, current_selected_id: Optional[str]) -> None:
        item = self.element_item_map.get(str(current_selected_id or ""))
        if item is None or item is self.currentItem():
            return
        was_blocked = self.blockSignals(True)
        try:
            self.setCurrentItem(item)
        finally:
            self.blockSignals(was_blocked)
        self.scrollToItem(item, QTreeWidget.ScrollHint.EnsureVisible)

    def expanded_element_ids(self) -> tuple[str, ...]:
        if self._filter_expanded_ids is not None:
            return tuple(sorted(self._filter_expanded_ids))
        expanded: list[str] = []
        for element_id, item in self.element_item_map.items():
            if item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) == "feature":
                continue
            if item.isExpanded():
                expanded.append(element_id)
        return tuple(sorted(expanded))

    def set_expanded_element_ids(self, element_ids: object) -> None:
        self._stored_expanded_element_ids = {
            str(item)
            for item in (element_ids or ())
            if str(item or "").strip()
        }
        if self._filter_text:
            self._filter_expanded_ids = set(self._stored_expanded_element_ids)
        was_blocked = self.blockSignals(True)
        try:
            for element_id, item in self.element_item_map.items():
                if item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) == "feature":
                    continue
                item.setExpanded(element_id in self._stored_expanded_element_ids)
        finally:
            self.blockSignals(was_blocked)
        if self._filter_text:
            self._apply_filter()

    def column_widths(self) -> tuple[int, ...]:
        # Automatic filling is a default layout, not a saved user preference.
        if not self._user_sized_columns:
            return ()
        return tuple(int(self.columnWidth(index)) for index in range(self.columnCount()))

    def _on_header_section_resized(self, _index: int, _old: int, _new: int) -> None:
        self._user_sized_columns = True
        self._has_sized_columns = True

    def _fill_default_name_column(self) -> None:
        if self._user_sized_columns:
            return
        next_width = max(self._default_name_width,
                         self.viewport().width() - self.columnWidth(self.COL_ID))
        header = self.header()
        was_blocked = header.blockSignals(True)
        try:
            self.setColumnWidth(self.COL_NAME, next_width)
        finally:
            header.blockSignals(was_blocked)

    def set_column_widths(self, widths: object) -> None:
        if not isinstance(widths, (list, tuple)):
            return
        for index, width in enumerate(widths[: self.columnCount()]):
            try:
                next_width = int(width)
            except Exception:
                continue
            if next_width > 0:
                self._user_sized_columns = True
                self.setColumnWidth(index, next_width)
                self._has_sized_columns = True

    def _item_tooltip(
        self,
        *,
        hidden: bool,
        module_entry: Dict[str, Any] | None,
    ) -> str:
        lines = [
            self.tr("Показать элемент и его дерево")
            if hidden
            else self.tr("Скрыть элемент и его дерево")
        ]
        if module_entry:
            freshness = str(module_entry.get("freshness") or "unknown")
            class_name = str(module_entry.get("class_name") or "")
            module_ref = str(module_entry.get("module_json_ref") or "")
            lines.append("")
            lines.append(self.tr("Модуль: {freshness}").format(freshness=freshness))
            if class_name:
                lines.append(self.tr("Класс: {class_name}").format(class_name=class_name))
            if module_ref:
                lines.append(self.tr("JSON: {module_ref}").format(module_ref=module_ref))
        return "\n".join(lines)

    def selected_subject_refs(self) -> list[dict[str, str]]:
        result: list[dict[str, str]] = []
        for item in self._selected_items():
            subject_id = self._subject_id_for_item(item)
            if not subject_id:
                continue
            subject_kind = str(
                item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) or "element"
            )
            result.append({"kind": subject_kind, "id": subject_id})
        return result

    # Translucent so it reads on light and dark palettes; selection still
    # draws above it and keeps its own meaning.
    FRAME_MARKUP_BACKGROUND = QColor(236, 72, 153, 56)

    @property
    def frame_markup_ids(self) -> frozenset[str]:
        return getattr(self, "_frame_markup_ids", frozenset())

    def set_frame_markup_highlight(self, subject_ids) -> None:
        """Mark element/feature rows of the current timeline frame.

        A view aid only: selection, current item and signals are unchanged.
        """
        identifiers = frozenset(str(value) for value in subject_ids or () if value)
        if identifiers == self.frame_markup_ids:
            return
        self._frame_markup_ids = identifiers
        self._apply_frame_markup_highlight()

    def _apply_frame_markup_highlight(self) -> None:
        marked = self.frame_markup_ids
        previous = getattr(self, "_frame_markup_items", {})
        brush = QBrush(self.FRAME_MARKUP_BACKGROUND)
        current = {}
        for subject_id in marked:
            item = self.element_item_map.get(subject_id)
            if item is not None:
                current[subject_id] = item
        for subject_id, item in previous.items():
            if current.get(subject_id) is not item:
                try:
                    for column in range(self.columnCount()):
                        item.setBackground(column, QBrush())
                except RuntimeError:
                    pass  # The item belonged to a replaced tree generation.
        for item in current.values():
            for column in range(self.columnCount()):
                item.setBackground(column, brush)
        self._frame_markup_items = current

    def set_selection_set_display(
        self,
        *,
        element_ids: object = (),
        feature_ids: object = (),
    ) -> None:
        """Project the shared SelectionSet without emitting a tree command."""

        requested = {
            *(str(value or "").strip() for value in element_ids or ()),
            *(str(value or "").strip() for value in feature_ids or ()),
        }
        requested.discard("")
        was_blocked = self.blockSignals(True)
        try:
            self.clearSelection()
            for subject_id in requested:
                item = self.element_item_map.get(subject_id)
                if item is not None:
                    item.setSelected(True)
        finally:
            self.blockSignals(was_blocked)

    def _subject_id_for_item(self, item: QTreeWidgetItem | None) -> str:
        if item is None or item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) == "dataset":
            return ""
        value = item.data(self.COL_NAME, Qt.ItemDataRole.UserRole)
        return str(value or item.text(self.COL_ID) or "")

    def _feature_item(
        self,
        *,
        feature_id: str,
        label_text: str,
        visible_id: str,
        hidden: bool,
        status: object | None,
    ) -> QTreeWidgetItem:
        status_value = str(
            getattr(status, "status", "")
            or (status.get("status", "") if isinstance(status, dict) else "")
            or "ok"
        )
        issue_count = int(
            getattr(status, "issue_count", 0)
            or (status.get("issue_count", 0) if isinstance(status, dict) else 0)
        )
        top_issue_code = str(
            getattr(status, "top_issue_code", "")
            or (
                status.get("top_issue_code", "")
                if isinstance(status, dict)
                else ""
            )
        )
        if status_value == "error":
            label_text = f"{label_text} [error]"
        elif status_value == "warning":
            label_text = f"{label_text} [warning]"
        feature_item = QTreeWidgetItem([label_text, visible_id])
        feature_item.setData(self.COL_NAME, Qt.ItemDataRole.UserRole, feature_id)
        feature_item.setData(self.COL_NAME, self.ROLE_ITEM_TYPE, "feature")
        feature_item.setData(self.COL_NAME, Qt.ItemDataRole.AccessibleTextRole, label_text)
        feature_item.setToolTip(self.COL_ID, feature_id)
        feature_item.setToolTip(
            self.COL_NAME,
            "\n".join(
                item
                for item in (
                    self.tr("Признак скрыт на canvas")
                    if hidden
                    else self.tr("Признак элемента"),
                    self.tr("Проблем: {count}").format(count=issue_count)
                    if issue_count
                    else "",
                    self.tr("Код: {code}").format(code=top_issue_code)
                    if top_issue_code
                    else "",
                )
                if item
            ),
        )
        feature_item.setData(self.COL_NAME, Qt.ItemDataRole.AccessibleDescriptionRole,
                             feature_item.toolTip(self.COL_NAME))

        feature_font = feature_item.font(self.COL_NAME)
        feature_font.setItalic(True)
        feature_item.setFont(self.COL_NAME, feature_font)
        color = (
            QColor("#8A93A3")
            if hidden
            else QColor("#DC2626")
            if status_value == "error"
            else QColor("#D97706")
            if status_value == "warning"
            else QColor("#64748B")
        )
        feature_item.setForeground(self.COL_NAME, QBrush(color))
        feature_item.setForeground(self.COL_ID, QBrush(color))
        return feature_item

    @staticmethod
    def _feature_display_name(feature_id: str, feature_obj: object) -> str:
        return str(
            getattr(feature_obj, "display_name", "")
            or getattr(feature_obj, "name", "")
            or feature_id
        )

    @staticmethod
    def _feature_visible_id(feature_id: str, feature_obj: object) -> str:
        return str(getattr(feature_obj, "display_id", "") or feature_id)

    def select_item_in_tree(self, element_id: Optional[str], emit_signal: bool = True):
        """Selects an element in the tree. If emit_signal=True, sends the item_selected signal."""
        was_blocked = self.blockSignals(True)
        selected_item = None
        if element_id and element_id in self.element_item_map:
            item_to_select = self.element_item_map[element_id]
            selected_item = item_to_select
            self.setCurrentItem(item_to_select)
            self.scrollToItem(item_to_select, QTreeWidget.ScrollHint.EnsureVisible)
            logger.debug(f"ElementTreeWidget: Element {element_id} selected in the tree.")
        elif element_id is None:
            self.setCurrentItem(None)
            logger.debug("ElementTreeWidget: Selection in the tree cleared.")
        else:
            self.setCurrentItem(None)
            logger.warning(
                f"ElementTreeWidget: Element {element_id} not found in the tree for selection."
            )
        self.blockSignals(was_blocked)
        if emit_signal:
            if selected_item is not None:
                if selected_item.data(self.COL_NAME, self.ROLE_ITEM_TYPE) == "feature":
                    self.feature_clicked.emit(element_id)
                else:
                    self.item_selected.emit(element_id)
            else:
                self.item_selected.emit(None)


def _element_type_label(element: Any) -> str:
    type_catalog_id = _element_value(element, "type_catalog_id")
    type_id = _element_value(element, "type_id")
    if type_catalog_id and type_id:
        return f"{type_catalog_id}:{type_id}"
    element_type = _element_value(element, "element_type")
    return element_type or "generic"


def _element_value(element: Any, key: str) -> str:
    if isinstance(element, ScreenElement):
        raw = getattr(element, key, "")
    elif isinstance(element, dict):
        raw = element.get(key, "")
    else:
        raw = getattr(element, key, "")
    raw = getattr(raw, "value", raw)
    return str(raw or "").strip()
