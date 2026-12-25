from pathlib import Path

import numpy as np
import pytest

from settings_core.issues import get_settings_issue_reporter
from settings_core.stores import get_nested, set_nested
from llm.core.cache import LLMResultCache
from llm.core.prompts.algorithm_selector import get_algorithm_selector_prompt
from llm.core.prompts.combined_selector import (
    build_combined_prompt,
    get_combined_system_prompt,
)
from llm.core.prompts.cv_expert import get_algorithm_context, get_system_prompt
from screen_selector.cv.methods.core.param_normalization import (
    normalize_external_cv_params,
    normalize_external_params_for_mode,
)
from vision.auto_tune.base import AutoTuner, BaseHeuristic, HeuristicResult
from vision.auto_tune.config import (
    AutoTuneConfig,
    AutoTuneConfigService,
    reset_legacy_config_file_if_present,
)


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self.values, key, self.values.get(key, default))
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        set_nested(self.values, key, value)
        return True


class _DummyEdgesHeuristic(BaseHeuristic):
    algorithm = "Edges"

    def analyze(self, image, analysis):
        return HeuristicResult(
            params={
                "threshold1": 25,
                "threshold2": 90,
                "aperture_size": 4,
            },
            confidence=0.5,
            explanation="dummy",
        )


def test_auto_tune_config_roundtrip_preserves_llm_delegate_threshold_and_prompt():
    config = AutoTuneConfig()
    config.llm.delegate_algorithm_selection = True
    config.llm.algorithm_selection_confidence_threshold = 0.77
    config.llm.custom_prompt = "Focus on UI edges."

    restored = AutoTuneConfig.from_dict(config.to_dict())

    assert restored.llm.delegate_algorithm_selection is True
    assert restored.llm.algorithm_selection_confidence_threshold == 0.77
    assert restored.llm.custom_prompt == "Focus on UI edges."


def test_corrupt_auto_tune_config_reports_issue_before_defaults(tmp_path):
    config_path = tmp_path / "auto_tune_config.json"
    config_path.write_text("{not valid json", encoding="utf-8")
    reporter = get_settings_issue_reporter()
    reporter.clear()

    try:
        config = AutoTuneConfig.load(config_path)

        issues = [issue for issue in reporter.issues() if issue.key == "cv.autotune.load"]
        assert issues
        assert issues[0].owner == "cv.autotune"
        assert issues[0].reason == "default_fallback"
        assert str(config_path) in issues[0].details
        assert config.mode.value == "llm_only"
        assert config.llm.enabled is True
        assert config.max_analysis_size == 512
    finally:
        reporter.clear()
        try:
            from settings_modules.settings_fallback_notifier import (
                clear_settings_fallback_notices_for_tests,
            )

            clear_settings_fallback_notices_for_tests()
        except Exception:
            pass


def test_auto_tune_default_load_uses_settings_manager(monkeypatch, tmp_path):
    from vision.auto_tune import config as auto_tune_config_module

    fake_manager = _FakeSettingsManager(
        {
            "cv.autotune.mode": "llm_assisted",
            "cv.autotune.heuristics": {
                "Edges": {
                    "enabled": True,
                    "confidence_threshold": 0.25,
                    "weight": 0.5,
                    "custom_params": {"aperture_size": 7},
                }
            },
            "cv.autotune.llm.enabled": True,
            "cv.autotune.llm.max_tokens": 2048,
            "cv.autotune.llm.temperature": 0.2,
            "cv.autotune.llm.use_global_generation_params": True,
            "cv.autotune.llm.timeout": 45.0,
            "cv.autotune.llm.cache_results": False,
            "cv.autotune.llm.retry_count": 1,
            "cv.autotune.llm.delegate_algorithm_selection": True,
            "cv.autotune.llm.algorithm_selection_confidence_threshold": 0.8,
            "cv.autotune.llm.custom_prompt": "Prefer clean edges.",
            "cv.autotune.llm.include_full_image_context": True,
            "cv.autotune.analyze_histogram": False,
            "cv.autotune.analyze_colors": True,
            "cv.autotune.analyze_edges": False,
            "cv.autotune.analyze_texture": True,
            "cv.autotune.max_analysis_size": 768,
        }
    )
    monkeypatch.setattr(
        auto_tune_config_module,
        "_get_config_path",
        lambda: tmp_path / "auto_tune_config.json",
    )

    config = AutoTuneConfig.load(settings_manager=fake_manager)

    assert config.mode.value == "llm_only"
    assert config.heuristics["Edges"].weight == 0.5
    assert config.heuristics["Edges"].custom_params["aperture_size"] == 7
    assert config.llm.enabled is True
    assert config.llm.retry_count == 0
    assert config.llm.delegate_algorithm_selection is True
    assert config.llm.algorithm_selection_confidence_threshold == 0.8
    assert config.llm.include_full_image_context is True
    assert config.analyze_histogram is False
    assert config.analyze_texture is True
    assert config.max_analysis_size == 768


