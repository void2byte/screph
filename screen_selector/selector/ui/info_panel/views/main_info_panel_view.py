"""
Module for the main widget of the information panel.
"""

import logging
from dataclasses import replace
from typing import Literal

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screen_selector.local_state_schema import (
    INFO_PANEL_DEFAULT_HEIGHTS,
    INFO_PANEL_MIN_HEIGHTS,
)
from screen_selector.local_state_service import (
    SelectorInfoPanelViewState,
    SelectorLocalStateService,
)
from .element_properties_widget import ElementPropertiesWidget
from .element_graph_widget import ElementGraphWidget
from .element_graph_window import ElementGraphWindow
from .element_tree_widget import ElementTreeWidget
from .element_tree_panel import ElementTreePanel
from .selection_area_widgets import SelectionAreaActionsWidget, SelectionAreaBasketWidget
from .project_diagnostics_widget import ProjectDiagnosticsWidget
from .dataset_areas_widget import DatasetAreasWidget
from ..dataset_projection import inspector_objects
from .edge_properties_widget import EdgePropertiesWidget
from .element_features_summary_widget import ElementFeaturesSummaryWidget
from .feature_properties_widget import FeaturePropertiesWidget
from .image_series_widget import ImageSeriesWidget

logger = logging.getLogger(__name__)


class _VerticalResizeHandle(QFrame):
    dragged = Signal(int)

    def __init__(self, tooltip_text: str, parent=None):
        super().__init__(parent)
        self._last_global_y: int | None = None
        self.setObjectName("InfoPanelResizeHandle")
        self.setFixedHeight(8)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip(tooltip_text)
        self.setStyleSheet("""
            QFrame#InfoPanelResizeHandle {
                background: palette(mid);
                border-top: 1px solid palette(light);
                border-bottom: 1px solid palette(dark);
            }
            QFrame#InfoPanelResizeHandle:hover {
                background: palette(highlight);
            }
            """)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_global_y = int(event.globalPosition().y())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self._last_global_y is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            current_y = int(event.globalPosition().y())
            delta = current_y - self._last_global_y
            if delta:
                self.dragged.emit(delta)
                self._last_global_y = current_y
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._last_global_y = None
        super().mouseReleaseEvent(event)


