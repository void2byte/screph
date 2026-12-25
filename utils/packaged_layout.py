"""Explicit Windows bundle layout shared by runtime and packaging tools."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


LAYOUT_DESCRIPTOR_NAME = "screph-layout.json"
_LAYOUTS = {"standalone", "installed"}
_EXECUTABLE_NAMES = {"main": "screph.exe", "pro_agent": "pro_agent.exe"}
_INSTALL_ROOT_DEPTH = {
    ("standalone", "main"): 0,
    ("standalone", "pro_agent"): 1,
    ("installed", "main"): 1,
    ("installed", "pro_agent"): 2,
}


class PackagedLayoutError(RuntimeError):
    """A packaged Windows executable lacks its exact layout contract."""


@dataclass(frozen=True)
class PackagedLayout:
    layout: str
    entrypoint: str
    resource_root: Path

    @property
    def install_root(self) -> Path:
        root = self.resource_root
        for _ in range(_INSTALL_ROOT_DEPTH[self.layout, self.entrypoint]):
            root = root.parent
        return root


def _validate_payload(payload: object) -> dict:
    if not isinstance(payload, dict) or set(payload) != {
        "schema_version", "layout", "entrypoint"
    }:
        raise ValueError("expected only schema_version, layout and entrypoint")
    if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
        raise ValueError("schema_version must be 1")
    if not isinstance(payload["layout"], str) or payload["layout"] not in _LAYOUTS:
        raise ValueError("layout must be standalone or installed")
    if (not isinstance(payload["entrypoint"], str)
            or payload["entrypoint"] not in _EXECUTABLE_NAMES):
        raise ValueError("entrypoint must be main or pro_agent")
    return payload


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    payload: dict = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError(f"duplicate key: {key}")
        payload[key] = value
    return payload


def read_packaged_layout(executable: str | Path) -> PackagedLayout:
    """Resolve roots from the executable's required descriptor, never ambient paths."""
    binary = Path(executable)
    if not binary.is_absolute():
        raise PackagedLayoutError("Packaged Windows executable path must be absolute")
    binary = binary.resolve()
    if not binary.is_file():
        raise PackagedLayoutError(f"Packaged Windows executable is missing: {binary}")
    descriptor = binary.parent / LAYOUT_DESCRIPTOR_NAME
    try:
        with descriptor.open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError("descriptor exceeds 4096 bytes")
        payload = _validate_payload(json.loads(raw, object_pairs_hook=_unique_object))
        if binary.name.lower() != _EXECUTABLE_NAMES[payload["entrypoint"]]:
            raise ValueError("entrypoint does not match executable name")
    except (OSError, ValueError, UnicodeError, RecursionError) as exc:
        raise PackagedLayoutError(f"Invalid packaged layout descriptor {descriptor}: {exc}") from exc
    return PackagedLayout(payload["layout"], payload["entrypoint"], binary.parent)


def write_packaged_layout(
    bundle_root: str | Path, *, layout: str, entrypoint: str = "main"
) -> tuple[Path, ...]:
    """Stamp an existing Windows payload without creating or modifying user data."""
    payload = _validate_payload({
        "schema_version": 1, "layout": layout, "entrypoint": entrypoint,
    })
    root = Path(bundle_root).expanduser().resolve()
    executable = root / _EXECUTABLE_NAMES[entrypoint]
    if not executable.is_file():
        raise FileNotFoundError(f"Packaged executable is missing: {executable}")
    targets = [(root, payload)]
    pro_root = root / "pro_agent"
    if entrypoint == "main" and (pro_root / "pro_agent.exe").is_file():
        targets.append((pro_root, {**payload, "entrypoint": "pro_agent"}))
    written: list[Path] = []
    for target, descriptor_payload in targets:
        descriptor = target / LAYOUT_DESCRIPTOR_NAME
        descriptor.write_text(
            json.dumps(descriptor_payload, indent=2) + "\n", encoding="utf-8"
        )
        written.append(descriptor)
    return tuple(written)
