import time
from types import SimpleNamespace

import numpy as np
import pytest

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QPushButton,
    QTextEdit,
    QCheckBox,
    QComboBox,
)

from gui.cv_settings_tab import CVSettingsTab
from llm.core.connections import LLMAvailableModel
from settings_core.issues import get_settings_issue_reporter
from settings_core.stores import get_nested, set_nested
from tests.settings_test_double import SettingsPatchTestDouble
from screen_selector.cv.auto_tune.llm_dialog import (
    LLMProgressDialog,
    LLMWorker,
    _detached_llm_task_count_for_tests,
)
from screen_selector.cv.auto_tune.request_dispatcher import (
    AutoTuneDispatchRequest,
    AutoTuneRequestDispatcher,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.cv.panel.constants import (
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_SINGLE_METHOD,
)
from screen_selector.cv.panel.settings_access import SHOW_LLM_DEBUG_PANEL_KEY
from screen_selector.cv.auto_tune.ui import (
    _apply_captured_auto_tune_prompt,
    _auto_tune_request_key,
    cycle_auto_tune_prompt_mode,
    get_auto_tuner,
    on_auto_tune,
    on_auto_tune_mode_changed,
    open_auto_tune_settings,
    open_llm_settings,
    prepare_tuning_images,
    refresh_panel_auto_tune_ui,
    update_llm_debug,
)
from screen_selector.cv.llm_debug import LlmCvDecisionDebugView
from screen_selector.selector.application.selection_coordinator import (
    SelectionCoordinator,
)
from vision.auto_tune.config import AutoTuneConfig, TuningMode

_APP = QApplication.instance() or QApplication([])


def _wait_until(predicate, timeout_s: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        _APP.processEvents()
        time.sleep(0.01)
    _APP.processEvents()
    return predicate()


class _FakeSettingsManager(SettingsPatchTestDouble):
    _instance_calls = 0

    def __init__(self):
        self._values = {}

    @classmethod
    def instance(cls):
        cls._instance_calls += 1
        return cls()

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self._values, key, self._values.get(key, default))
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        set_nested(self._values, key, value)


def _set_llm_profile(
    manager: _FakeSettingsManager,
    *,
    profile_id: str,
    label: str,
    kind: str,
    model: str,
    api_base: str | None = None,
) -> None:
    manager.set_setting(
        f"llm.profiles.{profile_id}",
        {
            "label": label,
            "kind": kind,
            "model": model,
            "api_base": api_base,
            "timeout_seconds": 60.0,
            "retry_count": 2,
            "enabled": True,
        },
    )


class _DummySignal:
    def connect(self, *_args, **_kwargs):
        return None


class _DummyTranslationManager:
    language_changed = _DummySignal()


@pytest.fixture(autouse=True)
def _fixture_profile_keys(monkeypatch):
    keys = {"LLM_PROFILE_CV_MAIN_API_KEY", "LLM_PROFILE_VISION_FLASH_API_KEY", "LLM_PROFILE_CV_OPENAI_API_KEY"}
    monkeypatch.setattr(
        "llm.core.profiles.read_profile_secret",
        lambda key, default="": "fixture" if key in keys else default,
    )


def _patch_cv_settings_tab_construction(monkeypatch) -> None:
    monkeypatch.setattr(
        "gui.base_tab.get_translation_manager", lambda: _DummyTranslationManager()
    )
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)


def test_cv_settings_tab_saves_shared_autotune_config(monkeypatch):
    config = AutoTuneConfig()
    config.llm.use_global_generation_params = True
    config.llm.temperature = 0.9
    config.llm.max_tokens = 3333
    saved_configs = []
    _FakeSettingsManager._instance_calls = 0
    manager = _FakeSettingsManager()
    _set_llm_profile(
        manager,
        profile_id="cv-main",
        label="CV Main",
        kind="direct",
        model="openai/gpt-4o",
    )
    _set_llm_profile(
        manager,
        profile_id="vision-flash",
        label="Vision Flash",
        kind="direct",
        model="gemini/gemini-2.5-flash",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-main")
    manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5-mini")

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager", _FakeSettingsManager
    )
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)
    monkeypatch.setattr(
        "gui.base_tab.get_translation_manager", lambda: _DummyTranslationManager()
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.get_config",
        lambda *_args, **_kwargs: config,
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.set_config",
        lambda cfg, *_args, **_kwargs: saved_configs.append(cfg),
    )

    tab = CVSettingsTab(manager)

    tab.cv_tuning_mode_combo.setCurrentIndex(
        tab.cv_tuning_mode_combo.findData("llm_only")
    )
    tab.cv_llm_provider_combo.setCurrentIndex(
        tab.cv_llm_provider_combo.findData("vision-flash")
    )
    tab._populate_cv_llm_models("vision-flash")
    tab.cv_llm_model_combo.setCurrentIndex(
        tab.cv_llm_model_combo.findData("gemini/gemini-2.5-flash")
    )
    tab.cv_autotune_timeout_spin.setValue(45)

    tab._save_cv_settings()

    assert config.mode is TuningMode.LLM_ONLY
    assert config.llm.enabled is True
    assert config.llm.timeout == 45.0
    assert config.llm.use_global_generation_params is True
    assert config.llm.temperature == 0.9
    assert config.llm.max_tokens == 3333
    assert get_nested(manager._values, "llm.roles.cv.profile_id") == "vision-flash"
    assert get_nested(manager._values, "llm.roles.cv.model_id") == "gemini/gemini-2.5-flash"
    assert saved_configs