def test_auto_tune_default_save_uses_settings_manager(monkeypatch):
    fake_manager = _FakeSettingsManager()
    config = AutoTuneConfig()
    config.mode = type(config.mode).LLM_ONLY
    config.llm.enabled = True
    config.llm.max_tokens = 1024
    config.llm.temperature = 0.1
    config.llm.include_full_image_context = True
    config.max_analysis_size = 640

    config.save(settings_manager=fake_manager)

    assert get_nested(fake_manager.values, "cv.autotune.mode") == "llm_only"
    assert get_nested(fake_manager.values, "cv.autotune.llm.enabled") is True
    assert "cv.autotune.llm.provider" not in fake_manager.values
    assert "cv.autotune.llm.model" not in fake_manager.values
    assert get_nested(fake_manager.values, "cv.autotune.llm.max_tokens") == 1024
    assert get_nested(fake_manager.values, "cv.autotune.llm.temperature") == 0.1
    assert (
        get_nested(fake_manager.values, "cv.autotune.llm.include_full_image_context")
        is True
    )
    assert get_nested(fake_manager.values, "cv.autotune.max_analysis_size") == 640


def test_auto_tune_config_service_uses_injected_settings_manager():
    fake_manager = _FakeSettingsManager({"cv.autotune.mode": "llm_only"})
    service = AutoTuneConfigService(fake_manager)

    config = service.load()
    config.max_analysis_size = 640
    service.save(config)

    assert config.mode.value == "llm_only"
    assert get_nested(fake_manager.values, "cv.autotune.max_analysis_size") == 640


def test_cv_autotune_call_sites_do_not_use_no_arg_config_access():
    for path in (
        Path("gui/cv_settings_tab.py"),
        Path("screen_selector/cv/auto_tune/ui.py"),
    ):
        source = path.read_text(encoding="utf-8")
        assert "get_config()" not in source
        assert "set_config(config)" not in source


def test_auto_tune_load_does_not_reset_legacy_file(monkeypatch, tmp_path):
    from vision.auto_tune import config as auto_tune_config_module

    legacy_path = tmp_path / "auto_tune_config.json"
    legacy_path.write_text('{"mode": "llm_only"}', encoding="utf-8")
    fake_manager = _FakeSettingsManager()
    monkeypatch.setattr(
        auto_tune_config_module,
        "_get_config_path",
        lambda: legacy_path,
    )
    reporter = get_settings_issue_reporter()
    reporter.clear()

    try:
        config = AutoTuneConfig.load(settings_manager=fake_manager)

        issues = [
            issue for issue in reporter.issues()
            if issue.key == "cv.autotune.legacy_file"
        ]
        assert not issues
        assert legacy_path.exists()
        assert config.mode.value == "llm_only"
    finally:
        reporter.clear()
        try:
            from settings_modules.settings_fallback_notifier import (
                clear_settings_fallback_notices_for_tests,
            )

            clear_settings_fallback_notices_for_tests()
        except Exception:
            pass


