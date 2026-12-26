from __future__ import annotations

from PySide6.QtWidgets import QApplication

from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.settings.capture_strategy_settings import (
    ActionCvConsumerSettingsWidget,
)
from screen_selector.capture.settings_schema import iter_capture_specs

_APP = QApplication.instance() or QApplication([])


def test_capture_schema_declares_action_cv_consumer_settings():
    keys = {spec.key for spec in iter_capture_specs()}

    assert "capture.action_cv.delegate_labeling_llm" in keys
    assert "capture.action_cv.auto_run_on_recording_stop" in keys
    assert "capture.action_cv.cache_llm_responses_on_disk" in keys
    assert "capture.action_cv.method_catalog_profile" in keys
    assert "capture.action_cv.image_privacy_mode" in keys
    assert "capture.action_cv.max_images_per_action" in keys
    assert "capture.action_cv.llm_response_contract" in keys
    assert "capture.action_cv.execute_llm_plans" in keys
    assert "capture.action_cv.llm_queue_retry_count" in keys
    assert "capture.action_cv.roi_hint_size_px" in keys
    assert "capture.action_cv.redaction_padding_px" in keys
    assert "capture.action_cv.descriptor_detail_level" in keys
    assert "capture.action_cv.include_future_search_recommendation" in keys
    assert "capture.action_cv.include_alternative_methods" in keys
    assert "capture.action_cv.require_review_default" in keys


def test_capture_settings_persist_action_cv_consumer_settings():
    manager = _FakeSettingsManager()
    settings = CaptureSettings(settings_manager=manager)

    settings.update_action_cv_consumer_settings(
        delegate_labeling_llm=True,
        auto_run_on_recording_stop=False,
        cache_llm_responses_on_disk=False,
        method_catalog_profile="all_pipeline",
        image_privacy_mode="block_unredacted",
        max_images_per_action=5,
        llm_response_contract="hybrid_plan_and_descriptor",
        execute_llm_plans=True,
        llm_queue_retry_count=2,
        roi_hint_size_px=320,
        redaction_padding_px=24,
        descriptor_detail_level="verbose",
        include_future_search_recommendation=False,
        include_alternative_methods=False,
        require_review_default=False,
    )

    action_cv = settings.action_cv_consumer_settings
    assert action_cv.delegate_labeling_llm is True
    assert action_cv.auto_run_on_recording_stop is False
    assert action_cv.cache_llm_responses_on_disk is False
    assert action_cv.method_catalog_profile == "all_pipeline"
    assert action_cv.image_privacy_mode == "block_unredacted"
    assert action_cv.max_images_per_action == 5
    assert action_cv.llm_response_contract == "hybrid_plan_and_descriptor"
    assert action_cv.execute_llm_plans is True
    assert action_cv.llm_queue_retry_count == 2
    assert action_cv.roi_hint_size_px == 320
    assert action_cv.redaction_padding_px == 24
    assert action_cv.descriptor_detail_level == "verbose"
    assert action_cv.include_future_search_recommendation is False
    assert action_cv.include_alternative_methods is False
    assert action_cv.require_review_default is False
    assert manager.values["capture.action_cv.delegate_labeling_llm"] is True
    assert manager.values["capture.action_cv.method_catalog_profile"] == "all_pipeline"
    assert manager.values["capture.action_cv.llm_response_contract"] == (
        "hybrid_plan_and_descriptor"
    )


def test_capture_settings_loads_and_normalizes_action_cv_consumer_settings():
    manager = _FakeSettingsManager(
        {
            "capture.action_cv.delegate_labeling_llm": True,
            "capture.action_cv.auto_run_on_recording_stop": True,
            "capture.action_cv.cache_llm_responses_on_disk": True,
            "capture.action_cv.method_catalog_profile": "unknown",
            "capture.action_cv.image_privacy_mode": "unknown",
            "capture.action_cv.max_images_per_action": 99,
            "capture.action_cv.llm_response_contract": "unknown",
            "capture.action_cv.llm_queue_retry_count": 99,
            "capture.action_cv.roi_hint_size_px": 4,
            "capture.action_cv.redaction_padding_px": 999,
            "capture.action_cv.descriptor_detail_level": "unknown",
        }
    )

    settings = CaptureSettings(settings_manager=manager)
    action_cv = settings.action_cv_consumer_settings

    assert action_cv.delegate_labeling_llm is True
    assert action_cv.method_catalog_profile == "safe_local"
    assert action_cv.image_privacy_mode == "block_unredacted"
    assert action_cv.max_images_per_action == 10
    assert action_cv.llm_response_contract == "object_descriptor"
    assert action_cv.llm_queue_retry_count == 5
    assert action_cv.roi_hint_size_px == 32
    assert action_cv.redaction_padding_px == 512
    assert action_cv.descriptor_detail_level == "normal"


def test_action_cv_padding_applies_only_to_the_action_area(qtbot):
    widget = ActionCvConsumerSettingsWidget(settings_manager=_FakeSettingsManager())
    qtbot.addWidget(widget)
    choice = widget.image_privacy_combo
    padding = widget.redaction_padding_spin
    assert choice.currentData() == "block_unredacted" and not padding.isEnabled()
    choice.setCurrentIndex(choice.findData("roi_only"))
    assert padding.isEnabled()
    padding.setValue(28)
    choice.setCurrentIndex(choice.findData("allow_unredacted"))
    assert not padding.isEnabled()
    choice.setCurrentIndex(choice.findData("roi_only"))
    assert padding.isEnabled() and widget.get_settings().redaction_padding_px == 28


def test_action_cv_settings_widget_edits_shared_cv_llm_model_selection():
    manager = _FakeSettingsManager(
        {
            "llm.profiles": {
                "cv-main": {
                    "label": "CV Main",
                    "kind": "direct",
                    "model": "openai/gpt-5.4",
                    "timeout_seconds": 60.0,
                    "retry_count": 2,
                    "enabled": True,
                },
                "cv-alt": {
                    "label": "CV Alt",
                    "kind": "direct",
                    "model": "gemini/gemini-2.5-flash",
                    "timeout_seconds": 60.0,
                    "retry_count": 2,
                    "enabled": True,
                },
            },
            "llm.roles.cv.profile_id": "cv-main",
            "llm.roles.cv.model_id": "",
        }
    )
    widget = ActionCvConsumerSettingsWidget(settings_manager=manager)

    assert "openai/gpt-5.4" in widget.cv_model_selector.selected_summary()

    combo = widget.cv_model_selector.combo
    index = combo.findData("gemini/gemini-2.5-flash")
    assert index >= 0
    combo.setCurrentIndex(index)

    assert manager.values["llm.roles.cv.profile_id"] == "cv-alt"
    assert manager.values["llm.roles.cv.model_id"] == "gemini/gemini-2.5-flash"
    widget.deleteLater()


class _FakeSettingsManager:
    def __init__(self, values: dict[str, object] | None = None):
        self.values = dict(values or {})

    def get_setting(self, key: str, default=None, expected_type=None):
        del expected_type
        return self.values.get(key, default)

    def set_setting(self, key: str, value) -> bool:
        self.values[key] = value
        return True
