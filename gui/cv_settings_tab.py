"""
CV settings tab: image processing parameters and the prompt editor.
"""

from ui_common.icons import set_icon_text
from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled

from ui_common import notifications
from ui_common.palette import make_secondary

import logging

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QComboBox,
    QCheckBox,
    QPushButton,
    QFileDialog,
    QColorDialog,
    QMessageBox,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QFormLayout,
    QSizePolicy,
)
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor

from gui.base_tab import BaseTab
from settings_modules.history_ui_actions import user_settings_action
from gui.cv_settings_view_model import (
    CVAutoTuneRuntimeViewModel,
    CVSettingsViewModel,
)
from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.assets import managed_asset_specs_for_component
from runtime.dependencies.service import RuntimeDependencyServiceError
from runtime.dependencies.state_store import (
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
)
from llm.core.connections import LLMAvailableModel, LLMConnectionService
from llm.core.profiles import LLMProfileService
from llm.core.prompts.cv_prompt_settings_service import (
    CVPromptEditorViewModel,
    CVPromptSettingsService,
)
from settings_core.requirements import require_settings_manager
from ui_common.scroll_area import install_scroll_area_content_guard
from screen_selector.capture.settings.frame_bound_settings_access import (
    FrameBoundGeometrySettings,
)
from gui.ui_helpers import CollapsibleSection

try:
    from vision.auto_tune.config import get_config, set_config, TuningMode

    _CONFIG_AVAILABLE = True
except ImportError:
    _CONFIG_AVAILABLE = False

logger = logging.getLogger(__name__)

_CV_MODEL_PROFILE_ROLE = Qt.ItemDataRole.UserRole + 1
_CV_MODEL_SOURCE_ROLE = Qt.ItemDataRole.UserRole + 2
_CV_MODEL_WARNING_ROLE = Qt.ItemDataRole.UserRole + 3


def _load_autotune_config(settings_manager=None):
    if not _CONFIG_AVAILABLE:
        return None
    manager = require_settings_manager(
        settings_manager,
        owner="CVSettingsTab.AutoTune",
    )
    return get_config(manager)


def _persist_autotune_config(config, settings_manager=None) -> None:
    if not _CONFIG_AVAILABLE:
        return
    manager = require_settings_manager(
        settings_manager,
        owner="CVSettingsTab.AutoTune",
    )
    set_config(config, settings_manager=manager)


def _load_cv_subtab_class(module_name: str, class_name: str):
    if (module_name, class_name) == ("models_tab.py", "SamModelsTab"):
        from gui.cv_settings_tabs.models_tab import SamModelsTab

        return SamModelsTab
    if (module_name, class_name) == (
        "omniparser_models_tab.py",
        "OmniParserModelsTab",
    ):
        from gui.cv_settings_tabs.omniparser_models_tab import (
            OmniParserModelsTab,
        )

        return OmniParserModelsTab
    if (module_name, class_name) == (
        "capture_settings_tab.py",
        "CaptureSettingsTab",
    ):
        from gui.cv_settings_tabs.capture_settings_tab import CaptureSettingsTab

        return CaptureSettingsTab
    if (module_name, class_name) == (
        "pipeline_settings_tab.py",
        "PipelineMethodFlowSettingsTab",
    ):
        from gui.cv_settings_tabs.pipeline_settings_tab import (
            PipelineMethodFlowSettingsTab,
        )

        return PipelineMethodFlowSettingsTab
    raise ValueError(f"Unsupported CV settings subtab: {module_name}:{class_name}")