def test_cv_settings_tab_materializes_openai_profile_before_saving_role(monkeypatch):
    config = AutoTuneConfig()
    saved_configs = []
    _FakeSettingsManager._instance_calls = 0
    manager = _FakeSettingsManager()

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager", _FakeSettingsManager
    )
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)
    monkeypatch.setattr(
        "gui.base_tab.get_translation_manager", lambda: _DummyTranslationManager()
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.get_config",
        lambda *_args, **_kwargs: config,
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.set_config",
        lambda cfg, *_args, **_kwargs: saved_configs.append(cfg),
    )

    tab = CVSettingsTab(manager)
    try:
        monkeypatch.setattr(
            tab._llm_connection_service,
            "list_available_models",
            lambda *, role: [
                LLMAvailableModel(
                    role=role,
                    connection_id="openai",
                    provider_label="OpenAI",
                    profile_id="openai_direct",
                    model_id="openai/gpt-5-mini",
                    display_label="gpt-5-mini · OpenAI",
                    source="openai",
                    authenticated=True,
                    configured=True,
                )
            ],
        )
        tab._populate_cv_llm_profiles()
        tab.cv_llm_provider_combo.setCurrentIndex(
            tab.cv_llm_provider_combo.findData("openai_direct")
        )
        tab._populate_cv_llm_models("openai_direct")
        tab.cv_llm_model_combo.setCurrentIndex(
            tab.cv_llm_model_combo.findData("openai/gpt-5-mini")
        )

        tab._save_cv_settings()

        assert get_nested(manager._values, "llm.profiles.openai_direct.label") == "OpenAI"
        assert get_nested(manager._values, "llm.roles.cv.profile_id") == "openai_direct"
        assert get_nested(manager._values, "llm.roles.cv.model_id") == "openai/gpt-5-mini"
        assert saved_configs
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_cv_settings_tab_saves_delegate_method_selection(monkeypatch):
    config = AutoTuneConfig()
    _FakeSettingsManager._instance_calls = 0

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager", _FakeSettingsManager
    )
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)
    monkeypatch.setattr(
        "gui.base_tab.get_translation_manager", lambda: _DummyTranslationManager()
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.get_config",
        lambda *_args, **_kwargs: config,
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.set_config",
        lambda cfg, *_args, **_kwargs: None,
    )
    manager = _FakeSettingsManager()
    _set_llm_profile(
        manager,
        profile_id="cv-main",
        label="CV Main",
        kind="direct",
        model="openai/gpt-5-mini",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-main")
    manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5-mini")
    manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5-mini")

    tab = CVSettingsTab(manager)
    tab.cv_delegate_algo_chk.setChecked(True)

    tab._save_cv_settings()

    assert config.llm.delegate_algorithm_selection is True


def test_cv_settings_tab_saves_full_image_context_flag(monkeypatch):
    config = AutoTuneConfig()
    _FakeSettingsManager._instance_calls = 0

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager", _FakeSettingsManager
    )
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)
    monkeypatch.setattr(
        "gui.base_tab.get_translation_manager", lambda: _DummyTranslationManager()
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.get_config",
        lambda *_args, **_kwargs: config,
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.set_config",
        lambda cfg, *_args, **_kwargs: None,
    )
    manager = _FakeSettingsManager()
    _set_llm_profile(
        manager,
        profile_id="cv-main",
        label="CV Main",
        kind="direct",
        model="openai/gpt-5-mini",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-main")
    manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5-mini")

    tab = CVSettingsTab(manager)
    assert tab.cv_include_full_context_chk.isChecked() is False

    tab.cv_include_full_context_chk.setChecked(True)
    tab._save_cv_settings()

    assert config.llm.include_full_image_context is True


def test_cv_settings_tab_keeps_diagnostics_checkbox_visible_in_heuristic_mode(monkeypatch):
    config = AutoTuneConfig()
    config.mode = TuningMode.HEURISTIC
    _FakeSettingsManager._instance_calls = 0

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager", _FakeSettingsManager
    )
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)
    monkeypatch.setattr(
        "gui.base_tab.get_translation_manager", lambda: _DummyTranslationManager()
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.get_config",
        lambda *_args, **_kwargs: config,
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.set_config",
        lambda cfg, *_args, **_kwargs: None,
    )
    manager = _FakeSettingsManager()
    _set_llm_profile(
        manager,
        profile_id="cv-main",
        label="CV Main",
        kind="direct",
        model="openai/gpt-5-mini",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-main")
    manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5-mini")

    tab = CVSettingsTab(manager)

    assert tab.cv_show_llm_debug_chk.isHidden() is False
    assert tab.cv_show_llm_debug_chk.isChecked() is True
    assert tab.cv_tuning_mode_combo.currentData() == "heuristic"
    assert tab.cv_tuning_mode_warning_label.isHidden() is False
    assert tab.cv_llm_provider_combo.isHidden() is True


def test_cv_settings_tab_uses_plain_model_labels(monkeypatch):
    config = AutoTuneConfig()
    _FakeSettingsManager._instance_calls = 0

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager", _FakeSettingsManager
    )
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)
    monkeypatch.setattr(
        "gui.base_tab.get_translation_manager", lambda: _DummyTranslationManager()
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.get_config",
        lambda *_args, **_kwargs: config,
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.set_config",
        lambda cfg, *_args, **_kwargs: None,
    )
    manager = _FakeSettingsManager()
    _set_llm_profile(
        manager,
        profile_id="cv-openai",
        label="Vision OpenAI",
        kind="direct",
        model="openai/o3-mini",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-openai")
    manager.set_setting("llm.roles.cv.model_id", "openai/o3-mini")
    manager.set_setting("llm.roles.cv.model_id", "openai/o3-mini")

    tab = CVSettingsTab(manager)
    tab.cv_llm_provider_combo.setCurrentIndex(
        tab.cv_llm_provider_combo.findData("cv-openai")
    )
    tab._populate_cv_llm_models("cv-openai")
    tab.cv_llm_model_combo.setCurrentIndex(
        tab.cv_llm_model_combo.findData("openai/o3-mini")
    )
    tab._update_cv_llm_model_status_label()

    assert "o3-mini" in tab.cv_llm_model_combo.currentText()
    assert "Модель не выбрана" not in tab.cv_llm_model_combo.currentText()
    assert "openai/o3-mini" in tab.cv_llm_model_status_label.text()
    assert tab.cv_llm_model_status_label.textFormat() == Qt.TextFormat.PlainText
    assert tab.ocr_status_label.textFormat() == Qt.TextFormat.PlainText
    assert (
        tab.ocr_runtime_dependency_status_label.textFormat()
        == Qt.TextFormat.PlainText
    )
    assert tab.prompts_status_label.textFormat() == Qt.TextFormat.PlainText


def test_cv_settings_tab_reflects_shared_ocr_runtime_dependency_status(monkeypatch):
    from runtime.dependencies.manifest import SOURCE_LOCAL
    from runtime.dependencies.state_store import (
        RuntimeDependencyComponentState,
        RuntimeDependencySnapshot,
    )

    _patch_cv_settings_tab_construction(monkeypatch)
    tab = CVSettingsTab(_FakeSettingsManager())
    snapshot = RuntimeDependencySnapshot(
        components=(
            RuntimeDependencyComponentState(
                id="ocr.runtime",
                title="Tesseract OCR runtime",
                group="ocr",
                feature_gate="ocr",
                selected_source=SOURCE_LOCAL,
                effective_source=SOURCE_LOCAL,
                status="missing",
                local_status="missing",
                global_status="missing",
                estimated_local_size_mb=180,
            ),
        )
    )

    tab._on_runtime_dependency_snapshot(snapshot)

    text = tab.ocr_runtime_dependency_status_label.text()
    assert "Tesseract OCR runtime" in text
    assert "ScrephData" in text
    assert "180 MB" in text


def test_cv_settings_tab_requests_shared_ocr_runtime_dependency_page(monkeypatch):
    _patch_cv_settings_tab_construction(monkeypatch)
    tab = CVSettingsTab(_FakeSettingsManager())
    requested = []
    tab.runtime_dependencies_requested.connect(requested.append)

    tab._request_runtime_dependencies_tab()

    assert requested == ["ocr.runtime"]


def test_cv_ocr_check_uses_runtime_dependency_path_when_explicit_path_empty(
    monkeypatch,
    tmp_path,
):
    import vision.text_recognition as text_recognition_module

    _patch_cv_settings_tab_construction(monkeypatch)
    tab = CVSettingsTab(_FakeSettingsManager())
    tesseract_path = str(tmp_path / "tesseract.exe")
    calls = []

    monkeypatch.setattr(
        tab._runtime_dependency_service,
        "executable_path_for_component",
        lambda component_id: tesseract_path,
    )

    class _Recognizer:
        def __init__(self, tesseract_cmd=None):
            calls.append(tesseract_cmd)

        def is_available(self):
            return True

        def _get_tesseract_version(self):
            return "5.0.0"

    monkeypatch.setattr(text_recognition_module, "TextRecognizer", _Recognizer)
    tab.ocr_tesseract_path_edit.clear()

    tab._on_check_tesseract()

    assert calls == [tesseract_path]
    assert "5.0.0" in tab.ocr_status_label.text()


def test_cv_settings_tab_requires_injected_settings_manager():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    try:
        with pytest.raises(ValueError, match="CVSettingsTab requires"):
            CVSettingsTab()

        assert any(
            issue.owner == "CVSettingsTab"
            and issue.reason == "settings_backend_missing"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()


def test_cv_settings_tab_points_to_llm_settings_for_global_generation_params(monkeypatch):
    config = AutoTuneConfig()
    _FakeSettingsManager._instance_calls = 0

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager", _FakeSettingsManager
    )
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)
    monkeypatch.setattr(
        "gui.base_tab.get_translation_manager", lambda: _DummyTranslationManager()
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.get_config",
        lambda *_args, **_kwargs: config,
    )
    monkeypatch.setattr(
        "gui.cv_settings_tab.set_config",
        lambda cfg, *_args, **_kwargs: None,
    )

    tab = CVSettingsTab(_FakeSettingsManager())

    assert "подключения к моделям" in tab.cv_global_generation_info_label.text().lower()
    assert "дефолты выбранной модели" in (
        tab.cv_global_generation_info_label.text().lower()
    )


