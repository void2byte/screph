
from ui_common.compact_icons import set_compact_icon
from copy import deepcopy
import logging

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QSlider,
    QSpinBox,
    QDoubleSpinBox,
    QCheckBox,
    QLineEdit,
    QListWidget,
    QSizePolicy,
    QVBoxLayout,
)

from screen_selector.cv.async_ops import init_async_processing
from screen_selector.cv.history import init_history
from screen_selector.cv.panel.panel_layout import configure_cv_panel_layout
from screen_selector.cv.panel import constants as cvp_constants
from screen_selector.cv.panel import capture_bar as cvp_capture_bar
from screen_selector.cv.panel import mode as cvp_mode
from screen_selector.cv.panel import overlay as cvp_overlay
from screen_selector.cv.panel import params as cvp_params
from screen_selector.cv.panel import presets as cvp_presets
from screen_selector.cv.panel import segmentation as cvp_segmentation_ui
from screen_selector.cv.panel import shortcuts as cvp_shortcuts
from screen_selector.cv.panel import state as cvp_state
from screen_selector.cv.panel import tooltips as cvp_tooltips
from screen_selector.cv.panel.settings_access import (
    cv_panel_settings_for_panel,
    save_cv_panel_auto_apply_future_selection_for_panel,
    save_cv_panel_show_llm_debug_panel_for_panel,
)
from screen_selector.cv.panel.help import init_cv_tooltips
from screen_selector.cv.panel.method_catalog import available_single_method_entries
from screen_selector.cv.panel.selected_outputs_bar import SelectedOutputsBar
from screen_selector.cv import segmentation as cv_segmentation
from screen_selector.cv.llm_debug import LlmCvDecisionDebugView
from screen_selector.cv.segmentation import SegmentClickHandler, SegmentExtractor
from screen_selector.cv.tools import EnhancedPipette
from screen_selector.selector.application.undo.history_contracts import HistoryText


logger = logging.getLogger(__name__)


def presentation_panel_state_snapshot(panel) -> dict:
    """Return the exact restorable UI/process draft of one presentation."""

    from screen_selector.cv.pipeline.models import serialize_pipeline_spec
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE

    return {
        "ui_mode": str(panel.mode_box.currentData(MODE_KEY_ROLE) or ""),
        "single_method": str(
            panel.single_method_box.currentData(MODE_KEY_ROLE) or ""
        ),
        "method_params": deepcopy(dict(panel._method_params_by_mode)),
        "pipeline": serialize_pipeline_spec(panel.pipeline_editor.get_spec()),
        "parameter_store": panel.context_ports.settings.parameter_store.get_all_settings(),
    }


def restore_presentation_panel_state(panel, payload: object) -> None:
    """Restore one presentation draft without recursively recording history."""

    from screen_selector.cv.panel.constants import (
        MODE_KEY_ROLE,
        UI_MODE_PIPELINE_LINEAR,
        UI_MODE_SINGLE_METHOD,
    )
    from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict

    state = deepcopy(dict(payload or {}))
    panel._restoring_local_history = True
    try:
        panel._method_params_by_mode = deepcopy(
            dict(state.get("method_params", {}) or {})
        )
        parameter_store = panel.context_ports.settings.parameter_store
        replace_all = getattr(parameter_store, "replace_all_settings", None)
        if callable(replace_all):
            replace_all(state.get("parameter_store", {}))

        mode_index = panel.mode_box.findData(
            str(state.get("ui_mode") or ""),
            MODE_KEY_ROLE,
        )
        if mode_index >= 0:
            panel.mode_box.blockSignals(True)
            panel.mode_box.setCurrentIndex(mode_index)
            panel.mode_box.blockSignals(False)
        method_index = panel.single_method_box.findData(
            str(state.get("single_method") or ""),
            MODE_KEY_ROLE,
        )
        if method_index >= 0:
            panel.single_method_box.blockSignals(True)
            panel.single_method_box.setCurrentIndex(method_index)
            panel.single_method_box.blockSignals(False)
        pipeline = state.get("pipeline")
        if isinstance(pipeline, dict):
            panel.pipeline_editor.hydrate_spec(
                deserialize_pipeline_spec_strict(pipeline),
                silent=True,
                mutation_origin="history",
                mutation_operation="restore_presentation_history",
            )

        current_mode = panel.mode_box.currentData(MODE_KEY_ROLE)
        is_single = current_mode == UI_MODE_SINGLE_METHOD
        panel.single_method_box.setVisible(is_single)
        panel.method_params_editor.setVisible(is_single)
        panel.pipeline_editor.setVisible(current_mode == UI_MODE_PIPELINE_LINEAR)
        if is_single:
            method_key = str(
                panel.single_method_box.currentData(MODE_KEY_ROLE) or ""
            )
            if method_key:
                panel.method_params_editor.set_mode(method_key)
        panel.context_ports.state.save(state)
    finally:
        panel._restoring_local_history = False