class CVSettingsTab(BaseTab):
    """Tab for CV settings and the prompt editor."""

    settings_changed = Signal()
    runtime_dependencies_requested = Signal(str)
    storage_settings_requested = Signal()
    settings_subpage_created = Signal(str)

    def __init__(self, settings_manager=None, parent=None):
        resolved_settings_manager = require_settings_manager(
            settings_manager,
            owner="CVSettingsTab",
        )
        super().__init__(parent)

        self.settings_manager = resolved_settings_manager
        self._llm_profile_service = LLMProfileService(
            settings_manager=self.settings_manager
        )
        self._llm_connection_service = LLMConnectionService(
            profile_service=self._llm_profile_service,
        )
        self._runtime_dependency_service = RuntimeDependencyService(
            settings_manager=self.settings_manager,
        )
        self._runtime_dependency_component = None
        self._runtime_dependency_subscription = None

        self._loading_cv_settings = False
        self._loading_autotune_settings = False
        self._linked_llm_settings_connected = False
        self._cv_available_models: list[LLMAvailableModel] = []

        self.destroyed.connect(self._unsubscribe_runtime_dependency_status)
        self._setup_ui()
        self._runtime_dependency_subscription = (
            self._runtime_dependency_service.subscription_hub.subscribe(
                self._on_runtime_dependency_snapshot,
            )
        )
        self._connect_signals()
        self._load_settings()
        self._load_runtime_dependency_status(refresh=False)

    def _unsubscribe_runtime_dependency_status(self, *_args) -> None:
        subscription = getattr(self, "_runtime_dependency_subscription", None)
        if subscription is None:
            return
        try:
            subscription.unsubscribe()
        finally:
            self._runtime_dependency_subscription = None

    def refresh_on_open(self) -> None:
        self._load_runtime_dependency_status(refresh=True, show_dialog=False)

    def refresh_runtime_dependency_status(self) -> None:
        self._load_runtime_dependency_status(refresh=True, show_dialog=True)

    def _load_runtime_dependency_status(
        self,
        *,
        refresh: bool,
        show_dialog: bool = False,
    ) -> None:
        try:
            snapshot = (
                self._runtime_dependency_service.refresh_status()
                if refresh
                else self._runtime_dependency_service.load_snapshot()
            )
            self._on_runtime_dependency_snapshot(snapshot)
        except (RuntimeDependencyServiceError, RuntimeDependencyStateError) as exc:
            logger.error("Error checking the runtime dependency ocr.runtime: %s", exc)
            self.ocr_runtime_dependency_status_label.setText(
                self.tr("Ошибка проверки ocr.runtime: {}").format(exc)
            )
            self.ocr_runtime_dependency_status_label.setStyleSheet("color: red;")
            if show_dialog:
                notifications.critical(
                    self,
                    self.tr("Runtime-зависимости"),
                    self.tr("Не удалось проверить ocr.runtime:\n{}").format(exc),
                )

    def _on_runtime_dependency_snapshot(
        self,
        snapshot: RuntimeDependencySnapshot,
    ) -> None:
        component = None
        for item in snapshot.components:
            if item.id == "ocr.runtime":
                component = item
                break
        self._runtime_dependency_component = component
        self._update_ocr_runtime_dependency_status_label()

    def _update_ocr_runtime_dependency_status_label(self) -> None:
        component = self._runtime_dependency_component
        asset_ready, asset_path, missing_files = self._managed_ocr_asset_status()
        explicit_path = self.ocr_tesseract_path_edit.text().strip()
        if component is None:
            self.ocr_runtime_dependency_status_label.setText(
                self.tr("ocr.runtime не найден в общем manifest зависимостей")
            )
            self.ocr_runtime_dependency_status_label.setStyleSheet("color: red;")
            return

        status_text = self._runtime_dependency_status_text(component.status)
        source_text = self._runtime_dependency_source_text(component.selected_source)
        if asset_ready:
            asset_text = self.tr("asset: {}").format(asset_path)
        elif asset_path:
            asset_text = self.tr("asset не установлен: {}").format(asset_path)
        else:
            asset_text = self.tr("managed asset не описан")
        if missing_files:
            asset_text = self.tr("asset поврежден, нет: {}").format(
                ", ".join(missing_files)
            )
        override_text = (
            self.tr("explicit path override активен; ") if explicit_path else ""
        )
        self.ocr_runtime_dependency_status_label.setText(
            self.tr(
                "{override}{title}: {status}; источник: {source}; локально: "
                "{size}; экономия глобально: {savings}; {asset}."
            ).format(
                override=override_text,
                title=component.title,
                status=status_text,
                source=source_text,
                size=self._format_dependency_mb(component.estimated_local_size_mb),
                savings=self._format_dependency_mb(
                    component.estimated_saved_mb_if_global
                ),
                asset=asset_text,
            )
        )
        if explicit_path or (component.status == "valid" and asset_ready):
            color = "green"
        elif component.status in {"missing", "unknown"}:
            color = "#F57C00"
        else:
            color = "red"
        self.ocr_runtime_dependency_status_label.setStyleSheet(f"color: {color};")

    def _managed_ocr_asset_status(self) -> tuple[bool, str, list[str]]:
        specs = managed_asset_specs_for_component("ocr.runtime")
        if not specs:
            return False, "", []
        spec = specs[0]
        target = spec.resolve_target()
        missing = []
        for relative_file in spec.required_files:
            parts = [
                part
                for part in str(relative_file).replace("\\", "/").split("/")
                if part
            ]
            if ".." in parts:
                missing.append(relative_file)
                continue
            if not (target.joinpath(*parts)).is_file():
                missing.append(relative_file)
        return target.exists() and not missing, str(target), missing

    def _request_runtime_dependencies_tab(self) -> None:
        self.runtime_dependencies_requested.emit("ocr.runtime")

    def _runtime_dependency_status_text(self, status: str) -> str:
        mapping = {
            "valid": self.tr("готово"),
            "missing": self.tr("отсутствует"),
            "broken": self.tr("ошибка"),
            "unknown": self.tr("не проверено"),
            "skipped": self.tr("отключено"),
        }
        return mapping.get(status, status)

    def _runtime_dependency_source_text(self, source: str) -> str:
        mapping = {
            "local": self.tr("ScrephData"),
            "global": self.tr("глобально"),
            "custom": self.tr("свой путь"),
            "install_global": self.tr("глобальная установка"),
            "skip": self.tr("не устанавливать"),
        }
        return mapping.get(source, source)

    def _format_dependency_mb(self, value: int) -> str:
        value = max(0, int(value or 0))
        if value >= 1024:
            return f"{value / 1024:.1f} GB"
        return f"{value} MB"

    def _setup_ui(self):
        """Creating the interface with scrolling."""
        # Use the layout from BaseTab, clear the margins
        self.layout.setContentsMargins(0, 0, 0, 0)

        self.main_tabs = QTabWidget()
        self.layout.addWidget(self.main_tabs)

        self.settings_tab = QWidget()
        settings_layout = QVBoxLayout(self.settings_tab)
        settings_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(8)

        # === Group: Behavior ===
        self._create_behavior_group()

        # === Group: Display ===
        self._create_display_group()

        # === Group: Auto-Tune / LLM ===
        self._create_autotune_group()

        # === Group: OCR Settings ===
        self._create_ocr_group()

        # === Group: Reset settings ===
        self._create_reset_group()

        # === Group: Prompt editor ===
        self._create_prompts_editor_group()

        self.content_layout.addStretch(1)
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        settings_layout.addWidget(scroll)
        self.main_tabs.addTab(self.settings_tab, self.tr("Настройки"))

        self._subpage_containers = {}
        for attr, title in self._subpage_titles():
            setattr(self, attr, None)
            container = QWidget(self.main_tabs)
            container.setObjectName("cvSettingsSubpage_" + attr)
            container_layout = QVBoxLayout(container)
            container_layout.setContentsMargins(0, 0, 0, 0)
            self._subpage_containers[attr] = container
            self.main_tabs.addTab(container, title)
        self.main_tabs.currentChanged.connect(self._on_settings_subpage_selected)

    def _subpage_titles(self):
        return (("models_tab", self.tr("Модели SAM")),
                ("omniparser_tab", self.tr("OmniParser")),
                ("capture_settings_tab", self.tr("Захват")),
                ("pipeline_settings_tab", self.tr("Граф обработки")))

    def _on_settings_subpage_selected(self, index):
        current = self.main_tabs.widget(index)
        for attr, container in self._subpage_containers.items():
            if container is current:
                self.ensure_settings_subpage(attr)
                return

    def select_settings_subpage(self, attr):
        """Explicit navigation; settings reads never construct hidden editors."""
        container = self._subpage_containers[attr]
        self.main_tabs.setCurrentWidget(container)
        return self.ensure_settings_subpage(attr)

    def ensure_settings_subpage(self, attr):
        page = getattr(self, attr)
        if page is not None:
            return page
        targets = {
            "models_tab": ("models_tab.py", "SamModelsTab"),
            "omniparser_tab": ("omniparser_models_tab.py", "OmniParserModelsTab"),
            "capture_settings_tab": ("capture_settings_tab.py", "CaptureSettingsTab"),
            "pipeline_settings_tab": ("pipeline_settings_tab.py", "PipelineMethodFlowSettingsTab"),
        }
        page_class = _load_cv_subtab_class(*targets[attr])
        if page_class is None:
            return None
        container = self._subpage_containers[attr]
        page = page_class(self.settings_manager, parent=container)
        setattr(self, attr, page)
        if hasattr(page, "runtime_dependencies_requested"):
            page.runtime_dependencies_requested.connect(self.runtime_dependencies_requested.emit)
        if hasattr(page, "storage_settings_requested"):
            page.storage_settings_requested.connect(self.storage_settings_requested.emit)
        if hasattr(page, "settings_changed"):
            page.settings_changed.connect(self.settings_changed.emit)
        container.layout().addWidget(page)
        self.settings_subpage_created.emit(attr)
        return page

    def _create_behavior_group(self):
        """Behavior settings group."""
        self._behavior_section = CollapsibleSection(
            self.tr("Поведение"), expanded=True
        )
        form = QWidget()
        layout = QFormLayout(form)
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.setContentsMargins(4, 0, 0, 0)

        self.cv_auto_recalculate_chk = QCheckBox(self.tr("Автопересчёт результата"))
        self.cv_auto_recalculate_chk.setToolTip(
            self.tr(
                "Обновлять несохранённый результат при изменении параметров или структуры обработки, текущего источника либо режима; смена выбранного объекта только проецирует его текущее состояние и историю обработки области"
            )
        )
        self.cv_auto_recalculate_chk.setChecked(True)
        layout.addRow("", self.cv_auto_recalculate_chk)

        self.cv_save_history_chk = QCheckBox(self.tr("Сохранять историю параметров"))
        self.cv_save_history_chk.setToolTip(
            self.tr("Запоминать последние наборы параметров")
        )
        self.cv_save_history_chk.setChecked(False)
        layout.addRow("", self.cv_save_history_chk)

        self.cv_save_results_data_chk = QCheckBox(
            self.tr("Сохранять данные результатов")
        )
        self.cv_save_results_data_chk.setToolTip(
            self.tr("Сохранять метрики и OCR-текст в проект и историю результатов")
        )
        self.cv_save_results_data_chk.setChecked(True)
        layout.addRow("", self.cv_save_results_data_chk)

        self.cv_confirm_reset_chk = QCheckBox(
            self.tr("Подтверждение при заводском сбросе")
        )
        self.cv_confirm_reset_chk.setToolTip(
            self.tr("Показывать диалог подтверждения перед сбросом")
        )
        self.cv_confirm_reset_chk.setChecked(True)
        layout.addRow("", self.cv_confirm_reset_chk)

        self.cv_geometry_policy_label = QLabel(
            self.tr("После изменения границ рамки:"),
            form,
        )
        self.cv_geometry_policy_combo = QComboBox(form)
        self.cv_geometry_policy_combo.addItem(
            self.tr("Как в настройках разметки"), "prompt"
        )
        self.cv_geometry_policy_combo.addItem(
            self.tr("Сохранить и пометить результаты устаревшими"),
            "mark_stale",
        )
        self.cv_geometry_policy_combo.addItem(
            self.tr("Обновить представления без повторного запуска обработки"),
            "refresh_current",
        )
        self.cv_geometry_policy_combo.setToolTip(self._geometry_policy_tooltip())
        layout.addRow(self.cv_geometry_policy_label, self.cv_geometry_policy_combo)

        self.cv_stale_policy_label = QLabel(
            self.tr("Устаревшие результаты обработки:"),
            form,
        )
        self.cv_stale_policy_combo = QComboBox(form)
        self.cv_stale_policy_combo.addItem(
            self.tr("Оставлять с предупреждением"),
            "keep_marked",
        )
        self.cv_stale_policy_combo.addItem(self.tr("Очищать"), "clear")
        layout.addRow(self.cv_stale_policy_label, self.cv_stale_policy_combo)

        self.frame_bound_geometry_policy_label = QLabel(
            self.tr("Запись серии при изменении рамки:"),
            form,
        )
        self.frame_bound_geometry_policy_combo = QComboBox(form)
        self.frame_bound_geometry_policy_combo.addItem(
            self.tr("Остановить запись"),
            "stop",
        )
        self.frame_bound_geometry_policy_combo.addItem(
            self.tr("Остановить и начать новую сессию"),
            "restart",
        )
        layout.addRow(
            self.frame_bound_geometry_policy_label,
            self.frame_bound_geometry_policy_combo,
        )

        self._behavior_section.container_layout.addWidget(form)
        self.content_layout.addWidget(self._behavior_section)

    def _create_display_group(self):
        """Display settings group."""
        self._display_section = CollapsibleSection(
            self.tr("Отображение"), expanded=False
        )
        form = QWidget()
        layout = QFormLayout(form)
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.setContentsMargins(4, 0, 0, 0)

        # Preview size
        self.cv_preview_size_label = QLabel(self.tr("Размер превью (px):"))
        self.cv_preview_size_spin = QSpinBox()
        self.cv_preview_size_spin.setRange(64, 4000)
        self.cv_preview_size_spin.setValue(300)
        self.cv_preview_size_spin.setToolTip(
            self.tr("Максимальный размер миниатюры в пикселях")
        )
        layout.addRow(self.cv_preview_size_label, self.cv_preview_size_spin)

        # Overlay color
        self.cv_default_color_label = QLabel(self.tr("Цвет overlay:"))
        self.cv_default_color_btn = QPushButton(self.tr("Выбрать"))
        self.cv_default_color_btn.setToolTip(self.tr("Дефолтный цвет маски overlay"))
        self.cv_default_color_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._cv_default_overlay_color = (0, 255, 0)
        layout.addRow(self.cv_default_color_label, self.cv_default_color_btn)

        # Opacity
        self.cv_default_alpha_label = QLabel(self.tr("Прозрачность:"))
        self.cv_default_alpha_spin = QSpinBox()
        self.cv_default_alpha_spin.setRange(0, 255)
        self.cv_default_alpha_spin.setValue(128)
        self.cv_default_alpha_spin.setToolTip(
            self.tr("Дефолтная прозрачность overlay (0-255)")
        )
        layout.addRow(self.cv_default_alpha_label, self.cv_default_alpha_spin)

        self.cv_show_metrics_chk = QCheckBox(self.tr("Показывать метрики"))
        self.cv_show_metrics_chk.setToolTip(
            self.tr("Отображать информацию о сегментах")
        )
        self.cv_show_metrics_chk.setChecked(True)
        layout.addRow("", self.cv_show_metrics_chk)

        self._display_section.container_layout.addWidget(form)
        self.content_layout.addWidget(self._display_section)

    def _create_autotune_group(self):
        """Auto-Tune/LLM settings group."""
        self._autotune_section = CollapsibleSection(
            self.tr("Auto-Tune / LLM"), expanded=False
        )
        form = QWidget()
        layout = QFormLayout(form)
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.setContentsMargins(4, 0, 0, 0)

        self.cv_autotune_sync_label = QLabel(
            self.tr(
                "Настройки компьютерного зрения синхронизированы с вкладкой 'Подключения к моделям'. "
                "Здесь отдельно настраиваются делегирование выбора операции и автоподбор параметров."
            )
        )
        self.cv_autotune_sync_label.setWordWrap(True)
        make_secondary(self.cv_autotune_sync_label)
        layout.addRow("", self.cv_autotune_sync_label)

        self.cv_method_selection_title_label = QLabel(
            self.tr("Автовыбор операции")
        )
        self.cv_method_selection_title_label.setStyleSheet("font-weight: 600;")
        layout.addRow("", self.cv_method_selection_title_label)

        self.cv_delegate_algo_chk = QCheckBox(
            self.tr("Делегировать выбор операции")
        )
        self.cv_delegate_algo_chk.setToolTip(
            self.tr(
                "Включает сценарий, где система сначала выбирает подходящую операцию, "
                "а затем подбирает её параметры."
            )
        )
        layout.addRow("", self.cv_delegate_algo_chk)

        self.cv_params_tuning_title_label = QLabel(
            self.tr("Автоподбор параметров")
        )
        self.cv_params_tuning_title_label.setStyleSheet("font-weight: 600;")
        layout.addRow("", self.cv_params_tuning_title_label)

        self.cv_tuning_mode_label = QLabel(
            self.tr("Режим подбора параметров:")
        )
        self.cv_tuning_mode_combo = QComboBox()
        self._populate_cv_tuning_mode_combo()
        self.cv_tuning_mode_combo.setToolTip(
            self.tr(
                "Выберите VLM для анализа изображения моделью или эвристики для локального частичного подбора."
            )
        )
        layout.addRow(self.cv_tuning_mode_label, self.cv_tuning_mode_combo)
        self.cv_tuning_mode_warning_label = QLabel(
            self.tr(
                "Эвристический auto-tune реализован частично и может давать неполные параметры."
            )
        )
        self.cv_tuning_mode_warning_label.setWordWrap(True)
        self.cv_tuning_mode_warning_label.setStyleSheet("color: #b26a00;")
        self.cv_tuning_mode_warning_label.setVisible(False)
        layout.addRow("", self.cv_tuning_mode_warning_label)

        self.cv_llm_provider_label = QLabel(self.tr("Подключение ИИ для обработки:"))
        self.cv_llm_provider_combo = QComboBox()
        self.cv_llm_provider_combo.setMinimumContentsLength(28)
        self._populate_cv_llm_profiles()
        layout.addRow(self.cv_llm_provider_label, self.cv_llm_provider_combo)

        self.cv_llm_model_label = QLabel(self.tr("Модель профиля:"))
        self.cv_llm_model_combo = QComboBox()
        self.cv_llm_model_combo.setMinimumContentsLength(28)
        self.cv_llm_model_combo.setEnabled(False)
        layout.addRow(self.cv_llm_model_label, self.cv_llm_model_combo)

        self.cv_llm_model_status_label = QLabel("")
        self.cv_llm_model_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.cv_llm_model_status_label.setWordWrap(True)
        make_secondary(self.cv_llm_model_status_label)
        layout.addRow("", self.cv_llm_model_status_label)

        self.cv_include_full_context_chk = QCheckBox(
            self.tr("Передавать исходное изображение вместе с областью обработки")
        )
        self.cv_include_full_context_chk.setToolTip(
            self.tr(
                "Когда выбрана область, дополнительно отправлять в LLM полное исходное изображение как контекст сцены."
            )
        )
        self.cv_include_full_context_chk.setChecked(False)
        layout.addRow("", self.cv_include_full_context_chk)

        self.cv_global_generation_info_label = QLabel(
            self.tr(
                "Глобальные generation-параметры настраиваются на вкладке 'Подключения к моделям'. По умолчанию используются дефолты выбранной модели."
            )
        )
        self.cv_global_generation_info_label.setWordWrap(True)
        make_secondary(self.cv_global_generation_info_label)
        layout.addRow("", self.cv_global_generation_info_label)

        self.cv_autotune_timeout_label = QLabel(self.tr("Контроль ожидания auto-tune (мин):"))
        self.cv_autotune_timeout_spin = QSpinBox()
        self.cv_autotune_timeout_spin.setRange(1, 120)
        self.cv_autotune_timeout_spin.setValue(30)
        self.cv_autotune_timeout_spin.setToolTip(
            self.tr(
                "Через сколько минут ожидания показать предложение продолжить, остановить или изменить таймаут. Сетевой аварийный предел остаётся 120 минут."
            )
        )
        layout.addRow(self.cv_autotune_timeout_label, self.cv_autotune_timeout_spin)

        self.cv_show_llm_debug_chk = QCheckBox(
            self.tr("Показывать панель диагностики auto-tune")
        )
        self.cv_show_llm_debug_chk.setToolTip(
            self.tr(
                "Показывать анализ области обработки, входные данные и итоговое решение автоподбора."
            )
        )
        self.cv_show_llm_debug_chk.setChecked(True)
        layout.addRow("", self.cv_show_llm_debug_chk)

        self._autotune_section.container_layout.addWidget(form)
        self.content_layout.addWidget(self._autotune_section)

    def _create_ocr_group(self):
        """OCR settings group."""
        self._ocr_section = CollapsibleSection(
            self.tr("OCR и Распознавание текста"), expanded=False
        )
        from gui.ocr_execution_settings import OCRExecutionSettings
        from gui.ocr_runtime_info import OCRRuntimeInfo

        # One tab per recognition package. Operation parameters (engine, model,
        # scale, confidence) stay in the Text / OCR step and its saved scheme.
        self.ocr_tabs = QTabWidget()
        self.ocr_tabs.setObjectName("ocrSettingsTabs")

        rapid_page = QWidget()
        rapid_layout = QVBoxLayout(rapid_page)
        rapid_layout.setContentsMargins(4, 4, 4, 4)
        self.ocr_runtime_info = OCRRuntimeInfo(rapid_page)
        self.ocr_runtime_info.dependency_requested.connect(
            self.runtime_dependencies_requested.emit
        )
        rapid_layout.addWidget(self.ocr_runtime_info)
        self.ocr_execution = OCRExecutionSettings(rapid_page)
        self.ocr_execution.set_command_provider(
            lambda: self._runtime_dependency_service.python_command_for_component(
                "ocr.neural.runtime"
            )
        )
        # Stable page attributes for the agent settings bindings.
        self.ocr_neural_threads_spin = self.ocr_execution.threads_spin
        self.ocr_neural_device_combo = self.ocr_execution.device_combo
        rapid_layout.addWidget(self.ocr_execution)
        rapid_layout.addStretch(1)
        self.ocr_tabs.addTab(rapid_page, self.tr("RapidOCR"))

        form = QWidget()
        layout = QFormLayout(form)
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.setContentsMargins(4, 4, 4, 4)

        # Path to Tesseract
        self.ocr_tesseract_path_label = QLabel(self.tr("Путь к Tesseract:"))
        path_layout = QHBoxLayout()
        self.ocr_tesseract_path_edit = QLineEdit()
        self.ocr_tesseract_path_edit.setPlaceholderText(
            "C:\\Program Files\\Tesseract-OCR\\tesseract.exe"
        )
        self.ocr_tesseract_path_btn = QPushButton("...")
        self.ocr_tesseract_path_btn.setFixedWidth(30)
        self.ocr_tesseract_path_btn.setToolTip(self.tr("Выбрать файл tesseract.exe"))
        path_layout.addWidget(self.ocr_tesseract_path_edit)
        path_layout.addWidget(self.ocr_tesseract_path_btn)
        layout.addRow(self.ocr_tesseract_path_label, path_layout)

        # Tesseract check
        check_layout = QHBoxLayout()
        self.ocr_check_btn = QPushButton(self.tr("Проверить"))
        self.ocr_check_btn.setToolTip(
            self.tr("Проверить доступность Tesseract и показать версию")
        )
        self.ocr_status_label = QLabel("")
        self.ocr_status_label.setTextFormat(Qt.TextFormat.PlainText)
        make_secondary(self.ocr_status_label, "font-size: 10pt;")
        check_layout.addWidget(self.ocr_check_btn)
        check_layout.addWidget(self.ocr_status_label, 1)
        layout.addRow("", check_layout)

        runtime_layout = QHBoxLayout()
        self.ocr_runtime_dependency_status_label = QLabel("")
        self.ocr_runtime_dependency_status_label.setTextFormat(
            Qt.TextFormat.PlainText
        )
        self.ocr_runtime_dependency_status_label.setWordWrap(True)
        make_secondary(self.ocr_runtime_dependency_status_label, "font-size: 10pt;")
        self.ocr_runtime_refresh_btn = QPushButton(self.tr("Проверить runtime"))
        self.ocr_runtime_refresh_btn.setToolTip(
            self.tr("Обновить состояние ocr.runtime в общем менеджере")
        )
        self.ocr_runtime_open_btn = QPushButton(self.tr("Зависимости..."))
        self.ocr_runtime_open_btn.setToolTip(
            self.tr("Открыть общие runtime-зависимости")
        )
        self.ocr_runtime_refresh_btn.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        self.ocr_runtime_open_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        runtime_layout.addWidget(self.ocr_runtime_dependency_status_label, 1)
        runtime_layout.addWidget(self.ocr_runtime_refresh_btn)
        runtime_layout.addWidget(self.ocr_runtime_open_btn)
        self.ocr_runtime_dependency_label = QLabel(self.tr("Runtime:"))
        layout.addRow(self.ocr_runtime_dependency_label, runtime_layout)

        # Language
        self.ocr_lang_label = QLabel(self.tr("Языки (через + / auto):"))
        self.ocr_lang_edit = QLineEdit()
        self.ocr_lang_edit.setPlaceholderText("eng")
        self.ocr_lang_edit.setToolTip(
            self.tr(
                "Коды языков, установленных в Tesseract (например: eng+rus). "
                "Используйте auto для автоопределения script/языка через Tesseract OSD."
            )
        )
        layout.addRow(self.ocr_lang_label, self.ocr_lang_edit)

        self.cv_save_ocr_images_chk = QCheckBox(self.tr("Сохранять изображения OCR"))
        self.cv_save_ocr_images_chk.setToolTip(
            self.tr("Сохранять результат OCR как изображение в результаты и инфопанель")
        )
        self.cv_save_ocr_images_chk.setChecked(False)

        # Installation information
        help_label = QLabel(
            self.tr(
                "<b>Установка Tesseract:</b><br>"
                "1. Нажмите «Зависимости...» и установите/почините ocr.runtime локально в ScrephData<br>"
                "2. Если Tesseract уже установлен глобально, выберите его в общем менеджере зависимостей<br>"
                '3. Для ручной global-установки: <a href="https://github.com/UB-Mannheim/tesseract/wiki">официальная страница</a>'
            )
        )
        help_label.setOpenExternalLinks(True)
        help_label.setWordWrap(True)
        make_secondary(
            help_label,
            "font-size: 9pt; padding: 5px; "
            "background-color: palette(alternateBase); border-radius: 3px;",
        )
        layout.addRow("", help_label)

        self.ocr_tabs.addTab(form, self.tr("Tesseract"))

        from gui.ocr_server_settings import OCRServerSettings

        server_page = QWidget()
        server_layout = QVBoxLayout(server_page)
        server_layout.setContentsMargins(4, 4, 4, 4)
        self.ocr_server = OCRServerSettings(server_page)
        # Stable page attributes for the agent settings bindings.
        self.ocr_remote_enabled_chk = self.ocr_server.remote_enabled_chk
        self.ocr_remote_host_edit = self.ocr_server.remote_host_edit
        self.ocr_remote_port_spin = self.ocr_server.remote_port_spin
        self.ocr_remote_fallback_combo = self.ocr_server.remote_fallback_combo
        self.ocr_server_bind_edit = self.ocr_server.server_bind_edit
        self.ocr_server_port_spin = self.ocr_server.server_port_spin
        self.ocr_server_clients_edit = self.ocr_server.server_clients_edit
        self.ocr_server_projects_edit = self.ocr_server.server_projects_edit
        self.ocr_server_autostart_chk = self.ocr_server.server_autostart_chk
        server_layout.addWidget(self.ocr_server)
        server_layout.addStretch(1)
        self.ocr_tabs.addTab(server_page, self.tr("Сервер распознавания"))
        self._ocr_section.container_layout.addWidget(self.ocr_tabs)
        # Applies to the result of either engine, so it sits below the tabs.
        self._ocr_section.container_layout.addWidget(self.cv_save_ocr_images_chk)
        self.content_layout.addWidget(self._ocr_section)

    def _create_reset_group(self):
        """Group of settings reset buttons."""
        self._reset_section = CollapsibleSection(
            self.tr("Сброс настроек обработки"), expanded=False
        )
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 0, 0, 0)

        reset_row1 = QHBoxLayout()
        reset_row1.setSpacing(8)
        self.cv_reset_mode_btn = QPushButton(self.tr("⟲ Сброс текущего режима"))
        set_icon_text(self.cv_reset_mode_btn, self.cv_reset_mode_btn.text(), glyph='reset')
        self.cv_reset_mode_btn.setToolTip(
            self.tr("Сбросить параметры текущей операции")
        )
        self.cv_reset_all_btn = QPushButton(self.tr("⟲ Сброс всех параметров"))
        set_icon_text(self.cv_reset_all_btn, self.cv_reset_all_btn.text(), glyph='reset')
        self.cv_reset_all_btn.setToolTip(
            self.tr("Сбросить все числовые параметры алгоритмов")
        )
        self.cv_reset_all_btn.setStyleSheet(
            "QPushButton { color: palette(text); }"
            "QPushButton:hover { background-color: rgba(255, 165, 0, 50); }"
        )
        reset_row1.addWidget(self.cv_reset_mode_btn)
        reset_row1.addWidget(self.cv_reset_all_btn)
        reset_row1.addStretch(1)

        reset_row2 = QHBoxLayout()
        reset_row2.setSpacing(8)
        self.cv_reset_overlay_btn = QPushButton(self.tr("⟲ Сброс overlay"))
        set_icon_text(self.cv_reset_overlay_btn, self.cv_reset_overlay_btn.text(), glyph='reset')
        self.cv_reset_overlay_btn.setToolTip(
            self.tr("Сбросить настройки отображения overlay")
        )
        self.cv_reset_factory_btn = QPushButton(self.tr("⚠ К заводским"))
        set_icon_text(self.cv_reset_factory_btn, self.cv_reset_factory_btn.text(), glyph='warning', semantic='warning')
        self.cv_reset_factory_btn.setToolTip(
            self.tr("Полный сброс настроек обработки")
        )
        self.cv_reset_factory_btn.setStyleSheet(
            "QPushButton { color: #e53935; font-weight: 600; }"
            "QPushButton:hover { background-color: rgba(229, 57, 53, 50); }"
        )
        reset_row2.addWidget(self.cv_reset_overlay_btn)
        reset_row2.addWidget(self.cv_reset_factory_btn)
        reset_row2.addStretch(1)

        layout.addLayout(reset_row1)
        layout.addLayout(reset_row2)
        self._reset_section.container_layout.addWidget(container)
        self.content_layout.addWidget(self._reset_section)

    def _create_prompts_editor_group(self):
        """LLM prompt editor group."""
        self._prompts_section = CollapsibleSection(
            self.tr("Промпты LLM"), expanded=False
        )

        # Tabs with prompts
        self.prompts_tabs = QTabWidget()

        # Tab: System prompt
        self.system_prompt_edit = QTextEdit()
        self.system_prompt_edit.setPlaceholderText(
            self.tr("Системная инструкция для помощника по обработке...")
        )
        self.system_prompt_edit.setMinimumHeight(200)
        self.prompts_tabs.addTab(self.system_prompt_edit, self.tr("Системный"))

        # Tab: Algorithm selection
        self.algo_selector_prompt_edit = QTextEdit()
        self.algo_selector_prompt_edit.setPlaceholderText(
            self.tr("Промпт для выбора алгоритма...")
        )
        self.algo_selector_prompt_edit.setMinimumHeight(200)
        self.prompts_tabs.addTab(
            self.algo_selector_prompt_edit, self.tr("Выбор алгоритма")
        )

        # Tab: Combined prompt
        self.combined_prompt_edit = QTextEdit()
        self.combined_prompt_edit.setPlaceholderText(
            self.tr("Объединённый промпт (алгоритм + параметры)...")
        )
        self.combined_prompt_edit.setMinimumHeight(200)
        self.prompts_tabs.addTab(self.combined_prompt_edit, self.tr("Объединённый"))

        # Tab: Algorithm contexts
        self.algo_contexts_edit = QTextEdit()
        self.algo_contexts_edit.setPlaceholderText(
            self.tr("JSON контекстов алгоритмов...")
        )
        self.algo_contexts_edit.setMinimumHeight(200)
        self.prompts_tabs.addTab(self.algo_contexts_edit, self.tr("Контексты"))

        self._prompts_section.container_layout.addWidget(self.prompts_tabs)

        # Prompt management buttons
        buttons_layout = QHBoxLayout()

        self.save_prompts_btn = QPushButton(self.tr("Сохранить промпты"))
        self.save_prompts_btn.setToolTip(self.tr("Сохранить изменения в промптах"))

        self.reset_prompts_btn = QPushButton(self.tr("Сбросить промпты"))
        self.reset_prompts_btn.setToolTip(
            self.tr("Вернуть промпты к исходным значениям")
        )

        buttons_layout.addWidget(self.save_prompts_btn)
        buttons_layout.addWidget(self.reset_prompts_btn)
        buttons_layout.addStretch()

        self._prompts_section.container_layout.addLayout(buttons_layout)

        # Change status
        self.prompts_status_label = QLabel("")
        self.prompts_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self._prompts_section.container_layout.addWidget(self.prompts_status_label)

        self.content_layout.addWidget(self._prompts_section)

    def _connect_signals(self):
        """Connecting signals."""
        # Overlay color
        self.cv_default_color_btn.clicked.connect(self._on_pick_overlay_color)

        # CVPanel reset buttons
        self.cv_reset_mode_btn.clicked.connect(self._on_cv_reset_mode)
        self.cv_reset_all_btn.clicked.connect(self._on_cv_reset_all)
        self.cv_reset_overlay_btn.clicked.connect(self._on_cv_reset_overlay)
        self.cv_reset_factory_btn.clicked.connect(self._on_cv_reset_factory)

        # Prompts
        self.save_prompts_btn.clicked.connect(self._on_save_prompts)
        self.reset_prompts_btn.clicked.connect(self._on_reset_prompts)

        # Autosave of CV settings
        self.cv_auto_recalculate_chk.toggled.connect(self._save_cv_settings)
        self.cv_save_history_chk.toggled.connect(self._save_cv_settings)
        self.cv_save_results_data_chk.toggled.connect(self._save_cv_settings)
        self.cv_confirm_reset_chk.toggled.connect(self._save_cv_settings)
        self.cv_geometry_policy_combo.currentIndexChanged.connect(
            self._save_cv_settings
        )
        self.cv_stale_policy_combo.currentIndexChanged.connect(
            self._save_cv_settings
        )
        self.frame_bound_geometry_policy_combo.currentIndexChanged.connect(
            self._save_cv_settings
        )
        self.cv_preview_size_spin.valueChanged.connect(self._save_cv_settings)
        self.cv_default_alpha_spin.valueChanged.connect(self._save_cv_settings)
        self.cv_show_metrics_chk.toggled.connect(self._save_cv_settings)
        self.cv_autotune_timeout_spin.valueChanged.connect(self._save_cv_settings)
        self.cv_show_llm_debug_chk.toggled.connect(self._save_cv_settings)
        self.cv_delegate_algo_chk.toggled.connect(self._save_cv_settings)
        self.cv_include_full_context_chk.toggled.connect(self._save_cv_settings)
        self.cv_tuning_mode_combo.currentIndexChanged.connect(
            self._on_cv_tuning_mode_changed
        )
        self.cv_llm_provider_combo.currentIndexChanged.connect(
            self._on_cv_llm_provider_changed
        )
        self.cv_llm_model_combo.currentIndexChanged.connect(
            self._on_cv_llm_model_changed
        )

        # OCR
        self.ocr_tesseract_path_btn.clicked.connect(self._on_pick_tesseract_path)
        self.ocr_check_btn.clicked.connect(self._on_check_tesseract)
        self.ocr_runtime_refresh_btn.clicked.connect(
            lambda _checked=False: self.refresh_runtime_dependency_status()
        )
        self.ocr_runtime_open_btn.clicked.connect(
            lambda _checked=False: self._request_runtime_dependencies_tab()
        )
        self.ocr_tesseract_path_edit.editingFinished.connect(self._save_cv_settings)
        self.ocr_tesseract_path_edit.editingFinished.connect(
            self._update_ocr_runtime_dependency_status_label
        )
        self.ocr_lang_edit.editingFinished.connect(self._save_cv_settings)
        self.cv_save_ocr_images_chk.toggled.connect(self._save_cv_settings)
        self.ocr_execution.changed.connect(self._save_cv_settings)
        self.ocr_server.changed.connect(self._save_cv_settings)

    def _load_settings(self):
        """Loading settings."""
        self._load_cv_settings()
        QTimer.singleShot(0, self._connect_linked_llm_settings_tab)
        if self.models_tab and hasattr(self.models_tab, "load_settings"):
            self.models_tab.load_settings()
        if self.omniparser_tab:
            if hasattr(self.omniparser_tab, "load_settings"):
                self.omniparser_tab.load_settings()
        if self.capture_settings_tab and hasattr(self.capture_settings_tab, "load_settings"):
            self.capture_settings_tab.load_settings()
        self._load_prompts()

    def _load_cv_settings(self):
        """Loading CV settings from settings_manager."""
        self._loading_cv_settings = True
        try:
            view_model = CVSettingsViewModel.load(self.settings_manager)
            self._apply_cv_view_model(view_model)
            self._load_autotune_runtime_settings()
        except Exception as e:
            logger.error(f"Error loading CV settings: {e}")
        finally:
            self._loading_cv_settings = False

    def _apply_cv_view_model(self, view_model: CVSettingsViewModel):
        """Apply typed CV settings values to widgets."""
        self.cv_auto_recalculate_chk.setChecked(view_model.auto_recalculate_result)
        self.cv_save_history_chk.setChecked(view_model.save_params_history)
        self.cv_save_results_data_chk.setChecked(view_model.save_results_data)
        self.cv_confirm_reset_chk.setChecked(view_model.confirm_factory_reset)
        self.cv_preview_size_spin.setValue(view_model.preview_max_size)
        self.cv_default_alpha_spin.setValue(view_model.default_overlay_alpha)
        self.cv_show_metrics_chk.setChecked(view_model.show_metrics)
        self._cv_default_overlay_color = tuple(view_model.overlay_color_rgb)
        self._update_color_button()
        self.cv_show_llm_debug_chk.setChecked(view_model.show_llm_debug_panel)
        self.ocr_tesseract_path_edit.setText(view_model.ocr_tesseract_path)
        self.ocr_lang_edit.setText(view_model.ocr_language)
        self.cv_save_ocr_images_chk.setChecked(view_model.save_ocr_images)
        self.ocr_execution.set_values(
            view_model.ocr_neural_threads, view_model.ocr_neural_device
        )
        self.ocr_server.set_values(
            remote_enabled=view_model.ocr_remote_enabled,
            remote_host=view_model.ocr_remote_host,
            remote_port=view_model.ocr_remote_port,
            remote_fallback=view_model.ocr_remote_fallback,
            server_bind_address=view_model.ocr_server_bind_address,
            server_port=view_model.ocr_server_port,
            server_allowed_clients=view_model.ocr_server_allowed_clients,
            server_projects=view_model.ocr_server_projects,
            server_autostart=view_model.ocr_server_autostart,
        )
        geometry_index = self.cv_geometry_policy_combo.findData(
            view_model.geometry_commit_policy
        )
        self.cv_geometry_policy_combo.setCurrentIndex(max(0, geometry_index))
        stale_index = self.cv_stale_policy_combo.findData(
            view_model.stale_result_policy
        )
        self.cv_stale_policy_combo.setCurrentIndex(max(0, stale_index))
        frame_bound = FrameBoundGeometrySettings.load(self.settings_manager)
        frame_index = self.frame_bound_geometry_policy_combo.findData(
            frame_bound.geometry_change_policy
        )
        self.frame_bound_geometry_policy_combo.setCurrentIndex(max(0, frame_index))
        self._update_ocr_runtime_dependency_status_label()

    def _geometry_policy_tooltip(self) -> str:
        return self.tr(
            "Политика применяется один раз после завершения многопроходного "
            "редактирования. «Как в настройках разметки» выполняет действия, "
            "отмеченные в Настройки разметки → Интерфейс → После изменения "
            "геометрии, и показывает подтверждение, только если оно там включено. "
            "Затратные операции автоматически не запускаются."
        )

    def _current_cv_view_model(self) -> CVSettingsViewModel:
        return CVSettingsViewModel(
            auto_recalculate_result=self.cv_auto_recalculate_chk.isChecked(),
            save_params_history=self.cv_save_history_chk.isChecked(),
            save_results_data=self.cv_save_results_data_chk.isChecked(),
            confirm_factory_reset=self.cv_confirm_reset_chk.isChecked(),
            preview_max_size=self.cv_preview_size_spin.value(),
            default_overlay_alpha=self.cv_default_alpha_spin.value(),
            overlay_color_rgb=tuple(self._cv_default_overlay_color),
            show_metrics=self.cv_show_metrics_chk.isChecked(),
            show_llm_debug_panel=self.cv_show_llm_debug_chk.isChecked(),
            ocr_tesseract_path=self.ocr_tesseract_path_edit.text(),
            ocr_language=(self.ocr_lang_edit.text() or "eng").strip() or "eng",
            save_ocr_images=self.cv_save_ocr_images_chk.isChecked(),
            ocr_neural_threads=self.ocr_execution.threads(),
            ocr_neural_device=self.ocr_execution.device(),
            **{"ocr_" + name: value for name, value in self.ocr_server.values().items()},
            geometry_commit_policy=str(
                self.cv_geometry_policy_combo.currentData() or "prompt"
            ),
            stale_result_policy=str(
                self.cv_stale_policy_combo.currentData() or "keep_marked"
            ),
        )

    def _profile_service(self) -> LLMProfileService:
        return self._llm_profile_service

    def _connection_service(self) -> LLMConnectionService:
        return self._llm_connection_service

    def _connect_linked_llm_settings_tab(self):
        if self._linked_llm_settings_connected:
            return

        main_window = self.window()
        linked_tab = getattr(main_window, "llm_settings_tab", None)
        if linked_tab is None or not hasattr(linked_tab, "settings_changed"):
            return

        linked_tab.settings_changed.connect(self.refresh_from_external_settings)
        self._linked_llm_settings_connected = True

    def refresh_from_external_settings(self):
        self._load_cv_settings()

    def _update_autotune_mode_visibility(self):
        mode_value = str(self.cv_tuning_mode_combo.currentData() or "llm_only")
        llm_enabled = mode_value != "heuristic"
        for widget in (
            self.cv_llm_provider_label,
            self.cv_llm_provider_combo,
            self.cv_llm_model_label,
            self.cv_llm_model_combo,
            self.cv_llm_model_status_label,
            self.cv_include_full_context_chk,
            self.cv_autotune_timeout_label,
            self.cv_autotune_timeout_spin,
        ):
            widget.setVisible(llm_enabled)
        self.cv_tuning_mode_warning_label.setVisible(not llm_enabled)
        self.cv_show_llm_debug_chk.setVisible(True)

    def _populate_cv_tuning_mode_combo(self) -> None:
        current_mode = str(self.cv_tuning_mode_combo.currentData() or "llm_only")
        if current_mode not in {"llm_only", "heuristic"}:
            current_mode = "llm_only"
        self.cv_tuning_mode_combo.blockSignals(True)
        clear_standard_combo_items(self.cv_tuning_mode_combo)
        self.cv_tuning_mode_combo.addItem(self.tr("VLM"), "llm_only")
        self.cv_tuning_mode_combo.addItem(
            self.tr("Эвристики (частично)"), "heuristic"
        )
        index = self.cv_tuning_mode_combo.findData(current_mode)
        self.cv_tuning_mode_combo.setCurrentIndex(index if index >= 0 else 0)
        self.cv_tuning_mode_combo.blockSignals(False)

    def _load_autotune_runtime_settings(self):
        self._loading_autotune_settings = True
        try:
            config = _load_autotune_config(self.settings_manager)
            view_model = CVAutoTuneRuntimeViewModel.from_runtime(
                config=config,
                settings_manager=self.settings_manager,
            )
            self._apply_autotune_view_model(view_model)
        finally:
            self._loading_autotune_settings = False

    def _apply_autotune_view_model(
        self,
        view_model: CVAutoTuneRuntimeViewModel,
    ) -> None:
        mode_idx = self.cv_tuning_mode_combo.findData(view_model.mode)
        if mode_idx >= 0:
            self.cv_tuning_mode_combo.setCurrentIndex(mode_idx)

        self._populate_cv_llm_profiles(
            view_model.profile_id,
            view_model.model_id,
        )

        self.cv_delegate_algo_chk.blockSignals(True)
        self.cv_delegate_algo_chk.setChecked(
            view_model.delegate_algorithm_selection
        )
        self.cv_delegate_algo_chk.blockSignals(False)
        self.cv_include_full_context_chk.blockSignals(True)
        self.cv_include_full_context_chk.setChecked(
            view_model.include_full_image_context
        )
        self.cv_include_full_context_chk.blockSignals(False)

        self._populate_cv_llm_models(
            view_model.profile_id,
            view_model.model_id,
        )
        self.cv_autotune_timeout_spin.setValue(view_model.timeout_minutes)
        self._update_cv_llm_model_status_label()
        self._update_autotune_mode_visibility()

    def _current_autotune_view_model(self) -> CVAutoTuneRuntimeViewModel:
        selected_profile_id = self._current_cv_llm_model_profile_id() or str(
            self.cv_llm_provider_combo.currentData() or ""
        )
        return CVAutoTuneRuntimeViewModel(
            mode=str(self.cv_tuning_mode_combo.currentData() or "llm_only"),
            profile_id=selected_profile_id,
            model_id=str(self.cv_llm_model_combo.currentData() or ""),
            timeout_minutes=self.cv_autotune_timeout_spin.value(),
            delegate_algorithm_selection=self.cv_delegate_algo_chk.isChecked(),
            include_full_image_context=self.cv_include_full_context_chk.isChecked(),
        )

    def _ensure_cv_llm_profile_materialized(self, profile_id: str) -> None:
        profile_id = str(profile_id or "").strip()
        if not profile_id:
            return
        try:
            self._connection_service().ensure_profile_for_id(profile_id)
        except Exception as exc:
            self.cv_llm_model_status_label.setText(
                self.tr("Ошибка подготовки LLM-профиля для CV: {}").format(exc)
            )
            self.cv_llm_model_status_label.setStyleSheet("color: #c62828;")
            raise

    def _list_cv_available_models(
        self,
        *,
        selected_profile_id: str = "",
        selected_model_id: str = "",
    ) -> list[LLMAvailableModel]:
        rows: list[LLMAvailableModel] = []
        seen: set[tuple[str, str]] = set()

        try:
            rows = list(self._connection_service().list_available_models(role="cv"))
        except Exception as exc:
            logger.debug("Could not load available CV LLM models: %s", exc)
            rows = []

        for row in rows:
            seen.add((row.profile_id, row.model_id))

        selected_profile_id = str(selected_profile_id or "").strip()
        selected_model_id = str(selected_model_id or "").strip()
        current_role_profile_id = ""
        try:
            current_role_profile_id = self._profile_service().get_role_profile_id("cv")
        except Exception:
            current_role_profile_id = ""
        try:
            profiles = self._profile_service().list_profiles()
        except Exception as exc:
            logger.debug("Could not load saved CV LLM profiles: %s", exc)
            profiles = []

        for profile in profiles:
            fallback_model = str(profile.model or "").strip()
            if not fallback_model:
                continue
            if (profile.id, fallback_model) in seen:
                continue
            if profile.kind == "chatgpt":
                # ChatGPT models are account-catalogued only; a saved profile
                # model must not become an available choice by fallback.
                continue
            if not profile.enabled:
                continue
            if rows and profile.id not in {
                selected_profile_id,
                current_role_profile_id,
            }:
                continue
            warning = (
                self.tr("Профиль отключен.")
                if not profile.enabled
                else self.tr("Доступ к модели ещё не проверен.")
            )
            rows.append(
                LLMAvailableModel(
                    role="cv",
                    connection_id="saved_profile",
                    provider_label=str(profile.label or profile.id or self.tr("Без имени")),
                    profile_id=profile.id,
                    model_id=fallback_model,
                    display_label=fallback_model,
                    source="saved_profile",
                    authenticated=False,
                    configured=True,
                    warning=warning,
                )
            )
            seen.add((profile.id, fallback_model))

        if (
            selected_profile_id
            and selected_model_id
            and (selected_profile_id, selected_model_id) not in seen
        ):
            try:
                profile = self._profile_service().get_profile(selected_profile_id)
            except Exception:
                profile = None
            rows.append(
                LLMAvailableModel(
                    role="cv",
                    connection_id="selected_profile",
                    provider_label=str(
                        profile.label if profile is not None else selected_profile_id
                    ),
                    profile_id=selected_profile_id,
                    model_id=selected_model_id,
                    display_label=selected_model_id,
                    source="selected_role",
                    authenticated=False,
                    configured=True,
                    warning=self.tr("Сохранённая модель сейчас недоступна в каталоге."),
                )
            )

        return rows

    def _populate_cv_llm_profiles(
        self,
        selected_profile_id: str = "",
        selected_model_id: str = "",
    ) -> None:
        selected_profile_id = str(selected_profile_id or "").strip()
        current = selected_profile_id
        self.cv_llm_provider_combo.blockSignals(True)
        clear_standard_combo_items(self.cv_llm_provider_combo)
        self._cv_available_models = self._list_cv_available_models(
            selected_profile_id=selected_profile_id,
            selected_model_id=selected_model_id,
        )

        try:
            profiles = self._profile_service().list_profiles()
        except Exception as exc:
            logger.debug("Could not load LLM profiles for CV settings: %s", exc)
            profiles = []

        profile_by_id = {profile.id: profile for profile in profiles}
        ordered_profile_ids: list[str] = []
        for row in self._cv_available_models:
            if row.profile_id and row.profile_id not in ordered_profile_ids:
                ordered_profile_ids.append(row.profile_id)
        for profile in profiles:
            if not profile.enabled and profile.id != current:
                continue
            if profile.id not in ordered_profile_ids:
                ordered_profile_ids.append(profile.id)

        if current and current not in ordered_profile_ids:
            ordered_profile_ids.insert(0, current)

        self.cv_llm_provider_combo.addItem(self.tr("LLM не настроен"), "")
        for profile_id in ordered_profile_ids:
            profile = profile_by_id.get(profile_id)
            if profile is not None:
                label = str(profile.label or profile.id)
                if profile.kind == "proxy":
                    suffix = self.tr("Proxy")
                elif profile.kind == "chatgpt":
                    suffix = self.tr("ChatGPT")
                else:
                    suffix = self.tr("Direct")
                self.cv_llm_provider_combo.addItem(
                    f"{label} ({suffix})",
                    profile.id,
                )
            else:
                matching = next(
                    (row for row in self._cv_available_models if row.profile_id == profile_id),
                    None,
                )
                label = (
                    str(matching.provider_label)
                    if matching is not None
                    else str(profile_id or self.tr("Без имени"))
                )
                self.cv_llm_provider_combo.addItem(label, profile_id)
            if (profile is not None and not profile.enabled) or (
                profile is None and not any(row.profile_id == profile_id and row.source != "selected_role"
                                           for row in self._cv_available_models)
            ):
                index = self.cv_llm_provider_combo.count() - 1
                self.cv_llm_provider_combo.setItemText(
                    index, self.tr("{profile} · недоступен").format(profile=profile_id)
                )
                set_combo_item_enabled(self.cv_llm_provider_combo, index, False)

        idx = self.cv_llm_provider_combo.findData(current)
        if idx >= 0:
            self.cv_llm_provider_combo.setCurrentIndex(idx)
        self.cv_llm_provider_combo.blockSignals(False)

    def _current_cv_llm_model_profile_id(self) -> str:
        index = self.cv_llm_model_combo.currentIndex()
        if index < 0:
            return ""
        return str(
            self.cv_llm_model_combo.itemData(index, _CV_MODEL_PROFILE_ROLE) or ""
        ).strip()

    def _populate_cv_llm_models(
        self,
        profile_id: str,
        selected_model_id: str = "",
        *,
        select_initial_model: bool = False,
    ) -> None:
        profile_id = str(profile_id or "").strip()
        selected_model_id = str(selected_model_id or "").strip()
        self.cv_llm_model_combo.blockSignals(True)
        clear_standard_combo_items(self.cv_llm_model_combo)

        current_model_id = selected_model_id
        try:
            profile = self._profile_service().get_profile(profile_id) if profile_id else None
        except Exception:
            profile = None
        if profile is not None and not current_model_id:
            current_model_id = str(profile.model or "").strip()
        matching_rows = [
            row for row in self._cv_available_models
            if profile_id and row.profile_id == profile_id
        ]

        if not matching_rows and profile_id:
            if (
                profile is not None
                and profile.enabled
                and profile.model
                and profile.kind != "chatgpt"
            ):
                matching_rows = [
                    LLMAvailableModel(
                        role="cv",
                        connection_id="saved_profile",
                        provider_label=str(profile.label or profile.id),
                        profile_id=profile.id,
                        model_id=str(profile.model),
                        display_label=str(profile.model),
                        source="saved_profile",
                        authenticated=False,
                        configured=True,
                        warning=self.tr("Доступ к модели ещё не проверен."),
                    )
                ]

        if matching_rows:
            # A new connection chosen by the user can start with its catalog
            # model. Merely loading a saved role must preserve an empty choice.
            if select_initial_model and profile is None and not current_model_id:
                current_model_id = matching_rows[0].model_id
            for row in matching_rows:
                self.cv_llm_model_combo.addItem(row.display_label, row.model_id)
                model_index = self.cv_llm_model_combo.count() - 1
                self.cv_llm_model_combo.setItemData(
                    model_index,
                    row.profile_id,
                    _CV_MODEL_PROFILE_ROLE,
                )
                self.cv_llm_model_combo.setItemData(
                    model_index,
                    row.source,
                    _CV_MODEL_SOURCE_ROLE,
                )
                self.cv_llm_model_combo.setItemData(
                    model_index,
                    row.warning,
                    _CV_MODEL_WARNING_ROLE,
                )
                self.cv_llm_model_combo.setItemData(
                    model_index,
                    row.warning or None,
                    Qt.ItemDataRole.ToolTipRole,
                )
            for index, row in enumerate(matching_rows):
                if row.source == "selected_role":
                    set_combo_item_enabled(self.cv_llm_model_combo, index, False)
            if not current_model_id:
                self.cv_llm_model_combo.addItem(self.tr("Модель не выбрана"), "")
                empty_index = self.cv_llm_model_combo.count() - 1
                self.cv_llm_model_combo.setItemData(
                    empty_index, profile_id, _CV_MODEL_PROFILE_ROLE
                )
                self.cv_llm_model_combo.setItemData(
                    empty_index, "empty", _CV_MODEL_SOURCE_ROLE
                )
            idx = self.cv_llm_model_combo.findData(current_model_id)
            if idx < 0 and current_model_id:
                self.cv_llm_model_combo.addItem(
                    current_model_id,
                    current_model_id,
                )
                idx = self.cv_llm_model_combo.count() - 1
                self.cv_llm_model_combo.setItemData(
                    idx, profile_id, _CV_MODEL_PROFILE_ROLE
                )
                self.cv_llm_model_combo.setItemData(
                    idx, "selected_role", _CV_MODEL_SOURCE_ROLE
                )
                self.cv_llm_model_combo.setItemData(
                    idx,
                    self.tr("Сохранённая модель сейчас недоступна в каталоге."),
                    _CV_MODEL_WARNING_ROLE,
                )
                set_combo_item_enabled(self.cv_llm_model_combo, idx, False)
            if idx >= 0:
                self.cv_llm_model_combo.setCurrentIndex(idx)
        else:
            self.cv_llm_model_combo.addItem(
                self.tr("{model} · сохранённый выбор (проверьте доступ)").format(model=current_model_id)
                if current_model_id else self.tr("Модель не выбрана"),
                current_model_id,
            )
            self.cv_llm_model_combo.setItemData(0, profile_id, _CV_MODEL_PROFILE_ROLE)
            self.cv_llm_model_combo.setItemData(0, "selected_role" if current_model_id else "empty", _CV_MODEL_SOURCE_ROLE)
            if current_model_id:
                set_combo_item_enabled(self.cv_llm_model_combo, 0, False)
            self.cv_llm_model_combo.setItemData(0, "", _CV_MODEL_WARNING_ROLE)
            self.cv_llm_model_combo.setItemData(
                0,
                self.tr("Сначала настройте доступ к LLM и выберите модель."),
                Qt.ItemDataRole.ToolTipRole,
            )
        self.cv_llm_model_combo.blockSignals(False)

    def _update_cv_llm_model_status_label(self) -> None:
        profile_id = self._current_cv_llm_model_profile_id() or str(
            self.cv_llm_provider_combo.currentData() or ""
        ).strip()
        model_id = str(self.cv_llm_model_combo.currentData() or "").strip()
        index = self.cv_llm_model_combo.currentIndex()
        source = str(
            self.cv_llm_model_combo.itemData(index, _CV_MODEL_SOURCE_ROLE) or ""
        ).strip()
        warning = str(
            self.cv_llm_model_combo.itemData(index, _CV_MODEL_WARNING_ROLE) or ""
        ).strip()

        if not profile_id or not model_id:
            self.cv_llm_model_status_label.setText(
                self.tr(
                    "Выберите модель для auto-tune или настройте доступ на вкладке 'Подключения к моделям'."
                )
            )
            make_secondary(self.cv_llm_model_status_label)
            return

        try:
            profile, effective_model = self._profile_service().resolve_profile_and_model(
                profile_id=profile_id,
                model_id=model_id,
            )
        except Exception:
            profile = None
            effective_model = model_id

        if profile is None:
            self.cv_llm_model_status_label.setText(
                self.tr("Назначенный источник LLM больше не найден.")
            )
            self.cv_llm_model_status_label.setStyleSheet("color: #c62828;")
            return

        if not profile.enabled:
            self.cv_llm_model_status_label.setText(
                self.tr("Выбранный источник LLM отключен.")
            )
            self.cv_llm_model_status_label.setStyleSheet("color: #c62828;")
            return

        profile_label = str(profile.label or profile.id or self.tr("без имени"))
        if warning or source in {"saved_profile", "selected_role"}:
            self.cv_llm_model_status_label.setText(
                self.tr(
                    "CV будет использовать модель {model} через {profile}. {warning}"
                ).format(
                    model=effective_model,
                    profile=profile_label,
                    warning=warning or self.tr("Доступ к модели ещё не подтверждён."),
                )
            )
            self.cv_llm_model_status_label.setStyleSheet("color: #d19a66;")
            return

        self.cv_llm_model_status_label.setText(
            self.tr(
                "CV будет использовать модель {model} через {profile}."
            ).format(
                model=effective_model,
                profile=profile_label,
            )
        )
        self.cv_llm_model_status_label.setStyleSheet("color: #2e7d32;")

    @user_settings_action
    def _on_cv_tuning_mode_changed(self, _index=None):
        self._update_autotune_mode_visibility()
        if self._loading_autotune_settings:
            return
        if str(self.cv_tuning_mode_combo.currentData() or "") == "heuristic":
            logger.warning(
                "CV auto-tune switched to partial heuristic mode by user"
            )
            notifications.warning(
                self,
                self.tr("Эвристики реализованы частично"),
                self.tr(
                    "Эвристический auto-tune реализован частично и может давать неполные параметры. "
                    "Для основного сценария используйте VLM."
                ),
            )
        self._save_cv_settings()

    @user_settings_action
    def _on_cv_llm_provider_changed(self, _index=None):
        if self._loading_autotune_settings:
            return
        profile_id = str(self.cv_llm_provider_combo.currentData() or "")
        self._populate_cv_llm_models(profile_id, select_initial_model=True)
        self._update_cv_llm_model_status_label()
        self._save_cv_settings()

    @user_settings_action
    def _on_cv_llm_model_changed(self, _index=None):
        profile_id = self._current_cv_llm_model_profile_id()
        if profile_id:
            provider_index = self.cv_llm_provider_combo.findData(profile_id)
            if provider_index >= 0 and provider_index != self.cv_llm_provider_combo.currentIndex():
                self.cv_llm_provider_combo.blockSignals(True)
                self.cv_llm_provider_combo.setCurrentIndex(provider_index)
                self.cv_llm_provider_combo.blockSignals(False)
        self._update_cv_llm_model_status_label()
        if self._loading_autotune_settings:
            return
        self._save_cv_settings()

    def _load_prompts(self):
        """Loading prompts into the editors."""
        try:
            self._apply_prompt_view_model(self._prompt_settings_service().load())
            self._update_prompts_status()

        except Exception as e:
            logger.error(f"Error loading prompts: {e}")
            self.prompts_status_label.setText(
                self.tr("Ошибка загрузки: {}").format(e)
            )

    def _apply_prompt_view_model(self, view_model: CVPromptEditorViewModel) -> None:
        self.system_prompt_edit.setPlainText(view_model.system)
        self.algo_selector_prompt_edit.setPlainText(
            view_model.algorithm_selector
        )
        self.combined_prompt_edit.setPlainText(view_model.combined)
        self.algo_contexts_edit.setPlainText(view_model.algorithm_contexts)

    def _current_prompt_view_model(self) -> CVPromptEditorViewModel:
        return CVPromptEditorViewModel(
            system=self.system_prompt_edit.toPlainText(),
            algorithm_selector=self.algo_selector_prompt_edit.toPlainText(),
            combined=self.combined_prompt_edit.toPlainText(),
            algorithm_contexts=self.algo_contexts_edit.toPlainText(),
        )

    def _prompt_title_by_key(self, key: str) -> str:
        titles = {
            "system": self.tr("Системный"),
            "algorithm_selector": self.tr("Выбор алгоритма"),
            "combined": self.tr("Объединённый"),
            "algorithm_contexts": self.tr("Контексты"),
        }
        return titles.get(key, key)

    def _prompt_settings_service(self) -> CVPromptSettingsService:
        return CVPromptSettingsService(settings_manager=self.settings_manager)

    @user_settings_action
    def _on_save_prompts(self):
        """Saving prompts."""
        try:
            self._prompt_settings_service().save(self._current_prompt_view_model())
            self.prompts_status_label.setText(self.tr("Промпты сохранены"))
            self._update_prompts_status()

        except Exception as e:
            logger.error(f"Error saving prompts: {e}")
            notifications.critical(
                self,
                self.tr("Ошибка"),
                self.tr("Не удалось сохранить промпты: {}").format(e),
            )

    @user_settings_action
    def _on_reset_prompts(self):
        """Reset of prompts to defaults."""
        reply = QMessageBox.question(
            self,
            self.tr("Сброс промптов"),
            self.tr("Вернуть все промпты к исходным значениям?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            try:
                self._apply_prompt_view_model(
                    self._prompt_settings_service().reset_to_defaults()
                )
                self.prompts_status_label.setText(self.tr("Промпты сброшены"))
                self._update_prompts_status()

            except Exception as e:
                logger.error(f"Error resetting prompts: {e}")
                notifications.critical(self, self.tr("Ошибка"), str(e))

    def _update_prompts_status(self):
        """Updating the status of prompt changes."""
        try:
            modified = [
                self._prompt_title_by_key(key)
                for key in self._prompt_settings_service().modified_keys()
            ]

            if modified:
                self.prompts_status_label.setText(
                    self.tr("Изменены: {}").format(", ".join(modified))
                )
            else:
                self.prompts_status_label.setText(self.tr("Промпты не изменены"))

        except Exception:
            pass

    @user_settings_action
    def _on_pick_overlay_color(self):
        """Choosing the overlay color."""
        r, g, b = self._cv_default_overlay_color
        color = QColorDialog.getColor(
            QColor(r, g, b), self, self.tr("Выбор цвета overlay")
        )
        if color.isValid():
            self._cv_default_overlay_color = (color.red(), color.green(), color.blue())
            self._update_color_button()
            self._save_cv_settings()

    @user_settings_action
    def _on_pick_tesseract_path(self):
        """Choosing the path to Tesseract."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите исполняемый файл Tesseract"),
            "",
            self.tr("Исполняемые файлы (*.exe);;Все файлы (*.*)"),
        )
        if path:
            self.ocr_tesseract_path_edit.setText(path)
            self._save_cv_settings()
            # Check automatically after selection
            QTimer.singleShot(100, self._on_check_tesseract)

    def _on_check_tesseract(self):
        """Checking Tesseract availability."""
        from vision.text_recognition import TextRecognizer

        tesseract_path = self.ocr_tesseract_path_edit.text().strip()
        if not tesseract_path:
            try:
                tesseract_path = (
                    self._runtime_dependency_service.executable_path_for_component(
                        "ocr.runtime"
                    )
                )
            except RuntimeDependencyServiceError as exc:
                logger.error("Tesseract OCR runtime is not ready: %s", exc)
                self.ocr_status_label.setText(self.tr("Tesseract не найден"))
                self.ocr_status_label.setStyleSheet(
                    "color: red; font-size: 10pt; font-weight: bold;"
                )
                notifications.warning(
                    self,
                    self.tr("Tesseract не найден"),
                    self.tr(
                        "Tesseract OCR не готов в общем менеджере зависимостей.\n\n{}"
                    ).format(exc),
                )
                self._load_runtime_dependency_status(refresh=True, show_dialog=False)
                return

        try:
            # Create a recognizer with the specified path
            recognizer = TextRecognizer(tesseract_path)

            if recognizer.is_available():
                # Get the version
                version = recognizer._get_tesseract_version()
                self.ocr_status_label.setText(
                    self.tr("Tesseract {} доступен").format(version)
                )
                self.ocr_status_label.setStyleSheet(
                    "color: green; font-size: 10pt; font-weight: bold;"
                )
            else:
                self.ocr_status_label.setText(self.tr("Tesseract не найден"))
                self.ocr_status_label.setStyleSheet(
                    "color: red; font-size: 10pt; font-weight: bold;"
                )

                # Show a hint
                notifications.warning(
                    self,
                    self.tr("Tesseract не найден"),
                    self.tr(
                        "Tesseract OCR не найден по указанному пути.\n\n"
                        "Убедитесь, что:\n"
                        "1. Tesseract установлен\n"
                        "2. Путь указывает на tesseract.exe\n"
                        "3. Файл существует и доступен"
                    ),
                )
        except Exception as e:
            self.ocr_status_label.setText(
                self.tr("Ошибка: {}").format(str(e)[:30])
            )
            self.ocr_status_label.setStyleSheet("color: red; font-size: 10pt;")

    @user_settings_action
    def _save_cv_settings(self, *args):
        """Saving CV settings."""
        try:
            if self._loading_cv_settings:
                return

            if self.settings_manager:
                self._current_cv_view_model().persist(self.settings_manager)
                FrameBoundGeometrySettings(
                    geometry_change_policy=str(
                        self.frame_bound_geometry_policy_combo.currentData()
                        or "stop"
                    )
                ).persist(self.settings_manager)

                cv_panel = self._get_cv_panel()
                if cv_panel:
                    cv_panel._ocr_settings_changed = True
                    logger.info(
                        "OCR settings changed - TextRecognizer will reload on next use"
                    )

            if not self._loading_autotune_settings:
                autotune_view_model = self._current_autotune_view_model()
                service = self._profile_service()
                stored = service.get_role_selection("cv")
                stored_model = stored.model_id
                if stored.profile_id and not stored_model:
                    try:
                        stored_model = service.get_profile(stored.profile_id).model
                    except Exception:
                        pass
                role_changed = (autotune_view_model.profile_id, autotune_view_model.model_id) != (
                    stored.profile_id, stored_model
                )
                if role_changed:
                    self._ensure_cv_llm_profile_materialized(autotune_view_model.profile_id)
                if _CONFIG_AVAILABLE:
                    config = _load_autotune_config(self.settings_manager)
                    mode_map = {
                        "heuristic": TuningMode.HEURISTIC,
                        "llm_only": TuningMode.LLM_ONLY,
                    }
                    autotune_view_model.apply_to_config(
                        config,
                        mode_map=mode_map,
                    )
                    _persist_autotune_config(config, self.settings_manager)
                if self.settings_manager:
                    if role_changed:
                        autotune_view_model.persist_role(self.settings_manager)
                    self._update_cv_llm_model_status_label()

            self.settings_changed.emit()

        except Exception as e:
            logger.exception("Error saving CV settings")
            notifications.critical(
                self,
                self.tr("Ошибка CV"),
                self.tr("Не удалось сохранить настройки CV.\n\n{}").format(e),
            )

    def _update_color_button(self):
        """Updating the color of the overlay button."""
        r, g, b = self._cv_default_overlay_color
        self.cv_default_color_btn.setStyleSheet(
            f"background-color: rgb({r}, {g}, {b}); color: {'white' if (r + g + b) / 3 < 128 else 'black'};"
        )

    def _get_cv_panel(self):
        """Get CVPanel from the main window."""
        try:
            main_window = self.window()
            if hasattr(main_window, "selector") and main_window.selector:
                if hasattr(main_window.selector, "cv_panel"):
                    return main_window.selector.cv_panel
        except Exception as e:
            logger.debug(f"Could not get CV panel: {e}")
        return None

    def _on_cv_reset_mode(self):
        """Resetting the parameters of the current mode."""
        panel = self._get_cv_panel()
        if panel and hasattr(panel, "reset_current_mode_params"):
            panel.reset_current_mode_params()
            notifications.information(
                self, self.tr("Сброс"), self.tr("Параметры режима сброшены")
            )
        else:
            notifications.warning(self, self.tr("Ошибка"), self.tr("Панель компьютерного зрения не найдена"))

    def _on_cv_reset_all(self):
        """Reset of all parameters."""
        panel = self._get_cv_panel()
        if panel and hasattr(panel, "reset_all_params"):
            panel.reset_all_params()
            notifications.information(
                self, self.tr("Сброс"), self.tr("Все параметры сброшены")
            )
        else:
            notifications.warning(self, self.tr("Ошибка"), self.tr("Панель компьютерного зрения не найдена"))

    def _on_cv_reset_overlay(self):
        """Reset of overlay settings."""
        panel = self._get_cv_panel()
        if panel and hasattr(panel, "reset_overlay_settings"):
            panel.reset_overlay_settings()
            notifications.information(self, self.tr("Сброс"), self.tr("Overlay сброшен"))
        else:
            notifications.warning(self, self.tr("Ошибка"), self.tr("Панель компьютерного зрения не найдена"))

    def _on_cv_reset_factory(self):
        """Full reset to factory defaults."""
        if self.cv_confirm_reset_chk.isChecked():
            reply = QMessageBox.question(
                self,
                self.tr("Заводской сброс"),
                self.tr("Сбросить все настройки компьютерного зрения к заводским?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        panel = self._get_cv_panel()
        if panel and hasattr(panel, "reset_to_factory"):
            panel.reset_to_factory()
            notifications.information(
                self, self.tr("Сброс"), self.tr("Настройки сброшены к заводским")
            )
        else:
            notifications.warning(self, self.tr("Ошибка"), self.tr("Панель компьютерного зрения не найдена"))

    def retranslate_ui(self):
        """Updating translations."""
        settings_idx = self.main_tabs.indexOf(self.settings_tab)
        if settings_idx >= 0:
            self.main_tabs.setTabText(settings_idx, self.tr("Настройки"))
        for attr, title in self._subpage_titles():
            index = self.main_tabs.indexOf(self._subpage_containers[attr])
            self.main_tabs.setTabText(index, title)
            page = getattr(self, attr)
            if page is not None and hasattr(page, "retranslate_ui"):
                page.retranslate_ui()

        # Behavior
        self._behavior_section.set_title(self.tr("Поведение"))
        self.cv_auto_recalculate_chk.setText(self.tr("Автопересчёт результата"))
        self.cv_auto_recalculate_chk.setToolTip(self.tr(
            "Обновлять несохранённый результат при изменении параметров или структуры обработки, текущего источника либо режима; смена выбранного объекта только проецирует его текущее состояние и историю обработки области"
        ))
        self.cv_save_history_chk.setText(self.tr("Сохранять историю параметров"))
        self.cv_save_results_data_chk.setText(self.tr("Сохранять данные результатов"))
        self.cv_confirm_reset_chk.setText(self.tr("Подтверждение при заводском сбросе"))
        self.cv_geometry_policy_label.setText(
            self.tr("После изменения границ рамки:")
        )
        self.cv_geometry_policy_combo.setItemText(
            0, self.tr("Как в настройках разметки")
        )
        self.cv_geometry_policy_combo.setItemText(
            1,
            self.tr("Сохранить и пометить результаты устаревшими"),
        )
        self.cv_geometry_policy_combo.setItemText(
            2,
            self.tr("Обновить представления без повторного запуска обработки"),
        )
        self.cv_geometry_policy_combo.setToolTip(self._geometry_policy_tooltip())
        self.cv_stale_policy_label.setText(self.tr("Устаревшие результаты обработки:"))
        self.cv_stale_policy_combo.setItemText(
            0,
            self.tr("Оставлять с предупреждением"),
        )
        self.cv_stale_policy_combo.setItemText(1, self.tr("Очищать"))
        self.frame_bound_geometry_policy_label.setText(
            self.tr("Запись серии при изменении рамки:")
        )
        self.frame_bound_geometry_policy_combo.setItemText(
            0,
            self.tr("Остановить запись"),
        )
        self.frame_bound_geometry_policy_combo.setItemText(
            1,
            self.tr("Остановить и начать новую сессию"),
        )

        # Display
        self._display_section.set_title(self.tr("Отображение"))
        self.cv_preview_size_label.setText(self.tr("Размер превью (px):"))
        self.cv_default_color_label.setText(self.tr("Цвет overlay:"))
        self.cv_default_color_btn.setText(self.tr("Выбрать"))
        self.cv_default_alpha_label.setText(self.tr("Прозрачность:"))
        self.cv_show_metrics_chk.setText(self.tr("Показывать метрики"))

        # Auto-Tune
        self._autotune_section.set_title(self.tr("Auto-Tune / LLM"))
        self.cv_autotune_sync_label.setText(
            self.tr(
                "Настройки компьютерного зрения синхронизированы с вкладкой 'Подключения к моделям'. "
                "Здесь отдельно настраиваются делегирование выбора операции и автоподбор параметров."
            )
        )
        self.cv_method_selection_title_label.setText(
            self.tr("Автовыбор операции")
        )
        self.cv_delegate_algo_chk.setText(
            self.tr("Делегировать выбор операции")
        )
        self.cv_delegate_algo_chk.setToolTip(
            self.tr(
                "Включает сценарий, где система сначала выбирает подходящую операцию, "
                "а затем подбирает её параметры."
            )
        )
        self.cv_params_tuning_title_label.setText(
            self.tr("Автоподбор параметров")
        )
        self.cv_tuning_mode_label.setText(self.tr("Режим подбора параметров:"))
        self.cv_tuning_mode_combo.setToolTip(
            self.tr(
                "Выберите VLM для анализа изображения моделью или эвристики для локального частичного подбора."
            )
        )
        self.cv_tuning_mode_warning_label.setText(
            self.tr(
                "Эвристический auto-tune реализован частично и может давать неполные параметры."
            )
        )
        self._populate_cv_tuning_mode_combo()
        self._update_autotune_mode_visibility()
        self.cv_llm_provider_label.setText(self.tr("Подключение ИИ для обработки:"))
        self.cv_include_full_context_chk.setText(self.tr(
            "Передавать исходное изображение вместе с областью обработки"
        ))
        self.cv_llm_model_label.setText(self.tr("Модель auto-tune:"))
        self.cv_global_generation_info_label.setText(
            self.tr(
                "Глобальные generation-параметры настраиваются на вкладке 'Подключения к моделям'. По умолчанию используются дефолты выбранной модели."
            )
        )
        self.cv_autotune_timeout_label.setText(self.tr("Контроль ожидания auto-tune (мин):"))
        self.cv_autotune_timeout_spin.setToolTip(
            self.tr(
                "Через сколько минут ожидания показать предложение продолжить, остановить или изменить таймаут. Сетевой аварийный предел остаётся 120 минут."
            )
        )
        self.cv_show_llm_debug_chk.setText(
            self.tr("Показывать панель диагностики auto-tune")
        )
        self.cv_show_llm_debug_chk.setToolTip(self.tr(
            "Показывать анализ области обработки, входные данные и итоговое решение автоподбора."
        ))

        # OCR
        self._ocr_section.set_title(self.tr("OCR и Распознавание текста"))
        self.ocr_tabs.setTabText(0, self.tr("RapidOCR"))
        self.ocr_tabs.setTabText(1, self.tr("Tesseract"))
        self.ocr_tabs.setTabText(2, self.tr("Сервер распознавания"))
        self.ocr_server.retranslate_ui()
        self.ocr_runtime_info.retranslate_ui()
        self.ocr_execution.retranslate_ui()
        self.ocr_tesseract_path_label.setText(self.tr("Путь к Tesseract:"))
        self.ocr_runtime_dependency_label.setText(self.tr("Runtime:"))
        self.ocr_runtime_refresh_btn.setText(self.tr("Проверить runtime"))
        self.ocr_runtime_open_btn.setText(self.tr("Зависимости..."))
        self.ocr_lang_label.setText(self.tr("Языки (через + / auto):"))
        self.cv_save_ocr_images_chk.setText(self.tr("Сохранять изображения OCR"))
        self._update_ocr_runtime_dependency_status_label()

        # Reset
        self._reset_section.set_title(self.tr("Сброс настроек обработки"))
        self.cv_reset_mode_btn.setToolTip(self.tr("Сбросить параметры текущей операции"))
        self.cv_reset_factory_btn.setToolTip(self.tr("Полный сброс настроек обработки"))
        set_icon_text(self.cv_reset_mode_btn, self.tr("⟲ Сброс текущего режима"), glyph='reset')
        set_icon_text(self.cv_reset_all_btn, self.tr("⟲ Сброс всех параметров"), glyph='reset')
        set_icon_text(self.cv_reset_overlay_btn, self.tr("⟲ Сброс overlay"), glyph='reset')
        set_icon_text(self.cv_reset_factory_btn, self.tr("⚠ К заводским"), glyph='warning', semantic='warning')

        # Prompts
        self._prompts_section.set_title(self.tr("Промпты LLM"))
        self.system_prompt_edit.setPlaceholderText(self.tr(
            "Системная инструкция для помощника по обработке..."
        ))
        self.prompts_tabs.setTabText(0, self.tr("Системный"))
        self.prompts_tabs.setTabText(1, self.tr("Выбор алгоритма"))
        self.prompts_tabs.setTabText(2, self.tr("Объединённый"))
        self.prompts_tabs.setTabText(3, self.tr("Контексты"))
        self.save_prompts_btn.setText(self.tr("Сохранить промпты"))
        self.reset_prompts_btn.setText(self.tr("Сбросить промпты"))
        self._update_cv_llm_model_status_label()
