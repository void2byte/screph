from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from ..models import PipelineSpec


CONVERSION_REPORT_SCHEMA_VERSION = "0.2.0"


class ConversionCategory(str, Enum):
    LOSSLESS = "lossless"
    LOWERED = "lowered"
    LOSSY = "lossy"
    UNSUPPORTED = "unsupported"


class ConversionTarget(str, Enum):
    GRAPH = "graph"
    FIELD = "field"
    NODE = "node"
    EDGE = "edge"


_CATEGORY_RANK = {
    ConversionCategory.LOSSLESS: 0,
    ConversionCategory.LOWERED: 1,
    ConversionCategory.LOSSY: 2,
    ConversionCategory.UNSUPPORTED: 3,
}


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                str(key): _freeze(item)
                for key, item in sorted(
                    value.items(),
                    key=lambda entry: str(entry[0]),
                )
            }
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    return value


def _normalized_ids(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            str(item or "").strip()
            for item in tuple(values or ())
            if str(item or "").strip()
        )
    )


@dataclass(frozen=True)
class ConversionDiagnostic:
    code: str
    message: str
    category: ConversionCategory
    severity: str = "blocker"
    target: ConversionTarget = ConversionTarget.GRAPH
    field_path: str = ""
    node_ids: tuple[str, ...] = ()
    edge_ids: tuple[str, ...] = ()
    recommended_action: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        code = str(self.code or "").strip()
        message = str(self.message or "").strip()
        severity = str(self.severity or "").strip().lower()
        if not code or not message:
            raise ValueError("Conversion diagnostic requires code and message.")
        if severity not in {"blocker", "warning", "note"}:
            raise ValueError(f"Unknown conversion diagnostic severity: {severity!r}.")
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "message", message)
        object.__setattr__(self, "category", ConversionCategory(self.category))
        object.__setattr__(self, "severity", severity)
        object.__setattr__(self, "target", ConversionTarget(self.target))
        object.__setattr__(self, "field_path", str(self.field_path or "").strip())
        object.__setattr__(self, "node_ids", _normalized_ids(self.node_ids))
        object.__setattr__(self, "edge_ids", _normalized_ids(self.edge_ids))
        object.__setattr__(
            self,
            "recommended_action",
            str(self.recommended_action or "").strip(),
        )
        object.__setattr__(self, "details", _freeze(dict(self.details or {})))

    def to_data(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "category": self.category.value,
            "severity": self.severity,
            "target": self.target.value,
            "field_path": self.field_path,
            "node_ids": list(self.node_ids),
            "edge_ids": list(self.edge_ids),
            "recommended_action": self.recommended_action,
            "details": _plain(self.details),
        }


def dominant_conversion_category(
    diagnostics: tuple[ConversionDiagnostic, ...] | list[ConversionDiagnostic],
    *,
    default: ConversionCategory = ConversionCategory.LOSSLESS,
) -> ConversionCategory:
    normalized = tuple(diagnostics or ())
    if not normalized:
        return ConversionCategory(default)
    result = ConversionCategory.LOSSLESS
    for diagnostic in normalized:
        candidate = ConversionCategory(diagnostic.category)
        if _CATEGORY_RANK[candidate] > _CATEGORY_RANK[result]:
            result = candidate
    return result


@dataclass(frozen=True)
class ConversionReport:
    category: ConversionCategory
    spec: PipelineSpec | None = None
    diagnostics: tuple[ConversionDiagnostic, ...] = ()
    source_valid: bool = True
    recommended_action: str = ""
    source_spec_id: str = ""
    source_semantic_digest: str = ""
    compiled_plan_digest: str = ""
    target_semantic_digest: str = ""
    source_projection_digest: str = ""
    roundtrip_projection_digest: str = ""
    parity_proven: bool = False
    schema_version: str = CONVERSION_REPORT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "category", ConversionCategory(self.category))
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics or ()))
        object.__setattr__(self, "source_valid", bool(self.source_valid))
        for field_name in (
            "recommended_action",
            "source_spec_id",
            "source_semantic_digest",
            "compiled_plan_digest",
            "target_semantic_digest",
            "source_projection_digest",
            "roundtrip_projection_digest",
            "schema_version",
        ):
            object.__setattr__(
                self,
                field_name,
                str(getattr(self, field_name) or "").strip(),
            )
        object.__setattr__(self, "parity_proven", bool(self.parity_proven))

    @property
    def compatible(self) -> bool:
        return bool(
            self.spec is not None
            and self.category
            in {ConversionCategory.LOSSLESS, ConversionCategory.LOWERED}
        )

    @property
    def requires_confirmation(self) -> bool:
        return bool(
            self.compatible
            and self.category is ConversionCategory.LOWERED
        )

    @property
    def can_apply_automatically(self) -> bool:
        return bool(
            self.compatible
            and self.category is ConversionCategory.LOSSLESS
        )

    @property
    def issues(self) -> list[str]:
        return [
            item.message
            for item in self.diagnostics
            if item.severity == "blocker"
        ]

    @property
    def warnings(self) -> list[str]:
        return [
            item.message
            for item in self.diagnostics
            if item.severity == "warning"
        ]

    @property
    def notes(self) -> list[str]:
        return [
            item.message
            for item in self.diagnostics
            if item.severity == "note"
        ]

    def to_data(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "category": self.category.value,
            "compatible": self.compatible,
            "requires_confirmation": self.requires_confirmation,
            "can_apply_automatically": self.can_apply_automatically,
            "source_valid": self.source_valid,
            "recommended_action": self.recommended_action,
            "source_spec_id": self.source_spec_id,
            "source_semantic_digest": self.source_semantic_digest,
            "compiled_plan_digest": self.compiled_plan_digest,
            "target_semantic_digest": self.target_semantic_digest,
            "source_projection_digest": self.source_projection_digest,
            "roundtrip_projection_digest": self.roundtrip_projection_digest,
            "parity_proven": self.parity_proven,
            "diagnostics": [item.to_data() for item in self.diagnostics],
        }
