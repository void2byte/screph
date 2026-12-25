import pytest

from ide_interaction.codegen.editor_host import (
    MonacoEditorConfiguration,
    MonacoLanguageServiceRegistry,
    MonacoLanguageServiceUnavailableError,
)
from ide_interaction.codegen.settings import EditorSettings


def test_monaco_editor_configuration_builds_typed_frontend_payload():
    configuration = MonacoEditorConfiguration(
        theme="hc-black",
        font_size=16,
        tab_size=2,
        insert_spaces=False,
        word_wrap="bounded",
        minimap_enabled=True,
        render_whitespace="all",
        bracket_pair_colorization=False,
    )

    assert configuration.to_payload() == {
        "theme": "hc-black",
        "fontSize": 16,
        "tabSize": 2,
        "insertSpaces": False,
        "wordWrap": "bounded",
        "minimapEnabled": True,
        "renderWhitespace": "all",
        "bracketPairColorization": False,
        "readOnly": False,
    }


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"theme": "legacy"}, "Unsupported Monaco theme"),
        ({"font_size": 9}, "font_size"),
        ({"tab_size": 0}, "tab_size"),
        ({"word_wrap": "legacy"}, "word_wrap"),
        ({"render_whitespace": "legacy"}, "render_whitespace"),
    ],
)
def test_monaco_editor_configuration_rejects_invalid_values(overrides, message):
    with pytest.raises(ValueError, match=message):
        MonacoEditorConfiguration(**overrides)


def test_language_service_registry_exposes_embedded_workers():
    registry = MonacoLanguageServiceRegistry()

    capability = registry.require(language="typescript", feature="diagnostics")

    assert capability.capability_id == "monaco.typescript.worker"
    assert capability.mode == "embedded_worker"


def test_language_service_registry_fails_closed_for_python_completion():
    registry = MonacoLanguageServiceRegistry()

    with pytest.raises(
        MonacoLanguageServiceUnavailableError,
        match="python/completion",
    ):
        registry.require(language="python", feature="completion")

    syntax = registry.require(
        language="python",
        feature="syntax_highlighting",
    )
    assert syntax.mode == "syntax_only"
    assert "No Python language-service provider" in syntax.reason


def test_language_service_registry_reports_external_lsp_as_unavailable():
    registry = MonacoLanguageServiceRegistry()

    unavailable = next(
        capability
        for capability in registry.capabilities()
        if capability.capability_id == "screph.external_lsp"
    )

    assert unavailable.mode == "unavailable"
    assert unavailable.languages == ("*",)
    assert "not configured" in unavailable.reason


def test_codegen_editor_settings_reject_invalid_and_legacy_values():
    with pytest.raises(ValueError, match="theme_mode"):
        EditorSettings(theme_mode="system")
    with pytest.raises(ValueError, match="insert_spaces"):
        EditorSettings(insert_spaces="true")
    with pytest.raises(ValueError, match="font_size"):
        EditorSettings(font_size=64)
