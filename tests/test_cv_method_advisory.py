from __future__ import annotations

from dataclasses import dataclass

import pytest

from ai_agent.application.cv_method_advisory import (
    CVMethodAdvisory,
    MethodAdvisoryError,
    MethodComparisonRequest,
    MethodSuggestionRequest,
)


@dataclass(frozen=True)
class _Family:
    value: str


class _Descriptor:
    def __init__(
        self,
        name: str,
        step_type: str,
        *,
        outputs: tuple[str, ...],
        family: str = "analysis",
    ) -> None:
        self.name = name
        self.display_name = name
        self.step_type = step_type
        self.category = "test"
        self.family = _Family(family)
        self.supports_ui = True
        self.supports_pipeline = True
        self.supports_point_prompt = False
        self.pipeline_only = False
        self.terminal_in_pipeline = False
        self.changes_geometry = False
        self._outputs = outputs

    def input_kinds(self) -> tuple[str, ...]:
        return ("image",)

    def output_kinds(self) -> tuple[str, ...]:
        return self._outputs


class _Method:
    def __init__(self, descriptor: _Descriptor) -> None:
        self._descriptor = descriptor

    def get_descriptor(self) -> _Descriptor:
        return self._descriptor


class _Catalog:
    def __init__(self) -> None:
        self.methods = (
            _Method(_Descriptor("Edges", "canny", outputs=("mask", "preview"))),
            _Method(_Descriptor("OCR", "text_ocr", outputs=("text", "preview"))),
        )

    def normalize_mode(self, value: object) -> str:
        if value == "broken":
            raise ValueError("unknown mode")
        return str(value)

    def pipeline_methods(self, *, cv_mode: str):
        return self.methods

    def compatible_methods(self, previous_step_type: str, *, cv_mode: str):
        return self.methods[1:]

    def resolve(self, identifier: str, *, cv_mode: str):
        return next(
            (
                method
                for method in self.methods
                if method.get_descriptor().step_type == identifier
                or method.get_descriptor().name == identifier
            ),
            None,
        )


def test_advisory_filters_and_limits_without_ui_dependencies() -> None:
    result = CVMethodAdvisory(_Catalog()).suggest(
        MethodSuggestionRequest(output_kind="text", cv_mode="general", limit=1)
    )

    assert [row["step_type"] for row in result.suggestions] == ["text_ocr"]
    assert result.to_payload()["context_summary"] == {
        "candidate_count": 1,
        "returned_count": 1,
        "method_count": 2,
    }


def test_advisory_reports_invalid_mode_as_typed_error() -> None:
    with pytest.raises(MethodAdvisoryError) as error:
        CVMethodAdvisory(_Catalog()).suggest(MethodSuggestionRequest(cv_mode="broken"))
    assert error.value.code == "agent.cv.mode_context_invalid"


def test_advisory_reports_unknown_comparison_method() -> None:
    with pytest.raises(MethodAdvisoryError) as error:
        CVMethodAdvisory(_Catalog()).compare(
            MethodComparisonRequest(("canny", "missing"))
        )
    assert error.value.code == "agent.cv.compare_methods_unknown"
    assert error.value.details == {"missing": ["missing"]}


def test_advisory_builds_comparison_matrix() -> None:
    payload = (
        CVMethodAdvisory(_Catalog())
        .compare(MethodComparisonRequest(("canny", "text_ocr")))
        .to_payload()
    )

    assert payload["comparison"]["step_types"] == ["canny", "text_ocr"]
    assert payload["context_summary"]["shared_output_kinds"] == ["preview"]