class _DummyModeBox:
    def __init__(self, mode: str = "Edges"):
        self._mode = mode

    def currentData(self, *_args, **_kwargs):
        return self._mode


class _DummyCheckBox:
    def __init__(self, checked: bool):
        self._checked = checked

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        self._checked = checked

    def blockSignals(self, _blocked: bool) -> bool:
        return False


class _DummyButton:
    def __init__(self):
        self._text = ""
        self.visible = None
        self.tooltip = ""
        self.maximum_width = None
        self.style_sheet = ""

    def setText(self, text: str) -> None:
        self._text = text

    def text(self) -> str:
        return self._text

    def setMaximumWidth(self, width: int) -> None:
        self.maximum_width = width

    def setToolTip(self, tooltip: str) -> None:
        self.tooltip = tooltip

    def setStyleSheet(self, style_sheet: str) -> None:
        self.style_sheet = style_sheet

    def setVisible(self, visible: bool) -> None:
        self.visible = visible


class _DummyRect:
    def __init__(self, width: int = 20, height: int = 12):
        self._width = width
        self._height = height

    def width(self):
        return self._width

    def height(self):
        return self._height


class _DummyPixmap:
    def __init__(self, null: bool = False):
        self._null = null

    def isNull(self) -> bool:
        return self._null


class _QtPanel:
    def __init__(self):
        self.delegate_algo_chk = QCheckBox()
        self.auto_tune_mode_combo = QComboBox()
        self.auto_tune_model_combo = QComboBox()
        self.auto_tune_btn = QPushButton()
        self.auto_apply_future_chk = QCheckBox()
        self.apply_to_full_image_chk = QCheckBox()
        self.llm_debug_toggle_chk = QCheckBox()
        self.auto_tune_status_label = QLabel()
        self.metrics_label = QLabel()
        self.llm_debug_text = QTextEdit()
        self.auto_tune_prompt_mode_btn = QPushButton()
        self.auto_tune_prompt_mic_btn = QPushButton()
        self.method_params_editor = None
        self.apply_calls = []
        self.mw = SimpleNamespace(
            settings_manager=None,
            canvas_controller=SimpleNamespace(
                selection_subject=SelectionSubject.element("el-1")
            ),
        )

    def tr(self, text: str) -> str:
        return text

    def apply(self, *args, **kwargs) -> None:
        self.apply_calls.append((args, kwargs))


def test_refresh_panel_auto_tune_ui_syncs_delegate_checkbox_and_status(monkeypatch):
    config = AutoTuneConfig()
    config.mode = TuningMode.LLM_ONLY
    config.llm.delegate_algorithm_selection = True
    manager = _FakeSettingsManager()
    _set_llm_profile(
        manager,
        profile_id="cv-openai",
        label="Vision OpenAI",
        kind="direct",
        model="openai/o3-mini",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-openai")

    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )

    panel = _QtPanel()
    panel.mw.settings_manager = manager
    panel.auto_apply_future_chk.setChecked(True)

    refresh_panel_auto_tune_ui(panel)

    assert panel.delegate_algo_chk.isChecked() is True
    assert panel.auto_tune_mode_combo.currentData() == "llm_only"
    assert panel.auto_tune_mode_combo.isHidden() is False
    assert "VLM" in panel.auto_tune_status_label.text()
    assert "CV-модель: openai/o3-mini · Vision OpenAI" in panel.auto_tune_status_label.text()
    assert panel.auto_tune_model_combo.currentData() == "openai/o3-mini"
    assert "Метод + параметры" in panel.auto_tune_btn.text()


def _build_visibility_panel(
    *,
    auto_apply: bool = False,
    delegate: bool = False,
    selected_roi: bool = True,
    full_image: bool = False,
):
    selection_manager = SimpleNamespace(
        selected_element_id="el-1" if selected_roi else None,
        get_element_by_id=lambda _element_id: SimpleNamespace(width=_DummyRect().width(), height=_DummyRect().height()),
    )
    return SimpleNamespace(
        mode_box=_DummyModeBox(UI_MODE_SINGLE_METHOD),
        single_method_box=_DummyModeBox("Edges"),
        auto_tune_btn=_DummyButton(),
        auto_tune_prompt_mode_btn=_DummyButton(),
        auto_tune_prompt_mic_btn=_DummyButton(),
        auto_apply_future_chk=_DummyCheckBox(auto_apply),
        delegate_algo_chk=_DummyCheckBox(delegate),
        apply_to_full_image_chk=_DummyCheckBox(full_image),
        mw=SimpleNamespace(
            settings_manager=_FakeSettingsManager(),
            selection_manager=selection_manager,
            canvas_controller=SimpleNamespace(
                selection_subject=(
                    SelectionSubject.element("el-1")
                    if selected_roi
                    else SelectionSubject.none()
                )
            ),
            canvas_view=SimpleNamespace(base_pixmap=_DummyPixmap()),
        ),
    )


