"""
Registry of CV methods.
"""

from .composition import configure_default_method_registry

configure_default_method_registry()

from .core.base import BaseCVMethod
from .core.registry import get_all_methods, get_method, get_method_by_step_type
from .core.types import CVIssue, CVResult, CVResultStatus

__all__ = [
    "BaseCVMethod",
    "CVIssue",
    "CVResult",
    "CVResultStatus",
    "get_method",
    "get_method_by_step_type",
    "get_all_methods",
]
