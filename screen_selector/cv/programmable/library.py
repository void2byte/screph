"""Named programmable operations persisted through the existing CV artifact repository."""
from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass
from pathlib import Path

from utils.app_paths import get_runtime_file
from ..pipeline.artifact_repository import NamedPipelineRepository
from ..pipeline.models import PipelineSpec, StepSpec
from .contracts import OPERATION_TYPES, resolve_contract, validate_published_source

PRESET_PREFIX = "custom-method:"


@dataclass(frozen=True)
class MethodPreset:
    id: str
    title: str
    operation_type: str
    params: dict

    @property
    def supports_single_image(self):
        return resolve_contract(self.params, self.operation_type).supports_single_image

    @property
    def method_name(self):
        return "PythonCode" if self.operation_type == "python_code" else "AIRequest"


class ProgrammableOperationLibrary:
    def __init__(self, root: str | Path | None = None):
        self.repository = NamedPipelineRepository(root or get_runtime_file("cv", "custom_methods"))

    def _read(self, title):
        spec = self.repository.load(title)
        if len(spec.steps) != 1 or spec.steps[0].type not in OPERATION_TYPES:
            raise ValueError("Invalid saved programmable operation.")
        step = spec.steps[0]
        resolve_contract(step.params, step.type)
        if step.type == "python_code" and step.params.get("source"):
            validate_published_source(step.params)
        ident = PRESET_PREFIX + step.type + ":" + hashlib.sha256(title.casefold().encode("utf-8")).hexdigest()[:24]
        return MethodPreset(ident, title, step.type, copy.deepcopy(step.params))

    def list_presets(self):
        return tuple(self._read(title) for title in self.repository.list_names())

    def load(self, ident: str):
        for preset in self.list_presets():
            if preset.id == ident:
                return preset
        raise ValueError("Saved programmable operation does not exist.")

    def save(self, title: str, operation_type: str, params: dict):
        title = self.repository.normalize_name(title)
        resolve_contract(params, operation_type)
        if operation_type == "python_code":
            validate_published_source(params)
        payload = copy.deepcopy(params)
        payload["title"] = title
        # Permission is local to an editing session, never inherited from a preset.
        payload["trusted_code"] = False
        payload["allow_image_upload"] = False
        spec = PipelineSpec(steps=[StepSpec("method", operation_type, params=payload)],
                            metadata={"custom_method_version": 1})
        self.repository.save(title, spec)
        return self._read(title)

    def delete(self, ident: str):
        return self.repository.delete(self.load(ident).title)
