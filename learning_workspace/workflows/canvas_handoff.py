"""Canvas handoff.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QAction, QCursor
from PySide6.QtWidgets import QLineEdit, QMenu, QWidgetAction

from learning_data import ClassificationDraftStore, ImageClassDefinition
from screen_selector.selector.application.creation_tools import (
    learning_handoff_route_from_properties,
)
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind

from ..dataset_wizard import DatasetSourceChoice
from ..canvas_dataset_receipts import CanvasDatasetReceiptError, assert_cv_result_matches_intent, assert_frozen_intent_matches
from ..selector_import import (
    CvResultDatasetRepresentation,
    SelectorDatasetImportError,
    materialize_selector_import,
    prepare_cv_result_import,
    prepare_selector_import,
)

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")

from .datasets import _LEARNING_COLORS


def on_selector_element_created(
    workspace: LearningWorkspaceCoordinator, element_id: str
) -> None:
    try:
        element = workspace._main_window.selection_manager.get_element_by_id(element_id)
    except Exception:
        logger.exception("Learning handoff could not resolve created Canvas element")
        return
    route = learning_handoff_route_from_properties(getattr(element, "properties", {}))
    if route in {"dataset_direct", "roi_result_to_dataset"}:
        source = workspace._canvas_controller.image_source
        if not workspace._ensure_dataset_for_quick_handoff():
            return
        class_id = workspace._resolve_quick_handoff_class(
            prompt=QCoreApplication.translate(
                "LearningWorkspaceCoordinator", "К какому классу относится выделенная область?"
            )
        )
        if class_id is None:
            return
        try:
            frozen_intent = workspace._freeze_canvas_dataset_intent(element_id, source, class_id)
        except Exception as error:
            workspace._show_operation_failure(str(error))
            return
    if route == "dataset_direct":
        QTimer.singleShot(
            0,
            lambda element_id=element_id, source=source, intent_id=frozen_intent.intent_id: (
                workspace._run_direct_selector_handoff(element_id, source, expected_intent_id=intent_id)
            ),
        )
        return
    if route == "roi_result_to_dataset":
        QTimer.singleShot(0, workspace._open_roi_dataset_handoff)


def run_direct_selector_handoff(
    workspace: LearningWorkspaceCoordinator, element_id: str, source, *, expected_intent_id: str | None = None,
) -> None:
    try:
        element = workspace._main_window.selection_manager.get_element_by_id(element_id)
    except Exception:
        return
    if element is None:
        return
    intent = workspace.canvas_dataset_receipts.intent_for(element_id)
    if intent is None:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Dataset destination was not frozen when the Canvas frame was created.",
            )
        )
        return
    if expected_intent_id is not None and intent.intent_id != expected_intent_id:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "The frozen Canvas target was replaced before this import could run.",
            )
        )
        return
    workspace._import_canvas_geometry(
        element.geometry_v1,
        source_override=source,
        open_sample=False,
        initial_class_id=intent.class_id,
        selector_element_id=element_id,
        frozen_intent=intent,
    )


def open_roi_dataset_handoff(workspace: LearningWorkspaceCoordinator) -> None:
    capture_tabs = workspace._main_window.capture_tabs
    roi_page = workspace._main_window.cv_panel_scroll
    roi_index = capture_tabs.indexOf(roi_page)
    if roi_index < 0:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Вкладка «Компьютерное зрение» недоступна в панели работы с изображениями.",
            )
        )
        return
    capture_tabs.setCurrentIndex(roi_index)
    workspace._main_window.statusBar().showMessage(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Область передана во вкладку «Компьютерное зрение». Настройте схему и нажмите «Запустить и сохранить»; сохранённый результат будет предложено добавить в датасет.",
        ),
        12000,
    )


def on_cv_result_persisted(
    workspace: LearningWorkspaceCoordinator, payload: object
) -> None:
    metadata = dict(payload or {}) if isinstance(payload, dict) else {}
    if metadata:
        QTimer.singleShot(
            0,
            lambda metadata=metadata: workspace._run_cv_result_handoff(metadata),
        )


def run_cv_result_handoff(
    workspace: LearningWorkspaceCoordinator, metadata: dict[str, object]
) -> None:
    element_id = str(metadata.get("element_id") or "").strip()
    run_id = str(metadata.get("run_id") or "").strip()
    if not element_id or not run_id:
        return
    try:
        element = workspace._main_window.selection_manager.get_element_by_id(element_id)
    except Exception:
        return
    if (
        learning_handoff_route_from_properties(getattr(element, "properties", {}))
        != "roi_result_to_dataset"
    ):
        return
    handoff_identity = (element_id, run_id)
    if handoff_identity in workspace._handled_cv_handoff_runs:
        return
    output_kind = str(metadata.get("primary_output_kind") or QCoreApplication.translate(
        "LearningMessages",
        "результат",
    ))
    intent = workspace.canvas_dataset_receipts.intent_for(element_id)
    if intent is None:
        workspace._show_operation_failure(QCoreApplication.translate("LearningWorkspaceCoordinator", "Dataset destination was not frozen when the Canvas frame was created."))
        return
    store = intent.store
    artifacts = workspace._artifacts
    if store is None or artifacts is None:
        return
    if workspace._resolve_receipt_store(intent.dataset_id) is not store:
        workspace._show_operation_failure(QCoreApplication.translate("LearningWorkspaceCoordinator", "Frozen Learning dataset is no longer available."))
        return
    representation = workspace._cv_result_representation(store)
    initial_class_id = intent.class_id
    try:
        assert_frozen_intent_matches(
            intent,
            source=workspace._canvas_controller.image_source,
            geometry=element.geometry_v1.to_payload(),
        )
        assert_cv_result_matches_intent(intent, metadata)
        workspace.canvas_dataset_receipts.bind_cv_run(
            element_id, run_id, intent.intent_id
        )
        plan = prepare_cv_result_import(
            metadata,
            dataset_id=store.draft_id,
            initial_class_id=initial_class_id,
            representation=representation,
        )
        result: dict[str, object] = {}
        workspace.canvas_dataset_receipts.materialize(
            element_id,
            materialize=lambda frozen: result.setdefault("value", materialize_selector_import(plan, artifacts=artifacts, store=frozen.store)),
            properties=element.properties,
        )
        materialized = result["value"]
    except (CanvasDatasetReceiptError, SelectorDatasetImportError) as error:
        workspace._show_operation_failure(str(error))
        return
    except Exception as error:
        logger.exception("Canonical ROI result import failed")
        workspace._show_operation_failure(str(error))
        return
    workspace._handled_cv_handoff_runs.add(handoff_identity)
    workspace._record_selector_dataset_binding(
        element_id, store, class_id=initial_class_id
    )
    workspace._finish_canvas_sample_import(
        materialized,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Результат ROI ({kind}) добавлен: {width}×{height} px.",
        ).format(
            kind=output_kind,
            width=materialized.sample.width,
            height=materialized.sample.height,
        ),
        open_sample=False,
    )


def cv_result_representation(store) -> CvResultDatasetRepresentation:
    if isinstance(store, ClassificationDraftStore):
        return CvResultDatasetRepresentation.DERIVED_OUTPUT
    return CvResultDatasetRepresentation.CANONICAL_SOURCE_WITH_MASK


def ensure_dataset_for_quick_handoff(workspace: LearningWorkspaceCoordinator) -> bool:
    if workspace._training_data_locked():
        return False
    workspace._ensure_project_scope(open_canvas_sample=False)
    if workspace._store is not None:
        return True
    return workspace._create_dataset(
        fixed_source=DatasetSourceChoice.CANVAS_AREA,
        defer_canvas_area_import=True,
    )


def choose_quick_handoff_class(
    workspace: LearningWorkspaceCoordinator, *, prompt: str
) -> str | None:
    if not workspace._dataset_mutation_available():
        return None
    mutation_context = workspace._dataset_mutation_context()
    store = workspace._store
    if store is None:
        return None
    classes = store.list_classes()
    selected_class = workspace._handoff_classes.get(store.draft_id)
    menu = QMenu(workspace._main_window)
    menu.setObjectName("learningQuickClassMenu")
    menu_title = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "Класс текущей разметки",
    )
    menu.setTitle(menu_title)
    menu.setAccessibleName(menu_title)
    prompt_action = menu.addAction(str(prompt))
    prompt_action.setObjectName("learningQuickClassPromptAction")
    prompt_action.setEnabled(False)
    menu.addSeparator()
    create_placeholder = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "Найти или добавить класс…",
    )
    create_name_edit = QLineEdit(menu)
    create_name_edit.setObjectName("learningQuickClassNameEdit")
    create_name_edit.setPlaceholderText(create_placeholder)
    create_name_edit.setAccessibleName(create_placeholder)
    create_name_edit.setClearButtonEnabled(True)
    placeholder_width = create_name_edit.fontMetrics().horizontalAdvance(
        create_placeholder + "    "
    )
    create_name_edit.setMinimumWidth(
        max(create_name_edit.sizeHint().width(), placeholder_width)
    )
    create_widget_action = QWidgetAction(menu)
    create_widget_action.setObjectName("learningQuickClassCreateWidgetAction")
    create_widget_action.setDefaultWidget(create_name_edit)
    menu.addAction(create_widget_action)
    suggestions_separator = menu.addSeparator()
    suggestions_separator.setVisible(bool(classes))
    class_actions: list[tuple[QAction, str]] = []
    for index, item in enumerate(classes):
        action = menu.addAction(item.name)
        action.setObjectName(f"learningQuickClassAction{index}")
        action.setData(item.class_id)
        action.setCheckable(True)
        action.setChecked(item.class_id == selected_class)
        normalized_name = " ".join(item.name.casefold().split())
        class_actions.append((action, normalized_name))
    created_names: list[str] = []

    def filter_class_suggestions(text: str) -> None:
        query_tokens = tuple(str(text).casefold().split())
        visible_count = 0
        for action, normalized_name in class_actions:
            visible = all(token in normalized_name for token in query_tokens)
            action.setVisible(visible)
            if visible:
                visible_count += 1
        suggestions_separator.setVisible(bool(visible_count))

    def submit_new_class() -> None:
        name = create_name_edit.text().strip()
        if not name:
            return
        created_names.append(name)
        menu.close()

    create_name_edit.returnPressed.connect(submit_new_class)
    create_name_edit.textChanged.connect(filter_class_suggestions)
    menu.aboutToShow.connect(
        lambda: create_name_edit.setFocus(Qt.FocusReason.PopupFocusReason)
    )
    selected_action = _exec_quick_class_menu(menu, QCursor.pos())
    selected_class_id = (
        str(selected_action.data() or "").strip()
        if selected_action is not None and selected_action is not create_widget_action
        else ""
    )
    created_name = created_names[-1] if created_names else ""
    menu.deleteLater()
    try:
        workspace._require_dataset_mutation(context=mutation_context)
    except ValueError as error:
        workspace._show_operation_failure(str(error))
        return None
    if selected_class_id:
        workspace._set_handoff_class(selected_class_id)
        return selected_class_id
    if not created_name:
        return None

    name = created_name
    for item in classes:
        if item.name.casefold() == name.casefold():
            workspace._set_handoff_class(item.class_id)
            return item.class_id
    class_id = f"class:{uuid4().hex}"
    try:
        store.add_classes(
            (
                ImageClassDefinition(
                    class_id=class_id,
                    name=name,
                    color=_LEARNING_COLORS[len(classes) % len(_LEARNING_COLORS)],
                ),
            ),
            expected_revision=store.revision,
        )
        workspace.dataset_panel.refresh_after_import()
        workspace.training_panel.refresh_readiness()
    except Exception as error:
        logger.exception("Quick handoff class creation failed")
        workspace._show_operation_failure(str(error))
        return None
    workspace._set_handoff_class(class_id)
    return class_id


def import_canvas_geometry(
    workspace: LearningWorkspaceCoordinator,
    geometry,
    *,
    source_override=None,
    open_sample: bool = True,
    initial_class_id: str | None = None,
    selector_element_id: str = "",
    frozen_intent=None,
) -> None:
    if not workspace._dataset_mutation_available():
        return
    store = frozen_intent.store if frozen_intent is not None else workspace._store
    artifacts = workspace._artifacts
    source = source_override or workspace._canvas_controller.image_source
    if store is None or artifacts is None or source is None:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Нет открытого датасета или изображения Canvas.",
            )
        )
        return
    try:
        workspace._require_dataset_mutation("dataset.import.canvas", store=store)
        if frozen_intent is not None and workspace._resolve_receipt_store(frozen_intent.dataset_id) is not store:
            raise SelectorDatasetImportError(QCoreApplication.translate("LearningWorkspaceCoordinator", "Frozen Learning dataset is no longer available."))
        if frozen_intent is not None:
            assert_frozen_intent_matches(
                frozen_intent, source=source, geometry=geometry.to_payload(),
            )
        plan = prepare_selector_import(
            source,
            dataset_id=(frozen_intent.dataset_id if frozen_intent is not None else store.draft_id),
            geometry=geometry,
            initial_class_id=initial_class_id,
            task_ref=store.summary().task_ref,
        )
        if frozen_intent is not None and selector_element_id:
            result: dict[str, object] = {}
            workspace.canvas_dataset_receipts.materialize(
                selector_element_id,
                materialize=lambda frozen: result.setdefault("value", materialize_selector_import(plan, artifacts=artifacts, store=frozen.store)),
                properties=workspace._main_window.selection_manager.get_element_by_id(selector_element_id).properties,
            )
            materialized = result["value"]
        else:
            materialized = materialize_selector_import(plan, artifacts=artifacts, store=store)
    except SelectorDatasetImportError as error:
        workspace._show_operation_failure(str(error))
        return
    except Exception as error:
        logger.exception("Selector Canvas import failed")
        workspace._show_operation_failure(str(error))
        return
    if selector_element_id:
        workspace._record_selector_dataset_binding(
            selector_element_id, store, class_id=initial_class_id
        )
    status_text = (
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Разметка добавлена к существующему исходному кадру.",
        )
        if materialized.reused_sample
        else QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Исходный кадр {width}×{height} px и разметка добавлены.",
        ).format(
            width=materialized.sample.width,
            height=materialized.sample.height,
        )
    )
    workspace._finish_canvas_sample_import(
        materialized,
        status_text,
        open_sample=open_sample,
    )


def record_selector_dataset_binding(
    workspace: LearningWorkspaceCoordinator, element_id: str, store,
    *, class_id: str | None = None,
) -> None:
    from copy import deepcopy

    from screen_selector.selector.domain.dataset_relations import (
        DATASET_BINDING_FORMAT,
        DATASET_BINDING_KEY,
        validate_dataset_binding,
    )
    from screen_selector.selector.domain.dataset_annotations import (
        DATASET_ANNOTATION_FORMAT,
        DATASET_ANNOTATION_KEY,
        validate_dataset_annotation,
    )

    element = workspace._main_window.selection_manager.get_element_by_id(element_id)
    if element is None:
        return
    summary = store.summary()
    binding = validate_dataset_binding(
        {
            "format": DATASET_BINDING_FORMAT,
            "dataset_id": summary.draft_id,
            "task_ref": summary.task_ref,
            "name": summary.name,
        }
    )
    updated = deepcopy(element)
    updated.properties[DATASET_BINDING_KEY] = binding
    if class_id is not None:
        definition = next(item for item in store.list_classes() if item.class_id == class_id)
        updated.properties[DATASET_ANNOTATION_KEY] = validate_dataset_annotation(
            {
                "format": DATASET_ANNOTATION_FORMAT,
                "dataset_id": summary.draft_id,
                "class_id": definition.class_id,
                "class_name": definition.name,
            },
            dataset_id=summary.draft_id,
        )
    else:
        updated.properties.pop(DATASET_ANNOTATION_KEY, None)
    if updated.properties == element.properties:
        return
    workspace._canvas_controller.update_element(updated)


def finish_canvas_sample_import(
    workspace: LearningWorkspaceCoordinator,
    materialized,
    status_text: str,
    *,
    open_sample: bool = True,
) -> None:
    workspace.dataset_panel.refresh_after_import()
    workspace.training_panel.refresh_readiness()
    if open_sample:
        workspace._open_sample(materialized.sample.sample_id)
    workspace.dataset_panel.status_label.setText(status_text)


def import_current_canvas_source(workspace: LearningWorkspaceCoordinator) -> None:
    if not workspace._dataset_mutation_available():
        return
    store = workspace._store
    artifacts = workspace._artifacts
    source = workspace._canvas_controller.image_source
    if store is None or artifacts is None or source is None:
        return
    geometry = None
    subject = workspace._canvas_controller.selection_subject
    if subject.kind is SelectionSubjectKind.ELEMENT:
        item = workspace._canvas_controller.visible_elements_map().get(subject.id)
        geometry = getattr(item, "geometry_v1", None)
    elif subject.kind is SelectionSubjectKind.FEATURE:
        item = workspace._canvas_controller.visible_features_map().get(subject.id)
        geometry = getattr(item, "geometry_v1", None)

    if geometry is not None:
        class_id = workspace._resolve_quick_handoff_class(
            prompt=QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "К какому классу относится выбранная область?",
            )
        )
        if class_id is None:
            return
        workspace._import_canvas_geometry(
            geometry,
            initial_class_id=class_id,
            selector_element_id=(
                subject.id if subject.kind is SelectionSubjectKind.ELEMENT else ""
            ),
        )
        return
    try:
        workspace._require_dataset_mutation("dataset.import.canvas", store=store)
        plan = prepare_selector_import(source, dataset_id=store.draft_id)
        materialized = materialize_selector_import(
            plan,
            artifacts=artifacts,
            store=store,
        )
    except SelectorDatasetImportError as error:
        workspace._show_operation_failure(str(error))
        return
    except Exception as error:
        logger.exception("Selector Canvas import failed")
        workspace._show_operation_failure(str(error))
        return

    workspace._finish_canvas_sample_import(
        materialized,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Canvas sample добавлен: {width}×{height} px.",
        ).format(
            width=materialized.sample.width,
            height=materialized.sample.height,
        ),
    )


def _exec_quick_class_menu(menu: QMenu, position) -> QAction | None:
    """Open the native cursor-positioned menu and return its chosen action."""

    return menu.exec(position)
