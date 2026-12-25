"""Portable, versioned contracts for programmable CV operations (independent of Qt)."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Mapping

KINDS = ("image", "mask", "contours", "detections", "elements", "text", "values")
OPERATION_TYPES = ("python_code", "ai_request")
MAX_SOURCE_BYTES = 65536


class ContractError(ValueError):
    """A declared method interface or published source is invalid."""


@dataclass(frozen=True)
class OperationPort:
    key: str
    kind: str
    optional: bool = False

    def __post_init__(self):
        if not isinstance(self.key, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", self.key):
            raise ContractError("Port keys must be identifiers of at most 64 characters.")
        if self.kind not in KINDS or type(self.optional) is not bool:
            raise ContractError("Unsupported port kind or optional flag.")

    def to_dict(self):
        return {"key": self.key, "kind": self.kind, "optional": self.optional}


@dataclass(frozen=True)
class OperationContract:
    inputs: tuple[OperationPort, ...]
    outputs: tuple[OperationPort, ...]

    def __post_init__(self):
        for ports in (self.inputs, self.outputs):
            if not ports or len(ports) > len(KINDS):
                raise ContractError("Declare at least one input and one output.")
            if len({p.key for p in ports}) != len(ports):
                raise ContractError("Duplicate port key.")
            if len({p.kind for p in ports}) != len(ports):
                raise ContractError("Only one port of each data kind is supported.")
        if any(p.optional for p in self.outputs):
            raise ContractError("Outputs must be explicit; return an empty value for an empty result.")

    def to_dict(self):
        return {"version": 1, "inputs": [p.to_dict() for p in self.inputs],
                "outputs": [p.to_dict() for p in self.outputs]}

    @property
    def digest(self):
        payload = self.to_dict()
        for direction in ("inputs", "outputs"):
            payload[direction].sort(key=lambda port: port["key"])
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @property
    def supports_single_image(self):
        return any(p.kind == "image" for p in self.inputs) and all(
            p.kind == "image" or p.optional for p in self.inputs
        )


def resolve_contract(params: Mapping, operation_type: str) -> OperationContract:
    if operation_type not in OPERATION_TYPES:
        raise ContractError("Unknown programmable operation type.")
    raw = params.get("contract")
    if raw is None:
        return OperationContract((OperationPort("image", "image"),),
                             (OperationPort("image", "image"),) if operation_type == "python_code"
                             else (OperationPort("text", "text"),))
    if not isinstance(raw, dict) or set(raw) != {"version", "inputs", "outputs"} or type(raw.get("version")) is not int or raw["version"] != 1:
        raise ContractError("Unsupported programmable operation contract version or fields.")
    def ports(key):
        items = raw[key]
        if not isinstance(items, (list, tuple)):
            raise ContractError("Ports must be a list.")
        result = []
        for item in items:
            if not isinstance(item, dict) or set(item) - {"key", "kind", "optional"}:
                raise ContractError("Invalid port declaration.")
            result.append(OperationPort(item.get("key"), item.get("kind"), item.get("optional", False)))
        return tuple(result)
    contract = OperationContract(ports("inputs"), ports("outputs"))
    if operation_type == "ai_request":
        if any(port.kind == "values" for port in contract.inputs):
            raise ContractError("Non-spatial values ports belong to Python operations.")
        input_kinds = {p.kind for p in contract.inputs}
        for port in contract.outputs:
            if port.kind not in {"text", "contours", "detections", "elements"}:
                raise ContractError("AI requests return text or select supplied geometry.")
            if port.kind != "text" and port.kind not in input_kinds:
                raise ContractError("Geometry selection requires an input of the same kind.")
    return contract


def default_params(operation_type: str) -> dict:
    return {"contract": resolve_contract({}, operation_type).to_dict(), "instruction": "",
            "source": "", "source_digest": "", "source_contract_digest": "", "revision": 0,
            "profile_id": "", "model_id": "", "allow_image_upload": False,
            "trusted_code": False, "timeout_seconds": 10.0 if operation_type == "python_code" else 60.0,
            "memory_limit_mb": 1024, "title": ""}


def python_code_authoring_contract(params: Mapping) -> dict:
    """Public source/value guidance for the actual programmable worker contract."""
    contract = resolve_contract(params, "python_code")
    return {
        "entrypoint": {"signature": "def process(inputs):", "synchronous": True,
            "decorators_allowed": False, "additional_parameters_allowed": False,
            "context_argument": False},
        "inputs": [port.to_dict() for port in contract.inputs],
        "outputs": [port.to_dict() for port in contract.outputs],
        "port_rules": {
            "inputs": "inputs is a dict of connected declared port keys; an unconnected optional input may be absent.",
            "outputs": "Return a dict with exactly every declared output key and no extra keys.",
            "publication": "These ports describe the catalog default contract. If publishing a changed contract, use its exact named keys and kinds.",
            "empty_outputs": "Geometry outputs use []; text uses ''. values may explicitly be None, false, zero or an empty collection. Raster outputs cannot be empty.",
        },
        "payloads": {
            "image": "Nonempty uint8 numpy.ndarray: HxW or HxWx(1,3,4). Standard Selector CV image inputs are BGR, not RGB; preserve the connected input channel order.",
            "mask": "Nonempty uint8 numpy.ndarray shaped HxW.",
            "contours": "A list of finite x,y arrays shaped Nx2 or Nx1x2.",
            "detections": "A list of finite JSON records.",
            "elements": "A list of finite JSON geometry records; OpenCV data requires an explicit geometry_format and data.",
            "text": "str.",
            "values": "Plain finite scalars, null, string-key dicts/lists, or numeric/bool numpy arrays; no CVValuePayload wrapper is supplied to process.",
        },
        "coordinates": {
            "space": "Current working pixel space of the connected input, not an assumed screenshot/desktop space.",
            "raster_dimensions": "Image/mask outputs must retain input spatial dimensions; do not rescale or change the coordinate mapping.",
        },
        "worker_api": {
            "implicit_context": False, "injected_helpers": [], "injected_modules": [],
            "imports": "Import modules explicitly, for example import numpy as np and import cv2. They must be installed in the exact selected CV Python; no host application SDK or helper API is implicitly provided.",
        },
        "source_limit_bytes": MAX_SOURCE_BYTES,
    }


def validate_source(source: str) -> None:
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ContractError("Python source is empty or exceeds 64 KiB.")
    try:
        tree = ast.parse(source, filename="cv_method.py")
    except (SyntaxError, ValueError) as exc:
        raise ContractError(str(exc)) from exc
    entries = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "process"]
    if len(entries) != 1 or not isinstance(entries[0], ast.FunctionDef):
        raise ContractError("Define exactly one synchronous function: process(inputs).")
    args = entries[0].args
    if len(args.posonlyargs) + len(args.args) != 1 or args.kwonlyargs or args.vararg or args.kwarg or entries[0].decorator_list:
        raise ContractError("The entry point must be an undecorated process(inputs) function.")


def publish_source(params: Mapping, source: str) -> dict:
    validate_source(source)
    contract = resolve_contract(params, "python_code")
    result = copy.deepcopy(dict(params))
    result.update(source=source, source_digest=hashlib.sha256(source.encode("utf-8")).hexdigest(),
                  source_contract_digest=contract.digest, revision=int(params.get("revision", 0)) + 1)
    return result


def validate_published_source(params: Mapping) -> str:
    source = params.get("source", "")
    validate_source(source)
    if params.get("source_digest") != hashlib.sha256(source.encode("utf-8")).hexdigest():
        raise ContractError("Source has changed since publication. Save it in the editor again.")
    if params.get("source_contract_digest") != resolve_contract(params, "python_code").digest:
        raise ContractError("The data contract has changed. Review and save the source again.")
    return source
