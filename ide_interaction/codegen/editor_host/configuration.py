from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


_MONACO_THEMES = frozenset({"vs", "vs-dark", "hc-black", "hc-light"})
_WORD_WRAP_MODES = frozenset({"off", "on", "wordWrapColumn", "bounded"})
_RENDER_WHITESPACE_MODES = frozenset(
    {"none", "boundary", "selection", "trailing", "all"}
)
MONACO_EDITOR_CONTRACT_VERSION = 7
MONACO_EMBEDDED_LANGUAGE_WORKERS = frozenset(
    {
        "javascript",
        "typescript",
        "json",
        "css",
        "scss",
        "less",
        "html",
        "handlebars",
        "razor",
    }
)


@dataclass(frozen=True)
class MonacoEditorConfiguration:
    theme: str = "vs-dark"
    font_size: int = 13
    tab_size: int = 4
    insert_spaces: bool = True
    word_wrap: str = "off"
    minimap_enabled: bool = False
    render_whitespace: str = "selection"
    bracket_pair_colorization: bool = True
    read_only: bool = False

    def __post_init__(self) -> None:
        if self.theme not in _MONACO_THEMES:
            raise ValueError(f"Unsupported Monaco theme: {self.theme}")
        if not 10 <= int(self.font_size) <= 32:
            raise ValueError("Monaco font_size must be in [10, 32].")
        if not 1 <= int(self.tab_size) <= 8:
            raise ValueError("Monaco tab_size must be in [1, 8].")
        if self.word_wrap not in _WORD_WRAP_MODES:
            raise ValueError(f"Unsupported Monaco word_wrap: {self.word_wrap}")
        if self.render_whitespace not in _RENDER_WHITESPACE_MODES:
            raise ValueError(
                "Unsupported Monaco render_whitespace: "
                f"{self.render_whitespace}"
            )
        if type(self.read_only) is not bool:
            raise ValueError("Monaco read_only must be a boolean.")

    def to_payload(self) -> dict[str, Any]:
        return {
            "theme": self.theme,
            "fontSize": int(self.font_size),
            "tabSize": int(self.tab_size),
            "insertSpaces": bool(self.insert_spaces),
            "wordWrap": self.word_wrap,
            "minimapEnabled": bool(self.minimap_enabled),
            "renderWhitespace": self.render_whitespace,
            "bracketPairColorization": bool(self.bracket_pair_colorization),
            "readOnly": self.read_only,
        }


@dataclass(frozen=True)
class MonacoLanguageServiceCapability:
    capability_id: str
    languages: tuple[str, ...]
    mode: str
    provider: str
    features: tuple[str, ...]
    reason: str = ""

    def to_payload(self) -> dict[str, Any]:
        return {
            "capabilityId": self.capability_id,
            "languages": list(self.languages),
            "mode": self.mode,
            "provider": self.provider,
            "features": list(self.features),
            "reason": self.reason,
        }


class MonacoLanguageServiceUnavailableError(RuntimeError):
    pass


class ExternalLanguageServiceProvider(Protocol):
    @property
    def capability(self) -> MonacoLanguageServiceCapability: ...


def bundled_language_service_capabilities() -> tuple[
    MonacoLanguageServiceCapability, ...
]:
    return (
        MonacoLanguageServiceCapability(
            capability_id="monaco.typescript.worker",
            languages=("javascript", "typescript"),
            mode="embedded_worker",
            provider="monaco-editor",
            features=(
                "completion",
                "diagnostics",
                "hover",
                "definitions",
                "formatting",
            ),
        ),
        MonacoLanguageServiceCapability(
            capability_id="monaco.json.worker",
            languages=("json",),
            mode="embedded_worker",
            provider="monaco-editor",
            features=("completion", "diagnostics", "hover", "formatting"),
        ),
        MonacoLanguageServiceCapability(
            capability_id="monaco.css.worker",
            languages=("css", "scss", "less"),
            mode="embedded_worker",
            provider="monaco-editor",
            features=("completion", "diagnostics", "hover", "formatting"),
        ),
        MonacoLanguageServiceCapability(
            capability_id="monaco.html.worker",
            languages=("html", "handlebars", "razor"),
            mode="embedded_worker",
            provider="monaco-editor",
            features=("completion", "diagnostics", "hover", "formatting"),
        ),
        MonacoLanguageServiceCapability(
            capability_id="monaco.syntax.python",
            languages=("python",),
            mode="syntax_only",
            provider="monaco-editor",
            features=("syntax_highlighting", "bracket_matching"),
            reason="No Python language-service provider is configured.",
        ),
        MonacoLanguageServiceCapability(
            capability_id="screph.external_lsp",
            languages=("*",),
            mode="unavailable",
            provider="",
            features=(),
            reason="External LSP transport is not configured.",
        ),
    )


class MonacoLanguageServiceRegistry:
    """Capability registry; absent external providers remain explicitly unavailable."""

    def __init__(
        self,
        *,
        external_providers: tuple[ExternalLanguageServiceProvider, ...] = (),
    ) -> None:
        bundled = list(bundled_language_service_capabilities())
        external = [provider.capability for provider in external_providers]
        if external:
            external_languages = {
                language
                for capability in external
                if capability.mode == "external_lsp"
                for language in capability.languages
            }
            bundled = [
                item
                for item in bundled
                if item.capability_id != "screph.external_lsp"
                and not (
                    item.mode == "syntax_only"
                    and (
                        "*" in external_languages
                        or bool(set(item.languages).intersection(external_languages))
                    )
                )
            ]
        self._capabilities = tuple([*bundled, *external])

    def capabilities(self) -> tuple[MonacoLanguageServiceCapability, ...]:
        return self._capabilities

    def require(
        self,
        *,
        language: str,
        feature: str,
    ) -> MonacoLanguageServiceCapability:
        language_id = str(language or "").strip().lower()
        feature_id = str(feature or "").strip()
        for capability in self._capabilities:
            if (
                language_id not in capability.languages
                and "*" not in capability.languages
            ):
                continue
            if feature_id in capability.features:
                return capability
        raise MonacoLanguageServiceUnavailableError(
            f"Language service feature is unavailable: {language_id}/{feature_id}"
        )


__all__ = [
    "ExternalLanguageServiceProvider",
    "MONACO_EDITOR_CONTRACT_VERSION",
    "MONACO_EMBEDDED_LANGUAGE_WORKERS",
    "MonacoEditorConfiguration",
    "MonacoLanguageServiceCapability",
    "MonacoLanguageServiceRegistry",
    "MonacoLanguageServiceUnavailableError",
    "bundled_language_service_capabilities",
]
