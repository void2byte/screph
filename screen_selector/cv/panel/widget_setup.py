import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QSlider,
    QSpinBox,
    QCheckBox,
    QLineEdit,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
)

from screen_selector.cv.async_ops import init_async_processing
from screen_selector.cv.history import init_history
from screen_selector.cv.panel.panel_layout import configure_cv_panel_layout
from screen_selector.cv.panel import constants as cvp_constants
from screen_selector.cv.panel import capture_bar as cvp_capture_bar
from screen_selector.cv.panel import cursor_pick_controls as cvp_cursor_pick_controls
from screen_selector.cv.panel import mode as cvp_mode
from screen_selector.cv.panel import overlay as cvp_overlay
from screen_selector.cv.panel import params as cvp_params
from screen_selector.cv.panel import presets as cvp_presets
from screen_selector.cv.panel import segmentation as cvp_segmentation_ui
from screen_selector.cv.panel import shortcuts as cvp_shortcuts
from screen_selector.cv.panel import state as cvp_state
from screen_selector.cv.panel import tooltips as cvp_tooltips
from screen_selector.cv.panel.help import init_cv_tooltips
from screen_selector.cv.panel.selected_outputs_bar import SelectedOutputsBar
from screen_selector.cv import segmentation as cv_segmentation
from screen_selector.cv.segmentation import SegmentClickHandler, SegmentExtractor
from screen_selector.cv.tools import EnhancedPipette

logger = logging.getLogger(__name__)


