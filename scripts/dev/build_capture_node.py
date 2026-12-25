"""Build the Windows window-reader source bundle for an owner-managed development node."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]

# No checkout, desktop backend, application program, recognition server, input device or local settings.
_MODULES = {
    "runtime": ("portable_values",),
    "runtime/transport": ("zenoh_link",),
    "runtime/inspection": ("contracts", "hub", "payloads", "ports"),
    "runtime/sources": ("contracts", "ports", "resolution"),
    "runtime/host_capture": ("_interactive", "console", "protocol", "publisher", "window", "zenoh_owner"),
    "screph_client": ("contracts", "framing"),
    "screph_capture": (
        "bgr", "contracts", "live_protocol", "shared_frame", "win32_capture_abi", "win32_capture_native",
        "win32_window_connection", "win32_window_provider", "win32_window_worker", "window_capture_polling",
        "window_capture_session", "window_contracts", "window_process_provider", "window_provider_factory",
        "window_provider_protocol", "window_target", "window_worker", "window_worker_protocol",
    ),
    "screph_process": (
        "messages", "pipe_transport", "pipe_transport_windows", "pipe_transport_windows_atomic", "platform_support",
        "windows_job", "windows_process_tree", "windows_process_tree_contracts", "windows_process_tree_native",
    ),
}


def build_sources(output: Path, *, packages, assets, index: str, schema: str, extra_requires=()) -> str:
    """Archive only named modules. A clean checkout and its reviewed development copy give identical bytes."""
    requirements = [line for line in (ROOT / "requirements/runtime_zenoh.txt").read_text(encoding="utf-8").splitlines()
                    if line and not line.startswith("#")]
    requirements.extend(extra_requires)
    manifest = {}
    modules = [f"{folder}/{name}.py" for folder, names in sorted(packages.items())
               for name in ("__init__", *names)]
    with ZipFile(output, "x") as archive:
        for member in (*modules, *assets):
            path = ROOT / member
            if (path.resolve() != path or not path.is_relative_to(ROOT) or not path.is_file()
                    or member in manifest or member == index):
                raise ValueError(f"Invalid source: {member}")
            data = path.read_bytes().replace(b"\r\n", b"\n")
            manifest[member] = sha256(data).hexdigest()
            archive.writestr(ZipInfo(member), data, compress_type=ZIP_DEFLATED)
        document = dict(schema=schema, requires=requirements, files=manifest)
        archive.writestr(ZipInfo(index), json.dumps(document, indent=2, sort_keys=True))
    return sha256(output.read_bytes()).hexdigest()


def build(output: Path) -> str:
    return build_sources(output, packages=_MODULES, assets=(), index="capture-node.json",
                         schema="screph.capture.windows.3")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(build(parser.parse_args().archive))
