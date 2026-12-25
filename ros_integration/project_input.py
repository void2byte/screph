"""Authored project input; global preferences never replace a saved binding."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import tempfile
from contextlib import nullcontext

from .node_input import canonical_bytes, configured_input, input_digest, validate_input

REF = ".screph/ros-node-input.json"


def _project_id(path):
    from screen_selector.selector.persistence.project_location import read_project_document
    document, _ = read_project_document(Path(path))
    identity = document.get("project_info", {}).get("project_id")
    if not isinstance(identity, str) or not identity:
        raise ValueError("ROS input requires a saved project identity")
    return identity


def read_project_binding(project_path):
    from screen_selector.selector.persistence.cv_code_delivery import safe_delivery_path
    path = safe_delivery_path(Path(project_path).absolute().parent, REF)
    if not path.exists():
        # The output pointer is a durable reference, so deleting input is not a reset.
        pointer = path.parent / "ros-output.json"
        if pointer.exists() and json.loads(pointer.read_bytes()).get("node_input_sha256"):
            raise ValueError("Referenced ROS program input is missing")
        return None
    if path.is_symlink() or path.is_junction() or path.stat().st_nlink != 1 or path.stat().st_size > 20000:
        raise ValueError("Unsafe ROS program input file")
    value = json.loads(path.read_bytes())
    if (set(value) != {"schema", "project_id", "input", "input_sha256", "domain_id", "program", "binding_sha256"}
            or value["schema"] != "screph.ros.project-input.v1"
            or value["project_id"] != _project_id(project_path)
            or type(value["domain_id"]) is not int or not 0 <= value["domain_id"] <= 232
            or value["input_sha256"] != input_digest(value["input"])):
        raise ValueError("ROS project input identity mismatch")
    _validated_program(value["program"])
    if value["binding_sha256"] != hashlib.sha256(canonical_bytes({key: item for key, item in value.items() if key != "binding_sha256"})).hexdigest():
        raise ValueError("ROS project input binding hash mismatch")
    return value


def read_project_input(project_path):
    binding = read_project_binding(project_path)
    return None if binding is None else validate_input(binding["input"])


def _validated_program(value):
    from .settings_schema import RosConfig
    if not isinstance(value, dict) or set(value) != {"image_topic", "result_topic", "output_qos"}:
        raise ValueError("Invalid ROS program output configuration")
    RosConfig(**value)
    return dict(value)


def program_projection(config):
    """Portable program settings, excluding the local inspection bridge."""
    return _validated_program({key: getattr(config, key) for key in ("image_topic", "result_topic", "output_qos")})


def write_project_input(project_path, value, *, expected_project_id, domain_id=0, image_topic="/screph/image",
                        result_topic="/screph/observations", output_qos="reliable", _lock_held=False,
                        validate_origin=None):
    from screen_selector.selector.persistence.current_project_lock import current_project_lock
    from screen_selector.selector.persistence.cv_code_delivery import safe_delivery_path
    value = validate_input(value)
    program = _validated_program(dict(image_topic=image_topic, result_topic=result_topic, output_qos=output_qos))
    if type(domain_id) is not int or not 0 <= domain_id <= 232:
        raise ValueError("Invalid ROS project domain")
    if type(expected_project_id) is not str or not expected_project_id:
        raise ValueError("ROS program input requires an expected project identity")
    with nullcontext() if _lock_held else current_project_lock(project_path):
        if validate_origin is not None:
            validate_origin()
        if _project_id(project_path) != expected_project_id:
            raise ValueError("ROS program input project changed")
        path = safe_delivery_path(Path(project_path).absolute().parent, REF)
        payload = {"schema": "screph.ros.project-input.v1", "project_id": expected_project_id,
                   "input": value, "input_sha256": input_digest(value), "domain_id": domain_id, "program": program}
        payload["binding_sha256"] = hashlib.sha256(canonical_bytes(payload)).hexdigest()
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".ros-input-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(canonical_bytes(payload)); stream.flush(); os.fsync(stream.fileno())
        try:
            if _project_id(project_path) != expected_project_id:
                raise ValueError("ROS program input project changed")
            if validate_origin is not None:
                validate_origin()
            os.replace(temporary, path)
            if read_project_input(project_path) != value:
                raise ValueError("ROS input read-back failed")
        finally:
            temporary.unlink(missing_ok=True)
    return value


def freeze_project_input(project_path, config, *, _lock_held=False):
    from screen_selector.selector.persistence.current_project_lock import current_project_lock
    with nullcontext() if _lock_held else current_project_lock(project_path):
        value = read_project_input(project_path)
        return value if value is not None else write_project_input(project_path, configured_input(config),
                                                                  expected_project_id=_project_id(project_path), domain_id=config.domain_id,
                                                                  **program_projection(config), _lock_held=True)


def frozen_project_config(project_path, config, *, _lock_held=False):
    from dataclasses import replace
    freeze_project_input(project_path, config, _lock_held=_lock_held)
    binding = read_project_binding(project_path)
    return replace(config, node_input=binding["input"], domain_id=binding["domain_id"], **binding["program"])


def copy_project_binding(source_project, destination_project):
    """Save As copies authored settings, never substitutes current preferences."""
    from screen_selector.selector.persistence.current_project_lock import current_project_lock
    source = read_project_binding(source_project)
    if source is None:
        return None
    with current_project_lock(destination_project):
        destination = read_project_binding(destination_project)
        keys = ("input", "domain_id", "program")
        if destination is not None:
            if any(destination[key] != source[key] for key in keys):
                raise ValueError("Destination has different ROS program settings")
            return destination
        write_project_input(destination_project, source["input"], expected_project_id=_project_id(destination_project),
                            domain_id=source["domain_id"], **source["program"], _lock_held=True)
        return read_project_binding(destination_project)
