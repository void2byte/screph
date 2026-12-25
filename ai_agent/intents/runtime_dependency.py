"""Runtime Dependency task parsing and response construction."""

from __future__ import annotations


def _looks_like_runtime_dependency_use_downloaded_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("runtime dependency", "runtime pack", "downloaded", "скачан")
    ) and any(
        marker in text for marker in ("использ", "use", "выбери", "select", "подключ")
    )


def _looks_like_runtime_dependency_repair_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "runtime dependency",
            "runtime dependencies",
            "runtime",
            "зависим",
        )
    ) and any(marker in text for marker in ("repair", "почин", "исправ", "восстанов"))


def _looks_like_runtime_dependency_status_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "runtime dependency",
            "runtime dependencies",
            "runtime depend",
            "зависим",
        )
    ) and any(
        marker in text for marker in ("объяс", "поясн", "статус", "состоя", "что с")
    )


def _looks_like_runtime_dependency_open_cache_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "runtime dependency",
            "runtime dependencies",
            "runtime pack",
            "cache",
            "кеш",
        )
    ) and any(marker in text for marker in ("cache", "кэш", "кеш"))


def _looks_like_runtime_dependency_open_settings_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("runtime dependency", "runtime dependencies", "зависим")
    ) and any(marker in text for marker in ("настрой", "settings", "открой", "open"))


def _looks_like_runtime_dependency_plan_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("runtime dependency", "runtime dependencies", "зависим")
    ) and any(marker in text for marker in ("plan", "план", "что делать", "вариант"))


def _looks_like_runtime_dependency_download_external_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("runtime dependency", "runtime pack", "external pack", "внешн")
    ) and any(marker in text for marker in ("скач", "download", "external", "внешн"))


def _looks_like_runtime_dependency_remove_local_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "runtime dependency",
            "runtime dependencies",
            "runtime",
            "local",
            "локальн",
            "зависим",
        )
    ) and any(marker in text for marker in ("remove", "удал", "delete", "снести"))


def _looks_like_runtime_dependency_verify_external_pack_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "runtime dependency",
            "runtime pack",
            "external pack",
            "external payload",
            "внешн",
            "runtime архив",
        )
    ) and any(
        marker in text for marker in ("проверь", "verify", "валид", "check", "провер")
    )


def _looks_like_runtime_dependency_clear_cache_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "runtime dependency",
            "runtime pack",
            "cache",
            "кэш",
            "кеш",
            "скачан",
        )
    ) and any(
        marker in text for marker in ("очист", "удал", "clear", "remove", "сброс")
    )


def _looks_like_runtime_dependency_open_log_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "runtime dependency",
            "runtime dependencies",
            "зависим",
            "installer",
        )
    ) and any(marker in text for marker in ("log", "логи", "лог", "журнал"))
