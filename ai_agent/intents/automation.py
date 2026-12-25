"""Automation task parsing and response construction."""

from __future__ import annotations


def _looks_like_automation_validate_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("automation", "автомат", "project", "проект")
    ) and any(marker in text for marker in ("validate", "вали", "проверь"))


def _looks_like_automation_project_readiness_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("automation", "автомат", "project", "проект")
    ) and any(marker in text for marker in ("readiness", "готов", "статус"))


def _looks_like_automation_execution_readiness_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("automation", "автомат", "script", "скрипт", "execute", "запуск")
    ) and any(
        marker in text
        for marker in (
            "execution readiness",
            "готовность запуска",
            "готов к запуску",
            "run readiness",
        )
    )


def _build_automation_context_payload(
    context: object | None,
) -> dict[str, object] | None:
    project_path = str(getattr(context, "project_path", "") or "").strip()
    metadata = getattr(context, "metadata", {}) or {}
    script_path = str(metadata.get("script_path") or "").strip()
    if not project_path and not script_path:
        return None
    payload: dict[str, object] = {}
    if project_path:
        payload["project_path"] = project_path
    if script_path:
        payload["script_path"] = script_path
    recording_path = str(metadata.get("recording_path") or "").strip()
    if recording_path:
        payload["recording_path"] = recording_path
    return payload


def _looks_like_automation_coordinate_contract_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("automation", "автомат")) and any(
        marker in text for marker in ("coordinate", "координ", "contract", "контракт")
    )


def _looks_like_automation_input_backend_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("automation", "автомат", "input", "ввод")
    ) and any(
        marker in text
        for marker in ("backend", "эмуляц", "device", "устрой", "arduino", "порт")
    )


def _looks_like_automation_open_manager_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("automation", "manager", "менедж", "manager")
    ) and any(marker in text for marker in ("открой", "open", "покажи"))


def _looks_like_automation_evt_trace_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("automation", "автомат", "evt", "trace", "лог")
    ) and any(
        marker in text
        for marker in ("summar", "summary", "истор", "трасс", "trace", "лог")
    )


def _looks_like_automation_create_script_draft_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("automation", "автомат", "script", "скрипт", "python")
    ) and any(marker in text for marker in ("draft", "чернов", "template", "шаблон"))


def _looks_like_automation_export_repro_context_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("repro", "context", "bundle", "бандл", "контекст")
    ) and any(marker in text for marker in ("export", "экспорт", "подготов", "собер"))


def _looks_like_automation_run_replay_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("automation", "автомат", "replay", "recording", "запис")
    ) and any(marker in text for marker in ("run", "start", "запус", "старт"))


def _looks_like_automation_prepare_recorded_replay_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("recorded replay", "recording", "запис", "replay")
    ) and any(
        marker in text for marker in ("prepare", "подготов", "configure", "настрой")
    )


def _looks_like_automation_test_input_device_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("input", "device", "arduino", "порт", "input device")
    ) and any(
        marker in text for marker in ("test", "probe", "проверь", "провер", "готов")
    )
