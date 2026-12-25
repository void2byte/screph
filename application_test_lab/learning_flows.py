"""Live Learning data handoff and workspace interface scenarios."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4
import numpy as np
from PySide6.QtCore import QCoreApplication, QEventLoop, QItemSelectionModel, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QTableWidget
from learning_data import ClassificationDraftStore, ImageClassDefinition
from learning_workspace.workflows import canvas_handoff as learning_canvas_handoff
from learning_workspace.training_environment_dialog import source_tree_ml_runtime_pack_path
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject

from .context import ScenarioContext


def _demo_dataset(context: ScenarioContext) -> dict[str, Any]:
    store = context.ensure_demo_dataset()
    coordinator = context.ensure_learning()
    summary = store.summary()
    classes = store.list_classes()
    if summary.sample_count != 300 or len(classes) != 5:
        raise RuntimeError("Bundled demo dataset contract differs")
    panel = coordinator.classification_panel
    if not panel.demo_guide_widget.isVisibleTo(coordinator.learning_page):
        raise RuntimeError("Bundled demo guidance is not visible")
    if not panel.demo_help_button.toolTip():
        raise RuntimeError("Bundled demo help action has no tooltip")
    if not coordinator.training_panel.start_button.toolTip():
        raise RuntimeError("Training preparation action has no readiness tooltip")
    if not coordinator.training_panel.next_step_title_label.text().strip():
        raise RuntimeError("Bundled demo does not expose an explicit next step")
    if not coordinator.training_panel.next_step_button.text().strip():
        raise RuntimeError("Bundled demo next step has no action")
    if (
        coordinator.training_panel.next_step_button.isVisible()
        and not coordinator.training_panel.next_step_button.isEnabled()
    ):
        raise RuntimeError("Bundled demo exposes a disabled next-step action")
    focused_environment_dialog = False
    local_runtime_pack_detected = False
    if (
        getattr(coordinator.training_panel, "_next_step_action", "") == "start"
        and getattr(coordinator, "_ml_runtime_status", "unknown") != "valid"
    ):
        if coordinator.training_panel.next_step_button.text() != "Начать обучение":
            raise RuntimeError(
                "Training primary action is not labeled as model training"
            )
        coordinator.training_panel.next_step_button.click()
        dialog = getattr(coordinator, "_training_environment_dialog", None)
        if dialog is None or not dialog.isVisible():
            raise RuntimeError(
                "Training preparation did not open the focused environment dialog"
            )
        if dialog.findChildren(QTableWidget):
            raise RuntimeError(
                "Training environment dialog leaked the all-components dependency table"
            )
        if "датасет" not in dialog.intro_label.text().lower():
            raise RuntimeError(
                "Training environment dialog does not explain dataset continuity"
            )
        if not dialog.advanced_button.isVisible():
            raise RuntimeError(
                "Training environment dialog has no explicit advanced settings path"
            )
        expected_source_pack = source_tree_ml_runtime_pack_path()
        if expected_source_pack is not None:
            selected_pack = Path(dialog.pack_path_edit.text()).resolve(strict=False)
            if selected_pack != expected_source_pack.resolve(strict=False):
                raise RuntimeError(
                    "Training environment dialog did not select the source-tree ML Runtime Pack"
                )
            if "локальный" not in dialog.pack_source_label.text().lower():
                raise RuntimeError(
                    "Training environment dialog does not identify the local project pack"
                )
            local_runtime_pack_detected = True
        focused_environment_dialog = True
        dialog.close()
    return {
        "draft_id": summary.draft_id,
        "sample_count": summary.sample_count,
        "class_names": [item.name for item in classes],
        "revision": store.revision,
        "demo_guidance_visible": True,
        "next_step": coordinator.training_panel.next_step_title_label.text(),
        "next_step_action": coordinator.training_panel.next_step_button.text(),
        "focused_environment_dialog": focused_environment_dialog,
        "local_runtime_pack_detected": local_runtime_pack_detected,
        "context_help_topics": ["dataset", "demo", "training", "results", "model"],
    }



def _create_live_classification_dataset(
    context: ScenarioContext,
    *,
    name: str,
    class_id: str,
    class_name: str,
) -> ClassificationDraftStore:
    coordinator = context.ensure_learning()
    coordinator.activate(open_canvas_sample=False)
    database = (
        coordinator.scope_root
        / "datasets"
        / f"test-lab-{uuid4().hex}"
        / "draft.sqlite3"
    )
    database.parent.mkdir(parents=True, exist_ok=True)
    with ClassificationDraftStore.create(
        database,
        draft_id=f"dataset:test-lab-{uuid4().hex}",
        name=name,
    ) as store:
        store.add_classes(
            (ImageClassDefinition(class_id, class_name, "#6f8b72"),),
            expected_revision=store.revision,
        )
    coordinator._refresh_dataset_choices(preferred_path=str(database.resolve()), open_canvas_sample=False)
    store = coordinator.current_store
    if not isinstance(store, ClassificationDraftStore):
        raise RuntimeError("Live handoff did not open a classification dataset")
    return store



def _live_canvas_source(*, source_ref: str) -> CanvasImageSource:
    image = QImage(32, 24, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#343a34"))
    context = CanvasImageContext.from_image_size(
        width=image.width(),
        height=image.height(),
        capture_context={
            "source_image_ref": source_ref,
            "source_split_group_id": source_ref,
        },
    )
    return CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=source_ref,
    )



def _with_quick_handoff_choices(coordinator, *, class_id: str, callback) -> None:
    missing = object()
    choose_dataset = coordinator.__dict__.get(
        "_choose_dataset_for_quick_handoff",
        missing,
    )
    show_failure = coordinator.__dict__.get("_show_operation_failure", missing)
    exec_class_menu = learning_canvas_handoff._exec_quick_class_menu

    def fail_scenario(message):
        # Surface the actual owner error instead of blocking this automated
        # scenario in a modal dialog until its timeout destroys the window.
        raise RuntimeError(str(message))

    def choose_and_close_class_menu(menu, _position):
        selected_action = next(
            (
                action
                for action in menu.actions()
                if str(action.data() or "") == str(class_id)
            ),
            None,
        )
        menu.close()
        if selected_action is None:
            raise RuntimeError(
                f"Quick handoff class menu has no action for {class_id!r}"
            )
        return selected_action

    try:
        coordinator._choose_dataset_for_quick_handoff = lambda **_kwargs: True
        coordinator._show_operation_failure = fail_scenario
        learning_canvas_handoff._exec_quick_class_menu = (
            choose_and_close_class_menu
        )
        callback()
    finally:
        learning_canvas_handoff._exec_quick_class_menu = exec_class_menu
        if choose_dataset is missing:
            delattr(coordinator, "_choose_dataset_for_quick_handoff")
        else:
            coordinator._choose_dataset_for_quick_handoff = choose_dataset
        if show_failure is missing:
            delattr(coordinator, "_show_operation_failure")
        else:
            coordinator._show_operation_failure = show_failure



def _canvas_region_to_dataset(context: ScenarioContext) -> dict[str, Any]:
    class_id = "class:test-lab-canvas"
    store = _create_live_classification_dataset(
        context,
        name="Test Lab · Canvas handoff",
        class_id=class_id,
        class_name="Canvas region",
    )
    selector = context.ensure_selector()
    coordinator = context.ensure_learning()
    source = _live_canvas_source(source_ref=f"test-lab:canvas:{uuid4().hex}")
    selector.canvas_controller.set_image_source(source)
    source = selector.canvas_controller.image_source
    element = ScreenElement(
        5,
        4,
        19,
        15,
        id=f"test-lab-canvas-{uuid4().hex}",
        name="Dataset region",
        properties={
            "geometry_source_revision": selector.canvas_controller.geometry_source_revision_token(),
            "geometry_source_size_px": {"w": source.image.width(), "h": source.image.height()},
            "learning_handoff": {
                "format": "screph.learning-canvas-handoff.v1",
                "route": "dataset_direct",
            }
        },
    )
    selector.canvas_controller.create_element(element, skip_signal=True)
    _with_quick_handoff_choices(
        coordinator,
        class_id=class_id,
        callback=lambda: coordinator.import_frame(element.id),
    )
    samples = store.list_samples(limit=10)
    if len(samples) != 1:
        raise RuntimeError("Canvas handoff did not create exactly one sample")
    sample = samples[0]
    if (sample.width, sample.height) != (14, 11):
        raise RuntimeError("Classification region was not materialized as a crop")
    if sample.state.label_id != class_id:
        raise RuntimeError("Canvas handoff lost the selected class")
    if selector.canvas_controller.image_source is not source:
        raise RuntimeError("Canvas handoff replaced the active source image")
    return {
        "draft_id": store.draft_id,
        "sample_id": sample.sample_id,
        "class_id": sample.state.label_id,
        "crop_size": [sample.width, sample.height],
        "canvas_source_preserved": True,
        "route": "dataset_direct",
    }



def _roi_result_to_dataset(context: ScenarioContext) -> dict[str, Any]:
    class_id = "class:test-lab-roi"
    store = _create_live_classification_dataset(
        context,
        name="Test Lab · ROI handoff",
        class_id=class_id,
        class_name="ROI result",
    )
    selector = context.ensure_selector()
    coordinator = context.ensure_learning()
    source = _live_canvas_source(source_ref=f"test-lab:roi:{uuid4().hex}")
    selector.canvas_controller.set_image_source(source)
    source = selector.canvas_controller.image_source
    element = ScreenElement(
        6,
        5,
        18,
        15,
        id=f"test-lab-roi-{uuid4().hex}",
        name="ROI dataset region",
        properties={
            "geometry_source_revision": selector.canvas_controller.geometry_source_revision_token(),
            "geometry_source_size_px": {"w": source.image.width(), "h": source.image.height()},
            "learning_handoff": {
                "format": "screph.learning-canvas-handoff.v1",
                "route": "roi_result_to_dataset",
            }
        },
    )
    selector.canvas_controller.create_element(element, skip_signal=True)
    selector.canvas_controller.set_selection_subject(
        SelectionSubject.element(element.id)
    )

    roi = np.zeros((10, 12, 3), dtype=np.uint8)
    roi[:, :] = (48, 104, 72)
    mask = np.zeros((10, 12), dtype=np.uint8)
    mask[1:9, 2:10] = 255
    token = selector.canvas_controller.build_selection_context_token(element.id)
    coordinator._freeze_canvas_dataset_intent(element.id, source, class_id)
    panel = selector.cv_panel_widget
    missing = object()
    temporary_state = {
        name: getattr(panel, name, missing)
        for name in (
            "_allow_legacy_cv_recipe_adapter",
            "last_roi",
            "last_mask",
            "last_contours",
            "_last_roi_shape_mask",
            "_last_roi_input_token",
            "_selection_context_status",
            "current_selection_context_token",
        )
    }
    try:
        panel._allow_legacy_cv_recipe_adapter = True
        panel.last_roi = roi
        panel.last_mask = mask
        panel.last_contours = None
        panel._last_roi_shape_mask = np.full((10, 12), 255, dtype=np.uint8)
        panel._last_roi_input_token = {
            "canonical_source_ref": source.source_ref,
            "canonical_source_sha256": "sha256:" + source.context.source_image_sha256.removeprefix("sha256:"),
            "canonical_source_split_group_id": source.source_ref,
            "geometry": [32, 24],
            "roi_window_px": {"x": 6, "y": 5, "w": 12, "h": 10},
            "selection_geometry": element.geometry_v1.to_payload(),
            "selection_context": token.to_dict(),
        }
        panel._selection_context_status = "current"
        panel.current_selection_context_token = lambda: token
        metadata = _persist_cv_bundle_for_panel(
            panel,
            series_kind="cv_result",
            primary_output_kind="cutout",
            result_frame=CVFrame(image=roi, base_image=roi, mask=mask),
        )
    finally:
        for name, value in temporary_state.items():
            if value is missing:
                try:
                    delattr(panel, name)
                except AttributeError:
                    pass
            else:
                setattr(panel, name, value)
    if not metadata:
        raise RuntimeError("ROI processing did not persist a canonical result bundle")
    _with_quick_handoff_choices(
        coordinator,
        class_id=class_id,
        callback=lambda: coordinator._run_cv_result_handoff(metadata),
    )
    samples = store.list_samples(limit=10)
    if len(samples) != 1:
        raise RuntimeError("ROI handoff did not create exactly one sample")
    sample = samples[0]
    if sample.state.label_id != class_id:
        raise RuntimeError("ROI handoff lost the selected class")
    if selector.canvas_controller.image_source is not source:
        raise RuntimeError("ROI handoff replaced the active source image")
    return {
        "draft_id": store.draft_id,
        "sample_id": sample.sample_id,
        "class_id": sample.state.label_id,
        "result_size": [sample.width, sample.height],
        "run_id": str(metadata.get("run_id") or ""),
        "canvas_source_preserved": True,
        "route": "roi_result_to_dataset",
    }



def _edit_label(context: ScenarioContext) -> dict[str, Any]:
    store = context.ensure_demo_dataset()
    panel = context.ensure_learning().classification_panel
    classes = tuple(store.list_classes())
    if len(classes) != 5:
        raise RuntimeError("Label-edit scenario requires the five Flowers demo classes")
    sample = store.list_samples(limit=1)[0]
    source_class_id = sample.state.label_id
    target_index = 1 if source_class_id == classes[0].class_id else 0
    target_class = classes[target_index]
    model_index = panel.model.ensure_sample_loaded(sample.sample_id)
    if not model_index.isValid():
        raise RuntimeError("Demo sample is absent in the visible GUI model")
    panel.sample_view.selectionModel().select(
        model_index,
        QItemSelectionModel.SelectionFlag.ClearAndSelect,
    )
    panel.sample_view.setCurrentIndex(model_index)
    revision_before = store.revision
    button = panel.class_button(target_class.class_id)
    if button is None:
        raise RuntimeError("Target class button is absent")
    button.click()
    edited = store.get_sample(sample.sample_id)
    if edited.state.label_id != target_class.class_id:
        raise RuntimeError("GUI class button did not change the selected sample")
    if store.revision != revision_before + 1:
        raise RuntimeError("GUI label edit did not produce exactly one revision")
    return {
        "sample_id": sample.sample_id,
        "source_class_id": source_class_id,
        "target_class_id": target_class.class_id,
        "revision_before": revision_before,
        "revision_after": store.revision,
    }



def _model_integration_ui(context: ScenarioContext) -> dict[str, Any]:
    coordinator = context.ensure_learning()
    panel = coordinator.training_panel
    required = (
        "promoted_combo",
        "make_active_button",
        "application_profile_button",
        "export_button",
    )
    missing = [name for name in required if getattr(panel, name, None) is None]
    if missing:
        raise RuntimeError(
            "Model integration controls are missing: " + ", ".join(missing)
        )
    if panel.minimumWidth() < 400:
        raise RuntimeError("Model training panel can compress below its contract")
    if panel.workspace_tabs.count() != 3:
        raise RuntimeError("Model training workflow is not split into focused pages")
    page_scrolls = (
        panel.setup_scroll,
        panel.results_scroll,
        panel.model_scroll,
    )
    if any(
        scroll.horizontalScrollBarPolicy()
        != Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        for scroll in page_scrolls
    ):
        raise RuntimeError("Model training pages permit horizontal overflow")
    if panel.promote_button.text() == panel.make_active_button.text():
        raise RuntimeError("Promotion and active-model selection are ambiguous")
    original_mode = coordinator.display_mode
    try:
        coordinator._set_display_mode("simple", persist=False)
        if panel.simple_settings_group.isHidden():
            raise RuntimeError("Simple training settings are not visible")
        if not panel.advanced_settings_group.isHidden():
            raise RuntimeError("Advanced settings leak into simple mode")
        if coordinator.import_files_action.isVisible():
            raise RuntimeError("Duplicate import action leaks into simple mode")
        if not coordinator.add_data_toolbar_action.isVisible():
            raise RuntimeError("Compact Add data menu is absent in simple mode")

        coordinator._set_display_mode("advanced", persist=False)
        if not panel.simple_settings_group.isHidden():
            raise RuntimeError("Simple recipes leak into advanced mode")
        if panel.advanced_settings_group.isHidden():
            raise RuntimeError("Advanced launch settings are hidden")
        if not panel.launch_summary_label.text().strip():
            raise RuntimeError("Advanced launch summary is empty")
    finally:
        coordinator._set_display_mode(original_mode, persist=False)
    context.selector.capture_tabs.setCurrentWidget(coordinator.learning_page)
    # Settle the page switch and queued thumbnail relayout before capturing.
    QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    screenshot_path = context.workspace_root / "learning" / "workspace-layout.png"
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    if not context.selector.grab().save(str(screenshot_path)):
        raise RuntimeError("Could not save the Learning workspace screenshot")
    return {
        "panel_minimum_width": panel.minimumWidth(),
        "workspace_pages": panel.workspace_tabs.count(),
        "controls": list(required),
        "display_modes": ["simple", "advanced"],
        "shared_configuration": True,
        "project_model_count": panel.promoted_combo.count(),
        "workspace_screenshot": str(screenshot_path),
        "training_viewport_height": panel.setup_scroll.viewport().height(),
    }