def test_auto_tune_legacy_file_explicit_reset_reports_issue(tmp_path):
    legacy_path = tmp_path / "auto_tune_config.json"
    legacy_path.write_text('{"mode": "llm_only"}', encoding="utf-8")
    reporter = get_settings_issue_reporter()
    reporter.clear()

    try:
        assert reset_legacy_config_file_if_present(legacy_path) is True

        issues = [
            issue
            for issue in reporter.issues()
            if issue.key == "cv.autotune.legacy_file"
        ]
        assert len(issues) == 1
        assert issues[0].owner == "cv.autotune"
        assert issues[0].reason == "legacy_reset"
        assert str(legacy_path) in issues[0].details
        assert not legacy_path.exists()
    finally:
        reporter.clear()


def test_llm_cache_preserves_exact_image_identity_and_owns_nested_results(monkeypatch):
    import llm.core.cache as cache_module
    clock = [10.0]
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: clock[0])
    cache = LLMResultCache(ttl_seconds=5)
    image = np.zeros((512, 512, 3), dtype=np.uint8)
    changed = image.copy()
    changed[200, 200, 0] = 1  # Disappears after the former 64x64 average resize.
    result = HeuristicResult(params={"nested": [1]})
    cache.put(image, "Edges", result)
    result.params["nested"].append(2)
    restored = cache.get(image, "Edges")
    assert restored.params == {"nested": [1]}
    restored.params["nested"].append(3)
    assert cache.get(image, "Edges").params == {"nested": [1]}
    assert cache.get(changed, "Edges") is None
    assert cache.get_cache_key(image, "Edges") != cache.get_cache_key(image.reshape(256, 1024, 3), "Edges")
    clock[0] = 15.0
    assert cache.get(image, "Edges") is None


@pytest.mark.parametrize("operation", ["params", "algorithm", "combined", "pipeline"])
def test_auto_tune_propagates_cancellation_without_retries(operation):
    from types import SimpleNamespace
    from llm.core.errors import LLMCancelledError
    config = AutoTuneConfig()
    config.llm.cache_results = False
    config.llm.retry_count = 3
    tuner = AutoTuner(config)
    calls = []
    def cancelled(*args, **kwargs):
        calls.append(True)
        raise LLMCancelledError("cancelled in provider")
    provider = SimpleNamespace(
        is_available=lambda: True, suggest_params_sync=cancelled,
        suggest_algorithm_sync=cancelled, suggest_algorithm_with_params_sync=cancelled,
        suggest_pipeline_sync=cancelled,
    )
    tuner._get_llm_provider = lambda: provider
    image = np.zeros((32, 32, 3), dtype=np.uint8)
    operations = {
        "params": lambda: tuner.suggest_params(image, "Edges"),
        "algorithm": lambda: tuner.suggest_algorithm(image),
        "combined": lambda: tuner.suggest_algorithm_with_params(image),
        "pipeline": lambda: tuner.suggest_pipeline(image, catalog={}),
    }
    with pytest.raises(LLMCancelledError, match="cancelled in provider"):
        operations[operation]()
    assert len(calls) == 1


def test_llm_cache_context_separates_prompt_and_model_variants():
    cache = LLMResultCache()
    image = np.zeros((24, 24, 3), dtype=np.uint8)
    cached_result = HeuristicResult(params={"threshold1": 25}, confidence=0.6)

    primary_context = {
        "provider": "openai",
        "model": "gpt-4o",
        "system_prompt": "prompt-a",
        "mode": "llm_only",
    }
    other_model_context = dict(primary_context, model="gpt-4.1")
    other_prompt_context = dict(primary_context, system_prompt="prompt-b")

    cache.put(image, "Edges", cached_result, primary_context)

    assert cache.get(image, "Edges", primary_context) is not None
    assert cache.get(image, "Edges", other_model_context) is None
    assert cache.get(image, "Edges", other_prompt_context) is None