class MainInfoPanelView(QWidget):
    # Signals that will be passed to the controller
    tree_element_selected = Signal(str)  # element_id
    tree_selection_set_requested = Signal(object)
    graph_edge_selected = Signal(str)
    element_visibility_toggled = Signal(str, bool)  # branch root, visible
    feature_visibility_toggled = Signal(str, bool)
    element_context_menu_requested = Signal(str, object, object)
    main_annotation_text_changed = Signal(str)  # new_text
    main_annotation_voice_requested = Signal()
    opened_by_command = Signal()  # a command, not a mere selection, has led the person to this panel
    element_markup_type_changed = Signal(str, str)  # type_catalog_id, type_id
    add_current_view_to_series_requested = Signal()
    edit_image_annotation_requested = Signal(object)
    edit_cv_run_note_requested = Signal(object)
    delete_image_entry_requested = Signal(object)
    delete_image_output_requested = Signal(str, str)
    open_image_file_requested = Signal(str)
    change_image_output_mode_requested = Signal(object, str)
    feature_name_changed = Signal(str)
    feature_description_changed = Signal(str)
    feature_owner_attach_requested = Signal()
    feature_owner_detach_requested = Signal()
    feature_source_attach_current_requested = Signal()
    feature_source_clear_requested = Signal()
    feature_pattern_similarity_changed = Signal(float)
    feature_pattern_exact_changed = Signal(bool)
    feature_pattern_resize_changed = Signal(float)
    feature_grid_rows_changed = Signal(int)
    feature_grid_cols_changed = Signal(int)
    feature_match_selected = Signal(object)
    feature_match_create_requested = Signal()
    feature_match_create_from_element_requested = Signal()
    feature_match_delete_requested = Signal(str)
    feature_match_kind_changed = Signal(str, str)
    feature_match_score_changed = Signal(str, float)
    feature_match_description_changed = Signal(str, str)
    feature_relation_selected = Signal(str)
    feature_relation_endpoint_selected = Signal(object)
    feature_issue_action_requested = Signal(str)
    edge_type_changed = Signal(str)
    edge_description_changed = Signal(str)
    edge_endpoint_repoint_requested = Signal(str, str, str)
    selection_area_refresh_requested = Signal()
    selection_area_attach_requested = Signal()
    selection_area_attach_all_requested = Signal()
    selection_area_detach_requested = Signal()
    selection_area_membership_lock_requested = Signal()
    selection_area_convert_to_element_requested = Signal()
    selection_area_convert_from_element_requested = Signal()
    selection_area_create_around_requested = Signal()
    selection_area_basket_add_requested = Signal()
    selection_area_basket_create_requested = Signal()
    selection_area_basket_clear_requested = Signal()
    element_feature_clicked = Signal(str)  # navigate to full feature inspector
    show_all_features_from_element_requested = Signal()  # show the element tree
    code_navigation_requested = Signal(object)  # (kind, owner identity)

    _DEFAULT_HEIGHTS = dict(INFO_PANEL_DEFAULT_HEIGHTS)
    _MIN_HEIGHTS = dict(INFO_PANEL_MIN_HEIGHTS)

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self._local_state_service = SelectorLocalStateService()
        self._section_heights = self._load_section_heights()
        self._view_state = self._load_view_state()
        self._last_ordinary_tab = "tree" if self._view_state.active_element_view_tab == "tree" else "graph"
        self._restoring_view_state = False
        # The focused subject changes with every selection. Its persistence
        # re-reads and rewrites the local state file, so it waits for a quiet
        # moment instead of blocking each click (measured: 40-55 ms).
        self._focus_save_timer = QTimer(self)
        self._focus_save_timer.setSingleShot(True)
        self._focus_save_timer.setInterval(self.FOCUS_SAVE_DELAY_MS)
        self._focus_save_timer.timeout.connect(self._save_view_state)
        application = QCoreApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.flush_view_state)
        self._details_subject_kind: str | None = None
        self._init_ui()
        self._connect_signals()
        self._restore_active_tabs()
        self._apply_section_heights()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.tabs.setTabText(self.tabs.indexOf(self.elements_tab), self.tr("Элементы"))
        self.tabs.setTabText(
            self.tabs.indexOf(self.diagnostics_tab), self.tr("Диагностика")
        )
        self.element_tree_tabs.setTabText(
            self.element_tree_tabs.indexOf(self.graph_block), self.tr("Граф")
        )
        self.element_tree_tabs.setTabText(
            self.element_tree_tabs.indexOf(self.element_tree_block), self.tr("Дерево")
        )
        self.element_tree_tabs.setTabText(
            self.element_tree_tabs.indexOf(self.dataset_areas), self.tr("Датасеты")
        )
        self.selection_area_actions.retranslate_ui()
        self.element_basket.retranslate_ui()
        self.feature_basket.retranslate_ui()
        self.diagnostics_tab.retranslate_ui()
        self.tree_resize_handle.setToolTip(
            self.tr("Потяните, чтобы изменить высоту блока графа и дерева.")
        )
        self.properties_resize_handle.setToolTip(
            self.tr("Потяните, чтобы изменить высоту блока свойств.")
        )
        self.image_series_resize_handle.setToolTip(
            self.tr("Потяните, чтобы изменить высоту блока серии изображений.")
        )
        self.element_tree_block.retranslate_ui()
        self.element_properties.retranslate_ui()
        self.edge_properties.retranslate_ui()
        self.image_series.retranslate_ui()
        self.element_graph.retranslate_ui()
        self.graph_window.setWindowTitle(self.tr("Граф элементов"))
        self.graph_window_placeholder.setText(self.tr("Граф открыт в отдельном окне — показать"))
        self.dataset_areas.retranslate_ui()
        self.code_navigation_button.setText(self.tr("Связанный код…"))
        self.code_navigation_button.setAccessibleName(
            self.tr("Открыть связанный код выбранного объекта")
        )
        self.code_navigation_button.setToolTip(
            self.tr("Открыть Screph Code и показать связи выбранного объекта с кодом.")
        )
        self.retranslate_image_inspection_tab()

    def _load_section_heights(self) -> dict[str, int]:
        try:
            heights = self._local_state_service.load_info_panel_heights()
        except Exception:
            logger.exception(
                "MainInfoPanelView: failed to load persisted section heights"
            )
            heights = dict(self._DEFAULT_HEIGHTS)
        return {
            key: max(self._MIN_HEIGHTS[key], int(heights.get(key, default_height)))
            for key, default_height in self._DEFAULT_HEIGHTS.items()
        }

    def _save_section_heights(self) -> None:
        try:
            self._local_state_service.save_info_panel_heights(self._section_heights)
        except Exception:
            logger.debug("MainInfoPanelView: failed to save section heights")

    def _load_view_state(self) -> SelectorInfoPanelViewState:
        try:
            return self._local_state_service.load_info_panel_view_state()
        except Exception:
            logger.exception("MainInfoPanelView: failed to load persisted view state")
            return SelectorInfoPanelViewState()

    FOCUS_SAVE_DELAY_MS = 1500

    def flush_view_state(self) -> None:
        """Write a postponed focus change now (quit, tests)."""
        if self._focus_save_timer.isActive():
            self._save_view_state()

    def _save_view_state(self) -> None:
        if getattr(self, "_restoring_view_state", False):
            return
        # A full save also carries a postponed focus change.
        timer = getattr(self, "_focus_save_timer", None)
        if timer is not None:
            timer.stop()
        try:
            self._local_state_service.save_info_panel_view_state(self._view_state)
        except Exception:
            logger.exception("MainInfoPanelView: failed to save view state")

    def _replace_view_state(self, **changes) -> None:
        self._view_state = replace(self._view_state, **changes)

    def _init_ui(self):
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.feature_operation_result_label = QLabel(self)
        self.feature_operation_result_label.setWordWrap(True)
        self.feature_operation_result_label.setContentsMargins(8, 5, 8, 5)
        self.feature_operation_result_label.setVisible(False)
        self.main_layout.addWidget(self.feature_operation_result_label)

        self.tabs = QTabWidget(self)
        self.main_layout.addWidget(self.tabs)

        self.elements_tab = QWidget(self.tabs)
        self.elements_layout = QVBoxLayout(self.elements_tab)
        self.elements_layout.setContentsMargins(0, 0, 0, 0)
        self.elements_layout.setSpacing(0)
        self.elements_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.element_tree_tabs = QTabWidget(self.elements_tab)
        self.element_tree_tabs.setMinimumHeight(self._MIN_HEIGHTS["tree"])
        self.element_tree_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        self.element_tree = ElementTreeWidget()
        self.element_tree.setMinimumHeight(0)
        self.element_tree.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.element_tree_block = ElementTreePanel(self.element_tree, self.element_tree_tabs)

        self.graph_block = QWidget(self.element_tree_tabs)
        self.graph_block_layout = QVBoxLayout(self.graph_block)
        self.graph_block_layout.setContentsMargins(0, 0, 0, 0)
        self.graph_block_layout.setSpacing(0)
        self.graph_block.setMinimumHeight(0)
        self.graph_block.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        self.element_graph = ElementGraphWidget(
            self.graph_block,
            settings_manager=getattr(getattr(self.controller, "main_window", None), "settings_manager", None),
        )
        self.element_graph.setMinimumHeight(0)
        self.element_graph.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.graph_block_layout.addWidget(self.element_graph)
        self.graph_window_placeholder = QPushButton(self.graph_block)
        self.graph_window_placeholder.setObjectName("elementGraphWindowPlaceholder")
        self.graph_window_placeholder.hide()
        self.graph_block_layout.addWidget(self.graph_window_placeholder)
        self.graph_window = ElementGraphWindow(self.graph_block)
        self.graph_window.return_requested.connect(self._return_element_graph_to_panel)
        self.element_graph.window_requested.connect(self._toggle_element_graph_window)
        self.graph_window_placeholder.clicked.connect(self._show_element_graph_window)

        self.element_tree_tabs.addTab(self.graph_block, self.tr("Граф"))
        self.element_tree_tabs.addTab(
            self.element_tree_block,
            self.tr("Дерево"),
        )
        self.dataset_areas = DatasetAreasWidget(self.element_tree_tabs)
        self.element_tree_tabs.addTab(self.dataset_areas, self.tr("Датасеты"))
        self.elements_layout.addWidget(self.element_tree_tabs)
        self.tree_resize_handle = _VerticalResizeHandle(
            self.tr("Потяните, чтобы изменить высоту блока графа и дерева."),
            self.elements_tab,
        )
        self.elements_layout.addWidget(self.tree_resize_handle)

        self.code_navigation_row = QWidget(self.elements_tab)
        self.code_navigation_row.setObjectName("infoPanelCodeNavigationRow")
        self.code_navigation_layout = QHBoxLayout(self.code_navigation_row)
        self.code_navigation_layout.setContentsMargins(6, 4, 6, 4)
        self.code_navigation_layout.setSpacing(6)
        self.code_navigation_layout.addStretch(1)
        self.code_navigation_button = QPushButton(
            self.tr("Связанный код…"), self.code_navigation_row
        )
        self.code_navigation_button.setObjectName("infoPanelOpenLinkedCode")
        self.code_navigation_button.setSizePolicy(
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        self.code_navigation_layout.addWidget(self.code_navigation_button)
        self.elements_layout.addWidget(self.code_navigation_row)

        # Group for the selected object's properties and the image series
        self.details_group = QGroupBox(self.tr("Детали элемента"), self.elements_tab)
        self.details_layout = QVBoxLayout(self.details_group)
        self.details_layout.setContentsMargins(0, 8, 0, 0)
        self.details_layout.setSpacing(0)
        self.elements_layout.insertWidget(2, self.details_group)

        self.element_properties = ElementPropertiesWidget(self.details_group)
        self.element_properties.setMinimumHeight(self._MIN_HEIGHTS["properties"])
        self.element_properties.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.details_layout.addWidget(self.element_properties)

        self.selection_area_actions = SelectionAreaActionsWidget(self.details_group)
        self.details_layout.addWidget(self.selection_area_actions)
        self.element_basket = SelectionAreaBasketWidget("SelectionAreaElementBasket", self.details_group)
        self.details_layout.addWidget(self.element_basket)

        self.element_features_summary = ElementFeaturesSummaryWidget(self.details_group)
        self.element_features_summary.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.element_features_summary.setVisible(False)
        self.details_layout.addWidget(self.element_features_summary)

        self.edge_properties = EdgePropertiesWidget(self.details_group)
        self.edge_properties.setMinimumHeight(self._MIN_HEIGHTS["properties"])
        self.edge_properties.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.edge_properties.setVisible(False)
        self.details_layout.addWidget(self.edge_properties)

        self.feature_properties = FeaturePropertiesWidget(self.details_group)
        self.feature_properties.setMinimumHeight(260)
        self.feature_properties.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Minimum,
        )
        self.feature_properties.setVisible(False)
        self.details_layout.addWidget(self.feature_properties)

        self.feature_basket = SelectionAreaBasketWidget("SelectionAreaFeatureBasket", self.details_group)
        self.details_layout.addWidget(self.feature_basket)

        self.properties_resize_handle = _VerticalResizeHandle(
            self.tr("Потяните, чтобы изменить высоту блока свойств."),
            self.details_group,
        )
        self.details_layout.addWidget(self.properties_resize_handle)

        self.image_series = ImageSeriesWidget(self.details_group)
        self.image_series.setMinimumHeight(self._MIN_HEIGHTS["image_series"])
        self.image_series.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.details_layout.addWidget(self.image_series)

        self.image_series_resize_handle = _VerticalResizeHandle(
            self.tr("Потяните, чтобы изменить высоту блока серии изображений."),
            self.details_group,
        )
        self.details_layout.addWidget(self.image_series_resize_handle)

        self.elements_layout.addStretch(1)
        self.tabs.addTab(self.elements_tab, self.tr("Элементы"))

        self.diagnostics_tab = ProjectDiagnosticsWidget(self.tabs)
        self.tabs.addTab(self.diagnostics_tab, self.tr("Диагностика"))

        self.clear_details_panel()

    def _show_element_graph_window(self) -> None:
        if self.element_graph.parentWidget() is not self.graph_window:
            self.graph_window.graph_layout.addWidget(self.element_graph)
            self.element_graph.set_separate_window(True)
            self.graph_window_placeholder.show()
        self.graph_window.show()
        self.element_graph.show()
        self.graph_window.raise_()
        self.graph_window.activateWindow()

    def _return_element_graph_to_panel(self) -> None:
        self.graph_block_layout.insertWidget(0, self.element_graph)
        self.element_graph.set_separate_window(False)
        self.graph_window_placeholder.hide()
        self.element_graph.show()
        self._sync_container_height()

    def _toggle_element_graph_window(self) -> None:
        if self.element_graph.parentWidget() is self.graph_window:
            self.graph_window.close()
        else:
            self._show_element_graph_window()

    def add_image_inspection_tab(self, widget: QWidget) -> int:
        if widget is None:
            raise ValueError("Image inspection tab requires a widget.")
        widget.setParent(self.tabs)
        self.image_inspection_tab = widget
        index = self.tabs.addTab(widget, self.tr("Изображение"))
        if self._view_state.active_tab == "image":
            self._restore_active_tabs()
        return index

    def retranslate_image_inspection_tab(self) -> None:
        widget = getattr(self, "image_inspection_tab", None)
        if widget is None:
            return
        index = self.tabs.indexOf(widget)
        if index >= 0:
            self.tabs.setTabText(index, self.tr("Изображение"))

    def _connect_signals(self):
        self.code_navigation_button.clicked.connect(self._request_code_navigation)
        # From the element tree
        self.element_tree.item_selected.connect(self.tree_element_selected)
        self.element_tree.feature_clicked.connect(self.element_feature_clicked)
        self.element_tree.selection_set_requested.connect(
            self.tree_selection_set_requested.emit
        )
        self.element_tree.element_visibility_toggled.connect(
            self.element_visibility_toggled
        )
        self.element_tree.feature_visibility_toggled.connect(
            self.feature_visibility_toggled
        )
        self.element_tree.context_menu_requested.connect(
            self.element_context_menu_requested
        )
        self.element_graph.element_visibility_toggled.connect(
            self.element_visibility_toggled
        )
        self.element_graph.feature_visibility_toggled.connect(
            self.feature_visibility_toggled
        )
        self.element_graph.element_selected.connect(self._on_graph_element_selected)
        self.element_graph.feature_clicked.connect(self.element_feature_clicked)
        self.element_graph.edge_clicked.connect(self.graph_edge_selected)
        self.element_graph.selection_set_requested.connect(self.tree_selection_set_requested)
        self.element_graph.context_menu_requested.connect(self.element_context_menu_requested)
        self.element_tree.dataset_selected.connect(self.show_dataset_reference)
        self.element_graph.dataset_selected.connect(self.show_dataset_reference)
        self.dataset_areas.element_selected.connect(self.tree_element_selected)
        self.dataset_areas.feature_selected.connect(self.element_feature_clicked)
        self.dataset_areas.edge_selected.connect(self.graph_edge_selected)
        self.dataset_areas.selection_set_requested.connect(self.tree_selection_set_requested)
        self.dataset_areas.element_visibility_toggled.connect(self.element_visibility_toggled)
        self.dataset_areas.feature_visibility_toggled.connect(self.feature_visibility_toggled)
        self.dataset_areas.context_menu_requested.connect(self.element_context_menu_requested)

        # From the element properties
        self.element_properties.main_annotation_changed.connect(
            self.main_annotation_text_changed
        )
        self.element_properties.main_annotation_voice_requested.connect(
            self.main_annotation_voice_requested
        )
        self.element_properties.markup_type_changed.connect(
            self.element_markup_type_changed
        )
        self.edge_properties.edge_type_changed.connect(self.edge_type_changed)
        self.edge_properties.description_changed.connect(self.edge_description_changed)
        self.edge_properties.endpoint_repoint_requested.connect(
            self.edge_endpoint_repoint_requested
        )
        self.selection_area_actions.refresh_requested.connect(self.selection_area_refresh_requested)
        self.selection_area_actions.attach_requested.connect(self.selection_area_attach_requested)
        self.selection_area_actions.attach_all_requested.connect(self.selection_area_attach_all_requested)
        self.selection_area_actions.detach_requested.connect(self.selection_area_detach_requested)
        self.selection_area_actions.membership_lock_requested.connect(self.selection_area_membership_lock_requested)
        self.selection_area_actions.convert_to_element_requested.connect(self.selection_area_convert_to_element_requested)
        self.selection_area_actions.create_around_requested.connect(self.selection_area_create_around_requested)
        self.selection_area_actions.convert_from_element_requested.connect(self.selection_area_convert_from_element_requested)
        for basket in (self.element_basket, self.feature_basket):
            basket.add_requested.connect(self.selection_area_basket_add_requested)
            basket.create_requested.connect(self.selection_area_basket_create_requested)
            basket.clear_requested.connect(self.selection_area_basket_clear_requested)

        # From the image series
        self.image_series.add_current_view_requested.connect(
            self.add_current_view_to_series_requested
        )
        self.image_series.edit_annotation_requested.connect(
            self.edit_image_annotation_requested
        )
        self.image_series.edit_run_note_requested.connect(
            self.edit_cv_run_note_requested
        )
        self.image_series.delete_entry_requested.connect(
            self.delete_image_entry_requested
        )
        self.image_series.delete_output_requested.connect(
            self.delete_image_output_requested
        )
        self.image_series.open_image_requested.connect(self.open_image_file_requested)
        self.image_series.change_output_mode_requested.connect(
            self.change_image_output_mode_requested
        )
        self.feature_properties.name_changed.connect(self.feature_name_changed)
        self.feature_properties.description_changed.connect(
            self.feature_description_changed
        )
        self.feature_properties.owner_attach_requested.connect(
            self.feature_owner_attach_requested
        )
        self.feature_properties.owner_detach_requested.connect(
            self.feature_owner_detach_requested
        )
        self.feature_properties.source_attach_current_requested.connect(
            self.feature_source_attach_current_requested
        )
        self.feature_properties.source_clear_requested.connect(
            self.feature_source_clear_requested
        )
        self.feature_properties.pattern_similarity_changed.connect(
            self.feature_pattern_similarity_changed
        )
        self.feature_properties.pattern_exact_changed.connect(
            self.feature_pattern_exact_changed
        )
        self.feature_properties.pattern_resize_changed.connect(
            self.feature_pattern_resize_changed
        )
        self.feature_properties.grid_rows_changed.connect(
            self.feature_grid_rows_changed
        )
        self.feature_properties.grid_cols_changed.connect(
            self.feature_grid_cols_changed
        )
        self.feature_properties.match_selected.connect(self.feature_match_selected)
        self.feature_properties.match_create_requested.connect(
            self.feature_match_create_requested
        )
        self.feature_properties.match_create_from_element_requested.connect(
            self.feature_match_create_from_element_requested
        )
        self.feature_properties.match_delete_requested.connect(
            self.feature_match_delete_requested
        )
        self.feature_properties.match_kind_changed.connect(
            self.feature_match_kind_changed
        )
        self.feature_properties.match_score_changed.connect(
            self.feature_match_score_changed
        )
        self.feature_properties.match_description_changed.connect(
            self.feature_match_description_changed
        )
        self.feature_properties.relation_selected.connect(
            self.feature_relation_selected
        )
        self.feature_properties.relation_endpoint_selected.connect(
            self.feature_relation_endpoint_selected
        )
        self.feature_properties.issue_action_requested.connect(
            self.feature_issue_action_requested
        )

        self.element_features_summary.feature_clicked.connect(
            self.element_feature_clicked
        )
        self.element_features_summary.show_all_features_requested.connect(
            self.show_all_features_from_element_requested
        )

        self.properties_resize_handle.dragged.connect(
            lambda delta: self._resize_section("properties", delta)
        )
        self.image_series_resize_handle.dragged.connect(
            lambda delta: self._resize_section("image_series", delta)
        )
        self.tree_resize_handle.dragged.connect(
            lambda delta: self._resize_section("tree", delta)
        )
        self.tabs.currentChanged.connect(self._on_main_tab_changed)
        self.element_tree_tabs.currentChanged.connect(self._on_element_tab_changed)
        self.element_tree.itemExpanded.connect(lambda _item: self._persist_tree_state())
        self.element_tree.itemCollapsed.connect(lambda _item: self._persist_tree_state())
        self.element_tree.header().sectionResized.connect(
            lambda *_args: self._persist_tree_state()
        )

    def _resize_section(self, key: str, delta: int) -> None:
        widget = {
            "tree": self.element_tree_tabs,
            "properties": self.edge_properties if self._details_subject_kind == "edge"
            else self.element_properties,
            "image_series": self.image_series,
        }[key]
        # A form's working minimum may exceed the saved preference. Start a
        # user's drag at its displayed boundary, without persisting layout events.
        current_height = widget.height()
        next_height = max(self._MIN_HEIGHTS[key], current_height + int(delta))
        if next_height == current_height:
            return
        self._section_heights[key] = next_height
        self._apply_section_heights()
        self._save_section_heights()

    def _set_section_heights(self, **kwargs) -> None:
        for key, value in kwargs.items():
            if key not in self._section_heights or value is None:
                continue
            self._section_heights[key] = max(self._MIN_HEIGHTS[key], int(value))
        self._apply_section_heights()
        self._save_section_heights()

    def _apply_section_heights(self) -> None:
        self._sync_container_height()

    def _fit_tree_section(self) -> bool:
        # Detaching the graph changes its actual geometry. The panel's section
        # preference remains the owner when that same widget is returned.
        height = max(
            int(self._section_heights["tree"]),
            self.element_tree_tabs.minimumSizeHint().height(),
        )
        if (self.element_tree_tabs.minimumHeight() == height
                and self.element_tree_tabs.maximumHeight() == height):
            return False
        self.element_tree_tabs.setFixedHeight(height)
        return True

    def _fit_detail_sections(self) -> bool:
        # Saved heights are user preferences, not permission to clip new fields,
        # larger fonts or wrapped form rows inside the enclosing scroll area.
        changed = False
        for widget, section in (
            (self.element_properties, "properties"),
            (self.edge_properties, "properties"),
            (self.image_series, "image_series"),
        ):
            height = int(self._section_heights[section])
            if not widget.isHidden():
                widget.ensurePolished()
                layout = widget.layout()
                minimum = widget.minimumSizeHint().height()
                if layout is not None and layout.hasHeightForWidth():
                    minimum = max(minimum, layout.totalMinimumHeightForWidth(widget.width()))
                height = max(height, minimum)
            if widget.minimumHeight() != height or widget.maximumHeight() != height:
                widget.setFixedHeight(height)
                changed = True
        return changed

    def _sync_container_height(self) -> None:
        self._fit_tree_section()
        self._fit_detail_sections()
        self.details_layout.activate()

        if not self.details_group.isHidden():
            details_height = max(
                self.details_group.minimumSizeHint().height(),
                self.details_group.sizeHint().height(),
            )
            self.details_group.setFixedHeight(details_height)
        else:
            self.details_group.setFixedHeight(0)

        # Recompute from the complete layout, including section handles, code
        # controls and both tab frames. Propagate child constraints before
        # asking the outer layout, not after its queued LayoutRequest arrives.
        self.elements_layout.invalidate()
        self.elements_tab.updateGeometry()
        self.tabs.updateGeometry()
        self.main_layout.invalidate()
        self.setMinimumHeight(self.main_layout.minimumSize().height())
        # Publish the content minimum; the enclosing widget-resizable scroll
        # area owns actual geometry. Resizing here feeds its scrollbar layout
        # back into this width-dependent calculation.
        self.updateGeometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "image_series") and event.size().width() != event.oldSize().width():
            self._sync_container_height()

    def event(self, event) -> bool:
        result = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest and hasattr(self, "image_series"):
            tree_changed = self._fit_tree_section()
            details_changed = self._fit_detail_sections()
            if tree_changed or details_changed:
                self._sync_container_height()
        return result

    def update_element_tree_display(
        self,
        elements_data: dict,
        current_selected_id: str,
        hidden_element_ids: set[str] | None = None,
        hidden_feature_ids: set[str] | None = None,
        tree_module_statuses: dict | None = None,
        edges_data: dict | None = None,
        features_data: dict | None = None,
        feature_statuses: dict | None = None,
    ):
        projection = inspector_objects(elements_data, features_data, edges_data)
        self.dataset_areas.set_objects(
            projection.dataset_areas, projection.dataset_features, elements_data, edges_data or {},
            datasets=projection.datasets, hidden_elements=hidden_element_ids,
            hidden_features=hidden_feature_ids,
        )
        ordinary_selected_id = current_selected_id if current_selected_id in projection.elements else None
        self._restoring_view_state = True
        try:
            self.element_tree.update_tree(
                projection.elements,
                ordinary_selected_id,
                hidden_element_ids=hidden_element_ids,
                hidden_feature_ids=hidden_feature_ids,
                tree_module_statuses=tree_module_statuses,
                features_data=projection.features,
                feature_statuses=feature_statuses,
                datasets=projection.datasets,
                dataset_connections=projection.connections,
            )
            self.element_tree.set_expanded_element_ids(
                self._view_state.expanded_element_ids
            )
            self.element_tree.set_column_widths(
                self._view_state.element_tree_column_widths
            )
        finally:
            self._restoring_view_state = False
        self.element_graph.update_graph(
            projection.elements,
            ordinary_selected_id,
            edges_data=projection.edges,
            hidden_element_ids=hidden_element_ids,
            hidden_feature_ids=hidden_feature_ids,
            tree_module_statuses=tree_module_statuses,
            features_data=projection.features,
            feature_statuses=feature_statuses,
            datasets=projection.datasets,
            dataset_connections=projection.connections,
        )
        if current_selected_id in projection.dataset_areas:
            self.dataset_areas.select_element(current_selected_id)
        if current_selected_id:
            self.set_focused_element_id(current_selected_id, persist=False)

    def select_element_in_tree_display(
        self,
        element_id: str,
        *,
        emit_signal: bool = True,
    ):
        is_dataset = self.dataset_areas.contains_element(element_id)
        self.element_tree.select_item_in_tree(None if is_dataset else element_id, emit_signal=emit_signal)
        self.element_graph.select_element(None if is_dataset else element_id)
        self.dataset_areas.select_element(element_id if is_dataset else None)
        self.set_focused_element_id(element_id)

    def set_selection_set_in_tree_display(self, payload: object) -> None:
        resolved = payload if isinstance(payload, dict) else {}
        self.element_tree.set_selection_set_display(
            element_ids=resolved.get("element_ids") or (),
            feature_ids=resolved.get("feature_ids") or (),
        )
        self.element_graph.set_selection_set(
            resolved.get("element_ids") or (), resolved.get("feature_ids") or (),
        )
        self.dataset_areas.set_selection_set(
            resolved.get("element_ids") or (), resolved.get("feature_ids") or (),
        )

    def select_element_in_graph_display(self, element_id: str | None):
        self.element_graph.select_element(None if self.dataset_areas.contains_element(element_id) else element_id)
        self.set_focused_element_id(element_id)

    def select_edge_in_graph_display(self, edge_id: str | None):
        self.element_graph.select_edge(edge_id)

    def _on_graph_element_selected(self, element_id: str) -> None:
        # Keep graph clicks on the exact same controller path as tree clicks.
        # The tree selection is synced quietly first, then the public tree signal is
        # re-emitted so InfoPanelController owns all element-selection behavior.
        self.element_tree.select_item_in_tree(element_id, emit_signal=False)
        self.set_focused_element_id(element_id)
        self.tree_element_selected.emit(element_id)

    def set_main_annotation_display(self, text: str):
        self.element_properties.set_main_annotation_text(text)

    def set_edge_data(
        self,
        edge,
        *,
        source_text: str = "",
        target_text: str = "",
        endpoint_options: list[tuple[str, str, str]] | None = None,
    ):
        self.edge_properties.set_edge(
            edge,
            source_text=source_text,
            target_text=target_text,
            endpoint_options=endpoint_options,
        )
        self._sync_container_height()

    def update_image_series_display(self, image_series_data: list):
        self.image_series.update_list(image_series_data)
        self._sync_container_height()

    def set_selection_area_actions_state(self, *, selected: bool, is_area: bool) -> None:
        self.selection_area_actions.set_selection(selected=selected, is_area=is_area)
        if is_area or selected:
            show_series = selected and not is_area
            self.image_series.set_enabled_state(show_series)
            self.image_series.setVisible(show_series)
            self.image_series_resize_handle.setVisible(show_series)
        self._sync_container_height()

    def set_selection_area_basket_state(
        self, *, element_count: int, feature_count: int,
        current_subject_available: bool, current_subject_in_basket: bool = False,
    ) -> None:
        element_count = max(0, int(element_count or 0))
        feature_count = max(0, int(feature_count or 0))
        visible = current_subject_available or element_count + feature_count > 0
        for kind, basket in (("element", self.element_basket), ("feature", self.feature_basket)):
            basket.set_state(
                element_count=element_count,
                feature_count=feature_count,
                current_subject_available=current_subject_available,
                current_subject_in_basket=current_subject_in_basket,
            )
            basket.setVisible(visible and self._details_subject_kind == kind)
        self._sync_container_height()

    def select_feature_in_tree_display(self, feature_id: str | None):
        is_dataset = self.dataset_areas.contains_feature(feature_id)
        self.element_tree.select_item_in_tree(None if is_dataset else feature_id, emit_signal=False)
        self.element_graph.select_element(None if is_dataset else feature_id)
        if is_dataset:
            self.dataset_areas.select_feature(feature_id)
            self.show_dataset_tab()
        elif feature_id:
            self.show_ordinary_element_tab()
        self.set_focused_subject("feature", feature_id)

    def set_feature_data(
        self,
        feature,
        json_preview: str = "",
        asset_previews: dict | None = None,
        matches: list | None = None,
        selected_match_id: str | None = None,
        relations: list | None = None,
        issues: list | None = None,
        active_selector_mode: str = "",
    ):
        self.feature_properties.set_feature(
            feature,
            active_selector_mode=active_selector_mode,
        )
        self.feature_properties.set_json_preview(
            json_preview if feature is not None else ""
        )
        self.feature_properties.set_asset_previews(
            asset_previews if feature is not None else None
        )
        self.feature_properties.set_matches(
            matches if feature is not None else None,
            selected_match_id=selected_match_id,
        )
        self.feature_properties.set_relations(
            getattr(feature, "id", None) if feature is not None else None,
            relations if feature is not None else None,
        )
        self.feature_properties.set_issues(
            issues if feature is not None else None,
        )
        self.feature_properties.set_enabled_state(feature is not None)
        self._sync_container_height()

    def show_elements_tab(self) -> None:
        self.tabs.setCurrentWidget(self.elements_tab)

    def show_element_tree_tab(self) -> None:
        self.show_elements_tab()
        self.element_tree_tabs.setCurrentWidget(self.element_tree_block)

    def show_element_graph(self) -> None:
        """Reveal the existing graph for an explicit navigation request."""
        if self.element_graph.parentWidget() is self.graph_window:
            if self.graph_window.isMinimized():
                self.graph_window.showNormal()
            self._show_element_graph_window()
        else:
            self.show_elements_tab()
            self.element_tree_tabs.setCurrentWidget(self.graph_block)
            self.opened_by_command.emit()

    def show_dataset_tab(self) -> None:
        self.show_elements_tab()
        self.element_tree_tabs.setCurrentWidget(self.dataset_areas)

    def show_dataset_area(self, element_id: str) -> None:
        self.clear_details_panel()
        self.dataset_areas.select_element(element_id)
        self.show_dataset_tab()

    def show_dataset_reference(self, key: str) -> None:
        self.clear_details_panel()
        self.dataset_areas.select_dataset(key)
        self.show_dataset_tab()
        self.opened_by_command.emit()

    def code_navigation_subject(self) -> tuple[str, str] | None:
        if self.element_tree_tabs.currentWidget() is self.dataset_areas:
            subject = self.dataset_areas.current_subject()
            if subject is not None:
                return subject
        kind = str(self._view_state.focused_subject_kind or "").strip()
        identity = str(self._view_state.focused_subject_id or "").strip()
        if kind in {"element", "feature", "edge"} and identity:
            return kind, identity
        subject = getattr(self.controller, "current_selection_subject", None)
        value = str(getattr(subject, "id", "") or "").strip()
        subject_kind = str(getattr(getattr(subject, "kind", None), "value", "") or "")
        if subject_kind in {"element", "feature", "edge"} and value:
            return subject_kind, value
        return None

    def _request_code_navigation(self) -> None:
        self.code_navigation_requested.emit(self.code_navigation_subject())

    def show_ordinary_element_tab(self) -> None:
        if self.element_tree_tabs.currentWidget() is self.dataset_areas:
            self.element_tree_tabs.setCurrentWidget(self._element_tab_widget_for_key(self._last_ordinary_tab))

    def show_diagnostics_tab(self) -> None:
        self.tabs.setCurrentWidget(self.diagnostics_tab)

    def set_project_diagnostics_display(self, text: str) -> None:
        self.diagnostics_tab.set_text(text)

    def set_feature_operation_result(self, payload: object) -> None:
        if not isinstance(payload, dict) or not payload:
            self.feature_operation_result_label.setText("")
            self.feature_operation_result_label.setVisible(False)
            return
        lines = [
            self.tr(
                "Последняя операция с признаком: {operation}, статус: {status}."
            ).format(
                operation=str(payload.get("operation") or ""),
                status=str(payload.get("status") or ""),
            ),
            self.tr(
                "Объект: {kind}:{subject_id}; удалено связей: {relations}; совпадений: {matches}."
            ).format(
                kind=str(payload.get("subject_kind") or ""),
                subject_id=str(payload.get("subject_id") or ""),
                relations=len(payload.get("removed_relation_ids") or []),
                matches=len(payload.get("removed_match_ids") or []),
            ),
        ]
        error = str(payload.get("error") or "").strip()
        if error:
            lines.append(self.tr("Ошибка операции: {error}.").format(error=error))
        self.feature_operation_result_label.setText("\n".join(lines))
        self.feature_operation_result_label.setVisible(True)

    def set_project_diagnostics_summary(self, status: str, issue_count: int) -> None:
        self.diagnostics_tab.set_summary(status, issue_count)

    def clear_details_panel(self):
        """Clears and deactivates the details panel (properties and image series)."""
        logger.debug("MainInfoPanelView: clear_details_panel called.")
        self._details_subject_kind = None
        self.element_properties.set_main_annotation_text("")
        self.element_properties.set_enabled_state(False)
        self.element_properties.setVisible(True)
        self.edge_properties.set_edge(None)
        self.edge_properties.setVisible(False)
        self.feature_properties.set_feature(None)
        self.feature_properties.set_enabled_state(False)
        self.feature_properties.setVisible(False)
        self.selection_area_actions.setVisible(False)
        self.element_basket.setVisible(False)
        self.feature_basket.setVisible(False)
        self.element_features_summary.clear()
        self.image_series.update_list([])
        self.image_series.set_enabled_state(False)
        self.image_series.setVisible(True)
        self.image_series_resize_handle.setVisible(True)
        self.details_group.setVisible(False)
        self._sync_container_height()

    def clear_feature_details_panel(self):
        self.feature_properties.set_feature(None)
        self.feature_properties.set_enabled_state(False)
        self.feature_properties.setVisible(False)
        self.feature_basket.setVisible(False)
        if self._details_subject_kind == "feature":
            self._details_subject_kind = None
            self.details_group.setVisible(False)
        self._sync_container_height()

    def show_subject_details(self, kind: Literal["element", "edge", "feature"]) -> None:
        """Select one detail presentation without changing the domain selection."""
        titles = {
            "element": self.tr("Детали элемента"),
            "edge": self.tr("Детали связи"),
            "feature": self.tr("Детали признака"),
        }
        if kind not in titles:
            raise ValueError(f"Unsupported inspector detail kind: {kind}")
        self._details_subject_kind = kind
        self.details_group.setTitle(titles[kind])
        for subject_kind, widget in (
            ("element", self.element_properties),
            ("edge", self.edge_properties),
            ("feature", self.feature_properties),
        ):
            widget.setVisible(subject_kind == kind)
            widget.set_enabled_state(subject_kind == kind)
        self.selection_area_actions.hide()
        self.element_basket.hide()
        self.feature_basket.hide()
        if kind != "element":
            self.element_features_summary.clear()
        self.properties_resize_handle.setVisible(kind != "feature")
        self.image_series.set_enabled_state(kind == "element")
        self.image_series.setVisible(kind == "element")
        self.image_series_resize_handle.setVisible(kind == "element")
        self.details_group.show()
        if kind == "feature":
            self._sync_container_height()
        else:
            self._apply_section_heights()

    def clear_all_ui(self):
        """Clear all inspector projections through their current widget contracts."""
        self.element_tree_block.clear_search()
        self.element_tree.update_tree({}, None, hidden_element_ids=set())
        self.element_graph.clear()
        self.dataset_areas.select_element(None)
        self.dataset_areas.set_objects({}, {}, {}, {})
        self.clear_details_panel()
        self.set_project_diagnostics_display("")
        self.set_project_diagnostics_summary("empty", 0)

    def persisted_focused_element_id(self) -> str | None:
        return self._view_state.focused_element_id

    def persisted_focused_subject(self) -> tuple[str | None, str | None]:
        return (
            self._view_state.focused_subject_kind,
            self._view_state.focused_subject_id,
        )

    def clear_persisted_focused_element_id(self) -> None:
        self.set_focused_subject(None, None)

    def set_focused_element_id(
        self,
        element_id: str | None,
        *,
        persist: bool = True,
    ) -> None:
        self.set_focused_subject("element", element_id, persist=persist)

    def set_focused_subject(
        self,
        subject_kind: str | None,
        subject_id: str | None,
        *,
        persist: bool = True,
    ) -> None:
        focused_kind = str(subject_kind or "").strip() or None
        focused_id = str(subject_id or "").strip() or None
        if not focused_kind or not focused_id:
            focused_kind = None
            focused_id = None
        focused_element_id = focused_id if focused_kind == "element" else None
        if (
            focused_kind == self._view_state.focused_subject_kind
            and focused_id == self._view_state.focused_subject_id
            and focused_element_id == self._view_state.focused_element_id
        ):
            return
        self._replace_view_state(
            focused_element_id=focused_element_id,
            focused_subject_kind=focused_kind,
            focused_subject_id=focused_id,
        )
        if persist and not getattr(self, "_restoring_view_state", False):
            self._focus_save_timer.start()

    def _on_main_tab_changed(self, _index: int) -> None:
        key = self._main_tab_key_for_widget(self.tabs.currentWidget())
        if not key or key == self._view_state.active_tab:
            return
        self._replace_view_state(
            active_tab=key,
        )
        self._save_view_state()

    def _on_element_tab_changed(self, _index: int) -> None:
        key = self._element_tab_key_for_widget(self.element_tree_tabs.currentWidget())
        if key in {"tree", "graph"}:
            self._last_ordinary_tab = key
        if key == "datasets":
            self.details_group.hide()
            self._sync_container_height()
        elif key and self._details_subject_kind:
            self.details_group.show()
            self._sync_container_height()
        if not key or key == self._view_state.active_element_view_tab:
            return
        self._replace_view_state(
            active_element_view_tab=key,
        )
        self._save_view_state()

    def _persist_tree_state(self) -> None:
        if getattr(self, "_restoring_view_state", False):
            return
        if not self.element_tree.element_item_map:
            return
        self._replace_view_state(
            expanded_element_ids=self.element_tree.expanded_element_ids(),
            element_tree_column_widths=self.element_tree.column_widths(),
        )
        self._save_view_state()

    def _restore_active_tabs(self) -> None:
        self._restoring_view_state = True
        try:
            main_widget = self._main_tab_widget_for_key(self._view_state.active_tab)
            if main_widget is not None:
                self.tabs.setCurrentWidget(main_widget)
            element_widget = self._element_tab_widget_for_key(
                self._view_state.active_element_view_tab
            )
            if element_widget is not None:
                self.element_tree_tabs.setCurrentWidget(element_widget)
        finally:
            self._restoring_view_state = False

    def _main_tab_key_for_widget(self, widget: QWidget | None) -> str | None:
        if widget is self.elements_tab:
            return "elements"
        if widget is self.diagnostics_tab:
            return "diagnostics"
        if widget is getattr(self, "image_inspection_tab", None):
            return "image"
        return None

    def _main_tab_widget_for_key(self, key: str | None) -> QWidget | None:
        widgets = {
            "elements": self.elements_tab,
            "diagnostics": self.diagnostics_tab,
            "image": getattr(self, "image_inspection_tab", None),
        }
        widget = widgets.get(str(key or ""))
        if widget is not None and self.tabs.indexOf(widget) >= 0:
            return widget
        return None

    def _element_tab_key_for_widget(self, widget: QWidget | None) -> str | None:
        if widget is self.graph_block:
            return "graph"
        if widget is self.element_tree_block:
            return "tree"
        if widget is self.dataset_areas:
            return "datasets"
        return None

    def _element_tab_widget_for_key(self, key: str | None) -> QWidget | None:
        widgets = {
            "graph": self.graph_block,
            "tree": self.element_tree_block,
            "datasets": self.dataset_areas,
        }
        return widgets.get(str(key or ""))
