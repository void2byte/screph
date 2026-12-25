"""Strict redaction gate for automation-context agent artifacts."""

from __future__ import annotations

import copy
import hashlib
import os
from dataclasses import dataclass
from typing import Any

KEY_EVENT_TYPES = {"key_down", "key_up"}

REDACTED_KEY = "[key_redacted]"
REDACTED_TEXT = "[text_redacted]"
REDACTED_CLIPBOARD = "[clipboard_redacted]"
REDACTED_TITLE = "[window_title_redacted]"
REDACTED_PATH = "[path_redacted]"
REDACTED_URL = "[url_redacted]"
REDACTED_PASSWORD = "[password_field_redacted]"

_TEXT_FIELD_NAMES = {
    "text",
    "typed_text",
    "raw_text",
    "text_value",
    "value",
    "name",
    "label",
    "ocr_text",
    "transcript",
    "automation_id",
    "class_name",
}
_CLIPBOARD_FIELD_NAMES = {
    "clipboard",
    "clipboard_text",
    "paste_text",
}
_TITLE_FIELD_NAMES = {
    "title",
    "window_title",
    "document_title",
    "user_title",
}
_PATH_FIELD_NAMES = {
    "path",
    "file_path",
    "document_path",
    "process_path",
    "exe_path",
    "command_line",
}
_URL_FIELD_NAMES = {
    "url",
    "uri",
}
_PASSWORD_MARKER_NAMES = {
    "is_password",
    "ispassword",
    "IsPassword",
}


@dataclass(frozen=True)
class AutomationRedactionPolicy:
    """Privacy policy for data that may leave local raw artifacts."""

    enabled: bool = False
    profile: str = "off"
    allow_raw_text_input: bool = False
    allow_clipboard_text: bool = False
    allow_window_titles: bool = False
    allow_process_paths: bool = False
    allow_urls: bool = False


@dataclass(frozen=True)
class AutomationRedactionResult:
    """Redacted agent steps plus a machine-readable report."""

    steps: list[dict]
    report: dict


