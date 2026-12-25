"""Context redaction helpers for agent payloads."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Any, Mapping


_SECRET_KEY_PARTS = (
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "auth_token",
    "bearer",
    "password",
    "passwd",
    "secret",
    "private_key",
    "credential",
    "cookie",
)
_ARTIFACT_KEYS = {
    "artifact_refs",
    "artifacts",
    "attachments",
    "crash_bundle",
    "crash_bundles",
    "project_export",
    "project_exports",
}
_IMAGE_KEYS = {
    "image",
    "images",
    "image_refs",
    "image_data",
    "screenshot",
    "screenshots",
    "frame",
    "frames",
    "raw_frame",
    "frame_pixels",
    "pixels",
}
_SECRET_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-+/=]{12,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret)\s*[:=]\s*([^\s,;]+)"),
)
_WINDOWS_ABSOLUTE_RE = re.compile(r"^[A-Za-z]:[\\/]")


@dataclass(frozen=True)
class RedactionPolicy:
    default_payload_mode: str = "text_only"
    allow_images: bool = False
    allow_artifacts: bool = False
    require_artifact_consent: bool = True
    artifact_consent_granted: bool = False
    show_report: bool = True
    allowed_absolute_path_prefixes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "default_payload_mode": self.default_payload_mode,
            "allow_images": self.allow_images,
            "allow_artifacts": self.allow_artifacts,
            "require_artifact_consent": self.require_artifact_consent,
            "artifact_consent_granted": self.artifact_consent_granted,
            "show_report": self.show_report,
            "allowed_absolute_path_prefixes": list(
                self.allowed_absolute_path_prefixes
            ),
        }


@dataclass(frozen=True)
class RedactionFinding:
    path: str
    reason: str
    action: str
    original_type: str = ""
    count: int = 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "reason": self.reason,
            "action": self.action,
            "original_type": self.original_type,
            "count": self.count,
        }


@dataclass(frozen=True)
class RedactionResult:
    payload: Any
    report: dict[str, Any]


def build_redaction_policy(
    settings: Any = None,
    *,
    allowed_absolute_path_prefixes: tuple[str, ...] = (),
    artifact_consent_granted: bool = False,
) -> RedactionPolicy:
    return RedactionPolicy(
        default_payload_mode=str(
            getattr(settings, "context_payload_mode", "text_only") or "text_only"
        ),
        allow_images=bool(getattr(settings, "allow_images", False)),
        allow_artifacts=bool(getattr(settings, "allow_artifacts", False)),
        require_artifact_consent=bool(
            getattr(settings, "require_artifact_consent", True)
        ),
        artifact_consent_granted=bool(artifact_consent_granted),
        show_report=bool(getattr(settings, "show_redaction_report", True)),
        allowed_absolute_path_prefixes=tuple(
            str(prefix or "") for prefix in allowed_absolute_path_prefixes if prefix
        ),
    )


def redact_context_payload(
    payload: Mapping[str, Any] | Any,
    *,
    policy: RedactionPolicy | None = None,
) -> RedactionResult:
    active_policy = policy or RedactionPolicy()
    findings: list[RedactionFinding] = []
    redacted_payload = _redact_value(
        payload,
        path="$",
        key="",
        policy=active_policy,
        findings=findings,
    )
    report = _build_report(findings, active_policy)
    return RedactionResult(payload=redacted_payload, report=report)


def _redact_value(
    value: Any,
    *,
    path: str,
    key: str,
    policy: RedactionPolicy,
    findings: list[RedactionFinding],
) -> Any:
    lowered_key = key.lower()
    if _is_secret_key(lowered_key):
        findings.append(
            RedactionFinding(
                path=path,
                reason="secret_key",
                action="value_redacted",
                original_type=type(value).__name__,
            )
        )
        return "[REDACTED_SECRET]"
    if _is_artifact_key(lowered_key) and not _artifacts_allowed(policy):
        findings.append(
            RedactionFinding(
                path=path,
                reason="artifact_requires_consent",
                action="artifact_payload_removed",
                original_type=type(value).__name__,
                count=_container_count(value),
            )
        )
        return {
            "redacted": True,
            "reason": "artifact_requires_consent",
            "count": _container_count(value),
        }
    if _is_image_key(lowered_key) and not policy.allow_images:
        findings.append(
            RedactionFinding(
                path=path,
                reason="image_context_disabled",
                action="image_payload_removed",
                original_type=type(value).__name__,
                count=_container_count(value),
            )
        )
        return {
            "redacted": True,
            "reason": "image_context_disabled",
            "count": _container_count(value),
        }
    if isinstance(value, Mapping):
        return {
            str(item_key): _redact_value(
                item_value,
                path=f"{path}.{item_key}",
                key=str(item_key),
                policy=policy,
                findings=findings,
            )
            for item_key, item_value in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [
            _redact_value(
                item,
                path=f"{path}[{index}]",
                key=key,
                policy=policy,
                findings=findings,
            )
            for index, item in enumerate(value)
        ]
    if isinstance(value, str):
        return _redact_string(
            value,
            path=path,
            key=lowered_key,
            policy=policy,
            findings=findings,
        )
    return value


def _redact_string(
    value: str,
    *,
    path: str,
    key: str,
    policy: RedactionPolicy,
    findings: list[RedactionFinding],
) -> str:
    if _is_blocked_absolute_path(value, policy):
        findings.append(
            RedactionFinding(
                path=path,
                reason="absolute_path_outside_allowed_roots",
                action="path_redacted",
                original_type="str",
            )
        )
        return _redacted_path_label(value)
    redacted = value
    changed = False
    for pattern in _SECRET_PATTERNS:
        new_value = pattern.sub(_secret_replacement, redacted)
        if new_value != redacted:
            redacted = new_value
            changed = True
    if changed:
        findings.append(
            RedactionFinding(
                path=path,
                reason="secret_like_text",
                action="text_fragment_redacted",
                original_type="str",
            )
        )
    return redacted


def _secret_replacement(match: re.Match[str]) -> str:
    text = match.group(0)
    if text.lower().startswith("bearer "):
        return "Bearer [REDACTED_TOKEN]"
    if text.startswith("sk-"):
        return "sk-[REDACTED]"
    key = match.group(1) if match.lastindex else "secret"
    return f"{key}=[REDACTED_SECRET]"


def _build_report(
    findings: list[RedactionFinding],
    policy: RedactionPolicy,
) -> dict[str, Any]:
    by_reason: dict[str, int] = {}
    for finding in findings:
        by_reason[finding.reason] = by_reason.get(finding.reason, 0) + finding.count
    return {
        "schema_version": 1,
        "has_redactions": bool(findings),
        "summary": {
            "finding_count": len(findings),
            "redacted_item_count": sum(finding.count for finding in findings),
            "by_reason": by_reason,
        },
        "policy": policy.as_dict(),
        "findings": [finding.as_dict() for finding in findings],
    }


def _is_secret_key(key: str) -> bool:
    normalized = key.replace("-", "_").replace(" ", "_")
    return any(part in normalized for part in _SECRET_KEY_PARTS)


def _is_artifact_key(key: str) -> bool:
    return key in _ARTIFACT_KEYS


def _is_image_key(key: str) -> bool:
    return key in _IMAGE_KEYS


def _artifacts_allowed(policy: RedactionPolicy) -> bool:
    if not policy.allow_artifacts:
        return False
    if policy.require_artifact_consent and not policy.artifact_consent_granted:
        return False
    return True


def _container_count(value: Any) -> int:
    if isinstance(value, Mapping):
        return len(value)
    if isinstance(value, (list, tuple, set)):
        return len(value)
    if value in (None, ""):
        return 0
    return 1


def _is_blocked_absolute_path(value: str, policy: RedactionPolicy) -> bool:
    text = str(value or "").strip()
    if not _WINDOWS_ABSOLUTE_RE.match(text):
        return False
    normalized = _normalize_path_prefix(text)
    for prefix in policy.allowed_absolute_path_prefixes:
        normalized_prefix = _normalize_path_prefix(prefix)
        if normalized_prefix and normalized.startswith(normalized_prefix):
            return False
    return True


def _normalize_path_prefix(value: str) -> str:
    return str(value or "").replace("/", "\\").rstrip("\\").lower()


def _redacted_path_label(value: str) -> str:
    try:
        name = PureWindowsPath(value).name
    except Exception:
        name = ""
    if name:
        return f"[REDACTED_ABSOLUTE_PATH:{name}]"
    return "[REDACTED_ABSOLUTE_PATH]"
