from settings_core.stores import MISSING, get_nested
from settings_modules.settings_registry import (
    build_settings_registry,
    provider_defaults,
)

from llm.core.prompts.cv_prompt_settings_service import (
    CVPromptEditorViewModel,
    CVPromptSettingsService,
)
from llm.core.prompts.cv_prompts_config import (
    load_custom_prompt,
)
from llm.core.prompts.algorithm_selector import get_algorithm_selector_prompt
from llm.core.prompts.combined_selector import get_combined_system_prompt
from llm.core.prompts.cv_expert import get_system_prompt
from settings_core.issues import get_settings_issue_reporter


class _FakeSettingsManager:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, expected_type=None):
        del expected_type
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def test_cv_prompt_settings_service_loads_saves_and_resets(monkeypatch):
    loaded = {
        "system": "sys",
        "algorithm_selector": "algo",
        "combined": "combo",
        "algorithm_contexts": "{}",
    }
    saved = {}

    monkeypatch.setattr(
        "llm.core.prompts.cv_prompt_settings_service.load_custom_prompt",
        lambda key, settings_manager=None: loaded[key],
    )
    monkeypatch.setattr(
        "llm.core.prompts.cv_prompt_settings_service.save_custom_prompt",
        lambda key, value, settings_manager=None: saved.__setitem__(key, value) or True,
    )
    monkeypatch.setattr(
        "llm.core.prompts.cv_prompt_settings_service.reset_all_prompts",
        lambda settings_manager=None: {
            "system": "default-system",
            "algorithm_selector": "default-selector",
            "combined": "default-combined",
            "algorithm_contexts": "default-contexts",
        },
    )
    monkeypatch.setattr(
        "llm.core.prompts.cv_prompt_settings_service.is_prompt_modified",
        lambda key, settings_manager=None: key in {"system", "combined"},
    )

    service = CVPromptSettingsService(_FakeSettingsManager())
    view_model = service.load()

    assert view_model == CVPromptEditorViewModel(
        system="sys",
        algorithm_selector="algo",
        combined="combo",
        algorithm_contexts="{}",
    )

    service.save(
        CVPromptEditorViewModel(
            system="saved-system",
            algorithm_selector="saved-selector",
            combined="saved-combined",
            algorithm_contexts="saved-contexts",
        )
    )
    reset_view_model = service.reset_to_defaults()

    assert saved == {
        "system": "saved-system",
        "algorithm_selector": "saved-selector",
        "combined": "saved-combined",
        "algorithm_contexts": "saved-contexts",
    }
    assert reset_view_model.system == "default-system"
    assert service.modified_keys() == ("system", "combined")


def test_cv_prompt_settings_service_raises_when_save_fails(monkeypatch):
    monkeypatch.setattr(
        "llm.core.prompts.cv_prompt_settings_service.save_custom_prompt",
        lambda *_args, **_kwargs: False,
    )

    service = CVPromptSettingsService(_FakeSettingsManager())

    try:
        service.save(
            CVPromptEditorViewModel(
                system="a",
                algorithm_selector="b",
                combined="c",
                algorithm_contexts="d",
            )
        )
    except RuntimeError as exc:
        assert "system" in str(exc)
    else:
        raise AssertionError("Expected prompt save failure to raise RuntimeError")


def test_cv_prompts_config_uses_explicit_settings_backend():
    backend = _FakeSettingsManager()
    backend.values["cv.prompts.system"] = "custom-system"

    assert load_custom_prompt("system", settings_manager=backend) == "custom-system"


def test_prompt_getters_accept_explicit_settings_backend():
    backend = _FakeSettingsManager()
    backend.values["cv.prompts.system"] = "custom-system"
    backend.values["cv.prompts.algorithm_selector"] = "custom-selector"
    backend.values["cv.prompts.combined"] = "custom-combined"

    assert get_system_prompt(settings_manager=backend) == "custom-system"
    assert (
        get_algorithm_selector_prompt(settings_manager=backend)
        == "custom-selector"
    )
    assert get_combined_system_prompt(settings_manager=backend) == "custom-combined"


def test_cv_prompts_config_reports_missing_backend_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    try:
        assert isinstance(load_custom_prompt("system"), str)
        assert any(
            issue.key == "cv.prompts.settings_backend_missing"
            and issue.reason == "settings_backend_missing"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()


def test_cv_prompts_config_rejects_unknown_prompt_keys():
    try:
        load_custom_prompt("unit_unknown_prompt", settings_manager=_FakeSettingsManager())
    except ValueError as exc:
        assert "unit_unknown_prompt" in str(exc)
    else:
        raise AssertionError("Unknown CV prompt key should fail explicitly")


def test_cv_prompt_keys_are_declared_in_cv_provider_defaults():
    registry = build_settings_registry()
    defaults = provider_defaults(registry)

    assert registry.get("cv.prompts.system") is not None
    assert registry.get("cv.prompts.algorithm_selector") is not None
    assert registry.get("cv.prompts.combined") is not None
    assert registry.get("cv.prompts.algorithm_contexts") is not None
    assert get_nested(defaults, "cv.prompts.system", MISSING) is None
    assert get_nested(defaults, "cv.prompts.algorithm_selector", MISSING) is None
    assert get_nested(defaults, "cv.prompts.combined", MISSING) is None
    assert get_nested(defaults, "cv.prompts.algorithm_contexts", MISSING) is None