def test_normalize_external_params_for_mode_remaps_aliases_and_clamps_steps():
    normalized = normalize_external_cv_params(
        "Contours",
        {
            "threshold1": 25,
            "threshold2": 90,
            "area_min": 12,
            "area_max": 34,
            "circularity_min": 0.4,
            "aperture_size": 4,
        },
    )

    assert normalized["threshold1"] == 25
    assert normalized["threshold2"] == 90
    assert normalized["contour_area_min"] == 12.0
    assert normalized["contour_area_max"] == 34.0
    assert normalized["contour_circ_min"] == 0.4
    assert normalized["aperture_size"] == 5


def test_normalize_external_params_wrapper_remains_available_for_compatibility():
    normalized = normalize_external_params_for_mode("Color-KMeans", {"kmeans_k": 4})

    assert normalized["k"] == 4


def test_external_cv_param_boundary_normalizes_legacy_autotune_shapes():
    kmeans = normalize_external_cv_params(
        "Color-KMeans",
        {"kmeans_k": 4, "space": "hsv", "pick": "LARGEST"},
    )
    assert kmeans["k"] == 4
    assert kmeans["space"] == "HSV"
    assert kmeans["pick"] == "largest"

    color = normalize_external_cv_params(
        "Color",
        {"h": [10, 20], "s": [30, 40], "v": [50, 60]},
    )
    assert color["h_min"] == 10
    assert color["h_max"] == 20
    assert color["s_min"] == 30
    assert color["s_max"] == 40
    assert color["v_min"] == 50
    assert color["v_max"] == 60

    circles = normalize_external_cv_params(
        "Hough-Circles",
        {"hough_dp": 1.6, "hough_min_dist": 24},
    )
    assert circles["dp"] == 1.6
    assert circles["min_dist"] == 24


def test_normalize_external_params_for_text_ocr_remaps_language_and_prefixed_aliases():
    normalized = normalize_external_cv_params(
        "Text / OCR",
        {
            "ocr_psm": 11,
            "ocr_oem": 2,
            "ocr_conf_min": 55,
            "ocr_language": "deu,eng",
        },
    )

    assert normalized["psm"] == 11
    assert normalized["oem"] == 2
    assert normalized["conf_min"] == 55
    assert normalized["language"] == "deu,eng"


def test_auto_tuner_suggest_params_uses_vlm_without_heuristic_fallback():
    class _ExplodingEdgesHeuristic(BaseHeuristic):
        algorithm = "Edges"

        def analyze(self, image, analysis):
            raise AssertionError("heuristic fallback must not run")

    class _DummyProvider:
        def __init__(self):
            self.heuristic_result = "not-called"

        def is_available(self):
            return True

        def suggest_params_sync(
            self,
            image,
            algorithm,
            analysis,
            heuristic_result=None,
            user_goal=None,
            progress_callback=None,
            cancel_requested=None,
        ):
            self.heuristic_result = heuristic_result
            return HeuristicResult(
                params={
                    "threshold1": 25,
                    "threshold2": 90,
                    "aperture_size": 4,
                },
                confidence=0.8,
                explanation="provider",
            )

    config = AutoTuneConfig()
    config.heuristics["Edges"].custom_params = {"aperture_size": 7}
    config.llm.cache_results = False

    tuner = AutoTuner(config)
    tuner._heuristics = {"Edges": _ExplodingEdgesHeuristic()}
    provider = _DummyProvider()
    tuner._get_llm_provider = lambda: provider

    image = np.zeros((32, 32, 3), dtype=np.uint8)
    progress_events = []
    result = tuner.suggest_params(
        image,
        "Edges",
        progress_callback=progress_events.append,
    )

    assert provider.heuristic_result is None
    assert result.params["threshold1"] == 25
    assert result.params["threshold2"] == 90
    assert result.params["aperture_size"] == 5
    assert result.confidence == 0.8
    assert any(
        "Отправляем VLM-запрос параметров Edges" in item
        for item in progress_events
    )
    assert any("VLM подобрал параметры Edges" in item for item in progress_events)


