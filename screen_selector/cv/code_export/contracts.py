"""Frozen, data-only boundary between CV compilation and project producers."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping

CODE_SCHEMA_VERSION = "2.0.0"
GENERATOR_VERSION = "screph.cv.python.2"
MAX_OPERATIONS = 128
MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_NATIVE_DEPENDENCY_BYTES = 48 * 1024 * 1024


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


@dataclass(frozen=True, slots=True)
class CVCodeIssue:
    code: str
    message: str
    subject_id: str = ""
    node_id: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "subject_id": self.subject_id, "node_id": self.node_id}


class CVCodeError(ValueError):
    def __init__(self, code: str, message: str, *, subject_id: str = "", node_id: str = ""):
        super().__init__(message)
        self.issue = CVCodeIssue(code, message, subject_id, node_id)


@dataclass(frozen=True, slots=True)
class CVCodeSubject:
    subject_id: str
    config_bytes: bytes
    source_binding_bytes: bytes
    recipe_bytes: bytes = b"{}"
    draft: bool = False

    @property
    def config(self) -> dict[str, Any]:
        return json.loads(self.config_bytes)

    @property
    def source_binding(self) -> dict[str, Any]:
        return json.loads(self.source_binding_bytes)

    @property
    def recipe(self) -> dict[str, Any]:
        return json.loads(self.recipe_bytes)

    @property
    def package_name(self) -> str:
        return "cv_" + digest(self.subject_id.encode("utf-8"))[:16]


@dataclass(frozen=True, slots=True)
class CVPortablePlan:
    subject: CVCodeSubject
    payload_bytes: bytes
    # The reference is deliberately the existing compiled runtime contract.
    runtime_plan: Any = field(default=None, repr=False, compare=False)
    runtime_spec: Any = field(default=None, repr=False, compare=False)

    @property
    def payload(self) -> dict[str, Any]:
        return json.loads(self.payload_bytes)

    @property
    def plan_digest(self) -> str:
        return digest(self.payload_bytes)


@dataclass(frozen=True, slots=True)
class CVCodeBundle:
    subject_id: str
    files: Mapping[str, bytes] = field(default_factory=dict)
    manifest: Mapping[str, Any] = field(default_factory=dict)
    requirements: tuple[str, ...] = ()
    issues: tuple[CVCodeIssue, ...] = ()

    @property
    def ready(self) -> bool:
        return not self.issues and bool(self.files)

    @property
    def preview_text(self) -> str:
        return self.files.get("pipeline.py", b"").decode("utf-8")


def capture_subject(subject_id: str, config: Mapping[str, Any], *, source_binding: Mapping[str, Any],
                    recipe: Any = None, draft: bool = False) -> CVCodeSubject:
    if not isinstance(subject_id, str) or not subject_id.strip() or len(subject_id) > 512:
        raise CVCodeError("invalid_subject", "A stable CV subject ID is required.")
    if not isinstance(config, Mapping) or not isinstance(source_binding, Mapping):
        raise CVCodeError("invalid_subject", "Config and source binding must be objects.", subject_id=subject_id)
    if recipe is None:
        recipe = config.get("execution_recipe_graph") or {}
    if hasattr(recipe, "to_dict"):
        recipe = recipe.to_dict()
    if not isinstance(recipe, Mapping):
        raise CVCodeError("invalid_recipe", "Execution recipe must be an object.", subject_id=subject_id)
    try:
        return CVCodeSubject(subject_id.strip(), canonical_bytes(dict(config)), canonical_bytes(dict(source_binding)),
                             canonical_bytes(dict(recipe)), bool(draft))
    except (TypeError, ValueError) as exc:
        raise CVCodeError("invalid_subject", f"CV subject contains non-portable data: {exc}", subject_id=subject_id) from exc
