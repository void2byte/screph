"""Owned, immutable inputs and authored cases; no widget or run-store authority."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import uuid
from typing import Any, Mapping

import numpy as np

from ..pipeline.models import (
    PipelineSpec, serialize_pipeline_spec, deserialize_pipeline_spec_strict,
)
from ..pipeline.method_graph_ui.models import (
    GraphSpec, serialize_graph_spec, deserialize_graph_spec_strict,
)

MAX_CASES = 8
MAX_INPUTS = 8
MAX_JOBS = 64
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_INPUT_TOTAL_BYTES = 64 * 1024 * 1024
MAX_RESULTS_BYTES = 128 * 1024 * 1024
STUDY_SCHEMA = "screph.cv_variant_study.v1"


def json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(json_bytes(value)).hexdigest()


def _id() -> str:
    return uuid.uuid4().hex


def _object_json(value: Mapping[str, Any]) -> str:
    return json_bytes(dict(value)).decode("utf-8")


@dataclass(frozen=True)
class CVFrozenInput:
    input_id: str
    label: str
    pixels: bytes = field(repr=False)
    shape: tuple[int, ...]
    sha256: str
    provenance_json: str = "{}"

    def __post_init__(self) -> None:
        if not self.input_id or not self.label:
            raise ValueError("Frozen input identity and label are required.")
        if (len(self.shape) not in (2, 3) or any(type(value) is not int or value <= 0 for value in self.shape)
                or (len(self.shape) == 3 and self.shape[2] not in (3, 4))):
            raise ValueError("Frozen input requires grayscale/BGR/BGRA image geometry.")
        if len(self.pixels) != math.prod(self.shape) or len(self.pixels) > MAX_INPUT_BYTES:
            raise ValueError("Frozen input exceeds its byte budget or has invalid geometry.")
        if self.sha256 != self.pixel_digest(self.pixels, self.shape):
            raise ValueError("Frozen input content hash mismatch.")
        if not isinstance(json.loads(self.provenance_json), dict):
            raise ValueError("Frozen input provenance must be an object.")

    @staticmethod
    def pixel_digest(pixels: bytes, shape: tuple[int, ...]) -> str:
        return hashlib.sha256(json_bytes({"shape": shape, "dtype": "uint8"}) + pixels).hexdigest()

    @classmethod
    def freeze(cls, image: np.ndarray, label: str, *, provenance=None, input_id="") -> "CVFrozenInput":
        image = np.asarray(image)
        if image.dtype != np.uint8:
            raise ValueError("Frame lab accepts uint8 inputs; conversion must be explicit.")
        if image.nbytes > MAX_INPUT_BYTES:
            raise ValueError("Frozen input exceeds 16 MiB.")
        pixels = np.ascontiguousarray(image).tobytes()
        return cls(input_id or _id(), str(label), pixels, tuple(image.shape),
                   cls.pixel_digest(pixels, tuple(image.shape)), _object_json(provenance or {}))

    def image(self) -> np.ndarray:
        """A read-only view backed by immutable bytes, never a borrowed source array."""
        return np.frombuffer(self.pixels, dtype=np.uint8).reshape(self.shape)

    @property
    def provenance(self) -> dict[str, Any]:
        return json.loads(self.provenance_json)


@dataclass(frozen=True)
class CVVariantCase:
    case_id: str
    label: str
    linear_json: str
    graph_json: str
    runtime_kind: str = "linear"
    revision: int = 0
    parent_case_id: str = ""
    comment: str = ""
    relationship_json: str = "{}"
    change_json: str = "{}"

    def __post_init__(self) -> None:
        if self.runtime_kind not in {"linear", "graph"}:
            raise ValueError("Unknown variant runtime kind.")
        if not self.case_id or not self.label or self.revision < 0:
            raise ValueError("Invalid variant identity/revision.")
        if len(self.linear_json.encode()) + len(self.graph_json.encode()) > 1024 * 1024:
            raise ValueError("Variant authoring envelope exceeds 1 MiB.")
        self.linear_spec()
        graph = self.graph_spec()
        if self.runtime_kind == "graph" and graph.execution_family != "frame":
            raise ValueError("Variant lab accepts frame graphs only.")

    @classmethod
    def capture(cls, label: str, linear: PipelineSpec, graph: GraphSpec, *,
                runtime_kind="linear", relationship=None, **values) -> "CVVariantCase":
        return cls(case_id=values.pop("case_id", _id()), label=label,
                   linear_json=_object_json(serialize_pipeline_spec(linear)),
                   graph_json=_object_json(serialize_graph_spec(graph)),
                   runtime_kind=runtime_kind, relationship_json=_object_json(relationship or {}), **values)

    def linear_spec(self) -> PipelineSpec:
        return deserialize_pipeline_spec_strict(json.loads(self.linear_json))

    def graph_spec(self) -> GraphSpec:
        return deserialize_graph_spec_strict(json.loads(self.graph_json))

    @property
    def spec_digest(self) -> str:
        from ..pipeline.models import pipeline_spec_semantic_digest
        from ..pipeline.method_graph_ui.models import graph_spec_semantic_digest
        return (pipeline_spec_semantic_digest(self.linear_spec()) if self.runtime_kind == "linear"
                else graph_spec_semantic_digest(self.graph_spec()))

    def duplicate(self, label: str) -> "CVVariantCase":
        return replace(self, case_id=_id(), label=label, parent_case_id=self.case_id, revision=0)


@dataclass(frozen=True)
class CVVariantStudy:
    project_id: str
    study_id: str = field(default_factory=_id)
    title: str = "CV variants"
    revision: int = 0
    inputs: tuple[CVFrozenInput, ...] = ()
    cases: tuple[CVVariantCase, ...] = ()
    baseline_case_id: str = ""
    preferred_case_id: str = ""
    comment: str = ""
    schema_version: str = STUDY_SCHEMA

    def __post_init__(self) -> None:
        if self.schema_version != STUDY_SCHEMA or not self.project_id or not self.study_id:
            raise ValueError("Invalid variant study identity/schema.")
        if self.revision < 0 or len(self.cases) > MAX_CASES or len(self.inputs) > MAX_INPUTS:
            raise ValueError("Variant study exceeds its finite 8 × 8 budget.")
        if sum(len(value.pixels) for value in self.inputs) > MAX_INPUT_TOTAL_BYTES:
            raise ValueError("Frozen inputs exceed 64 MiB.")
        ids = [item.case_id for item in self.cases]
        if len(ids) != len(set(ids)) or len({item.input_id for item in self.inputs}) != len(self.inputs):
            raise ValueError("Study contains duplicate input/case identities.")
        if any(value and value not in ids for value in (self.baseline_case_id, self.preferred_case_id)):
            raise ValueError("Study selection points to a missing case.")

    def with_input(self, value: CVFrozenInput) -> "CVVariantStudy":
        if any(item.sha256 == value.sha256 and item.provenance == value.provenance for item in self.inputs):
            raise ValueError("This exact input is already in the study.")
        return replace(self, inputs=(*self.inputs, value), revision=self.revision + 1)

    def with_case(self, value: CVVariantCase) -> "CVVariantStudy":
        existing = next((item for item in self.cases if item.case_id == value.case_id), None)
        cases = tuple(value if item.case_id == value.case_id else item for item in self.cases)
        if existing is None:
            cases = (*cases, value)
        return replace(self, cases=cases, revision=self.revision + 1,
                       baseline_case_id=self.baseline_case_id or value.case_id)


def semantic_changes(before: CVVariantCase, after: CVVariantCase) -> tuple[str, ...]:
    """Report authored changes, separately from measured output differences."""
    if before.runtime_kind != after.runtime_kind:
        return (f"runtime: {before.runtime_kind} → {after.runtime_kind}",)
    left = json.loads(before.linear_json if before.runtime_kind == "linear" else before.graph_json)
    right = json.loads(after.linear_json if after.runtime_kind == "linear" else after.graph_json)
    changes: list[str] = []

    def walk(a, b, path):
        if type(a) is dict and type(b) is dict:
            for key in sorted(set(a) | set(b)):
                if key not in {"revision", "metadata", "position", "spec_id"}:
                    walk(a.get(key), b.get(key), f"{path}.{key}" if path else key)
        elif type(a) is list and type(b) is list and len(a) == len(b):
            for index, (left_item, right_item) in enumerate(zip(a, b)):
                walk(left_item, right_item, f"{path}[{index}]")
        elif a != b:
            changes.append(f"{path}: {json.dumps(a, ensure_ascii=False)} → {json.dumps(b, ensure_ascii=False)}")

    walk(left, right, "")
    return tuple(changes)