def test_refresh_panel_auto_tune_ui_hides_manual_button_without_roi(monkeypatch):
    config = AutoTuneConfig()
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    panel = _build_visibility_panel(selected_roi=False)

    refresh_panel_auto_tune_ui(panel)

    assert panel.auto_tune_btn.visible is False


def test_refresh_panel_auto_tune_ui_shows_manual_button_for_roi(monkeypatch):
    config = AutoTuneConfig()
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    panel = _build_visibility_panel(selected_roi=True)

    refresh_panel_auto_tune_ui(panel)

    assert panel.auto_tune_btn.visible is True
    assert "Автоподбор" in panel.auto_tune_btn.text()


def test_refresh_panel_auto_tune_ui_keeps_manual_button_when_auto_apply_enabled(
    monkeypatch,
):
    config = AutoTuneConfig()
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    panel = _build_visibility_panel(auto_apply=True, selected_roi=True)

    refresh_panel_auto_tune_ui(panel)

    assert panel.auto_tune_btn.visible is True


def test_refresh_panel_auto_tune_ui_keeps_parameter_prompt_independent_of_future_roi(
    monkeypatch,
):
    config = AutoTuneConfig()
    config.mode = TuningMode.LLM_ONLY
    config.llm.enabled = True
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    panel = _build_visibility_panel(auto_apply=False, delegate=False, selected_roi=True)

    refresh_panel_auto_tune_ui(panel)

    assert panel.auto_tune_prompt_mode_btn.visible is True
    assert panel.auto_tune_prompt_mic_btn.visible is False


def test_refresh_panel_auto_tune_ui_shows_prompt_controls_for_llm_auto_apply(
    monkeypatch,
):
    config = AutoTuneConfig()
    config.mode = TuningMode.LLM_ONLY
    config.llm.enabled = True
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    panel = _build_visibility_panel(auto_apply=True, delegate=False, selected_roi=True)

    refresh_panel_auto_tune_ui(panel)

    assert panel.auto_tune_prompt_mode_btn.visible is True
    assert panel.auto_tune_prompt_mic_btn.visible is False


def test_refresh_panel_auto_tune_ui_shows_prompt_controls_for_llm_delegate(
    monkeypatch,
):
    config = AutoTuneConfig()
    config.mode = TuningMode.LLM_ONLY
    config.llm.enabled = True
    config.llm.delegate_algorithm_selection = True
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    panel = _build_visibility_panel(auto_apply=False, delegate=False, selected_roi=True)

    refresh_panel_auto_tune_ui(panel)

    assert panel.delegate_algo_chk.isChecked() is True
    assert panel.auto_tune_prompt_mode_btn.visible is True
    assert panel.auto_tune_prompt_mic_btn.visible is False


def test_refresh_panel_auto_tune_ui_shows_prompt_mic_when_prompt_enabled(
    monkeypatch,
):
    config = AutoTuneConfig()
    config.mode = TuningMode.LLM_ONLY
    config.llm.enabled = True
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    panel = _build_visibility_panel(auto_apply=True, delegate=False, selected_roi=True)
    panel._auto_tune_prompt_mode = "once"

    refresh_panel_auto_tune_ui(panel)

    assert panel.auto_tune_prompt_mode_btn.visible is True
    assert panel.auto_tune_prompt_mic_btn.visible is True


def test_refresh_panel_auto_tune_ui_allows_full_image_target(monkeypatch):
    config = AutoTuneConfig()
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    panel = _build_visibility_panel(selected_roi=False, full_image=True)

    refresh_panel_auto_tune_ui(panel)

    assert panel.auto_tune_btn.visible is True


def test_refresh_panel_auto_tune_ui_syncs_llm_debug_toggle_and_visibility(monkeypatch):
    config = AutoTuneConfig()
    config.mode = TuningMode.LLM_ONLY
    manager = _FakeSettingsManager()
    _set_llm_profile(
        manager,
        profile_id="cv-main",
        label="CV Main",
        kind="direct",
        model="openai/gpt-5-mini",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-main")

    panel = _QtPanel()
    panel.mw = SimpleNamespace(
        settings_manager=manager
    )
    manager.set_setting(SHOW_LLM_DEBUG_PANEL_KEY, True)

    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )

    refresh_panel_auto_tune_ui(panel)

    assert panel.llm_debug_toggle_chk.isChecked() is True
    assert panel.llm_debug_text.isVisible() is True


def test_apply_captured_auto_tune_prompt_enables_once_mode_from_off(monkeypatch):
    config = AutoTuneConfig()
    monkeypatch.setattr("vision.auto_tune.config.get_config", lambda *_args, **_kwargs: config)

    panel = _QtPanel()

    captured = _apply_captured_auto_tune_prompt(panel, "  find   small object  ")

    assert captured == "find small object"
    assert panel._auto_tune_prompt_text == "find small object"
    assert panel._auto_tune_prompt_mode == "once"
    assert panel.auto_tune_prompt_mode_btn.text() == "1 раз"
    assert "find small object" in panel.auto_tune_prompt_mic_btn.toolTip()


def test_cycle_auto_tune_prompt_mode_cycles_off_once_pinned(monkeypatch):
    config = AutoTuneConfig()
    monkeypatch.setattr("vision.auto_tune.config.get_config", lambda *_args, **_kwargs: config)

    panel = _QtPanel()
    panel._auto_tune_prompt_text = "keep this"
    panel._auto_tune_prompt_mode = "off"
    panel._auto_tune_prompt_revision = 1

    assert cycle_auto_tune_prompt_mode(panel) == "once"
    assert cycle_auto_tune_prompt_mode(panel) == "pinned"
    assert cycle_auto_tune_prompt_mode(panel) == "off"
    assert panel.auto_tune_prompt_mode_btn.text() == "Выкл"


def test_auto_tune_request_key_includes_prompt_hash_when_prompt_active():
    panel = _QtPanel()

    request_key = _auto_tune_request_key(panel, "el-1", "find small object")

    assert request_key.startswith("el-1:context:el-1:prompt:")
    assert len(request_key.split(":prompt:")[1]) == 12