def initialize_presentation_panel(panel, main_window) -> None:
    """Assemble the lightweight full-image role without main-only subsystems."""
    from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
    from screen_selector.cv.panel.constants import (
        MODE_KEY_ROLE,
        UI_MODE_NO_PROCESSING,
        UI_MODE_PIPELINE_LINEAR,
        UI_MODE_SINGLE_METHOD,
    )
    from screen_selector.cv.panel.panel_layout import (
        configure_presentation_panel_layout,
    )

    panel.mw = main_window
    panel._role_components = frozenset(
        {"method_catalog", "method_params", "linear_pipeline", "preview", "apply", "job_progress"}
    )
    panel._params_dirty = False
    panel._auto_save_on_apply = False
    panel._runtime_algo_mode_override = None
    panel._method_params_by_mode = {}
    panel._full_image_mask = None
    panel._full_image_contours = None
    panel._full_image_mode = None
    panel._pipeline_frame = None
    panel._last_result_frame = None
    panel._pipeline_step_previews = []
    panel.last_roi = None
    panel.last_roi_rect = None
    panel._last_roi_shape_mask = None
    panel.last_mask = None
    panel.last_contours = []
    panel.last_detections = None
    panel.last_elements = None
    panel.last_values = None
    panel.last_text = None
    panel.last_metrics = {}
    panel.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.MinimumExpanding,
    )

    state = panel.context_ports.state.load()
    parameter_state = dict(state.get("method_params", {}) or {})
    if parameter_state:
        panel._method_params_by_mode = parameter_state

    panel.mode_box = QComboBox(panel)
    panel.mode_box.addItem(
        QCoreApplication.translate("panel", "Без обработки"),
        UI_MODE_NO_PROCESSING,
    )
    panel.mode_box.setItemData(0, UI_MODE_NO_PROCESSING, cvp_constants.MODE_KEY_ROLE)
    panel.mode_box.addItem(
        QCoreApplication.translate("panel", "Одна операция"),
        UI_MODE_SINGLE_METHOD,
    )
    panel.mode_box.setItemData(1, UI_MODE_SINGLE_METHOD, cvp_constants.MODE_KEY_ROLE)
    panel.mode_box.addItem(
        QCoreApplication.translate("panel", "Цепочка"),
        UI_MODE_PIPELINE_LINEAR,
    )
    panel.mode_box.setItemData(2, UI_MODE_PIPELINE_LINEAR, cvp_constants.MODE_KEY_ROLE)
    panel.mode_box.setCurrentIndex(0)

    panel.single_method_box = QComboBox(panel)
    cvp_constants.populate_single_method_box(
        panel,
        panel.single_method_box,
        method_entries=available_single_method_entries(
            panel,
            presentation=True,
        ),
    )
    panel.single_method_box.setEnabled(panel.single_method_box.count() > 0)

    panel.apply_to_full_image_chk = QCheckBox(
        QCoreApplication.translate("panel", "Всё изображение"), panel
    )
    panel.apply_to_full_image_chk.setChecked(True)
    panel.apply_to_full_image_chk.setEnabled(False)
    panel.apply_btn = QPushButton(
        QCoreApplication.translate("panel", "Обновить представление"), panel
    )
    panel.apply_now_btn = panel.apply_btn
    panel.reset_btn = QPushButton(QCoreApplication.translate("panel", "Сброс"), panel)
    set_compact_icon(
        panel.reset_btn,
        QCoreApplication.translate("panel", "Сбросить параметры"),
        glyph="reset",
    )
    from ..widgets.result_preview_label import ResultPreviewLabel
    panel.preview = ResultPreviewLabel(panel)
    panel.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
    panel.preview.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    panel.metrics_label = QLabel(panel)
    panel.metrics_label.setWordWrap(True)
    panel.method_params_editor = MethodParamsEditor(
        panel,
        panel,
        include_auto_tune=False,
    )
    from screen_selector.cv.panel.presentation_pipeline_editor import (
        PresentationPipelineEditor,
    )

    panel.pipeline_editor = PresentationPipelineEditor(panel, panel)

    if panel.context_ports.jobs is None:
        init_async_processing(panel)
        panel.context_ports.jobs = panel._cv_apply_jobs
    else:
        from screen_selector.cv.async_ops.progress_widget import ProcessingProgressWidget

        panel._progress_widget = ProcessingProgressWidget(panel)
        panel._cv_apply_jobs = panel.context_ports.jobs
        binder = getattr(panel._cv_apply_jobs, "bind_panel", None)
        if callable(binder):
            binder(panel)
        panel._progress_widget.cancel_requested.connect(panel._cv_apply_jobs.cancel)
    configure_presentation_panel_layout(panel)

    def save_local_state(*_args) -> None:
        payload = presentation_panel_state_snapshot(panel)
        panel.context_ports.state.save(payload)
        history = getattr(panel, "_presentation_snapshot_history", None)
        if history is not None and not bool(
            getattr(panel, "_restoring_local_history", False)
        ):
            history.record(
                payload,
                label=HistoryText.translated(
                    "PresentationProcessingHistory",
                    QCoreApplication.translate("CVMessages", "Параметры обработки представления"),
                ),
            )

    panel.presentation_local_state_snapshot = (
        lambda: presentation_panel_state_snapshot(panel)
    )
    panel.restore_presentation_local_state = (
        lambda payload: restore_presentation_panel_state(panel, payload)
    )

    def sync_mode(*_args) -> None:
        is_single = (
            panel.mode_box.currentData(MODE_KEY_ROLE) == UI_MODE_SINGLE_METHOD
        )
        panel.single_method_box.setVisible(is_single)
        panel.method_params_editor.setVisible(is_single)
        panel.pipeline_editor.setVisible(
            panel.mode_box.currentData(MODE_KEY_ROLE) == UI_MODE_PIPELINE_LINEAR
        )
        if is_single:
            method_key = str(
                panel.single_method_box.currentData(MODE_KEY_ROLE) or ""
            )
            if method_key:
                panel.method_params_editor.set_mode(method_key)
        save_local_state()

    panel.mode_box.currentIndexChanged.connect(sync_mode)
    panel.single_method_box.currentIndexChanged.connect(sync_mode)
    panel.method_params_editor.params_changed.connect(
        lambda *_args: save_local_state()
    )
    panel.pipeline_editor.changed.connect(save_local_state)
    panel.apply_btn.clicked.connect(lambda _checked=False: panel.apply(force_save=True))
    panel.reset_btn.clicked.connect(panel.reset_params)

    stored_mode = str(state.get("ui_mode") or UI_MODE_NO_PROCESSING)
    mode_index = panel.mode_box.findData(stored_mode, MODE_KEY_ROLE)
    if mode_index >= 0:
        panel.mode_box.setCurrentIndex(mode_index)
    stored_method = str(state.get("single_method") or "")
    method_index = panel.single_method_box.findData(stored_method, MODE_KEY_ROLE)
    if method_index >= 0:
        panel.single_method_box.setCurrentIndex(method_index)
    stored_pipeline = state.get("pipeline")
    if isinstance(stored_pipeline, dict):
        from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict

        panel.pipeline_editor.hydrate_spec(
            deserialize_pipeline_spec_strict(stored_pipeline),
            silent=True,
            mutation_origin="persistence",
            mutation_operation="restore_presentation_pipeline",
        )
    sync_mode()


