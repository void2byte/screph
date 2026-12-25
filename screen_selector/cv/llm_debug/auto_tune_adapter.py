"""Adapter from auto-tune debug strings to the shared LLM/CV debug view."""

from __future__ import annotations

from typing import Any


def build_auto_tune_llm_debug_payload(
    *,
    request_info: str | None = None,
    response_info: str | None = None,
    image_preview: Any = None,
    context_image_preview: Any = None,
) -> dict[str, dict[str, Any]]:
    """Return a common debug payload for the existing CV auto-tune flow."""

    metadata = {
        "image_preview_attached": image_preview is not None,
        "context_image_preview_attached": context_image_preview is not None,
    }
    request_payload: dict[str, Any] = {
        "title": "Auto-tune request",
        "text": request_info or "",
    }
    if any(metadata.values()):
        request_payload["payload"] = {"preview_metadata": metadata}
    return {
        "request": request_payload,
        "response": {
            "title": "Auto-tune response",
            "text": response_info or "",
        },
        "plan": {},
        "runtime_trace": {},
        "candidates": {},
    }