class AutomationRedactor:
    """Apply strict privacy rules before building `agent/*` artifacts."""

    def __init__(self, policy: AutomationRedactionPolicy | None = None) -> None:
        self.policy = policy or AutomationRedactionPolicy()

    def redact_steps_for_agent(self, steps: list[dict]) -> AutomationRedactionResult:
        if not self.policy.enabled:
            return AutomationRedactionResult(
                steps=self._unfiltered_steps(steps),
                report={
                    "schema_version": 1,
                    "enabled": False,
                    "profile": self.policy.profile,
                    "state": "disabled",
                    "agent_export_allowed": True,
                    "raw_text_exported": True,
                    "raw_clipboard_exported": True,
                    "raw_window_titles_exported": True,
                    "raw_process_paths_exported": True,
                    "masked_item_count": 0,
                    "masked_items": [],
                    "notes": [
                        "Redaction is disabled by user setting; agent artifacts are exported unfiltered.",
                    ],
                },
            )

        masked_items: list[dict] = []
        redacted_steps: list[dict] = []
        for step_index, step in enumerate(steps):
            agent_step = copy.deepcopy(step)
            self._redact_key_event(agent_step, step_index, masked_items)
            self._redact_sensitive_fields(agent_step, f"steps[{step_index}]", masked_items)
            contains_masked_fields = any(
                item["path"].startswith(f"steps[{step_index}]")
                for item in masked_items
            )
            existing_redaction = dict(agent_step.get("redaction") or {})
            agent_step["redaction"] = {
                "state": "masked"
                if contains_masked_fields
                else existing_redaction.get("state", "safe"),
                "contains_masked_fields": contains_masked_fields,
            }
            redacted_steps.append(agent_step)

        state = "masked" if masked_items else "safe"
        return AutomationRedactionResult(
            steps=redacted_steps,
            report={
                "schema_version": 1,
                "enabled": True,
                "profile": self.policy.profile,
                "state": state,
                "agent_export_allowed": True,
                "raw_text_exported": bool(self.policy.allow_raw_text_input),
                "raw_clipboard_exported": bool(self.policy.allow_clipboard_text),
                "raw_window_titles_exported": bool(self.policy.allow_window_titles),
                "raw_process_paths_exported": bool(self.policy.allow_process_paths),
                "masked_item_count": len(masked_items),
                "masked_items": masked_items,
                "notes": [
                    "Raw event logs remain local; agent artifacts pass through strict redaction.",
                    "Screenshot pixels are not embedded in agent/context.json; visual redaction must run before exporting image files externally.",
                ],
            },
        )

    def _unfiltered_steps(self, steps: list[dict]) -> list[dict]:
        agent_steps = copy.deepcopy(steps)
        for step in agent_steps:
            step["redaction"] = {
                "state": "disabled",
                "contains_masked_fields": False,
            }
        return agent_steps

    def _redact_key_event(
        self,
        step: dict,
        step_index: int,
        masked_items: list[dict],
    ) -> None:
        event = step.get("event")
        if not isinstance(event, dict):
            return
        if event.get("type") not in KEY_EVENT_TYPES or event.get("key") is None:
            return
        event["key"] = REDACTED_KEY
        masked_items.append(
            _masked_item(
                f"steps[{step_index}].event.key",
                "typed_key_default_strict",
            )
        )

    def _redact_sensitive_fields(
        self,
        value: Any,
        path: str,
        masked_items: list[dict],
        *,
        password_scope: bool = False,
    ) -> Any:
        if isinstance(value, dict):
            current_password_scope = password_scope or _dict_marks_password(value)
            for key in list(value.keys()):
                field_path = f"{path}.{key}"
                field_value = value[key]
                normalized_key = _normalize_key(key)
                if current_password_scope and normalized_key in _TEXT_FIELD_NAMES:
                    if _has_value(field_value):
                        value[key] = REDACTED_PASSWORD
                        masked_items.append(
                            _masked_item(field_path, "password_field_default_strict")
                        )
                    continue
                if normalized_key in _TEXT_FIELD_NAMES and not self.policy.allow_raw_text_input:
                    if _has_value(field_value):
                        value[key] = REDACTED_TEXT
                        masked_items.append(_masked_item(field_path, "text_default_strict"))
                    continue
                if (
                    normalized_key in _CLIPBOARD_FIELD_NAMES
                    and not self.policy.allow_clipboard_text
                ):
                    if _has_value(field_value):
                        value[key] = REDACTED_CLIPBOARD
                        masked_items.append(
                            _masked_item(field_path, "clipboard_default_strict")
                        )
                    continue
                if (
                    normalized_key in _TITLE_FIELD_NAMES
                    and not self.policy.allow_window_titles
                ):
                    if _has_value(field_value):
                        value[f"{key}_hash"] = _stable_hash(str(field_value))
                        value[key] = REDACTED_TITLE
                        masked_items.append(
                            _masked_item(field_path, "window_title_default_strict")
                        )
                    continue
                if normalized_key in _PATH_FIELD_NAMES and not self.policy.allow_process_paths:
                    if _has_value(field_value):
                        basename = _basename(str(field_value))
                        if basename:
                            value[f"{key}_basename"] = basename
                        value[key] = REDACTED_PATH
                        masked_items.append(_masked_item(field_path, "path_default_strict"))
                    continue
                if normalized_key in _URL_FIELD_NAMES and not self.policy.allow_urls:
                    if _has_value(field_value):
                        value[key] = REDACTED_URL
                        masked_items.append(_masked_item(field_path, "url_default_strict"))
                    continue
                value[key] = self._redact_sensitive_fields(
                    field_value,
                    field_path,
                    masked_items,
                    password_scope=current_password_scope,
                )
            return value
        if isinstance(value, list):
            for index, item in enumerate(value):
                value[index] = self._redact_sensitive_fields(
                    item,
                    f"{path}[{index}]",
                    masked_items,
                    password_scope=password_scope,
                )
        return value


def _dict_marks_password(value: dict) -> bool:
    for key, item in value.items():
        if key in _PASSWORD_MARKER_NAMES or _normalize_key(key) in _PASSWORD_MARKER_NAMES:
            if bool(item):
                return True
    return False


def _normalize_key(key: str) -> str:
    return str(key).strip().replace("-", "_").lower()


def _has_value(value: Any) -> bool:
    return value is not None and value != ""


def _masked_item(path: str, reason: str) -> dict:
    return {
        "artifact": "agent/context.json",
        "path": path,
        "reason": reason,
    }


def _stable_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _basename(value: str) -> str:
    return os.path.basename(value.replace("\\", os.sep).replace("/", os.sep))
