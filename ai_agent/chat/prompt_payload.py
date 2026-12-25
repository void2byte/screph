"""Lossless prompt composition; model/provider owns context admission."""
from __future__ import annotations

from copy import deepcopy
import json
from typing import Callable


def compact_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def final_prompt_chars(system: str, user: str, response_format: dict | None) -> int:
    """Diagnostic size only; never a local admission budget."""
    return len(system) + len(user) + len(compact_json(response_format or {}))


def render_chat_prompt(payload: dict, *, system: str, response_format: dict,
                       render: Callable[[dict], str]) -> tuple[str, dict]:
    prompt = render(deepcopy(payload))
    return prompt, {"chars": final_prompt_chars(system, prompt, response_format),
                    "payload_chars": len(prompt), "includes_response_schema": True}
