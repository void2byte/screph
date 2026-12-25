"""Typed CV method suggestion and comparison use case."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence
from screph_process.messages import translate


class MethodCatalog(Protocol):
    def normalize_mode(self, value: object) -> str: ...

    def pipeline_methods(self, *, cv_mode: str) -> Sequence[object]: ...

    def compatible_methods(
        self, previous_step_type: str, *, cv_mode: str
    ) -> Sequence[object]: ...

    def resolve(self, identifier: str, *, cv_mode: str) -> object | None: ...


class MethodAdvisoryError(ValueError):
    def __init__(
        self, code: str, message: str, *, details: Mapping[str, Any] | None = None
    ):
        super().__init__(message)
        self.code = str(code)
        self.details = dict(details or {})


@dataclass(frozen=True)
class MethodSuggestionRequest:
    query: str = ""
    output_kind: str = ""
    family: str = ""
    previous_step_type: str = ""
    cv_mode: object = "general"
    limit: int = 8


@dataclass(frozen=True)
class MethodSuggestionResult:
    cv_mode: str
    request: MethodSuggestionRequest
    suggestions: tuple[dict[str, Any], ...]
    candidate_count: int
    method_count: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "filters": {
                "query": self.request.query,
                "output_kind": self.request.output_kind,
                "family": self.request.family,
                "previous_step_type": self.request.previous_step_type,
                "cv_mode": self.cv_mode,
                "limit": self.request.limit,
            },
            "suggestions": [dict(item) for item in self.suggestions],
            "context_summary": {
                "candidate_count": self.candidate_count,
                "returned_count": len(self.suggestions),
                "method_count": self.method_count,
            },
        }


@dataclass(frozen=True)
class MethodComparisonRequest:
    identifiers: tuple[str, ...]
    cv_mode: object = "general"


@dataclass(frozen=True)
class MethodComparisonResult:
    methods: tuple[dict[str, Any], ...]

    def to_payload(self) -> dict[str, Any]:
        rows = [dict(item) for item in self.methods]
        return {
            "methods": rows,
            "comparison": _method_comparison_matrix(rows),
            "context_summary": {
                "requested_count": len(self.methods),
                "resolved_count": len(rows),
                "shared_output_kinds": sorted(
                    set(rows[0]["output_kinds"]).intersection(
                        *[set(row["output_kinds"]) for row in rows[1:]]
                    )
                ),
                "shared_input_kinds": sorted(
                    set(rows[0]["input_kinds"]).intersection(
                        *[set(row["input_kinds"]) for row in rows[1:]]
                    )
                ),
            },
        }


class CVMethodAdvisory:
    def __init__(self, catalog: MethodCatalog) -> None:
        self._catalog = catalog

    def suggest(self, request: MethodSuggestionRequest) -> MethodSuggestionResult:
        try:
            cv_mode = self._catalog.normalize_mode(request.cv_mode)
        except Exception as exc:
            raise MethodAdvisoryError(
                "agent.cv.mode_context_invalid",
                f"CV method suggestion cv_mode is invalid: {exc}",
                details={"cv_mode": request.cv_mode},
            ) from exc

        methods = (
            self._catalog.compatible_methods(
                request.previous_step_type, cv_mode=cv_mode
            )
            if request.previous_step_type
            else self._catalog.pipeline_methods(cv_mode=cv_mode)
        )
        candidates: list[dict[str, Any]] = []
        for method in methods:
            descriptor = method.get_descriptor()
            row = _method_descriptor_row(descriptor)
            score, reasons = _score_method_suggestion(
                row,
                query=request.query,
                desired_output=request.output_kind,
                family=request.family,
                previous_step_type=request.previous_step_type,
            )
            if score <= 0:
                continue
            row["score"] = score
            row["reasons"] = reasons
            candidates.append(row)
        candidates.sort(
            key=lambda item: (
                -int(item.get("score") or 0),
                str(item.get("display_name") or item.get("step_type") or ""),
            )
        )
        return MethodSuggestionResult(
            cv_mode=cv_mode,
            request=request,
            suggestions=tuple(candidates[: request.limit]),
            candidate_count=len(candidates),
            method_count=len(methods),
        )

    def compare(self, request: MethodComparisonRequest) -> MethodComparisonResult:
        if len(request.identifiers) < 2:
            raise MethodAdvisoryError(
                "agent.cv.compare_methods_missing",
                translate(
                    "AgentMessages",
                    "CV method comparison требует минимум два method/step identifiers.",
                ),
            )
        try:
            cv_mode = self._catalog.normalize_mode(request.cv_mode)
        except Exception as exc:
            raise MethodAdvisoryError(
                "agent.cv.mode_context_invalid",
                f"CV method comparison cv_mode is invalid: {exc}",
                details={"cv_mode": request.cv_mode},
            ) from exc

        rows: list[dict[str, Any]] = []
        missing: list[str] = []
        for token in request.identifiers:
            method = self._catalog.resolve(token, cv_mode=cv_mode)
            if method is None:
                missing.append(token)
            else:
                rows.append(_method_descriptor_row(method.get_descriptor()))
        if missing:
            raise MethodAdvisoryError(
                "agent.cv.compare_methods_unknown",
                translate("AgentMessages", "Неизвестные CV methods для сравнения."),
                details={"missing": missing},
            )
        if len(rows) < 2:
            raise MethodAdvisoryError(
                "agent.cv.compare_methods_not_enough_resolved",
                translate("AgentMessages", "После resolution осталось меньше двух CV methods."),
                details={"requested": list(request.identifiers)},
            )
        return MethodComparisonResult(methods=tuple(rows))


def clamp_limit(value: object, *, default: int = 8, maximum: int = 24) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(parsed, maximum))


def _method_comparison_matrix(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "step_types": [str(row.get("step_type") or "") for row in rows],
        "families": {
            str(row.get("step_type") or ""): row.get("family") for row in rows
        },
        "outputs": {
            str(row.get("step_type") or ""): list(row.get("output_kinds") or [])
            for row in rows
        },
        "inputs": {
            str(row.get("step_type") or ""): list(row.get("input_kinds") or [])
            for row in rows
        },
        "pipeline_only": {
            str(row.get("step_type") or ""): bool(row.get("pipeline_only"))
            for row in rows
        },
        "terminal_in_pipeline": {
            str(row.get("step_type") or ""): bool(row.get("terminal_in_pipeline"))
            for row in rows
        },
        "changes_geometry": {
            str(row.get("step_type") or ""): bool(row.get("changes_geometry"))
            for row in rows
        },
    }


def _method_descriptor_row(descriptor: object) -> dict[str, Any]:
    input_kinds = getattr(descriptor, "input_kinds", None)
    output_kinds = getattr(descriptor, "output_kinds", None)
    family = getattr(descriptor, "family", "")
    return {
        "name": str(getattr(descriptor, "name", "") or ""),
        "display_name": str(getattr(descriptor, "display_name", "") or ""),
        "step_type": str(getattr(descriptor, "step_type", "") or ""),
        "category": str(getattr(descriptor, "category", "") or ""),
        "family": str(getattr(family, "value", family) or ""),
        "input_kinds": list(input_kinds()) if callable(input_kinds) else [],
        "output_kinds": list(output_kinds()) if callable(output_kinds) else [],
        "supports_ui": bool(getattr(descriptor, "supports_ui", False)),
        "supports_pipeline": bool(getattr(descriptor, "supports_pipeline", False)),
        "supports_point_prompt": bool(
            getattr(descriptor, "supports_point_prompt", False)
        ),
        "pipeline_only": bool(getattr(descriptor, "pipeline_only", False)),
        "terminal_in_pipeline": bool(
            getattr(descriptor, "terminal_in_pipeline", False)
        ),
        "changes_geometry": bool(getattr(descriptor, "changes_geometry", False)),
    }


def _score_method_suggestion(
    row: Mapping[str, Any],
    *,
    query: str,
    desired_output: str,
    family: str,
    previous_step_type: str,
) -> tuple[int, list[str]]:
    score = 10
    reasons: list[str] = []
    haystack = " ".join(
        [
            str(row.get("name") or ""),
            str(row.get("display_name") or ""),
            str(row.get("step_type") or ""),
            str(row.get("category") or ""),
            str(row.get("family") or ""),
            " ".join(str(item) for item in list(row.get("input_kinds") or [])),
            " ".join(str(item) for item in list(row.get("output_kinds") or [])),
        ]
    ).lower()
    if query:
        if query not in haystack:
            return 0, []
        score += 60
        reasons.append("query_match")
    if desired_output:
        outputs = {str(item).lower() for item in list(row.get("output_kinds") or [])}
        if desired_output not in outputs:
            return 0, []
        score += 40
        reasons.append("output_match")
    if family:
        if family != str(row.get("family") or "").lower():
            return 0, []
        score += 30
        reasons.append("family_match")
    if previous_step_type:
        score += 20
        reasons.append("compatible_after_previous")
    if bool(row.get("terminal_in_pipeline")):
        score -= 5
        reasons.append("terminal")
    if bool(row.get("changes_geometry")):
        score -= 3
        reasons.append("changes_geometry")
    return max(score, 1), reasons or ["registry_candidate"]
