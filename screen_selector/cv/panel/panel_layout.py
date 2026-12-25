import logging

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QGroupBox,
    QLabel,
    QLayout,
    QScrollArea,
    QSizePolicy,
    QWidget,
    QPushButton,
    QComboBox,
    QTabBar,
)
from PySide6.QtCore import Qt
from .panel_block import PanelBlock
from .layout_controls import PanelLayoutController
from .responsive_grid import ResponsiveWidgetGrid
from .help import HelpButton
from .resizable_stage import UserResizableStage
from screen_selector.cv.widgets.flow_layout import FlowLayout
from .panel_sections import (
    configure_point_prompt_layout, create_overlay_group,
    configure_assisted_controls, configure_result_actions,
    retranslate_layout_sections,
)
from .processing_columns import ProcessingColumns

logger = logging.getLogger(__name__)

_METHOD_DEMO_TOPICS = {
    "canny": "cv-edges",
    "image_lighting": "cv-lighting",
    "hsv_mask": "cv-color",
    "adaptive_threshold": "cv-threshold",
    "python_code": "cv-code",
    "ai_request": "cv-ai",
}


def _cv_demo_topic_for_step_type(step_type: str) -> str | None:
    return _METHOD_DEMO_TOPICS.get(str(step_type or ""))


def _set_method_demo_button(button, step_type: str) -> None:
    topic = _cv_demo_topic_for_step_type(step_type)
    if topic:
        button.set_topic(topic)
    button.setVisible(bool(topic))

CV_PIPELINE_STAGE_MIN_HEIGHT = 600
CV_PIPELINE_STAGE_MAX_HEIGHT = CV_PIPELINE_STAGE_MIN_HEIGHT * 3
CV_WORKSPACE_STAGE_MIN_HEIGHT = 700
CV_WORKSPACE_STAGE_MAX_HEIGHT = CV_WORKSPACE_STAGE_MIN_HEIGHT * 3
CV_PREVIEW_SECTION_MIN_HEIGHT = 280
CV_PREVIEW_SECTION_MAX_HEIGHT = CV_PREVIEW_SECTION_MIN_HEIGHT * 3
CV_PREVIEW_CANVAS_MIN_HEIGHT = 120
CV_DIAGNOSTICS_SECTION_MIN_HEIGHT = 200
CV_DIAGNOSTICS_SECTION_MAX_HEIGHT = CV_DIAGNOSTICS_SECTION_MIN_HEIGHT * 3
CV_DIAGNOSTICS_VIEW_MIN_HEIGHT = 140


def configure_presentation_panel_layout(panel) -> None:
    """Build only the controls valid for full-image presentation processing."""
    panel.setContentsMargins(0, 0, 0, 0)
    root = QVBoxLayout(panel)
    root.setContentsMargins(6, 6, 6, 6)
    root.setSpacing(6)

    scope_row = QHBoxLayout()
    scope_row.addWidget(panel.mode_box, 1)
    scope_row.addWidget(panel.single_method_box, 2)
    scope_row.addWidget(panel.apply_to_full_image_chk)
    root.addLayout(scope_row)
    root.addWidget(panel.method_params_editor)
    root.addWidget(panel.pipeline_editor)

    apply_row = QHBoxLayout()
    apply_row.addStretch(1)
    apply_row.addWidget(panel.reset_btn)
    apply_row.addWidget(panel.apply_btn)
    root.addLayout(apply_row)

    if getattr(panel, "_progress_widget", None) is not None:
        root.addWidget(panel._progress_widget)
    root.addWidget(panel.preview, 1)
    root.addWidget(panel.metrics_label)
    _install_preview_selection(panel, root)


def _install_preview_selection(panel, preview_layout):
    from .preview_selection import ProcessingPreviewSelection
    from ..widgets.preview_selection_controls import PreviewSelectionControls

    panel.preview_selection = ProcessingPreviewSelection(panel)
    from ..widgets.preview_popup import PreviewPopupButton
    for button in panel.findChildren(PreviewPopupButton):
        panel.preview_selection.changed.connect(button._refresh_enabled)
        button._refresh_enabled()
    panel.preview_selection_controls = PreviewSelectionControls(panel.preview_selection, panel)
    panel.preview_popup_button = panel.preview_selection_controls.open_button
    preview_layout.insertWidget(preview_layout.indexOf(panel.preview), panel.preview_selection_controls)