def test_on_auto_tune_passes_runtime_prompt_to_suggest_params(monkeypatch):
    config = AutoTuneConfig()
    config.mode = TuningMode.LLM_ONLY
    config.llm.enabled = True

    seen = {}

    class _DummyDialog:
        was_cancelled = False

        def __init__(self, *_args, **_kwargs):
            pass

        def run_task(self, task):
            return True, task()

    class _DummyTuner:
        def suggest_params(
            self,
            image,
            algorithm,
            current_params=None,
            request_image=None,
            user_goal=None,
            progress_callback=None,
            cancel_requested=None,
        ):
            seen["algorithm"] = algorithm
            seen["user_goal"] = user_goal
            seen["image_shape"] = tuple(image.shape)
            seen["request_image_shape"] = tuple(request_image.shape)
            return SimpleNamespace(
                params={"threshold1": 42, "threshold2": 96},
                confidence=0.82,
                explanation="ok",
                warnings=[],
            )

    image = np.zeros((12, 16, 3), dtype=np.uint8)

    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.get_auto_tuner",
        lambda _panel: _DummyTuner(),
    )
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: config,
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.prepare_tuning_images",
        lambda _panel: (image, image.copy(), None),
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.get_current_algo_mode_key",
        lambda _panel: "Edges",
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui._build_debug_analysis_info",
        lambda *_args, **_kwargs: "analysis",
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.llm_dialog.LLMProgressDialog",
        _DummyDialog,
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.apply_auto_tuned_params",
        lambda *_args, **_kwargs: None,
    )

    panel = _QtPanel()
    _apply_captured_auto_tune_prompt(panel, "find small object")

    on_auto_tune(panel, async_mode=False, show_dialog=False)

    assert seen["algorithm"] == "Edges"
    assert seen["user_goal"] == "find small object"
    assert seen["image_shape"] == (12, 16, 3)
    assert seen["request_image_shape"] == (12, 16, 3)
    assert panel._auto_tune_prompt_text == ""
    assert panel._auto_tune_prompt_mode == "off"
    assert panel.apply_calls


def test_update_llm_debug_renders_request_image_preview():
    panel = _QtPanel()
    image = np.zeros((24, 18, 3), dtype=np.uint8)
    image[:, :, 1] = 200

    update_llm_debug(
        panel,
        request_info="Запрос: подобрать параметры",
        append=False,
        image_preview=image,
    )

    assert "ДИАГНОСТИКА AUTO-TUNE" in panel.llm_debug_text.toPlainText()
    assert "<img" in panel.llm_debug_text.toHtml().lower()


def test_update_llm_debug_updates_shared_decision_view():
    panel = _QtPanel()
    panel.llm_decision_debug_view = LlmCvDecisionDebugView()

    update_llm_debug(
        panel,
        request_info="request payload",
        response_info="response payload",
    )

    assert "request payload" in panel.llm_decision_debug_view.section_text("request")
    assert "response payload" in panel.llm_decision_debug_view.section_text("response")
    panel.llm_decision_debug_view.deleteLater()


def test_get_auto_tuner_rebuilds_after_runtime_mode_change(monkeypatch):
    created_modes = []

    class _DummyTuner:
        def __init__(self, config, *, settings_manager):
            assert settings_manager is manager
            self.mode = config.mode.value
            created_modes.append(self.mode)

    manager = _FakeSettingsManager()
    manager.set_setting("cv.autotune.mode", "heuristic")
    manager.set_setting("cv.autotune.llm.enabled", False)
    _set_llm_profile(
        manager,
        profile_id="cv-main",
        label="CV Main",
        kind="direct",
        model="openai/gpt-5.4",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-main")
    manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5.4")
    panel = SimpleNamespace(
        _auto_tuner=None,
        mw=SimpleNamespace(settings_manager=manager),
    )

    monkeypatch.setattr("vision.auto_tune.AutoTuner", _DummyTuner)

    first = get_auto_tuner(panel)

    manager.set_setting("cv.autotune.mode", "llm_only")
    manager.set_setting("cv.autotune.llm.enabled", True)

    second = get_auto_tuner(panel)

    assert first is not second
    assert created_modes == ["heuristic", "llm_only"]


def test_get_auto_tuner_rebuilds_after_role_model_change(monkeypatch):
    created_models = []

    class _DummyTuner:
        def __init__(self, _config, *, settings_manager):
            assert settings_manager is manager
            created_models.append(manager.get_setting("llm.roles.cv.model_id"))

    manager = _FakeSettingsManager()
    manager.set_setting("cv.autotune.mode", "llm_only")
    manager.set_setting("cv.autotune.llm.enabled", True)
    _set_llm_profile(
        manager,
        profile_id="cv-main",
        label="CV Main",
        kind="direct",
        model="openai/gpt-5.4",
    )
    manager.set_setting("llm.roles.cv.profile_id", "cv-main")
    manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5.4")
    panel = SimpleNamespace(
        _auto_tuner=None,
        mw=SimpleNamespace(settings_manager=manager),
    )

    monkeypatch.setattr("vision.auto_tune.AutoTuner", _DummyTuner)

    first = get_auto_tuner(panel)

    manager.set_setting("llm.roles.cv.model_id", "openai/gpt-5-mini")

    second = get_auto_tuner(panel)

    assert first is not second
    assert created_models == ["openai/gpt-5.4", "openai/gpt-5-mini"]


def test_on_auto_tune_mode_changed_persists_mode_to_settings_manager(monkeypatch):
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *_args, **_kwargs: None,
    )
    manager = _FakeSettingsManager()
    manager._values.update(
        {
            "cv.autotune.mode": "heuristic",
            "cv.autotune.llm.enabled": False,
        }
    )
    panel = _QtPanel()
    panel.mw = SimpleNamespace(settings_manager=manager)

    on_auto_tune_mode_changed(panel, "heuristic")

    assert get_nested(manager._values, "cv.autotune.mode") == "heuristic"
    assert get_nested(manager._values, "cv.autotune.llm.enabled") is False


class _DummyCVPanel:
    def __init__(self, auto_apply: bool, mode: str = "Edges"):
        pipeline_modes = {UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH}
        self.mode_box = _DummyModeBox(
            mode if mode in pipeline_modes else UI_MODE_SINGLE_METHOD
        )
        self.single_method_box = _DummyModeBox(
            "Edges" if mode in pipeline_modes else mode
        )
        self.auto_apply_future_chk = _DummyCheckBox(auto_apply)
        self.show_overlay_chk = _DummyCheckBox(False)
        self.apply_calls = []
        self.auto_tune_calls = 0
        self.async_auto_tune_calls = []
        self.pipeline_editor = _DummyPipelineWorkspace()

    def apply(self, force_save: bool = True, show_warning_dialogs=None, initiator="user"):
        self.apply_calls.append((force_save, show_warning_dialogs))

    def _on_auto_tune(self):
        self.auto_tune_calls += 1

    def _start_auto_tune_async(self, selection_guard_id=None):
        self.async_auto_tune_calls.append(selection_guard_id)


class _DummyPipelineWorkspace:
    def __init__(self):
        self.linear_calls = []
        self.graph_calls = []

    def run_linear_pipeline(self, *, force_save: bool = True):
        self.linear_calls.append(force_save)

    def run_graph_pipeline(self, *, force_save: bool = True):
        self.graph_calls.append(force_save)


class _DummySelectionManager:
    def get_element_by_id(self, _element_id):
        return SimpleNamespace(name="Element", image_series=[])


class _DummyCanvasController:
    def __init__(self):
        self.view_updates = 0
        self.last_selected = None
        self.selection_subject = SelectionSubject.none()

    def set_selection_subject(self, subject):
        self.selection_subject = subject

    def get_mode(self):
        return "select"

    def is_edge_creation_pending(self):
        return False

    def update_view(self):
        self.view_updates += 1

    def update_view_for_selection(self, element_id):
        self.last_selected = element_id


