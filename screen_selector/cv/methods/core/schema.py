from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


@dataclass(frozen=True)
class Choice:
    value: Any
    label: str


@dataclass(frozen=True)
class ParamDef:
    name: str
    label: str
    kind: str
    default: Any
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    step: Optional[float] = None
    choices: Tuple[Choice, ...] = ()
    help: str = ""
    decimals: Optional[int] = None
    suffix: str = ""
    special_value_text: str = ""
    value_rule: str = ""
    scrub_scale: str = ""
    log_floor: Optional[float] = None


@dataclass(frozen=True)
class StepDefinition:
    type: str
    title: str
    params: Tuple[ParamDef, ...] = ()
    default_params: Dict[str, Any] = field(default_factory=dict)
    changes_geometry: bool = False