def align_scheme_form_labels(panel) -> None:
    """Give the scheme rows one label column sized by the longest label."""
    labels = [
        label
        for label in (
            getattr(panel, "single_method_label", None),
            getattr(panel, "lbl_segment_geometry", None),
            getattr(panel, "lbl_preset", None),
        )
        if label is not None
    ]
    width = max((label.sizeHint().width() for label in labels), default=0)
    for label in labels:
        label.setMinimumWidth(width)


def configure_cv_panel_layout(panel):
    # Root container for the whole CV panel
    panel.setContentsMargins(0, 0, 0, 0)

    # Main vertical stack: top controls, advanced groups, bottom action row
    root = QVBoxLayout(panel)
    root.setContentsMargins(8, 8, 8, 8)
    root.setSpacing(8)
    root.setAlignment(Qt.AlignmentFlag.AlignTop)
    root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
    panel.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )

    # Overview: configuration on the left, preview/diagnostics on the right.
    panel.cv_overview_stage = QWidget(panel)
    panel.cv_overview_stage.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )
    overview_layout = QVBoxLayout(panel.cv_overview_stage)
    overview_layout.setContentsMargins(0, 0, 0, 0)
    overview_layout.setSpacing(0)
    root.addWidget(panel.cv_overview_stage)

    panel.cv_columns_splitter = ProcessingColumns(panel.cv_overview_stage)
    panel.cv_columns_splitter.setChildrenCollapsible(False)
    panel.cv_columns_splitter.setHandleWidth(6)
    panel.cv_columns_splitter.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )
    overview_layout.addWidget(panel.cv_columns_splitter)

    panel.cv_left_column_widget = QWidget(panel.cv_columns_splitter)
    panel.cv_right_column_widget = QWidget(panel.cv_columns_splitter)

    left_col = QVBoxLayout(panel.cv_left_column_widget)
    left_col.setContentsMargins(0, 0, 0, 0)
    left_col.setSpacing(8)
    left_col.setAlignment(Qt.AlignmentFlag.AlignTop)
    left_col.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
    right_col = QVBoxLayout(panel.cv_right_column_widget)
    right_col.setContentsMargins(0, 0, 0, 0)
    right_col.setSpacing(8)
    right_col.setAlignment(Qt.AlignmentFlag.AlignTop)
    right_col.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
    panel.cv_left_column_widget.setMinimumWidth(360)
    panel.cv_right_column_widget.setMinimumWidth(240)
    panel.cv_left_column_widget.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )
    panel.cv_right_column_widget.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )

    panel.cv_columns_splitter.addWidget(panel.cv_left_column_widget)
    panel.cv_columns_splitter.addWidget(panel.cv_right_column_widget)
    panel.cv_columns_splitter.setStretchFactor(0, 2)
    panel.cv_columns_splitter.setStretchFactor(1, 1)

    def _make_scroll_group(title: str, minimum_height: int):
        group = QGroupBox(title, panel)
        group.setMinimumHeight(minimum_height)
        group.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        group_layout = QVBoxLayout(group)
        group_layout.setContentsMargins(4, 4, 4, 4)
        group_layout.setSpacing(2)
        scroll = QScrollArea(group)
        scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        content = QWidget(scroll)
        content.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(4, 4, 4, 4)
        content_layout.setSpacing(8)
        scroll.setWidget(content)
        group_layout.addWidget(scroll)
        return group, content, content_layout

    # --- Row 1a: Algo + Thresholds / Row 1b: HSV + Overlay ---
    for combo in (panel.mode_box, panel.single_method_box, panel.preset_box):
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(20)
    panel.save_segments_mode_box.setMaximumWidth(300)
    panel.session_id_edit.setMaximumWidth(240)
    algo_group = QGroupBox(QCoreApplication.translate("panel", "Построение схемы"), panel)
    panel.algo_group = algo_group
    algo_v = QVBoxLayout(algo_group)
    algo_v.setContentsMargins(2, 2, 2, 2)
    algo_v.setSpacing(2)
    algo_help = HelpButton(panel, "algo")
    hdr = FlowLayout()
    # Runtime selection remains internal; gestures in the operation picker and
    # the view tabs choose it for the user.
    panel.mode_box.hide()
    hdr.addWidget(panel.apply_to_full_image_chk)
    from ..frame_trials.controls import FrameTrialControls
    panel.frame_trial_controls = FrameTrialControls(panel)
    hdr.addWidget(panel.frame_trial_controls)
    from screen_selector.cv.auto_tune.new_region_prompt import create_new_region_control
    create_new_region_control(panel)
    panel.variant_lab_button = QPushButton(QCoreApplication.translate("VariantLabWidget", "Варианты"), panel)
    panel.variant_lab_button.setObjectName("CVPanelVariantLab")
    panel.variant_lab_button.setAccessibleName(QCoreApplication.translate("VariantLabWidget", "Открыть сравнение вариантов"))
    from ..variant_lab.launcher import open_variant_lab
    panel.variant_lab_button.clicked.connect(lambda: open_variant_lab(panel))
    hdr.addWidget(panel.variant_lab_button)
    hdr.addWidget(algo_help)
    algo_v.addLayout(hdr)
    # Label/field rows share one label width; a trailing stretch keeps each
    # field beside its label once the theme caps the combo width.
    panel.single_method_row = QWidget(panel)
    single_method_layout = QHBoxLayout(panel.single_method_row)
    single_method_layout.setContentsMargins(0, 0, 0, 0)
    single_method_layout.setSpacing(6)
    single_method_layout.addWidget(panel.single_method_label)
    single_method_layout.addWidget(panel.single_method_box, 3)
    single_method_layout.addStretch(1)
    algo_v.addWidget(panel.single_method_row)
    panel.processing_view_tabs = QTabBar(panel)
    panel.processing_view_tabs.setObjectName("cvProcessingViewTabs")
    panel.processing_view_tabs.addTab(QCoreApplication.translate("panel", "Цепочка"))
    panel.processing_view_tabs.addTab(QCoreApplication.translate("panel", "Граф"))
    algo_v.addWidget(panel.processing_view_tabs)
    if (
        hasattr(panel, "mode_description_label")
        and panel.mode_description_label is not None
    ):
        # The description explains the selected operation, so it follows it.
        panel.mode_description_label.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred
        )
        panel.mode_description_label.setWordWrap(True)
        algo_v.addWidget(panel.mode_description_label)
    configure_point_prompt_layout(panel)
    segment_geometry_h = QHBoxLayout()
    segment_geometry_h.setSpacing(6)
    segment_geometry_h.addWidget(panel.lbl_segment_geometry)
    panel.segment_geometry_box.setMaximumWidth(140)
    segment_geometry_h.addWidget(panel.segment_geometry_box)
    segment_geometry_h.addStretch()
    algo_v.addLayout(segment_geometry_h)
    # The preset selector stays last: its save/import row is appended below it.
    algo_preset_h = QHBoxLayout()
    algo_preset_h.setSpacing(6)
    algo_preset_h.addWidget(panel.lbl_preset)
    algo_preset_h.addWidget(panel.preset_box, 3)
    algo_preset_h.addStretch(1)
    algo_v.addLayout(algo_preset_h)
    align_scheme_form_labels(panel)

    panel.thr_group = None
    panel.hsv_group = None

    # A single row of auto-update and manual recalculation for all CV runtimes.
    row_auto_recalculate = FlowLayout()
    row_auto_recalculate.setSpacing(6)
    row_auto_recalculate.addWidget(panel.apply_now_btn)
    if callable(getattr(panel, "open_cv_practice", None)):
        from .help import PracticeEntryButton
        panel.practice_entry_btn = PracticeEntryButton(panel)
        row_auto_recalculate.addWidget(panel.practice_entry_btn)
    row_auto_recalculate.addWidget(panel.reset_btn)
    row_auto_recalculate.addWidget(panel.auto_recalculate_result_chk)
    panel.apply_now_btn.setObjectName("cvRecalculateResult")

    # History toolbar (Undo/Redo)
    if hasattr(panel, "_history_toolbar") and panel._history_toolbar:
        row_auto_recalculate.addWidget(panel._history_toolbar)


    # Overlay block: alpha, RGB, stroke, visibility toggles
    # Overlay is placed in the RIGHT column next to preview for logical proximity.
    overlay_group = create_overlay_group(panel)

    # preview_overlay_group: lightweight container for auto-recalculation row.
    # Created here so preview_overlay_layout exists before the responsive grid.
    panel.preview_overlay_group = QGroupBox(panel)
    panel.preview_overlay_group.setFlat(True)
    preview_overlay_layout = QVBoxLayout(panel.preview_overlay_group)
    preview_overlay_layout.setContentsMargins(0, 0, 0, 0)
    preview_overlay_layout.setSpacing(0)
    root.insertWidget(0, panel.preview_overlay_group)

    method_params_c = PanelBlock(
        QCoreApplication.translate("panel", "Параметры шага"),
        HelpButton(panel, "algo"),
        panel,
    )
    from application_test_lab.context_help import DemoHelpButton

    method_demo_button = DemoHelpButton(
        "cv-edges", getattr(getattr(panel, "mw", None), "settings_manager", None),
        method_params_c,
    )
    method_demo_button.hide()
    method_params_c.set_header_widget(method_demo_button)
    panel.method_demo_button = method_demo_button

    try:
        from ..methods.core.params_editor import MethodParamsEditor

        panel.method_params_editor = MethodParamsEditor(panel, method_params_c, include_auto_tune=False)
        panel.method_params_editor.step_type_changed.connect(
            lambda step_type: _set_method_demo_button(method_demo_button, step_type)
        )
        method_params_c.setContent(panel.method_params_editor)
    except Exception:
        logger.exception("Failed to create MethodParamsEditor")
        panel.method_params_editor = None
        method_params_c.setContent(
            QLabel(
                QCoreApplication.translate("panel", "Параметры операции недоступны"),
                panel,
            )
        )
    panel.method_params_group = method_params_c
    method_params_c.setExpanded(True)
    panel.configuration_stage = QWidget(panel.cv_left_column_widget)
    configuration_stage_layout = QVBoxLayout(panel.configuration_stage)
    configuration_stage_layout.setContentsMargins(0, 0, 0, 0)
    configuration_stage_layout.setSpacing(8)
    left_col.addWidget(panel.configuration_stage)

    # -------------------------------------------------------------------------
    # Video CV and mode — a resizable scrollable area.
    # -------------------------------------------------------------------------
    (
        panel.cv_workspace_stage_group,
        panel.cv_workspace_stage_content,
        workspace_col,
    ) = _make_scroll_group(
        QCoreApplication.translate("panel", "Инструменты режима"),
        CV_WORKSPACE_STAGE_MIN_HEIGHT,
    )
    try:
        from ..pipeline.artifact_repository import NamedPipelineRepository
        from ..pipeline.method_graph_ui.workspace import CVMethodFlowWorkspace

        if getattr(panel, "pipeline_artifact_repository", None) is None:
            panel.pipeline_artifact_repository = NamedPipelineRepository.default()
        panel.pipeline_editor = CVMethodFlowWorkspace(panel)
        panel.pipeline_linear_editor = getattr(panel.pipeline_editor, "linear_editor", None)
        panel.pipeline_graph_editor = getattr(panel.pipeline_editor, "graph_host", None)
        panel.pipeline_linear_group = getattr(panel.pipeline_editor, "linear_group", None)
        panel.pipeline_graph_group = getattr(panel.pipeline_editor, "graph_group", None)
        panel.pipeline_editor.setMinimumHeight(CV_PIPELINE_STAGE_MIN_HEIGHT)
        panel.pipeline_editor.setMaximumHeight(CV_PIPELINE_STAGE_MAX_HEIGHT)
        panel.pipeline_editor.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        panel.pipeline_stage_scroll = QScrollArea(panel)
        panel.pipeline_stage_scroll.setFrameShape(QFrame.Shape.NoFrame)
        panel.pipeline_stage_scroll.setWidgetResizable(True)
        panel.pipeline_stage_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        panel.pipeline_stage_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        panel.pipeline_stage_scroll.setWidget(panel.pipeline_editor)
        panel.pipeline_stage = UserResizableStage(
            panel.pipeline_stage_scroll,
            minimum_content_height=CV_PIPELINE_STAGE_MIN_HEIGHT,
            maximum_content_height=CV_PIPELINE_STAGE_MAX_HEIGHT,
            parent=panel,
        )
    except Exception:
        logger.exception("Failed to create PipelineEditor")
        panel.pipeline_editor = None
        panel.pipeline_linear_editor = None
        panel.pipeline_graph_editor = None
        panel.pipeline_linear_group = None
        panel.pipeline_graph_group = None
        panel.pipeline_unavailable_label = QLabel(
            QCoreApplication.translate("panel", "Построение схемы недоступно"),
            panel,
        )
        panel.pipeline_unavailable_label.setMinimumHeight(
            CV_PIPELINE_STAGE_MIN_HEIGHT
        )
        panel.pipeline_unavailable_label.setMaximumHeight(
            CV_PIPELINE_STAGE_MAX_HEIGHT
        )
        panel.pipeline_unavailable_label.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        panel.pipeline_stage = UserResizableStage(
            panel.pipeline_unavailable_label,
            minimum_content_height=CV_PIPELINE_STAGE_MIN_HEIGHT,
            maximum_content_height=CV_PIPELINE_STAGE_MAX_HEIGHT,
            parent=panel,
        )

    panel.pipeline_section = PanelBlock(
        QCoreApplication.translate("panel", "Построение схемы"), parent=panel, framed=False,
    )
    panel.pipeline_section.setContent(panel.pipeline_stage, follow_visibility=True)
    left_col.addWidget(panel.pipeline_section)

    panel.mode_tools_stage = UserResizableStage(
        panel.cv_workspace_stage_group,
        minimum_content_height=CV_WORKSPACE_STAGE_MIN_HEIGHT,
        maximum_content_height=CV_WORKSPACE_STAGE_MAX_HEIGHT,
        parent=panel,
    )
    panel.mode_tools_section = PanelBlock(
        QCoreApplication.translate("panel", "Инструменты режима"), parent=panel, framed=False,
    )
    panel.mode_tools_section.setObjectName("cvModeToolsSection")
    panel.mode_tools_section.setContent(panel.mode_tools_stage)
    left_col.addWidget(panel.mode_tools_section)

    try:
        from .video_workspace import install_video_cv_workspace

        install_video_cv_workspace(panel, workspace_col)
    except Exception:
        logger.exception("Failed to create Video CV workspace")
        panel.video_cv_workspace = None
        workspace_col.addWidget(
            QLabel(
                QCoreApplication.translate(
                    "panel",
                    "Video CV workspace недоступен. Подробности в логе.",
                ),
                panel,
            )
        )

    try:
        from .general_image_workspace import install_general_image_cv_workspace

        install_general_image_cv_workspace(panel, workspace_col)
    except Exception:
        logger.exception("Failed to create General Image CV workspace")
        panel.general_image_cv_workspace = None
        workspace_col.addWidget(
            QLabel(
                QCoreApplication.translate(
                    "panel",
                    "General Image CV workspace недоступен. Подробности в логе.",
                ),
                panel,
            )
        )

    from mode_plugins.qt_host import install_panel_extensions

    install_panel_extensions(panel, workspace_col)
    # workspace_col: no stretch — group sizes to content (Fixed height policy)

    # Right-column blocks resize independently. Growing one increases the
    # scrollable page height instead of shrinking its neighbour.
    panel.cv_preview_section = QWidget(panel.cv_right_column_widget)
    panel.cv_preview_section.setMinimumHeight(CV_PREVIEW_SECTION_MIN_HEIGHT)
    panel.cv_preview_section.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )
    preview_col = QVBoxLayout(panel.cv_preview_section)
    preview_col.setContentsMargins(0, 0, 0, 0)
    preview_col.setSpacing(4)

    panel.preview_stage = UserResizableStage(
        panel.cv_preview_section,
        minimum_content_height=CV_PREVIEW_SECTION_MIN_HEIGHT,
        maximum_content_height=CV_PREVIEW_SECTION_MAX_HEIGHT,
        follow_content_minimum=True,
        parent=panel.cv_right_column_widget,
    )
    panel.preview_section = PanelBlock(
        QCoreApplication.translate("panel", "Превью"), parent=panel, framed=False,
    )
    preview_block_content = QWidget(panel.cv_right_column_widget)
    preview_block_layout = QVBoxLayout(preview_block_content)
    preview_block_layout.setContentsMargins(0, 0, 0, 0)
    preview_block_layout.setSpacing(8)
    preview_block_layout.addWidget(panel.preview_stage)
    preview_block_layout.addWidget(panel.preview_outputs_bar)
    panel.preview_section.setContent(preview_block_content)
    right_col.addWidget(panel.preview_section)
    right_col.addWidget(overlay_group)
    configure_result_actions(panel, right_col)

    panel.cv_diagnostics_section = QWidget(panel.cv_right_column_widget)
    panel.cv_diagnostics_section.setMinimumHeight(
        CV_DIAGNOSTICS_SECTION_MIN_HEIGHT
    )
    panel.cv_diagnostics_section.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )
    diagnostics_col = QVBoxLayout(panel.cv_diagnostics_section)
    diagnostics_col.setContentsMargins(0, 0, 0, 0)
    diagnostics_col.setSpacing(4)

    panel.diagnostics_stage = UserResizableStage(
        panel.cv_diagnostics_section,
        minimum_content_height=CV_DIAGNOSTICS_SECTION_MIN_HEIGHT,
        maximum_content_height=CV_DIAGNOSTICS_SECTION_MAX_HEIGHT,
        follow_content_minimum=True,
        parent=panel.cv_right_column_widget,
    )
    panel.diagnostics_section = PanelBlock(
        QCoreApplication.translate("panel", "Диагностика и контекст агента"), parent=panel,
    )
    panel.diagnostics_section.setObjectName("cvDiagnosticsSection")
    panel.diagnostics_section.setContent(panel.diagnostics_stage)
    right_col.addWidget(panel.diagnostics_section)
    right_col.addStretch(1)

    if not hasattr(panel, "selection_context_status_label"):
        panel.selection_context_status_label = QLabel(panel)
        panel.selection_context_status_label.setWordWrap(True)
        panel.selection_context_status_label.setVisible(False)
        panel.selection_context_status_label.setObjectName(
            "cvSelectionContextStatus"
        )
    if not hasattr(panel, "roi_source_status_label"):
        panel.roi_source_status_label = QLabel(panel)
        panel.roi_source_status_label.setWordWrap(True)
        panel.roi_source_status_label.setVisible(False)
        panel.roi_source_status_label.setObjectName("cvRoiSourceStatus")
    preview_col.addWidget(panel.roi_source_status_label)
    preview_col.addWidget(panel.selection_context_status_label)
    from .depth_result import create_depth_result_button
    preview_col.addWidget(create_depth_result_button(panel))
    panel.preview.setMinimumHeight(CV_PREVIEW_CANVAS_MIN_HEIGHT)
    panel.preview.setMaximumHeight(16777215)
    panel.preview.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )
    preview_col.addWidget(panel.preview, 1)
    preview_col.addWidget(panel.metrics_label)
    # Overlay controls — logically belong next to the preview they affect.
    # Overlay appearance is optional; result actions remain directly reachable.

    # Auto-tune diagnostics text (shows ROI processing and the final decision)
    if (
        hasattr(panel, "llm_decision_debug_view")
        and panel.llm_decision_debug_view is not None
    ):
        panel.llm_decision_debug_view.setMinimumHeight(
            CV_DIAGNOSTICS_VIEW_MIN_HEIGHT
        )
        panel.llm_decision_debug_view.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        diagnostics_col.addWidget(panel.llm_decision_debug_view, 1)
    elif hasattr(panel, "llm_debug_text"):
        panel.llm_debug_text.setMinimumHeight(CV_DIAGNOSTICS_VIEW_MIN_HEIGHT)
        panel.llm_debug_text.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        diagnostics_col.addWidget(panel.llm_debug_text, 1)

    try:
        from ui_common.agent_ui_hooks import agent_ui_hooks

        agent_ui_hooks().install_cv_panel(panel, diagnostics_col)
    except Exception:
        logger.exception("Failed to install CV agent panel")
        diagnostics_col.addWidget(
            QLabel(
                QCoreApplication.translate(
                    "panel",
                    "Агент обработки недоступен. Подробности в логе.",
                ),
                panel,
            )
        )

    panel.morph_group = None
    panel.kmeans_group = None
    panel.grabcut_group = None
    panel.superpixels_group = None
    panel.yolo_group = None
    panel.ocr_group = None
    panel.omniparser_group = None
    panel.hough_lines_group = None
    panel.hough_circles_group = None
    panel.connected_components_group = None
    panel.contours_group = None

    # Add auto-recalculation AFTER all algorithm settings blocks
    preview_overlay_layout.addLayout(row_auto_recalculate)
    configure_assisted_controls(panel, root, preview_overlay_layout)
    panel.cv_configuration_grid = ResponsiveWidgetGrid(
        (algo_group, method_params_c, panel.automatic_section, panel.point_prompt_group),
        panel.configuration_stage,
    )
    configuration_stage_layout.addWidget(panel.cv_configuration_grid)

    diagnostics_col.addStretch()

    panel.layout_controller = PanelLayoutController(panel)
    row_auto_recalculate.addWidget(panel.layout_controller.button)
    _install_preview_selection(panel, preview_col)
    retranslate_layout_sections(panel)
    from .plugin_host import install_cv_plugins
    install_cv_plugins(panel)