def initialize_panel(panel, main_window) -> None:
    panel.mw = main_window
    panel.capture_bar = None
    panel._capture_bar_adapter = None
    panel.capture_bar_host = None
    panel.capture_bar_host_layout = None
    panel._capture_widget = None
    panel._capture_model = None
    panel.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding
    )
    panel.setMinimumHeight(0)

    panel.mode_box = QComboBox(panel)
    cvp_constants.populate_algo_mode_box(panel, panel.mode_box)
    panel.single_method_label = QLabel(panel.tr("Метод обработки"), panel)
    panel.single_method_box = QComboBox(panel)
    cvp_constants.populate_single_method_box(panel, panel.single_method_box)
    panel.cursor_pick_enabled_chk = QCheckBox(panel.tr("Включено"), panel)
    panel.cursor_pick_trigger_key_chk = QCheckBox(
        panel.tr("Запуск по клавише"), panel
    )
    panel.cursor_pick_trigger_hover_chk = QCheckBox(
        panel.tr("Запуск по задержке"), panel
    )
    panel.cursor_pick_delay_label = QLabel(panel.tr("Задержка (мс)"), panel)
    panel.cursor_pick_delay_spin = QSpinBox(panel)
    panel.cursor_pick_key_label = QLabel(panel.tr("Клавиша"), panel)
    panel.cursor_pick_key_edit = QLineEdit(panel)
    panel.cursor_pick_auto_chk = QCheckBox(panel.tr("Авто метод"), panel)
    panel.cursor_pick_method_label = QLabel(panel.tr("Метод"), panel)
    panel.cursor_pick_method_box = QComboBox(panel)

    panel.apply_to_full_image_chk = QCheckBox(
        panel.tr("Всё изображение"), panel
    )
    panel.apply_to_full_image_chk.setToolTip(
        panel.tr(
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
    panel._live_preview_states = {}
    panel._runtime_algo_mode_override = None

    panel.live_preview_chk = QCheckBox(panel.tr("Рисовка на лету"), panel)
    panel.live_preview_chk.setToolTip(
        panel.tr(
            "Автоматически применять алгоритм при изменении параметров.\n"
            "Отключите для экономии ресурсов на больших изображениях."
        )
    )
    panel.live_preview_chk.setChecked(True)

    panel.apply_now_btn = QPushButton(panel.tr("Обновить превью"), panel)
    panel.apply_now_btn.setToolTip(
        panel.tr("Применить текущие параметры алгоритма")
    )
    panel.apply_now_btn.setVisible(False)
    panel.apply_now_btn.clicked.connect(panel.apply)
    panel.live_preview_chk.toggled.connect(
        lambda checked: cvp_params.on_live_preview_toggled(panel, checked)
    )

    panel.auto_tune_btn = QPushButton(panel.tr("🔮 Параметры"), panel)
    panel.auto_tune_btn.setToolTip(
        panel.tr(
            "Сценарий 2: подобрать параметры для текущего метода\n"
            "на основе изображения, LLM и/или эвристик"
        )
    )
    panel.auto_tune_btn.setMaximumWidth(180)
    panel.auto_tune_btn.clicked.connect(panel._on_auto_tune)
    panel.auto_tune_btn.setVisible(False)

    panel.delegate_algo_chk = QCheckBox(panel.tr("AI выбор метода"), panel)
    panel.delegate_algo_chk.setToolTip(
        panel.tr(
            "Сценарий 1: сначала автоматически выбрать метод,\n"
            "а затем подобрать параметры для него.\n"
            "В LLM-режимах используется анализ изображения моделью."
        )
    )
    panel.delegate_algo_chk.setChecked(False)
    panel.delegate_algo_chk.setVisible(False)
    panel.delegate_algo_chk.toggled.connect(panel._on_delegate_algo_toggled)

    panel.auto_apply_future_chk = QCheckBox(panel.tr("Применять автоматически"), panel)
    panel.auto_apply_future_chk.setToolTip(
        panel.tr(
            "Автоматически применять текущий CV-метод к будущим выделенным областям.\n"
            "Полезно, когда нужно быстро просматривать серию похожих ROI."
        )
    )
    panel.auto_apply_future_chk.setChecked(True)
    panel.auto_apply_future_chk.setVisible(False)
    panel.auto_apply_future_chk.setToolTip(
        panel.tr(
            "Автоматически повторять сценарий кнопки «Параметры» для будущих выделенных областей.\n"
            "Если включён AI выбор метода, для новой ROI будет заново выполнен выбор метода и подбор параметров."
        )
    )

    def _save_auto_apply_future(checked: bool) -> None:
        try:
            sm = getattr(panel.mw, "settings_manager", None)
            if sm:
                sm.set_setting("cv_panel.auto_apply_future_selection", bool(checked))
        except Exception as exc:
            logger.debug("CVPanel: failed to persist auto-apply-future flag: %s", exc)
        try:
            from screen_selector.cv.auto_tune import refresh_panel_auto_tune_ui

            refresh_panel_auto_tune_ui(panel)
        except Exception as exc:
            logger.debug("CVPanel: failed to refresh auto-tune UI after auto-apply-future toggle: %s", exc)

    panel.auto_apply_future_chk.toggled.connect(_save_auto_apply_future)

    from screen_selector.cv.auto_tune import (
        setup_llm_button,
        connect_settings_changed,
        refresh_panel_auto_tune_ui,
    )

    setup_llm_button(panel)

    try:
        QTimer.singleShot(1000, lambda: connect_settings_changed(panel))
    except Exception as e:
        logger.warning(f"Failed to schedule connect_settings_changed: {e}")

    panel._auto_tuner = None
    panel._segment_click_handler = SegmentClickHandler(panel)
    panel._segment_extractor = SegmentExtractor(panel)
    cvp_overlay.init_full_image_processor(panel)

    init_history(panel)
    init_async_processing(panel)
    panel._enhanced_pipette = EnhancedPipette(panel)

    try:
        if hasattr(panel.mw, "canvas_controller") and panel.mw.canvas_controller:
            panel.mw.canvas_controller.mode_changed.connect(
                lambda new_mode, *_: cv_segmentation.on_toolbar_mode_changed(
                    panel, new_mode
                )
            )
            logger.debug(
                "CVPanel: Подписались на mode_changed от canvas_controller"
            )
    except Exception as e:
        logger.debug(
            f"CVPanel: Не удалось подписаться на mode_changed: {e}"
        )

    panel.preset_box = QComboBox(panel)
    panel._presets = {}
    panel.lbl_preset = QLabel(panel.tr("Пресет"), panel)

    panel.lbl_segment_geometry = QLabel(panel.tr("Обводка"), panel)
    panel.segment_geometry_box = QComboBox(panel)
    panel.segment_geometry_box.addItem(panel.tr("Рамка"), "rect")
    panel.segment_geometry_box.addItem(panel.tr("Контур (лассо)"), "polygon")
    panel.segment_geometry_box.setToolTip(
        panel.tr(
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
    panel.preview = QLabel(panel)
    panel.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
    panel.metrics_label = QLabel(panel)
    panel.auto_tune_status_card = QFrame(panel)
    panel.auto_tune_status_card.setObjectName("cvAutoTuneStatusCard")
    panel.auto_tune_status_card.setStyleSheet(
        """
        QFrame#cvAutoTuneStatusCard {
            border: 1px solid rgba(110, 110, 115, 120);
            border-radius: 8px;
            background-color: rgba(255, 255, 255, 8);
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

    panel.llm_debug_text = QTextEdit(panel)
    panel.llm_debug_text.setReadOnly(True)
    panel.llm_debug_text.setPlaceholderText(
        panel.tr("Здесь будет информация о запросах и ответах LLM...")
    )
    panel.llm_debug_text.setMaximumHeight(260)
    panel.llm_debug_text.setVisible(False)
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
    panel.lbl_alpha = QLabel(panel.tr("Прозрачность наложения"), panel)
    panel.lbl_r = QLabel(panel.tr("R"), panel)
    panel.lbl_g = QLabel(panel.tr("G"), panel)
    panel.lbl_b = QLabel(panel.tr("B"), panel)
    panel.apply_btn = QPushButton(panel.tr("Применить"), panel)
    panel.save_btn = QPushButton(panel.tr("Сохранить"), panel)
    panel.add_btn = QPushButton(panel.tr("Добавить как элементы"), panel)
    panel.reset_btn = QPushButton(panel.tr("Сброс"), panel)
    panel.clear_overlay_btn = QPushButton(panel.tr("Очистить overlay"), panel)
    panel.pipette_btn = QPushButton(panel.tr("Пипетка HSV"), panel)
    panel.export_svg_btn = QPushButton(panel.tr("Экспорт SVG"), panel)
    panel.export_png_btn = QPushButton(panel.tr("Экспорт PNG"), panel)
    panel.export_mask_svg_btn = QPushButton(
        panel.tr("Экспорт Маски SVG"), panel
    )
    panel.export_mask_png_btn = QPushButton(
        panel.tr("Экспорт Маски PNG"), panel
    )
    panel.save_to_results_btn = QPushButton(
        panel.tr("Добавить маску в результаты"), panel
    )
    panel.save_segments_mode_box = QComboBox(panel)
    cvp_constants.populate_segment_mode_box(panel, panel.save_segments_mode_box)
    panel.save_segments_btn = QPushButton(
        panel.tr("Сохранить сегменты"), panel
    )
    cvp_tooltips.init_segment_mode_tooltips(panel)
    cvp_tooltips.init_algo_mode_tooltips(panel)

    panel.per_segment_color_chk = QCheckBox(
        panel.tr("Цвет для каждого сегмента"), panel
    )
    panel.per_segment_color_chk.setChecked(False)
    panel.edit_segment_colors_btn = QPushButton(
        panel.tr("Настроить цвета..."), panel
    )
    panel._segment_colors = {}

    panel.add_mode_box = QComboBox(panel)
    panel.add_mode_box.addItem(panel.tr("Многоугольник"), "polygon")
    panel.add_mode_box.addItem(panel.tr("Прямоугольник"), "rect")
    panel.export_presets_btn = QPushButton(panel.tr("Экспорт пресетов"), panel)
    panel.recent_sessions_box = QComboBox(panel)
    panel.lbl_session = QLabel(panel.tr("Сессия"), panel)
    panel.lbl_recent = QLabel(panel.tr("Недавние"), panel)
    panel.session_id_edit = QLineEdit(panel)
    panel.session_id_edit.setText("cv_session")
    panel.stroke_width = QSpinBox(panel)
    panel.stroke_width.setRange(1, 10)
    panel.stroke_width.setValue(1)
    panel.lbl_stroke = QLabel(panel.tr("Толщина контура"), panel)
    panel.show_overlay_chk = QCheckBox(panel.tr("Показать overlay"), panel)
    panel.show_overlay_chk.setChecked(True)
    panel.fill_overlay_chk = QCheckBox(panel.tr("Заливка маски"), panel)
    panel.fill_overlay_chk.setChecked(True)
    panel.pick_color_btn = QPushButton(panel.tr("Цвет overlay"), panel)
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
        cvp_mode.update_visible_groups_for_mode(panel)
    except Exception as e:
        logger.warning(f"CVPanel: cursor_pick init failed: {e}")

    panel.save_preset_btn = QPushButton(panel.tr("Сохранить пресет"), panel)
    panel.import_preset_btn = QPushButton(panel.tr("Импорт пресета"), panel)
    try:
        if (
            hasattr(panel, "actions_group")
            and panel.actions_group
            and panel.actions_group.layout()
        ):
            panel.preset_actions_row = QHBoxLayout()
            panel.preset_actions_row.setSpacing(6)
            panel.preset_actions_row.addWidget(panel.save_preset_btn)
            panel.preset_actions_row.addWidget(panel.import_preset_btn)
            panel.preset_actions_row.addStretch(1)
            panel.actions_group.layout().addLayout(panel.preset_actions_row)
    except Exception as exc:
        logger.debug("CVPanel: failed to add preset actions row: %s", exc)

    panel._connect_action_signals()
    panel._connect_overlay_signals()
    cvp_presets.connect_preset_signals(panel)
    cvp_cursor_pick_controls.initialize_cursor_pick_controls(panel)
    cvp_shortcuts.install_shortcuts(panel)
    panel._params_dirty = False
    panel._auto_save_on_apply = True
    cvp_params.connect_param_change_signals(panel)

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