def initialize_panel(panel, main_window) -> None:
    from .method_picker import MethodPicker

    panel.mw = main_window
    panel.capture_bar = None
    panel._capture_bar_host_connection = None
    panel._capture_widget = None
    panel._capture_model = None
    panel.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding
    )

    panel.mode_box = QComboBox(panel)
    cvp_constants.populate_algo_mode_box(panel, panel.mode_box)
    panel.single_method_label = QLabel(QCoreApplication.translate("panel", "Операция"), panel)
    panel.single_method_box = MethodPicker(panel)
    cvp_constants.populate_single_method_box(
        panel,
        panel.single_method_box,
        method_entries=available_single_method_entries(panel),
    )
    panel.point_prompt_enabled_chk = QCheckBox(
        QCoreApplication.translate("panel", "Инструмент активен"), panel
    )
    panel.point_prompt_auto_chk = QCheckBox(
        QCoreApplication.translate("panel", "Автовыбор операции"), panel
    )
    panel.point_prompt_method_label = QLabel(
        QCoreApplication.translate("panel", "Операция"), panel
    )
    panel.point_prompt_method_box = QComboBox(panel)
    panel.point_prompt_scope_label = QLabel(
        QCoreApplication.translate("panel", "Область"), panel
    )
    panel.point_prompt_scope_box = QComboBox(panel)
    panel.point_prompt_brush_label = QLabel(
        QCoreApplication.translate("panel", "Brush"), panel
    )
    panel.point_prompt_brush_radius_label = QLabel(
        QCoreApplication.translate("panel", "Radius"), panel
    )
    panel.point_prompt_start_correction_btn = QPushButton(
        QCoreApplication.translate("panel", "Начать correction"), panel
    )
    panel.point_prompt_correction_operation_box = QComboBox(panel)
    panel.point_prompt_correction_brush_radius = QSpinBox(panel)
    panel.point_prompt_correction_brush_radius.setRange(1, 256)
    panel.point_prompt_correction_brush_radius.setValue(8)
    panel.point_prompt_correction_undo_btn = QPushButton(
        QCoreApplication.translate("panel", "Undo"), panel
    )
    set_compact_icon(
        panel.point_prompt_correction_undo_btn,
        QCoreApplication.translate("panel", "Отменить исправление маски"),
        glyph="undo",
    )
    panel.point_prompt_correction_redo_btn = QPushButton(
        QCoreApplication.translate("panel", "Redo"), panel
    )
    set_compact_icon(
        panel.point_prompt_correction_redo_btn,
        QCoreApplication.translate("panel", "Повторить исправление маски"),
        glyph="redo",
    )
    panel.point_prompt_cancel_correction_btn = QPushButton(
        QCoreApplication.translate("panel", "Cancel"), panel
    )
    panel.point_prompt_remove_islands_threshold = QSpinBox(panel)
    panel.point_prompt_remove_islands_threshold.setRange(0, 1_000_000)
    panel.point_prompt_remove_islands_threshold.setValue(32)
    panel.point_prompt_remove_islands_btn = QPushButton(
        QCoreApplication.translate("panel", "Удалить островки"), panel
    )
    panel.point_prompt_fill_holes_btn = QPushButton(
        QCoreApplication.translate("panel", "Заполнить отверстия"), panel
    )
    panel.point_prompt_min_component_threshold = QSpinBox(panel)
    panel.point_prompt_min_component_threshold.setRange(1, 1_000_000)
    panel.point_prompt_min_component_threshold.setValue(64)
    panel.point_prompt_min_component_btn = QPushButton(
        QCoreApplication.translate("panel", "Мин. компонент"), panel
    )
    panel.point_prompt_simplify_epsilon = QDoubleSpinBox(panel)
    panel.point_prompt_simplify_epsilon.setRange(0.0, 100.0)
    panel.point_prompt_simplify_epsilon.setDecimals(2)
    panel.point_prompt_simplify_epsilon.setValue(1.0)
    panel.point_prompt_simplify_btn = QPushButton(
        QCoreApplication.translate("panel", "Simplify"), panel
    )
    panel.point_prompt_vector_preview_btn = QPushButton(
        QCoreApplication.translate("panel", "Geometry V1 preview"), panel
    )
    panel.point_prompt_vector_components = QListWidget(panel)
    panel.point_prompt_vector_components.setMaximumHeight(96)
    panel.point_prompt_publish_correction_btn = QPushButton(
        QCoreApplication.translate("panel", "Publish correction"), panel
    )
    panel.point_prompt_apply_selected_btn = QPushButton(
        QCoreApplication.translate("panel", "Apply selected"), panel
    )

    panel.apply_to_full_image_chk = QCheckBox(
        QCoreApplication.translate("panel", "Всё изображение"), panel
    )
    panel.apply_to_full_image_chk.setToolTip(
        QCoreApplication.translate("panel",
            "Обработать всё изображение.\n"
            "Затем можно выделять области для вырезки из результата."
        )
    )
    panel.apply_to_full_image_chk.setChecked(False)

    panel._full_image_mask = None
    panel._full_image_contours = None
    panel._full_image_mode = None
    panel._suggested_roi_bboxes = []
    panel._hover_suggested_idx = None
    panel._runtime_algo_mode_override = None

    panel.auto_recalculate_result_chk = QCheckBox(
        QCoreApplication.translate("panel", "Автопересчёт результата"),
        panel,
    )
    panel.auto_recalculate_result_chk.setToolTip(
        QCoreApplication.translate(
            "panel",
            "Автоматически рассчитывать несохранённый результат для новой рамки "
            "и при изменении параметров, структуры обработки или входного изображения. "
            "Готовые результаты других рамок восстанавливаются из истории. "
            "Сложные расчёты можно отложить: их настройки сохраняются с рамкой. "
            "Вычисленный результат сохраняется отдельно.",
        )
    )
    panel.auto_recalculate_result_chk.setChecked(
        cv_panel_settings_for_panel(panel).auto_recalculate_result
    )
    from screen_selector.cv.panel.automatic_compute import CVAutomaticCompute
    from screen_selector.cv.panel.compute_cost_control import (
        create_compute_cost_control,
    )

    panel.automatic_compute = CVAutomaticCompute(panel)
    panel._auto_recalculate_result_timer = panel.automatic_compute.timer
    create_compute_cost_control(panel)
    panel.request_auto_recalculate_result = (
        lambda *_args: cvp_params.request_auto_recalculate_result(panel)
    )
    panel.auto_recalculate_result_chk.toggled.connect(
        lambda checked: cvp_params.on_auto_recalculate_result_toggled(
            panel,
            checked,
        )
    )

    panel.apply_btn = QPushButton(
        QCoreApplication.translate("panel", "Запустить и сохранить"),
        panel,
    )
    panel.apply_now_btn = panel.apply_btn
    panel.apply_now_btn.setToolTip(
        QCoreApplication.translate(
            "panel",
            "Запустить текущую операцию, цепочку или граф и сохранить результат",
        )
    )
    panel.apply_now_btn.setVisible(True)
    panel.auto_tune_btn = QPushButton(QCoreApplication.translate("panel", "Автоподбор"), panel)
    panel.auto_tune_btn.setObjectName("CVAutoTune")
    panel.auto_tune_btn.setToolTip(
        QCoreApplication.translate("panel",
            "Сценарий 2: подобрать параметры для текущей операции\n"
            "на основе выбранного режима auto-tune"
        )
    )
    panel.auto_tune_btn.setMaximumWidth(180)
    panel.auto_tune_btn.clicked.connect(panel._on_auto_tune)
    panel.auto_tune_btn.setVisible(False)

    panel.delegate_algo_chk = QCheckBox(
        QCoreApplication.translate("panel", "Делегировать выбор операции"), panel
    )
    panel.delegate_algo_chk.setObjectName("CVDelegateOperation")
    panel.delegate_algo_chk.setToolTip(
        QCoreApplication.translate("panel",
            "Сценарий 1: сначала автоматически выбрать операцию,\n"
            "а затем подобрать её параметры.\n"
            "Для анализа изображения используется VLM."
        )
    )
    panel.delegate_algo_chk.setChecked(False)
    panel.delegate_algo_chk.setVisible(False)
    panel.delegate_algo_chk.toggled.connect(panel._on_delegate_algo_toggled)

    panel.auto_tune_mode_combo = QComboBox(panel)
    panel.auto_tune_mode_combo.setObjectName("CVAutoTuneMode")
    panel.auto_tune_mode_combo.setMaximumWidth(200)
    panel.auto_tune_mode_combo.setToolTip(
        QCoreApplication.translate(
            "panel",
            "Выберите VLM для анализа изображения моделью или эвристики для локального частичного подбора.",
        )
    )
    panel.auto_tune_mode_combo.setVisible(False)
    panel.auto_tune_mode_combo.currentIndexChanged.connect(
        panel._on_auto_tune_mode_changed
    )

    panel.auto_apply_future_chk = QCheckBox(
        QCoreApplication.translate("panel", "Применять автоматически"), panel
    )
    panel.auto_apply_future_chk.setChecked(False)
    panel.auto_apply_future_chk.setVisible(False)
    panel.auto_apply_future_chk.setToolTip(
        QCoreApplication.translate("panel",
            "Для новой рамки использует текущую операцию или схему и её параметры "
            "как начальную настройку, запускает расчёт и сохраняет результат в эту рамку.\n"
            "Смена кадра или выбор существующей рамки не создаёт новое выделение. "
            "Подбор операции и параметров запускается отдельно кнопкой автоподбора.\n"
            "Если выделение, геометрия или исходный кадр изменятся во время обработки, "
            "устаревший результат будет отброшен."
        )
    )

    def _save_auto_apply_future(checked: bool) -> None:
        try:
            save_cv_panel_auto_apply_future_selection_for_panel(panel, checked)
        except Exception as exc:
            logger.debug("CVPanel: failed to persist auto-apply-future flag: %s", exc)
        try:
            from screen_selector.cv.auto_tune import refresh_panel_auto_tune_ui

            refresh_panel_auto_tune_ui(panel)
        except Exception as exc:
            logger.debug("CVPanel: failed to refresh auto-tune UI after auto-apply-future toggle: %s", exc)

    panel.auto_apply_future_chk.toggled.connect(_save_auto_apply_future)

    panel.llm_debug_toggle_chk = QCheckBox(
        QCoreApplication.translate("panel", "Диагностика auto-tune"), panel
    )
    panel.llm_debug_toggle_chk.setToolTip(
        QCoreApplication.translate("panel",
            "Показывать справа панель диагностики автоподбора: анализ области обработки, входные данные и итоговое решение."
        )
    )
    panel.llm_debug_toggle_chk.setVisible(False)

    def _save_llm_debug_panel_visibility(checked: bool) -> None:
        try:
            save_cv_panel_show_llm_debug_panel_for_panel(panel, checked)
        except Exception as exc:
            logger.debug("CVPanel: failed to persist llm debug panel flag: %s", exc)
        try:
            from screen_selector.cv.auto_tune import (
                refresh_panel_auto_tune_ui,
                sync_open_auto_tune_settings_views,
            )

            sync_open_auto_tune_settings_views(
                panel,
                refresh_cv=True,
                refresh_llm=False,
            )
            refresh_panel_auto_tune_ui(panel)
        except Exception as exc:
            logger.debug(
                "CVPanel: failed to refresh auto-tune UI after llm debug toggle: %s",
                exc,
            )

    panel.llm_debug_toggle_chk.toggled.connect(_save_llm_debug_panel_visibility)

    from screen_selector.cv.auto_tune import (
        setup_auto_tune_toolbar,
        connect_settings_changed,
        refresh_panel_auto_tune_ui,
    )

    setup_auto_tune_toolbar(panel)

    try:
        QTimer.singleShot(1000, lambda: connect_settings_changed(panel))
    except Exception as e:
        logger.warning(f"Failed to schedule connect_settings_changed: {e}")

    panel._auto_tuner = None
    panel._segment_click_handler = SegmentClickHandler(panel)
    panel._segment_extractor = SegmentExtractor(panel)
    cvp_overlay.init_full_image_processor(panel)

    init_history(panel)
    if panel.context_ports.jobs is None:
        init_async_processing(panel)
        panel.context_ports.jobs = panel._cv_apply_jobs
    else:
        from screen_selector.cv.async_ops.progress_widget import ProcessingProgressWidget

        panel._progress_widget = ProcessingProgressWidget(panel)
        panel._cv_apply_jobs = panel.context_ports.jobs
        binder = getattr(panel._cv_apply_jobs, "bind_panel", None)
        if callable(binder):
            binder(panel)
        panel._progress_widget.cancel_requested.connect(panel._cv_apply_jobs.cancel)
    panel._enhanced_pipette = EnhancedPipette(panel)

    try:
        if hasattr(panel.mw, "canvas_controller") and panel.mw.canvas_controller:
            slot = lambda new_mode, *_: cv_segmentation.on_toolbar_mode_changed(
                panel, new_mode
            )
            panel.bind_external_signal(panel.mw.canvas_controller.mode_changed, slot)
            logger.debug(
                "CVPanel: Subscribed to mode_changed from canvas_controller"
            )
    except Exception as e:
        logger.debug(
            f"CVPanel: Failed to subscribe to mode_changed: {e}"
        )

    panel.preset_box = QComboBox(panel)
    panel._presets = {}
    panel.lbl_preset = QLabel(QCoreApplication.translate("panel", "Набор параметров"), panel)

    panel.lbl_segment_geometry = QLabel(QCoreApplication.translate("panel", "Обводка"), panel)
    panel.segment_geometry_box = QComboBox(panel)
    panel.segment_geometry_box.addItem(QCoreApplication.translate("panel", "Рамка"), "rect")
    panel.segment_geometry_box.addItem(QCoreApplication.translate("panel", "Контур (лассо)"), "polygon")
    panel.segment_geometry_box.setToolTip(
        QCoreApplication.translate("panel",
            "Режим обводки сегментов:\n"
            "• Рамка — прямоугольник по границам объекта\n"
            "• Контур (лассо) — точная обводка по границе сегментации"
        )
    )

    panel.mode_description_label = QLabel(panel)
    panel.mode_description_label.setWordWrap(True)
    panel.mode_description_label.setAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
    )
    panel.preview_outputs_bar = SelectedOutputsBar(panel)
    panel.selection_context_status_label = QLabel(panel)
    panel.selection_context_status_label.setWordWrap(True)
    panel.selection_context_status_label.setVisible(False)
    panel.selection_context_status_label.setObjectName("cvSelectionContextStatus")
    panel.selection_context_status_label.setStyleSheet(
        "QLabel#cvSelectionContextStatus {"
        "background: palette(alternate-base); border: 1px solid #b07000; "
        "border-radius: 3px; padding: 4px 6px; color: palette(text); }"
    )
    panel.roi_source_status_label = QLabel(panel)
    panel.roi_source_status_label.setWordWrap(True)
    panel.roi_source_status_label.setVisible(False)
    panel.roi_source_status_label.setObjectName("cvRoiSourceStatus")
    panel.roi_source_status_label.setStyleSheet(
        "QLabel#cvRoiSourceStatus {"
        "background: palette(alternate-base); border: 1px solid palette(highlight); "
        "border-radius: 3px; padding: 4px 6px; color: palette(text); }"
        "QLabel#cvRoiSourceStatus[blocked=\"true\"] {"
        "background: palette(alternate-base); border-color: #a84f35; color: palette(text); }"
    )
    from ..widgets.result_preview_label import ResultPreviewLabel
    panel.preview = ResultPreviewLabel(panel)
    panel.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
    panel.preview.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    panel.metrics_label = QLabel(panel)
    panel.metrics_label.setWordWrap(True)
    panel.auto_tune_status_card = QFrame(panel)
    panel.auto_tune_status_card.setObjectName("cvAutoTuneStatusCard")
    panel.auto_tune_status_card.setStyleSheet(
        """
        QFrame#cvAutoTuneStatusCard {
            border: 0;
            border-left: 1px solid palette(mid);
            border-radius: 0;
            background-color: transparent;
        }
        """
    )
    panel.auto_tune_status_card.setSizePolicy(
        QSizePolicy.Policy.Preferred,
        QSizePolicy.Policy.Fixed,
    )
    panel.auto_tune_status_card.setVisible(False)
    panel.auto_tune_status_label = QLabel(panel.auto_tune_status_card)
    panel.auto_tune_status_label.setWordWrap(True)
    panel.auto_tune_status_label.setObjectName("cvAutoTuneStatusLabel")
    panel.auto_tune_status_label.setStyleSheet(
        "color: #9aa4b2; font-size: 11px; padding: 2px 0 4px 0;"
    )
    auto_tune_status_layout = QVBoxLayout(panel.auto_tune_status_card)
    auto_tune_status_layout.setContentsMargins(10, 8, 10, 6)
    auto_tune_status_layout.setSpacing(0)
    auto_tune_status_layout.addWidget(panel.auto_tune_status_label)

    panel.llm_decision_debug_view = LlmCvDecisionDebugView(panel)
    panel.llm_decision_debug_view.setVisible(False)
    panel.alpha_slider = QSlider(Qt.Orientation.Horizontal, panel)
    panel.alpha_slider.setRange(0, 255)
    panel.alpha_slider.setValue(128)
    panel.color_r = QSpinBox(panel)
    panel.color_r.setRange(0, 255)
    panel.color_r.setValue(0)
    panel.color_g = QSpinBox(panel)
    panel.color_g.setRange(0, 255)
    panel.color_g.setValue(255)
    panel.color_b = QSpinBox(panel)
    panel.color_b.setRange(0, 255)
    panel.color_b.setValue(0)
    panel.lbl_alpha = QLabel(QCoreApplication.translate("panel", "Прозрачность наложения"), panel)
    panel.lbl_r = QLabel(QCoreApplication.translate("panel", "R"), panel)
    panel.lbl_g = QLabel(QCoreApplication.translate("panel", "G"), panel)
    panel.lbl_b = QLabel(QCoreApplication.translate("panel", "B"), panel)
    panel.save_btn = QPushButton(QCoreApplication.translate("panel", "Сохранить"), panel)
    panel.add_btn = QPushButton(QCoreApplication.translate("panel", "Добавить как элементы"), panel)
    panel.reset_btn = QPushButton(QCoreApplication.translate("panel", "Сброс"), panel)
    set_compact_icon(
        panel.reset_btn,
        QCoreApplication.translate("panel", "Сбросить параметры"),
        glyph="reset",
    )
    panel.clear_overlay_btn = QPushButton(QCoreApplication.translate("panel", "Очистить наложение"), panel)
    panel.pipette_btn = QPushButton(QCoreApplication.translate("panel", "Пипетка HSV"), panel)
    set_compact_icon(
        panel.pipette_btn,
        QCoreApplication.translate("panel", "Пипетка HSV"),
        glyph="pipette",
    )
    panel.export_svg_btn = QPushButton(QCoreApplication.translate("panel", "Экспорт SVG"), panel)
    panel.export_png_btn = QPushButton(QCoreApplication.translate("panel", "Экспорт PNG"), panel)
    panel.export_mask_svg_btn = QPushButton(
        QCoreApplication.translate("panel", "Экспорт маски SVG"), panel
    )
    panel.export_mask_png_btn = QPushButton(
        QCoreApplication.translate("panel", "Экспорт маски PNG"), panel
    )
    panel.save_to_results_btn = QPushButton(
        QCoreApplication.translate("panel", "Добавить маску в результаты"), panel
    )
    panel.save_segments_mode_box = QComboBox(panel)
    cvp_constants.populate_segment_mode_box(panel, panel.save_segments_mode_box)
    panel.save_segments_btn = QPushButton(
        QCoreApplication.translate("panel", "Сохранить сегменты"), panel
    )
    cvp_tooltips.init_segment_mode_tooltips(panel)
    cvp_tooltips.init_algo_mode_tooltips(panel)

    panel.per_segment_color_chk = QCheckBox(
        QCoreApplication.translate("panel", "Цвет для каждого сегмента"), panel
    )
    panel.per_segment_color_chk.setChecked(False)
    panel.edit_segment_colors_btn = QPushButton(
        QCoreApplication.translate("panel", "Настроить цвета..."), panel
    )
    set_compact_icon(
        panel.edit_segment_colors_btn,
        QCoreApplication.translate("panel", "Настроить цвета сегментов"),
        glyph="palette-layers",
    )
    panel._segment_colors = {}

    panel.add_mode_box = QComboBox(panel)
    panel.add_mode_box.addItem(QCoreApplication.translate("panel", "Многоугольник"), "polygon")
    panel.add_mode_box.addItem(QCoreApplication.translate("panel", "Прямоугольник"), "rect")
    panel.export_presets_btn = QPushButton(QCoreApplication.translate("panel", "Экспорт наборов параметров"), panel)
    panel.recent_sessions_box = QComboBox(panel)
    panel.lbl_session = QLabel(QCoreApplication.translate("panel", "Сессия"), panel)
    panel.lbl_recent = QLabel(QCoreApplication.translate("panel", "Недавние"), panel)
    panel.session_id_edit = QLineEdit(panel)
    panel.session_id_edit.setText("cv_session")
    panel.stroke_width = QSpinBox(panel)
    panel.stroke_width.setRange(1, 10)
    panel.stroke_width.setValue(1)
    panel.lbl_stroke = QLabel(QCoreApplication.translate("panel", "Толщина контура"), panel)
    panel.show_overlay_chk = QCheckBox(QCoreApplication.translate("panel", "Показать наложение"), panel)
    panel.show_overlay_chk.setChecked(True)
    panel.fill_overlay_chk = QCheckBox(QCoreApplication.translate("panel", "Заливка маски"), panel)
    panel.fill_overlay_chk.setChecked(True)
    panel.pick_color_btn = QPushButton(QCoreApplication.translate("panel", "Цвет overlay"), panel)
    set_compact_icon(
        panel.pick_color_btn,
        QCoreApplication.translate("panel", "Цвет наложения"),
        glyph="palette",
    )
    panel.dH = QSpinBox(panel)
    panel.dH.setRange(0, 90)
    panel.dH.setValue(10)
    panel.dS = QSpinBox(panel)
    panel.dS.setRange(0, 255)
    panel.dS.setValue(40)
    panel.dV = QSpinBox(panel)
    panel.dV.setRange(0, 255)
    panel.dV.setValue(40)

    cvp_capture_bar.init_capture_bar(panel)
    configure_cv_panel_layout(panel)
    try:
        from screen_selector.cv.panel.point_prompt_controls import (
            initialize_point_prompt_controls,
        )

        initialize_point_prompt_controls(panel)
        cvp_mode.update_visible_groups_for_mode(panel)
    except Exception as e:
        logger.error("CVPanel: point-prompt initialization failed: %s", e)
        panel.point_prompt_enabled_chk.setChecked(False)

    panel.save_preset_btn = QPushButton(QCoreApplication.translate("panel", "Сохранить набор параметров…"), panel)
    panel.import_preset_btn = QPushButton(QCoreApplication.translate("panel", "Импортировать набор параметров…"), panel)
    try:
        if (
            hasattr(panel, "algo_group")
            and panel.algo_group.layout()
        ):
            panel.preset_actions_row = QHBoxLayout()
            panel.preset_actions_row.setSpacing(6)
            panel.preset_actions_row.addWidget(panel.save_preset_btn)
            panel.preset_actions_row.addWidget(panel.import_preset_btn)
            panel.preset_actions_row.addStretch(1)
            panel.algo_group.layout().addLayout(panel.preset_actions_row)
    except Exception as exc:
        logger.debug("CVPanel: failed to add preset actions row: %s", exc)

    panel._connect_action_signals()
    panel._connect_overlay_signals()
    cvp_presets.connect_preset_signals(panel)
    if panel.pipeline_editor is not None:
        from .method_selection import MethodSelectionController

        panel.method_selection = MethodSelectionController(panel)
    else:
        # The single-operation path remains usable if the optional workspace
        # could not be constructed; its unavailable add actions explain why.
        from .method_picker import ADD_DISABLED_REASON_ROLE

        panel.single_method_box.activated.connect(
            lambda index: cvp_constants.set_current_algo_mode(
                panel, str(panel.single_method_box.itemData(index, cvp_constants.MODE_KEY_ROLE) or ""),
            )
        )

        def disable_unavailable_step_actions():
            for index in range(panel.single_method_box.count()):
                panel.single_method_box.setItemData(
                    index, QCoreApplication.translate("panel", "Редактор схемы недоступен."),
                    ADD_DISABLED_REASON_ROLE,
                )

        panel.single_method_box.popupOpened.connect(disable_unavailable_step_actions)
        panel.processing_view_tabs.hide()
    # Frozen legacy mode: cursor-pick controls stay in code for compatibility,
    # but are no longer initialized or exposed in the active UI.
    cvp_shortcuts.install_shortcuts(panel)
    panel._params_dirty = False
    panel._auto_save_on_apply = True

    try:
        if panel.method_params_editor is not None:
            panel.method_params_editor.params_changed.connect(
                lambda mode, params: cvp_segmentation_ui.refresh_selected_outputs_bar(panel, mode, params)
            )
        panel.preview_outputs_bar.remove_mode_requested.connect(
            lambda mode: cvp_segmentation_ui.remove_selected_output_mode(panel, mode)
        )
    except Exception as e:
        logger.debug(f"CVPanel: failed to connect preview output bar signals: {e}")

    panel.preview.mousePressEvent = panel._on_preview_click
    panel._load_presets()
    init_cv_tooltips(panel)

    cvp_state.restore_ui_state(panel)
    cvp_mode.restore_last_mode(panel)
    try:
        cvp_tooltips.update_algo_mode_tooltip(panel, panel.mode_box.currentIndex())
    except Exception as exc:
        logger.debug("CVPanel: failed to update initial algo-mode tooltip: %s", exc)
    try:
        cvp_segmentation_ui.refresh_selected_outputs_bar(panel)
    except Exception as exc:
        logger.debug("CVPanel: failed to refresh selected outputs bar during startup: %s", exc)
    try:
        refresh_panel_auto_tune_ui(panel)
    except Exception as exc:
        logger.debug("CVPanel: failed to refresh auto-tune UI during startup: %s", exc)