class _DummyInfoPanel:
    def __init__(self):
        self.updated = []
        self.added_views = []
        self.refreshed = 0

    def refresh_element_tree(self):
        self.refreshed += 1

    def update_for_new_selection(self, element_id):
        self.updated.append(element_id)

    def add_initial_view_for_element_if_needed(self, element_id):
        self.added_views.append(element_id)


class _DummyCaptureTabs:
    def __init__(self, roi_page, *, roi_index: int = 1):
        self.indices = []
        self.roi_page = roi_page
        self.roi_index = roi_index

    def indexOf(self, page):
        return self.roi_index if page is self.roi_page else -1

    def setCurrentIndex(self, index: int):
        self.indices.append(index)


class _DummyUIManager:
    def auto_finalize_if_pending(self):
        return None


def _build_main_window(
    auto_apply: bool,
    mode: str = "Edges",
    *,
    roi_index: int = 1,
):
    roi_page = object()
    return SimpleNamespace(
        selection_manager=_DummySelectionManager(),
        canvas_controller=_DummyCanvasController(),
        info_panel_controller=_DummyInfoPanel(),
        tools_panel=None,
        ui_manager=_DummyUIManager(),
        cv_panel_widget=_DummyCVPanel(auto_apply=auto_apply, mode=mode),
        cv_panel_scroll=roi_page,
        capture_tabs=_DummyCaptureTabs(roi_page, roi_index=roi_index),
        update_status_bar=lambda *_args, **_kwargs: None,
        mark_dirty=lambda: None,
    )


def _run_single_shot_immediately(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.selector.application.selection_coordinator.QTimer.singleShot",
        lambda _delay, callback: callback(),
    )


def test_selection_coordinator_does_not_auto_apply_cv_when_existing_element_selected(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True)
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_selected("el-1")

    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.auto_tune_calls == 0
    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.cv_panel_widget.pipeline_editor.linear_calls == []
    assert main_window.cv_panel_widget.pipeline_editor.graph_calls == []
    assert main_window.capture_tabs.indices == []
    assert main_window.info_panel_controller.added_views == []


def test_selection_coordinator_syncs_cv_history_for_selected_element(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=False)
    synced = []
    main_window.cv_panel_widget.sync_to_selected_element = synced.append
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_selected("el-1")

    assert synced == ["el-1"]


def test_selection_coordinator_does_not_route_selection_area_into_cv(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=False)
    main_window.selection_manager.get_element_by_id = lambda _element_id: (
        SimpleNamespace(
            name="SelectionArea",
            image_series=[],
            properties={"entity_kind": "selection_area"},
        )
    )
    synced = []
    main_window.cv_panel_widget.sync_to_selected_element = synced.append
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_selected("area-1")

    assert synced == [None]


def test_selection_coordinator_does_not_capture_initial_view_when_existing_element_selected(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=False)
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_selected("el-1")

    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.capture_tabs.indices == []
    assert main_window.info_panel_controller.added_views == []


def test_selection_coordinator_does_not_apply_new_roi_when_auto_apply_disabled(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=False, mode="Edges")
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")

    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.capture_tabs.indices == []
    assert main_window.info_panel_controller.added_views == ["el-1"]


def test_selection_coordinator_logs_no_processing_without_changing_cv_mode(monkeypatch, caplog):
    import logging

    from screen_selector.cv.panel.constants import UI_MODE_NO_PROCESSING, UI_MODE_TO_EFFECTIVE_MODE

    _run_single_shot_immediately(monkeypatch)
    mode = UI_MODE_TO_EFFECTIVE_MODE[UI_MODE_NO_PROCESSING]
    main_window = _build_main_window(auto_apply=True, mode=mode)
    coordinator = SelectionCoordinator(main_window)

    with caplog.at_level(logging.INFO, logger=SelectionCoordinator.__module__):
        coordinator.on_element_created_on_canvas("el-1")

    assert "mode=no_processing use_cv=False" in caplog.text
    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.info_panel_controller.added_views == ["el-1"]


def test_selection_coordinator_auto_applies_cv_when_element_is_created(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True)
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")

    assert main_window.canvas_controller.selection_subject == SelectionSubject.element("el-1")
    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.auto_tune_calls == 0
    assert main_window.cv_panel_widget.apply_calls == [(True, False)]
    assert main_window.capture_tabs.indices == [1]
    assert main_window.info_panel_controller.added_views == []


@pytest.mark.parametrize("changed", ["selection", "frame"])
def test_created_roi_apply_is_discarded_if_target_changes_before_dispatch(monkeypatch, changed):
    queued = []
    monkeypatch.setattr(
        "screen_selector.selector.application.selection_coordinator.QTimer.singleShot",
        lambda _delay, callback: queued.append(callback),
    )
    main_window = _build_main_window(auto_apply=True, mode="Contours")
    context = ["frame-one"]
    panel = main_window.cv_panel_widget
    panel.current_selection_context_token = lambda: context[0]
    coordinator = SelectionCoordinator(main_window)
    coordinator.on_element_created_on_canvas("el-1")
    assert len(queued) == 1

    if changed == "selection":
        main_window.canvas_controller.selection_subject = SelectionSubject.element("el-2")
    else:
        context[0] = "frame-two"
    queued[0]()

    assert panel.apply_calls == []
    assert panel.async_auto_tune_calls == []
    assert panel.auto_tune_calls == 0


def test_direct_dataset_area_skips_cv_auto_apply(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True)
    main_window.selection_manager.get_element_by_id = lambda _element_id: (
        SimpleNamespace(
            name="Element",
            image_series=[],
            properties={
                "learning_handoff": {
                    "format": "screph.learning-canvas-handoff.v1",
                    "route": "dataset_direct",
                }
            },
        )
    )
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("dataset-area-1")

    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.capture_tabs.indices == []
    assert main_window.info_panel_controller.added_views == []


def test_roi_dataset_area_skips_redundant_initial_crop_when_auto_apply_is_off(
    monkeypatch,
):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=False, mode="Edges")
    main_window.selection_manager.get_element_by_id = lambda _element_id: (
        SimpleNamespace(
            name="Element",
            image_series=[],
            properties={
                "learning_handoff": {
                    "format": "screph.learning-canvas-handoff.v1",
                    "route": "roi_result_to_dataset",
                }
            },
        )
    )
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("roi-dataset-area-1")

    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.capture_tabs.indices == []
    assert main_window.info_panel_controller.added_views == []


def test_selection_coordinator_resolves_reordered_roi_tab_by_widget(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True, roi_index=3)
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")

    assert main_window.capture_tabs.indices == [3]
    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.apply_calls == [(True, False)]


