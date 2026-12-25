"""Cancellable UI jobs for programmable CV operations."""

from __future__ import annotations

from typing import Any

from runtime.qt_jobs import QtJobController


# ``generate_code`` owns a 60 second provider timeout. The Qt supervisor gets
# a small independent margin for queued teardown/result delivery.
GENERATION_SUPERVISOR_TIMEOUT_SECONDS = 65.0


class CodeGenerationJob(QtJobController):
    """Runs the explicit code-generation request outside the GUI thread."""

    def start_generation(self, *, instruction: str, contract: dict, source: str,
                         route: Any, params: dict) -> object:
        frozen_params = dict(params or {})

        def execute(_request, token):
            # Imports stay in the worker so merely opening a method does not
            # initialize an LLM provider or generate text.
            from .generation import generate_code

            from .contracts import resolve_contract
            result = generate_code(
                instruction, resolve_contract({"contract": contract}, "python_code"),
                source=source, route=route,
                cancel_requested=lambda: token.is_cancelled,
            )
            token.checkpoint()
            return {"source": str(result.source), "summary": str(result.summary or "")}

        return self.start(
            "cv_programmable_generate", execute,
            context_revision=str(frozen_params.get("revision", "")),
            timeout_seconds=GENERATION_SUPERVISOR_TIMEOUT_SECONDS,
        )