def test_auto_tuner_uses_partial_heuristics_when_explicitly_selected():
    config = AutoTuneConfig()
    config.mode = type(config.mode).HEURISTIC
    config.heuristics["Edges"].weight = 0.5
    config.heuristics["Edges"].confidence_threshold = 0.3
    config.heuristics["Edges"].custom_params = {"aperture_size": 7}

    tuner = AutoTuner(config)
    tuner._heuristics = {"Edges": _DummyEdgesHeuristic()}
    tuner._get_llm_provider = lambda: (_ for _ in ()).throw(
        AssertionError("VLM provider must not run in heuristic mode")
    )

    image = np.zeros((32, 32, 3), dtype=np.uint8)
    result = tuner.suggest_params(image, "Edges")

    assert result.params["threshold1"] == 25
    assert result.params["threshold2"] == 90
    assert result.params["aperture_size"] == 7
    assert result.confidence == 0.25
    assert any("частично" in warning for warning in result.warnings)
    assert any("ниже порога" in warning for warning in result.warnings)


def test_prompt_getters_prefer_saved_custom_prompts(monkeypatch):
    def _fake_load_custom_prompt(key: str, **_kwargs) -> str:
        return f"custom:{key}"

    monkeypatch.setattr(
        "llm.core.prompts.cv_prompts_config.load_custom_prompt",
        _fake_load_custom_prompt,
    )

    assert get_system_prompt() == "custom:system"
    assert get_algorithm_selector_prompt() == "custom:algorithm_selector"
    assert get_combined_system_prompt() == "custom:combined"


def test_visual_algorithm_prompts_explicitly_describe_output_mode_selection():
    context = get_algorithm_context("Edges")
    combined_prompt = build_combined_prompt(
        {
            "dimensions": {"width": 32, "height": 32},
            "histogram": {"mean": 120, "std": 40, "median": 128},
            "colors": {"dominant": [], "variance": 0, "saturation_mean": 0, "brightness_mean": 120},
            "edges": {"density": 0.15, "strength_mean": 45},
            "characteristics": {
                "high_contrast": True,
                "low_light": False,
                "colorful": False,
                "noisy": False,
            },
        }
    )

    assert "output_mode" in context
    assert "cutout" in context
    assert "output_mode" in combined_prompt
    assert "grayscale" in combined_prompt


def test_text_ocr_prompt_requires_language_param():
    context = get_algorithm_context("Text / OCR")

    assert "language" in context
    assert "REQUIRED" in context
    assert '"auto"' in context


def test_auto_tune_config_roundtrip_preserves_full_image_context_flag():
    config = AutoTuneConfig()
    config.llm.include_full_image_context = False

    restored = AutoTuneConfig.from_dict(config.to_dict())

    assert restored.llm.include_full_image_context is False


def test_auto_tuner_uses_request_image_for_llm_but_keeps_roi_analysis():
    class _DummyProvider:
        def __init__(self):
            self.image_shape = None
            self.analysis_dims = None
            self.heuristic_result = "not-called"

        def is_available(self):
            return True

        def suggest_params_sync(
            self,
            image,
            algorithm,
            analysis,
            heuristic_result=None,
            user_goal=None,
            progress_callback=None,
            cancel_requested=None,
        ):
            self.image_shape = tuple(image.shape)
            self.analysis_dims = (analysis.width, analysis.height)
            self.heuristic_result = heuristic_result
            return HeuristicResult(
                params={"threshold1": 10, "threshold2": 20},
                confidence=0.8,
                explanation="provider",
            )

    config = AutoTuneConfig()
    config.mode = type(config.mode).LLM_ONLY
    config.llm.enabled = True
    config.llm.cache_results = False

    tuner = AutoTuner(config)
    tuner._heuristics = {"Edges": _DummyEdgesHeuristic()}

    provider = _DummyProvider()
    tuner._get_llm_provider = lambda: provider

    roi = np.zeros((20, 30, 3), dtype=np.uint8)
    request_image = np.zeros((80, 120, 3), dtype=np.uint8)

    result = tuner.suggest_params(roi, "Edges", request_image=request_image)

    assert provider.image_shape == request_image.shape
    assert provider.analysis_dims == (30, 20)
    assert provider.heuristic_result is None
    assert result.params["threshold1"] == 10
