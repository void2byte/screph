"""Explicit artifact targets, separate from host discovery and readiness.

Adding a declaration does not enable a managed component. Its owning manifest,
platform locks, artifact integrity and native qualification must agree first.
"""

from __future__ import annotations

from runtime.pack_target import NativePackTarget


WINDOWS_CPYTHON_312_CPU_TARGET = NativePackTarget(
    platform="windows",
    architecture="x86_64",
    python_implementation="cpython",
    python_version=(3, 12),
    python_abi="cp312",
    compute_kind="cpu",
    cuda_version=None,
    glibc_minimum=None,
)

_WINDOWS_PYTHON_COMPONENTS = frozenset({
    "python.automation", "script.runtime", "cv.runtime", "voice.local",
    "codegen.runtime", "ml.runtime", "ocr.neural.runtime",
})


def managed_pack_target(
    component_id: str, *, platform_name: str,
) -> NativePackTarget | None:
    """Return only a declared catalog entry, never a best-match fallback."""
    if platform_name == "windows" and component_id in _WINDOWS_PYTHON_COMPONENTS:
        return WINDOWS_CPYTHON_312_CPU_TARGET
    return None
