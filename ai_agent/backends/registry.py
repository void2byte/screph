"""Finite, statically imported backend catalog for source and packaged runtimes."""

from .custom import CustomBackend
from .codex.backend import CodexBackend
from .openhands.backend import OpenHandsBackend


BACKENDS = {backend.descriptor.id: backend for backend in (OpenHandsBackend(), CustomBackend(), CodexBackend())}


def backend_for(request):
    backend_id = request.backend_context.backend_id if request.backend_context else "custom"
    try:
        return BACKENDS[backend_id]
    except KeyError as exc:
        raise ValueError("The conversation's agent backend is unavailable") from exc
