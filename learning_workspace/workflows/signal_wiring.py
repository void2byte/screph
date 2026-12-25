"""Signal wiring.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QApplication

from learning_data import SegmentationProposalDecisionKind

from ..display_mode import LearningDisplayMode

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator


def connect_signals(workspace: LearningWorkspaceCoordinator) -> None:
    workspace._main_window.capture_tabs.currentChanged.connect(
        workspace._on_capture_tab_changed
    )
    for panel in (
        workspace.classification_panel,
        workspace.detection_panel,
        workspace.segmentation_panel,
    ):
        panel.create_dataset_requested.connect(workspace._create_dataset)
        panel.dataset_selected.connect(workspace._open_dataset)
        panel.class_selected.connect(workspace._set_handoff_class)
        panel.import_files_requested.connect(workspace._choose_import_files)
        panel.import_folder_requested.connect(workspace._choose_import_folder)
        panel.add_class_requested.connect(workspace._add_class)
        panel.sample_preview_requested.connect(workspace._preview_sample)
        sample_edit_requested = getattr(panel, "sample_edit_requested", None)
        if sample_edit_requested is not None:
            sample_edit_requested.connect(workspace._open_sample)
        panel.operation_failed.connect(workspace._show_operation_failure)
        panel.dataset_changed.connect(workspace._on_dataset_changed)
    workspace.canvas_adapter.sample_opened.connect(workspace._on_sample_opened)
    workspace.training_panel.create_dataset_requested.connect(workspace._create_dataset)
    workspace.training_panel.dataset_next_step_requested.connect(
        workspace._focus_dataset_next_step
    )
    workspace.training_panel.tutorial_training_requested.connect(
        workspace._start_demo_training_suite
    )
    workspace.training_panel.advanced_mode_requested.connect(
        lambda: workspace._set_display_mode(LearningDisplayMode.ADVANCED)
    )
    workspace.training_panel.training_requested.connect(workspace._start_training)
    workspace.training_panel.environment_probe_requested.connect(
        workspace._request_training_environment_probe
    )
    workspace.training_panel.runtime_dependencies_requested.connect(
        workspace._open_training_runtime_dependencies
    )
    workspace.training_panel.pretrained_weights_install_requested.connect(
        workspace._start_pretrained_weights_install
    )
    workspace.training_panel.pretrained_weights_cancel_requested.connect(
        workspace._cancel_pretrained_weights_install
    )
    workspace.training_panel.training_continue_requested.connect(
        workspace._continue_training
    )
    workspace.training_panel.training_resume_requested.connect(
        workspace._resume_training
    )
    workspace.training_panel.cancel_requested.connect(workspace._cancel_training)
    workspace.training_panel.run_snapshot_requested.connect(
        workspace._export_run_snapshot
    )
    workspace.training_panel.run_runtime_requested.connect(
        workspace._open_training_run_runtime
    )
    workspace.training_panel.run_comparison_requested.connect(
        workspace._compare_training_runs
    )
    workspace.training_panel.final_evaluation_requested.connect(
        workspace._request_final_evaluation
    )
    workspace.training_panel.preprocessing_preview_previous_requested.connect(
        workspace._show_previous_preprocessing_preview
    )
    workspace.training_panel.preprocessing_preview_next_requested.connect(
        workspace._show_next_preprocessing_preview
    )
    workspace.training_panel.preprocessing_preview_variant_requested.connect(
        workspace._refresh_preprocessing_preview
    )
    workspace.training_panel.error_sample_requested.connect(
        workspace._open_evaluation_error_sample
    )
    workspace.training_panel.correction_draft_requested.connect(
        workspace._create_correction_draft
    )
    workspace.training_panel.promotion_requested.connect(
        workspace._request_model_promotion
    )
    workspace.training_panel.export_requested.connect(workspace._request_model_export)
    workspace.training_panel.application_profile_requested.connect(
        workspace._request_model_application_profile
    )
    workspace.training_panel.active_model_requested.connect(
        workspace._request_make_model_active
    )
    workspace.training_panel.inference_preview_requested.connect(
        workspace._request_inference_preview
    )
    workspace.training_panel.model_runtime_requested.connect(
        workspace._open_image_model_runtime
    )
    workspace.training_panel.inference_previous_requested.connect(
        workspace._show_previous_inference_result
    )
    workspace.training_panel.inference_next_requested.connect(
        workspace._show_next_inference_result
    )
    workspace.training_panel.inference_close_requested.connect(
        workspace._close_inference_preview
    )
    workspace.training_panel.inference_threshold_changed.connect(
        workspace._rerender_inference_result
    )
    workspace.detection_panel.annotation_import_requested.connect(
        workspace._choose_detection_annotation_import
    )
    workspace.detection_panel.annotation_export_requested.connect(
        workspace._choose_detection_annotation_export
    )
    workspace.segmentation_panel.annotation_import_requested.connect(
        workspace._choose_segmentation_annotation_import
    )
    workspace.segmentation_panel.annotation_export_requested.connect(
        workspace._choose_segmentation_annotation_export
    )
    workspace.segmentation_panel.proposal_run_requested.connect(
        workspace._request_segmentation_proposals
    )
    workspace.segmentation_panel.proposal_accept_requested.connect(
        lambda: workspace._decide_segmentation_proposals(
            SegmentationProposalDecisionKind.ACCEPT
        )
    )
    workspace.segmentation_panel.proposal_reject_requested.connect(
        lambda: workspace._decide_segmentation_proposals(
            SegmentationProposalDecisionKind.REJECT
        )
    )
    workspace.segmentation_panel.proposal_unsure_requested.connect(
        lambda: workspace._decide_segmentation_proposals(
            SegmentationProposalDecisionKind.UNSURE
        )
    )
    workspace.segmentation_panel.proposal_correction_requested.connect(
        workspace._correct_segmentation_proposal_decisions
    )
    workspace.segmentation_panel.proposal_history_visibility_changed.connect(
        workspace._on_segmentation_proposal_history_visibility_changed
    )
    workspace.segmentation_panel.proposal_selection_changed.connect(
        workspace._render_segmentation_proposals
    )
    workspace.segmentation_panel.proposal_queue_open_requested.connect(
        workspace._open_queued_segmentation_proposals
    )
    workspace.segmentation_panel.proposal_cancel_requested.connect(
        workspace._cancel_segmentation_proposals
    )
    workspace.segmentation_panel.prompt_model_install_requested.connect(
        workspace._start_prompt_model_install
    )
    workspace.segmentation_panel.prompt_model_cancel_requested.connect(
        workspace._cancel_prompt_model_install
    )
    workspace.segmentation_panel.prompt_segmentation_requested.connect(
        workspace._request_prompt_segmentation
    )
    workspace.segmentation_panel.mask_propagation_requested.connect(
        workspace._request_mask_propagation
    )
    workspace.segmentation_panel.mask_propagation_cancel_requested.connect(
        workspace._cancel_mask_propagation
    )
    workspace.segmentation_panel.mask_propagation_provider_changed.connect(
        workspace._on_mask_propagation_provider_changed
    )
    workspace.segmentation_panel.mask_propagation_model_install_requested.connect(
        workspace._start_mask_propagation_model_install
    )
    workspace.segmentation_panel.mask_propagation_model_cancel_requested.connect(
        workspace._cancel_mask_propagation_model_install
    )
    workspace.segmentation_panel.mask_propagation_runtime_requested.connect(
        lambda: workspace._open_runtime_dependencies("ml.runtime")
    )
    workspace.segmentation_canvas.selection_changed.connect(
        workspace._refresh_mask_propagation_context
    )
    workspace.segmentation_canvas.instances_changed.connect(
        workspace._on_mask_propagation_instances_changed
    )
    workspace.detection_canvas.tool_changed.connect(
        workspace._on_learning_canvas_tool_changed
    )
    workspace.segmentation_canvas.tool_changed.connect(
        workspace._on_learning_canvas_tool_changed
    )
    workspace._canvas_controller.document_tool_handler_changed.connect(
        workspace._on_document_tool_handler_changed
    )
    workspace._canvas_controller.document_gesture_started.connect(
        workspace._on_document_gesture_started
    )
    tools_panel = getattr(workspace._main_window, "tools_panel", None)
    selector_mode_changed = getattr(tools_panel, "mode_changed", None)
    if selector_mode_changed is not None:
        selector_mode_changed.connect(workspace._on_selector_tool_selected)
        selector_mode_changed.connect(workspace._on_dataset_target_mode_changed)
    canvas_mode_changed = getattr(workspace._canvas_controller, "mode_changed", None)
    if canvas_mode_changed is not None:
        canvas_mode_changed.connect(workspace._on_dataset_target_mode_changed)
    element_controller = getattr(
        workspace._canvas_controller, "element_controller", None
    )
    if element_controller is not None:
        element_controller.element_created.connect(
            workspace._on_selector_element_created
        )
    cv_panel = getattr(workspace._main_window, "cv_panel_widget", None)
    result_persisted = getattr(cv_panel, "result_persisted", None)
    if result_persisted is not None:
        result_persisted.connect(workspace._on_cv_result_persisted)
    application = QApplication.instance()
    if application is not None:
        application.focusChanged.connect(workspace._on_focus_changed)
