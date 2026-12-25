"""Client of Screph's LAN recognition server for programs that run without Screph.

Markup bindings, explicit CV methods, template matching and text are evaluated
on the Screph PC of the local network (ADR-042, ADR-044); this package signs
and sends the pixels. It needs numpy only; ``zstandard`` is optional.
"""
from __future__ import annotations

_EXPORTS = {
    "RecognitionClient": "recognition",
    "ProjectSnapshot": "recognition",
    "recognition_client": "recognition",
    "with_reference_pixels": "recognition",
    "REFERENCE_PREFIX": "recognition",
    "REFERENCE_PIXELS_KEY": "recognition",
    "RETRY_AFTER_S": "recognition",
    "SignedChannel": "transport",
    "RecognitionError": "contracts",
    "RecognitionUnavailable": "contracts",
    "RecognitionConfigurationError": "contracts",
    "ProjectChanged": "contracts",
    "DEFAULT_PORT": "contracts",
    "OCR_SCHEMA": "contracts",
    "RECOGNITION_SCHEMA": "contracts",
    "read_shared_key": "keys",
    "store_shared_key": "keys",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(f"{__name__}.{module}"), name)
    globals()[name] = value
    return value