def test_selection_coordinator_auto_apply_reads_canvas_selection_subject(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True)
    main_window.canvas_controller.selection_subject = SelectionSubject.element("el-1")
    coordinator = SelectionCoordinator(main_window)

    applied = coordinator._auto_apply_cv_to_current_selection()

    assert applied is True
    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.apply_calls == [(True, False)]


def test_selection_coordinator_does_not_duplicate_auto_apply_after_created_selection(
    monkeypatch,
):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True)
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")
    coordinator.on_element_selected("el-1")

    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.auto_tune_calls == 0
    assert main_window.cv_panel_widget.apply_calls == [(True, False)]
    assert main_window.info_panel_controller.added_views == []


def test_selection_coordinator_panel_selection_does_not_refresh_image_series(
    monkeypatch,
):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True, mode="Seg-GrabCut")
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_selected_from_panel("el-1")

    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.auto_tune_calls == 0
    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.cv_panel_widget.pipeline_editor.linear_calls == []
    assert main_window.cv_panel_widget.pipeline_editor.graph_calls == []
    assert main_window.capture_tabs.indices == []
    assert main_window.info_panel_controller.added_views == []
    assert main_window.info_panel_controller.updated == ["el-1"]


def test_selection_coordinator_auto_applies_for_contours_mode_after_creation(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True, mode="Contours")
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")

    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.apply_calls == [(True, False)]
    assert main_window.cv_panel_widget.auto_tune_calls == 0
    assert main_window.info_panel_controller.added_views == []


def test_selection_coordinator_auto_applies_for_segmentation_mode_after_creation(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True, mode="Seg-GrabCut")
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")

    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.auto_tune_calls == 0
    assert main_window.cv_panel_widget.apply_calls == [(True, False)]
    assert main_window.info_panel_controller.added_views == []


def test_selection_coordinator_auto_applies_linear_pipeline_with_force_save(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True, mode=UI_MODE_PIPELINE_LINEAR)
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")

    assert main_window.cv_panel_widget.pipeline_editor.linear_calls == [True]
    assert main_window.cv_panel_widget.pipeline_editor.graph_calls == []
    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.info_panel_controller.added_views == []


def test_selection_coordinator_does_not_apply_pipeline_when_auto_apply_disabled(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=False, mode=UI_MODE_PIPELINE_LINEAR)
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")

    assert main_window.cv_panel_widget.pipeline_editor.linear_calls == []
    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.capture_tabs.indices == []
    assert main_window.info_panel_controller.added_views == ["el-1"]


def test_selection_coordinator_auto_applies_graph_pipeline_with_force_save(monkeypatch):
    _run_single_shot_immediately(monkeypatch)
    main_window = _build_main_window(auto_apply=True, mode=UI_MODE_PIPELINE_GRAPH)
    coordinator = SelectionCoordinator(main_window)

    coordinator.on_element_created_on_canvas("el-1")

    assert main_window.cv_panel_widget.pipeline_editor.graph_calls == [True]
    assert main_window.cv_panel_widget.pipeline_editor.linear_calls == []
    assert main_window.cv_panel_widget.async_auto_tune_calls == []
    assert main_window.cv_panel_widget.apply_calls == []
    assert main_window.info_panel_controller.added_views == []


def test_llm_progress_dialog_is_non_modal_and_auto_closes_on_success():
    dialog = LLMProgressDialog(title="LLM", message="Running")

    ok, result = dialog.run_task(lambda: {"ok": True})

    assert dialog.isModal() is False
    assert dialog.windowModality() == Qt.WindowModality.NonModal
    assert ok is True
    assert result == {"ok": True}


def test_llm_progress_dialog_async_callback_returns_result():
    dialog = LLMProgressDialog(title="LLM", message="Running")
    completed = []

    dialog.run_task_async(lambda: {"ok": True}, lambda ok, result: completed.append((ok, result)))

    assert _wait_until(lambda: bool(completed))

    assert completed == [(True, {"ok": True})]


def test_llm_progress_dialog_async_keeps_dialog_open_on_success():
    dialog = LLMProgressDialog(title="LLM", message="Running")
    completed = []

    dialog.run_task_async(
        lambda: {"ok": True},
        lambda ok, result: completed.append((ok, result)),
        show_dialog=True,
    )

    assert _wait_until(lambda: bool(completed))

    assert completed == [(True, {"ok": True})]
    assert dialog.isVisible() is True
    assert dialog.close_btn.isVisible() is True
    assert dialog.cancel_btn.isVisible() is False


def test_llm_progress_dialog_async_hidden_does_not_show_dialog():
    dialog = LLMProgressDialog(title="LLM", message="Running")
    completed = []

    dialog.run_task_async(
        lambda: {"ok": True},
        lambda ok, result: completed.append((ok, result)),
        show_dialog=False,
    )

    assert _wait_until(lambda: bool(completed))

    assert completed == [(True, {"ok": True})]
    assert dialog.isVisible() is False


def test_llm_worker_emits_cancelled_after_task_returns_late():
    events = []
    holder = {}

    def _task():
        holder["worker"].cancel()
        return {"ignored": True}

    worker = LLMWorker(_task)
    holder["worker"] = worker
    worker.finished.connect(lambda _result: events.append("finished"))
    worker.error.connect(lambda message: events.append(f"error:{message}"))
    worker.cancelled.connect(lambda message: events.append(message))

    worker.run()

    assert events == ["Отменено пользователем"]


def test_llm_worker_passes_progress_callback_to_task():
    events = []

    def _task(progress=None):
        progress("stage one")
        return {"ok": True}

    worker = LLMWorker(_task)
    worker.progress.connect(lambda message: events.append(f"progress:{message}"))
    worker.finished.connect(lambda result: events.append(result))

    worker.run()

    assert events == [
        "progress:Фоновый поток запущен.",
        "progress:stage one",
        {"ok": True},
    ]


def test_llm_progress_dialog_formats_timeout_status():
    dialog = LLMProgressDialog(title="LLM", message="Running")
    dialog.set_timeout_seconds(120)
    dialog._last_progress_text = "Отправляем VLM-запрос"

    status = dialog._format_running_status(15)

    assert "Отправляем VLM-запрос" in status
    assert "00:15" in status
    assert "02:00" in status
    assert "01:45" in status

    dialog._next_attention_prompt_at = 375
    status = dialog._format_running_status(180)

    assert "03:00" in status
    assert "03:15" in status
    assert "02:00" in status


def test_llm_progress_dialog_cancel_keeps_running_thread_alive_until_return():
    before = _detached_llm_task_count_for_tests()
    dialog = LLMProgressDialog(title="LLM", message="Running")
    dialog._thread_cleanup_wait_ms = 10

    QTimer.singleShot(10, dialog._on_cancel)

    ok, result = dialog.run_task(lambda: time.sleep(0.15) or {"late": True})

    assert ok is False
    assert result == "Отменено пользователем"
    assert _detached_llm_task_count_for_tests() >= before
    assert _wait_until(lambda: _detached_llm_task_count_for_tests() == before)


