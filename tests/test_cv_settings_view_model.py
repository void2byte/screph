from vision.auto_tune.config import AutoTuneConfig, TuningMode

from gui.cv_settings_view_model import (
    CVAutoTuneRuntimeViewModel,
    CVPipelineSettingsViewModel,
    CVSettingsViewModel,
    SamModelsSettingsViewModel,
)
from settings_core.stores import get_nested, set_nested


class _FakeSettingsManager:
    def __init__(self, values=None):
        self._values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self._values, key, self._values.get(key, default))
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        set_nested(self._values, key, value)


class _DecliningSettingsManager(_FakeSettingsManager):
    def set_setting(self, key, value):
        del key, value
        return False


def test_cv_settings_view_model_loads_typed_values_and_exports_payload():
    manager = _FakeSettingsManager(
        {
            "cv": {
                "panel": {
                    "auto_recalculate_result": 0,
                    "save_params_history": True,
                    "confirm_factory_reset": True,
                    "preview_max_size": "512",
                    "show_metrics": 0,
                    "show_llm_debug_panel": 1,
                },
                "results": {"save_data": False},
                "overlay": {
                    "default_alpha": "144",
                    "default_color": {"r": "10", "g": 20, "b": 30},
                },
                "ocr": {
                    "tesseract_path": "C:/Tools/Tesseract/tesseract.exe",
                    "language": " deu+eng ",
                    "save_images": 1,
                },
            },
        }
    )

    view_model = CVSettingsViewModel.load(manager)

    assert view_model.auto_recalculate_result is False
    assert view_model.preview_max_size == 512
    assert view_model.default_overlay_alpha == 144
    assert view_model.overlay_color_rgb == (10, 20, 30)
    assert view_model.show_metrics is False
    assert view_model.show_llm_debug_panel is True
    assert view_model.ocr_language == "deu+eng"
    assert view_model.to_settings_dict()["cv.overlay.default_color.g"] == 20
    assert (
        view_model.to_settings_dict()["cv.ocr.tesseract_path"]
        == "C:/Tools/Tesseract/tesseract.exe"
    )


def test_cv_settings_view_model_raises_when_backend_declines_save():
    try:
        CVSettingsViewModel().persist(_DecliningSettingsManager())
    except RuntimeError as exc:
        assert "cv.panel.auto_recalculate_result" in str(exc)
    else:
        raise AssertionError("Declined CV settings save should fail explicitly")


def test_cv_autotune_runtime_view_model_reads_config_and_secret_overrides():
    config = AutoTuneConfig()
    config.mode = TuningMode.HEURISTIC
    config.llm.timeout = 47.9
    config.llm.delegate_algorithm_selection = True
    config.llm.include_full_image_context = False
    manager = _FakeSettingsManager(
        {
            "llm.roles.cv.profile_id": "vision-main",
            "llm.roles.cv.model_id": "gemini/gemini-2.5-flash",
        }
    )

    view_model = CVAutoTuneRuntimeViewModel.from_runtime(
        config=config,
        settings_manager=manager,
    )

    assert view_model.mode == "heuristic"
    assert view_model.profile_id == "vision-main"
    assert view_model.model_id == "gemini/gemini-2.5-flash"
    assert view_model.timeout_minutes == 47
    assert view_model.delegate_algorithm_selection is True
    assert view_model.include_full_image_context is False
    assert view_model.to_settings_dict()["cv"]["autotune"]["llm"]["enabled"] is False


def test_cv_autotune_runtime_view_model_applies_to_config_and_role_assignment():
    config = AutoTuneConfig()
    manager = _FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "local-dev": {
                        "label": "Local Dev",
                        "kind": "direct",
                        "model": "ollama/llava",
                    }
                }
            }
        }
    )
    view_model = CVAutoTuneRuntimeViewModel(
        mode="llm_only",
        profile_id="local-dev",
        model_id="ollama/llava:13b",
        timeout_minutes=60,
        delegate_algorithm_selection=True,
        include_full_image_context=True,
    )

    view_model.apply_to_config(
        config,
        mode_map={
            "heuristic": TuningMode.HEURISTIC,
            "llm_only": TuningMode.LLM_ONLY,
        },
    )
    view_model.persist_role(manager)

    assert config.mode is TuningMode.LLM_ONLY
    assert config.llm.enabled is True
    assert config.llm.timeout == 60.0
    assert config.llm.delegate_algorithm_selection is True
    assert config.llm.include_full_image_context is True
    assert get_nested(manager._values, "llm.roles.cv.profile_id") == "local-dev"
    assert get_nested(manager._values, "llm.roles.cv.model_id") == "ollama/llava:13b"


def test_sam_models_settings_view_model_loads_and_persists():
    manager = _FakeSettingsManager(
        {
            "sam.models_dir": "C:/Models/SAM",
            "sam.default_backend": "SAM-Fast",
            "sam.autoload": 0,
            "sam.mobile.checkpoint": "C:/Models/SAM/mobile.pt",
            "sam.fast.checkpoint": "C:/Models/SAM/fast.pt",
            "sam.efficient.checkpoint": "",
        }
    )

    view_model = SamModelsSettingsViewModel.load(
        manager,
        fallback_models_dir="C:/Fallback/SAM",
    )

    assert view_model.models_dir == "C:/Models/SAM"
    assert view_model.default_backend == "SAM-Fast"
    assert view_model.autoload is False
    assert view_model.checkpoint_path_by_model_name()["SAM-Mobile"] == (
        "C:/Models/SAM/mobile.pt"
    )

    updated = view_model.from_widget_values(
        models_dir=" D:/Alt/SAM ",
        default_backend="SAM-Mobile",
        autoload=True,
        mobile_checkpoint=" D:/Alt/SAM/mobile.pt ",
        fast_checkpoint="",
        efficient_checkpoint=" D:/Alt/SAM/efficient.pt ",
        fallback_models_dir="C:/Fallback/SAM",
    )
    updated.persist(manager)

    assert get_nested(manager._values, "sam.models_dir") == "D:/Alt/SAM"
    assert get_nested(manager._values, "sam.default_backend") == "SAM-Mobile"
    assert get_nested(manager._values, "sam.autoload") is True
    assert (
        get_nested(manager._values, "sam.mobile.checkpoint")
        == "D:/Alt/SAM/mobile.pt"
    )
    assert get_nested(manager._values, "sam.fast.checkpoint") == ""
    assert (
        get_nested(manager._values, "sam.efficient.checkpoint")
        == "D:/Alt/SAM/efficient.pt"
    )


def test_cv_pipeline_settings_view_model_loads_and_persists():
    manager = _FakeSettingsManager(
        {"cv_panel.pipeline.collapsed_steps": {"one": True}}
    )

    view_model = CVPipelineSettingsViewModel.load(manager)

    assert view_model.collapsed_steps == {"one": True}

    updated = view_model.with_collapsed_steps({"two": True})
    updated.persist(manager)

    assert get_nested(manager._values, "cv_panel.pipeline.collapsed_steps") == {
        "two": True
    }
