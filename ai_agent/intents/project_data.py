"""Project Data task parsing and response construction."""

from __future__ import annotations


def _looks_like_project_export_ai_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("project", "проект"))
        and any(marker in text for marker in ("export", "экспорт"))
        and any(
            marker in text for marker in ("ai agent", "ai-agent", "ассистент", "агент")
        )
    )


def _looks_like_project_schema_status_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("project", "проект")) and any(
        marker in text
        for marker in (
            "schema",
            "схем",
            "json_role",
            "canonical",
            "канонич",
            "status",
            "статус",
        )
    )


def _looks_like_project_artifact_validation_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("project", "проект")) and any(
        marker in text
        for marker in (
            "artifact",
            "артефакт",
            "validation",
            "валид",
            "integrity",
            "целост",
        )
    )


def _looks_like_project_export_automation_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("project", "проект"))
        and any(marker in text for marker in ("export", "экспорт"))
        and any(marker in text for marker in ("automation", "автоматизац"))
    )


def _looks_like_project_history_mirror_audit_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("project", "проект"))
        and any(marker in text for marker in ("history", "истори"))
        and any(marker in text for marker in ("mirror", "копи", "аудит", "проверь"))
    )


def _looks_like_project_validate_artifacts_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("project", "проект"))
        and any(marker in text for marker in ("artifact", "артефакт"))
        and any(
            marker in text
            for marker in (
                "validate artifacts",
                "validate project artifacts",
                "запусти валидац",
                "выполни валидац",
                "провалидируй",
            )
        )
    )
