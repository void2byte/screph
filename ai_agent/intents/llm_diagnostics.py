"""Llm Diagnostics task parsing and response construction."""

from __future__ import annotations


def _parse_llm_role(text: str) -> str:
    for role in (
        "agent",
        "cv",
        "codegen",
        "test",
        "semantic_selection",
        "model_training",
    ):
        if f"role={role}" in text or f"роль {role}" in text:
            return role
    return "agent"


def _looks_like_llm_usage_task(text: str) -> bool:
    return any(
        marker in text
        for marker in ("llm usage", "расход llm", "статистика llm", "токены llm")
    )


def _looks_like_llm_readiness_task(text: str) -> bool:
    return any(
        marker in text
        for marker in (
            "готов ли llm",
            "готовность llm",
            "llm readiness",
            "готов ли агент",
            "готов ли ассистент",
        )
    )


def _parse_llm_open_action(text: str) -> str:
    if not any(marker in text for marker in ("открой", "открыть", "open")):
        return ""
    if "llm" not in text:
        return ""
    if any(marker in text for marker in ("usage", "расход", "токен", "потреблен")):
        return "llm.open_usage_panel"
    if any(marker in text for marker in ("role", "роль", "модели для задач")):
        return "llm.open_role_selector"
    return "llm.open_settings"


def _looks_like_llm_profile_task(text: str) -> bool:
    return "llm" in text and any(
        marker in text for marker in ("профиль", "profile", "модель", "model")
    )


def _looks_like_llm_roles_task(text: str) -> bool:
    return "llm" in text and any(
        marker in text for marker in ("roles", "роли", "role selection", "выбор роли")
    )


def _looks_like_llm_network_access_task(text: str) -> bool:
    return "llm" in text and any(
        marker in text
        for marker in (
            "проверь доступ",
            "проверить доступ",
            "сетевая проверка",
            "network access check",
        )
    )
