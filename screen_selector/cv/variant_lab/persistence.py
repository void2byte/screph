"""Portable study snapshots; blobs are published by the Selector ArtifactStore."""

from __future__ import annotations

import base64
from dataclasses import asdict, fields
from enum import Enum
import hashlib
import json
from typing import Any

import numpy as np

from .contracts import CVFrozenInput, CVVariantCase, CVVariantStudy, MAX_RESULTS_BYTES, json_bytes
from .execution import CVCaseRun, MAX_RUN_HISTORY

LIBRARY_ROLE = "cv_variant_library"
LIBRARY_SCHEMA = "screph.cv_variant_library.v1"
MAX_LIBRARY_BYTES = 192 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_ASSETS = 8192


class StudyCodec:
    def __init__(self, assets: dict[str, bytes] | None = None):
        self.assets = dict(assets or {})
        self._decoded = {}
        self._decoded_bytes = 0

    def blob(self, value: bytes) -> str:
        key = hashlib.sha256(value).hexdigest()
        if key not in self.assets:
            if len(self.assets) >= MAX_ASSETS or sum(map(len, self.assets.values())) + len(value) > MAX_LIBRARY_BYTES:
                raise ValueError("Variant library asset budget exceeded.")
            self.assets[key] = value
        return key

    def read(self, key: str) -> bytes:
        value = self.assets[key]
        if hashlib.sha256(value).hexdigest() != key:
            raise ValueError("Variant asset content hash mismatch.")
        return value

    def encode(self, value: Any) -> Any:
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QImage
        from ..methods.core.types import CVIssue
        if isinstance(value, np.ndarray):
            if value.dtype.hasobject or value.nbytes > MAX_RESULTS_BYTES:
                raise ValueError("Unsupported or oversized variant array.")
            return {"$array": self.blob(value.tobytes(order="C")), "dtype": str(value.dtype), "shape": list(value.shape)}
        if isinstance(value, QImage):
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not value.save(buffer, "PNG"):
                raise ValueError("Variant preview PNG encoding failed.")
            return {"$qimage": self.blob(bytes(buffer.data()))}
        if isinstance(value, CVIssue):
            return {"$issue": self.encode(value.to_data())}
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, dict):
            return {str(key): self.encode(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.encode(item) for item in value]
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        raise TypeError(f"Unsupported variant artifact value: {type(value).__name__}")

    def decode(self, value: Any) -> Any:
        if isinstance(value, list):
            return [self.decode(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "$array" in value:
            if set(value) != {"$array", "dtype", "shape"}:
                raise ValueError("Invalid array descriptor.")
            dtype = np.dtype(value["dtype"])
            shape = tuple(value["shape"])
            if dtype.hasobject or len(shape) > 8 or any(type(v) is not int or v < 0 for v in shape):
                raise ValueError("Unsafe variant array descriptor.")
            import math
            expected = math.prod(shape) * dtype.itemsize
            if expected > MAX_RESULTS_BYTES:
                raise ValueError("Variant array budget exceeded.")
            cache_key = ("array", value["$array"], str(dtype), shape)
            if cache_key in self._decoded:
                return self._decoded[cache_key]
            if self._decoded_bytes + expected > MAX_LIBRARY_BYTES:
                raise ValueError("Decoded variant library budget exceeded.")
            data = self.read(value["$array"])
            if expected != len(data):
                raise ValueError("Variant array geometry mismatch.")
            result = np.frombuffer(data, dtype=dtype).reshape(shape)
            self._decoded[cache_key] = result
            self._decoded_bytes += expected
            return result
        if "$qimage" in value:
            from PySide6.QtGui import QImage
            if set(value) != {"$qimage"}:
                raise ValueError("Invalid preview descriptor.")
            cache_key = ("qimage", value["$qimage"])
            if cache_key in self._decoded:
                return self._decoded[cache_key]
            data = self.read(value["$qimage"])
            import struct
            if (len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n"
                    or data[12:16] != b"IHDR"):
                raise ValueError("Invalid variant PNG header.")
            width, height = struct.unpack(">II", data[16:24])
            if not width or not height or width * height * 8 > MAX_RESULTS_BYTES:
                raise ValueError("Variant preview geometry budget exceeded.")
            if self._decoded_bytes + width * height * 8 > MAX_LIBRARY_BYTES:
                raise ValueError("Decoded variant library budget exceeded.")
            result = QImage.fromData(data, "PNG")
            if result.isNull() or result.sizeInBytes() > MAX_RESULTS_BYTES:
                raise ValueError("Invalid variant preview.")
            self._decoded[cache_key] = result
            self._decoded_bytes += int(result.sizeInBytes())
            return result
        if "$issue" in value:
            from ..methods.core.types import CVIssue
            return CVIssue.from_any(self.decode(value["$issue"]))
        return {key: self.decode(item) for key, item in value.items()}


def snapshot_study(study: CVVariantStudy, runs: list[CVCaseRun], codec: StudyCodec, *, fragments=()) -> dict:
    inputs = []
    for value in study.inputs:
        item = {key: val for key, val in asdict(value).items() if key != "pixels"}
        item["shape"] = list(value.shape)
        item["pixels_ref"] = codec.blob(value.pixels)
        inputs.append(item)
    result = {item.name: getattr(study, item.name) for item in fields(study)
              if item.name not in {"inputs", "cases"}}
    result["inputs"] = inputs
    result["cases"] = [asdict(value) for value in study.cases]
    result["runs"] = []
    for run in runs:
        item = {key: val for key, val in vars(run).items() if key not in {"frame", "trace"}}
        item["frame"] = codec.encode(vars(run.frame)) if run.frame is not None else None
        item["trace"] = codec.encode(run.trace)
        result["runs"].append(item)
    result["fragments"] = list(fragments)
    return result


def restore_study(payload: dict, codec: StudyCodec) -> tuple[CVVariantStudy, list[CVCaseRun], list[dict]]:
    from ..methods.core.types import CVFrame
    values = dict(payload)
    runs = values.pop("runs")
    fragments = values.pop("fragments")
    inputs = []
    for raw in values.pop("inputs"):
        item = dict(raw)
        item["pixels"] = codec.read(item.pop("pixels_ref"))
        item["shape"] = tuple(item["shape"])
        inputs.append(CVFrozenInput(**item))
    cases = tuple(CVVariantCase(**raw) for raw in values.pop("cases"))
    study = CVVariantStudy(**values, inputs=tuple(inputs), cases=cases)
    if not isinstance(runs, list) or len(runs) > MAX_RUN_HISTORY:
        raise ValueError("Variant run budget exceeded.")
    restored_runs = []
    for raw in runs:
        item = dict(raw)
        frame = item.pop("frame")
        if frame is not None:
            frame = CVFrame(**codec.decode(frame))
        trace = codec.decode(item.pop("trace"))
        run = CVCaseRun(**item, frame=frame, trace=trace)
        original = CVVariantCase(**run.case_snapshot)
        if original.case_id != run.case_id or original.spec_digest != run.case_digest:
            raise ValueError("Run authoring snapshot identity mismatch.")
        if run.state not in {"queued", "running", "completed", "failed", "cancelled", "unavailable"}:
            raise ValueError("Unknown variant run state.")
        if run.state in {"queued", "running"}:
            run.state, run.error = "cancelled", "Interrupted before the study was reopened."
        if run.case_id not in {v.case_id for v in cases} or run.input_id not in {v.input_id for v in inputs}:
            raise ValueError("Run points outside this study.")
        restored_runs.append(run)
    from .execution import result_nbytes
    if result_nbytes([(run.frame, run.trace) for run in restored_runs]) > MAX_RESULTS_BYTES:
        raise ValueError("Decoded study result budget exceeded.")
    if not isinstance(fragments, list) or len(fragments) > 32:
        raise ValueError("Invalid fragment library.")
    from .fragments import validate_fragment
    for fragment in fragments:
        validate_fragment(fragment)
    return study, restored_runs, fragments


def build_library(study: CVVariantStudy, runs: list[CVCaseRun], *, previous=None, fragments=()) -> dict:
    """Replace one study while preserving other project-owned studies and blobs."""
    previous = previous or {"json_role": LIBRARY_ROLE, "schema_version": LIBRARY_SCHEMA,
                            "project_id": study.project_id, "revision": 0, "studies": [], "assets": {}}
    decoded, codec = validate_library(previous)
    if decoded["project_id"] != study.project_id:
        raise ValueError("Variant library belongs to a different project.")
    studies = [item for item in decoded["studies"] if item["study_id"] != study.study_id]
    if len(studies) >= 8:
        raise ValueError("The project already contains eight studies.")
    studies.append(snapshot_study(study, runs, codec, fragments=fragments))
    result = {**decoded, "studies": studies, "revision": decoded["revision"] + 1,
              "assets": {key: base64.b64encode(value).decode("ascii") for key, value in codec.assets.items()}}
    # Drop only unreferenced content from this new manifest; old artifact generations remain immutable.
    refs = referenced_assets(studies)
    result["assets"] = {key: value for key, value in result["assets"].items() if key in refs}
    validate_library(result)
    return result


def referenced_assets(value) -> set[str]:
    if isinstance(value, dict):
        own = {str(item) for key, item in value.items() if key in {"pixels_ref", "$array", "$qimage"}}
        return own | set().union(*(referenced_assets(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(referenced_assets(item) for item in value))
    return set()


def validate_library(payload: dict) -> tuple[dict, StudyCodec]:
    if not isinstance(payload, dict) or set(payload) != {"json_role", "schema_version", "project_id", "revision", "studies", "assets"}:
        raise ValueError("Invalid CV variant library fields.")
    if payload["json_role"] != LIBRARY_ROLE or payload["schema_version"] != LIBRARY_SCHEMA:
        raise ValueError("Unsupported CV variant library schema.")
    if not payload["project_id"] or type(payload["revision"]) is not int or payload["revision"] < 0:
        raise ValueError("Invalid CV variant library identity/revision.")
    if not isinstance(payload["studies"], list) or len(payload["studies"]) > 8:
        raise ValueError("Variant library study budget exceeded.")
    raw_assets = payload["assets"]
    if not isinstance(raw_assets, dict) or len(raw_assets) > MAX_ASSETS:
        raise ValueError("Invalid CV variant assets.")
    assets = {}
    total = 0
    for key, encoded in raw_assets.items():
        if not isinstance(encoded, str) or len(encoded) > MAX_LIBRARY_BYTES * 4 // 3 + 4:
            raise ValueError("Variant blob budget exceeded.")
        data = base64.b64decode(encoded, validate=True)
        total += len(data)
        if total > MAX_LIBRARY_BYTES or hashlib.sha256(data).hexdigest() != key:
            raise ValueError("Variant assets exceed budget or fail integrity verification.")
        assets[key] = data
    if referenced_assets(payload["studies"]) != set(assets):
        raise ValueError("Variant manifest has missing or unreferenced assets.")
    if len(json_bytes({**payload, "assets": {}})) > MAX_MANIFEST_BYTES:
        raise ValueError("Variant manifest exceeds 4 MiB.")
    codec = StudyCodec(assets)
    seen = set()
    for raw in payload["studies"]:
        study, _runs, _fragments = restore_study(raw, codec)
        if study.project_id != payload["project_id"] or study.study_id in seen:
            raise ValueError("Variant study identity mismatch.")
        seen.add(study.study_id)
    return payload, codec