def test_llm_progress_dialog_shows_without_activating_window(monkeypatch):
    dialog = LLMProgressDialog(title="LLM", message="Running")
    completed = []
    calls = []

    monkeypatch.setattr(dialog, "show", lambda: calls.append("show"))
    monkeypatch.setattr(dialog, "raise_", lambda: calls.append("raise"))
    monkeypatch.setattr(dialog, "activateWindow", lambda: calls.append("activate"))

    dialog.run_task_async(
        lambda: {"ok": True},
        lambda ok, result: completed.append((ok, result)),
        show_dialog=True,
    )

    assert _wait_until(lambda: bool(completed))

    assert dialog.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating) is True
    assert completed == [(True, {"ok": True})]
    assert calls == ["show"]


def test_auto_tune_dispatcher_deduplicates_same_selection_request():
    dispatcher = AutoTuneRequestDispatcher(lambda: 4)
    starts = []
    callbacks = []
    duplicates = []

    def _start(label):
        def _runner(done):
            starts.append(label)
            callbacks.append(done)
            return None

        return _runner

    dispatcher.submit(
        AutoTuneDispatchRequest(
            selection_key="el-1",
            show_dialog=False,
            start=_start("first"),
        )
    )
    dispatcher.submit(
        AutoTuneDispatchRequest(
            selection_key="el-1",
            show_dialog=False,
            start=_start("second"),
            on_duplicate=lambda is_running: duplicates.append(is_running),
        )
    )

    assert starts == ["first"]
    assert duplicates == [True]
    callbacks[0]()
    assert dispatcher.active_count == 0


def test_auto_tune_dispatcher_queues_when_parallelism_is_limited():
    dispatcher = AutoTuneRequestDispatcher(lambda: 1)
    starts = []
    callbacks = []
    queued = []

    def _start(label):
        def _runner(done):
            starts.append(label)
            callbacks.append(done)
            return None

        return _runner

    dispatcher.submit(
        AutoTuneDispatchRequest(
            selection_key="el-1",
            show_dialog=False,
            start=_start("first"),
        )
    )
    dispatcher.submit(
        AutoTuneDispatchRequest(
            selection_key="el-2",
            show_dialog=False,
            start=_start("second"),
            on_queued=lambda queue_size: queued.append(queue_size),
        )
    )

    assert starts == ["first"]
    assert queued == [1]

    callbacks[0]()

    assert starts == ["first", "second"]
    assert dispatcher.active_count == 1


def test_auto_tune_dispatcher_duplicate_show_does_not_activate_existing_handle():
    dispatcher = AutoTuneRequestDispatcher(lambda: 4)
    calls = []
    handle = SimpleNamespace(
        _show_without_activation=lambda: calls.append("show_without_activation"),
        show=lambda: calls.append("show"),
        raise_=lambda: calls.append("raise"),
        activateWindow=lambda: calls.append("activate"),
    )

    dispatcher.submit(
        AutoTuneDispatchRequest(
            selection_key="el-1",
            show_dialog=True,
            start=lambda _done: handle,
        )
    )
    dispatcher.submit(
        AutoTuneDispatchRequest(
            selection_key="el-1",
            show_dialog=True,
            start=lambda _done: None,
        )
    )

    assert calls == ["show_without_activation"]


def test_update_llm_debug_renders_full_image_context_preview():
    panel = _QtPanel()
    image = np.zeros((24, 18, 3), dtype=np.uint8)
    context_image = np.zeros((40, 60, 3), dtype=np.uint8)
    context_image[:, :, 2] = 220

    update_llm_debug(
        panel,
        request_info="debug",
        append=False,
        image_preview=image,
        context_image_preview=context_image,
    )

    plain = panel.llm_debug_text.toPlainText()
    assert "ROI" in plain
    assert "Основное изображение" in plain


def test_prepare_tuning_images_includes_full_context_when_enabled(monkeypatch):
    config = AutoTuneConfig()
    config.llm.include_full_image_context = True
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui._load_auto_tune_config",
        lambda *_args, **_kwargs: (config, TuningMode),
    )

    roi = np.zeros((24, 18, 3), dtype=np.uint8)
    full = np.zeros((80, 120, 3), dtype=np.uint8)
    qimg = QImage(
        full.data,
        full.shape[1],
        full.shape[0],
        full.strides[0],
        QImage.Format.Format_BGR888,
    ).copy()
    pixmap = QPixmap.fromImage(qimg)

    panel = SimpleNamespace(
        apply_to_full_image_chk=_DummyCheckBox(False),
        mw=SimpleNamespace(canvas_view=SimpleNamespace(base_pixmap=pixmap)),
        last_roi=None,
    )

    monkeypatch.setattr(
        "screen_selector.cv.utils.roi.get_selected_roi",
        lambda _panel: (roi, object()),
    )

    analysis_image, request_image, context_image = prepare_tuning_images(panel)

    assert analysis_image.shape == roi.shape
    assert context_image.shape == full.shape
    assert request_image.shape[1] > roi.shape[1]


def test_open_llm_settings_uses_stacked_navigation(monkeypatch):
    selected_pages = []
    shown = []

    class _FakeMainWindow:
        def __init__(self):
            self.llm_settings_tab = object()
            self.cv_settings_tab = object()
            self._page_widgets = [object(), self.llm_settings_tab, self.cv_settings_tab]

        def _select_page_index(self, page_index):
            selected_pages.append(page_index)

        def show(self):
            shown.append("show")

        def raise_(self):
            shown.append("raise")

        def activateWindow(self):
            shown.append("activate")

    fake_main_window = _FakeMainWindow()
    panel = SimpleNamespace(mw=fake_main_window)

    monkeypatch.setattr("gui.main_window.MainWindow", _FakeMainWindow)
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.connect_settings_changed",
        lambda _panel: True,
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.refresh_panel_auto_tune_ui",
        lambda _panel: None,
    )

    open_llm_settings(panel)

    assert selected_pages == [1]
    assert shown == ["show", "raise", "activate"]


def test_open_auto_tune_settings_prefers_cv_settings_page(monkeypatch):
    selected_pages = []

    class _FakeMainWindow:
        def __init__(self):
            self.llm_settings_tab = object()
            self.cv_settings_tab = object()
            self._page_widgets = [object(), self.llm_settings_tab, self.cv_settings_tab]

        def _select_page_index(self, page_index):
            selected_pages.append(page_index)

        def show(self):
            return None

        def raise_(self):
            return None

        def activateWindow(self):
            return None

    fake_main_window = _FakeMainWindow()
    panel = SimpleNamespace(mw=fake_main_window)

    monkeypatch.setattr("gui.main_window.MainWindow", _FakeMainWindow)
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.connect_settings_changed",
        lambda _panel: True,
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.refresh_panel_auto_tune_ui",
        lambda _panel: None,
    )

    open_auto_tune_settings(panel)

    assert selected_pages == [2]
