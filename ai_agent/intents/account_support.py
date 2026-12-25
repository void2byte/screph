"""Account Support task parsing and response construction."""

from __future__ import annotations


def _looks_like_account_open_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("аккаунт", "account")) and any(
        marker in text for marker in ("открой", "open", "покажи")
    )


def _looks_like_crash_report_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("crash", "краш", "авар", "report", "отчет")
    ) and any(
        marker in text for marker in ("объяс", "поясн", "послед", "что случ", "покажи")
    )


def _looks_like_updates_check_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("обнов", "update")) and any(
        marker in text for marker in ("проверь", "check", "поищи", "найди")
    )


def _looks_like_support_prepare_bundle_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("diagnostic", "диагност", "bundle", "бандл")
    ) and any(marker in text for marker in ("подготов", "создай", "собери", "export"))


def _looks_like_account_state_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("аккаунт", "account", "авторизац", "login")
    ) and any(
        marker in text
        for marker in ("объяс", "поясн", "статус", "состоя", "что с", "что сейчас")
    )


def _looks_like_crash_open_folder_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("crash", "краш", "авар", "report", "отчет")
    ) and any(
        marker in text for marker in ("папк", "folder", "директор", "открой", "open")
    )


def _looks_like_support_open_chat_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("support", "поддержк", "чат")) and any(
        marker in text for marker in ("открой", "open", "покажи")
    )


def _looks_like_support_requirements_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "diagnostic",
            "диагност",
            "bundle",
            "бандл",
            "support",
            "поддержк",
        )
    ) and any(
        marker in text
        for marker in ("требован", "что нужно", "объяс", "поясн", "состав")
    )


def _looks_like_updates_status_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("обнов", "update")) and any(
        marker in text
        for marker in ("объяс", "поясн", "статус", "состоя", "что сейчас")
    )


def _looks_like_account_auth_error_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("auth", "логин", "авторизац", "callback")
    ) and any(
        marker in text
        for marker in ("ошиб", "error", "проблем", "не работает", "почему")
    )


def _looks_like_updates_open_settings_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("обнов", "update")) and any(
        marker in text for marker in ("настрой", "settings", "открой", "open")
    )
