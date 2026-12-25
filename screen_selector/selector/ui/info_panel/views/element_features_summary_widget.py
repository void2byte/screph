"""Compact collapsible widget showing features attached to the selected element."""

from __future__ import annotations

import logging
from typing import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.features import (
    FeatureKind,
    ImagePrimitiveFeature,
)

logger = logging.getLogger(__name__)


class ElementFeaturesSummaryWidget(QWidget):
    """Lightweight collapsible list of features owned by the current element.

    Intended to be embedded in the element details group on the "Elements" tab.
    """

    feature_clicked = Signal(str)  # feature_id
    show_all_features_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._collapsed = False
        self._init_ui()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 4)
        root.setSpacing(4)

        # Header row: title + collapse toggle + "All features" button
        header = QHBoxLayout()
        header.setContentsMargins(6, 0, 6, 0)
        header.setSpacing(6)

        self._toggle_button = QPushButton("▾", self)
        self._toggle_button.setFixedSize(20, 20)
        self._toggle_button.setFlat(True)
        self._toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_button.setToolTip(self.tr("Свернуть/развернуть список признаков"))
        self._toggle_button.clicked.connect(self._on_toggle)
        header.addWidget(self._toggle_button)

        self._title_label = QLabel(self.tr("Признаки (0)"), self)
        self._title_label.setStyleSheet("font-weight: 600;")
        header.addWidget(self._title_label, 1)

        self._show_all_button = QPushButton(self.tr("Все признаки"), self)
        self._show_all_button.setFixedHeight(20)
        self._show_all_button.setFlat(True)
        self._show_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._show_all_button.setStyleSheet(
            "color: palette(link); text-decoration: underline; border: none; padding: 0 4px;"
        )
        self._show_all_button.clicked.connect(self.show_all_features_requested.emit)
        header.addWidget(self._show_all_button)

        root.addLayout(header)

        # Compact tree list
        self._tree = QTreeWidget(self)
        self._tree.setColumnCount(3)
        self._tree.setHeaderLabels(
            [self.tr("Имя"), self.tr("Тип"), self.tr("ID")]
        )
        self._tree.setColumnWidth(0, 120)
        self._tree.setColumnWidth(1, 70)
        self._tree.setRootIsDecorated(False)
        self._tree.setFixedHeight(100)
        self._tree.setAlternatingRowColors(True)
        self._tree.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self._tree.itemClicked.connect(self._on_item_clicked)
        root.addWidget(self._tree)

        self.setVisible(False)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_features(self, features: Sequence[ImagePrimitiveFeature]) -> None:
        """Populate the compact list with the given features.

        If the list is empty the widget hides itself entirely.
        """
        self._tree.clear()
        feature_list = list(features or [])
        count = len(feature_list)

        self._title_label.setText(
            self.tr("Признаки ({count})").format(count=count)
        )

        if count == 0:
            self.setVisible(False)
            return

        for feature in feature_list:
            kind = feature.kind
            kind_text = kind.value if isinstance(kind, FeatureKind) else str(kind or "")
            display_name = str(feature.display_name or feature.name or feature.id)
            item = QTreeWidgetItem(
                [display_name, kind_text, str(feature.id)]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, feature.id)
            item.setToolTip(0, display_name)
            item.setToolTip(2, str(feature.id))
            self._tree.addTopLevelItem(item)

        self.setVisible(True)
        self._apply_collapsed_state()

    def clear(self) -> None:
        self._tree.clear()
        self._title_label.setText(self.tr("Признаки (0)"))
        self.setVisible(False)

    # ------------------------------------------------------------------
    # Collapse / expand
    # ------------------------------------------------------------------

    def _on_toggle(self) -> None:
        self._collapsed = not self._collapsed
        self._apply_collapsed_state()

    def _apply_collapsed_state(self) -> None:
        self._tree.setVisible(not self._collapsed)
        self._toggle_button.setText("▸" if self._collapsed else "▾")

    # ------------------------------------------------------------------
    # Item interaction
    # ------------------------------------------------------------------

    def _on_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        feature_id = str(item.data(0, Qt.ItemDataRole.UserRole) or "").strip()
        if feature_id:
            self.feature_clicked.emit(feature_id)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        feature_id = str(item.data(0, Qt.ItemDataRole.UserRole) or "").strip()
        if feature_id:
            self.feature_clicked.emit(feature_id)
