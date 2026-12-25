"""Tree Module task parsing and response construction."""

from __future__ import annotations


def _looks_like_tree_module_create_agent_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("tree module", "module", "модул"))
        and any(
            marker in text
            for marker in ("agent_task", "agent task", "задач агент", "задачу агент")
        )
        and any(marker in text for marker in ("созд", "подготов", "create", "prepare"))
    )


def _looks_like_tree_module_send_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("tree module", "module", "модул")) and any(
        marker in text
        for marker in ("screph code", "codegen", "отправ", "передай", "handoff")
    )


def _looks_like_tree_module_copy_context(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("tree module", "module", "модул"))
        and any(marker in text for marker in ("контекст", "context"))
        and any(marker in text for marker in ("копир", "copy", "clipboard", "буфер"))
    )


def _looks_like_tree_module_refresh_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("tree module", "module", "модул")) and any(
        marker in text for marker in ("обнов", "refresh", "перегенер", "rebuild")
    )


def _looks_like_tree_module_create_task(text: str) -> bool:
    if not text or _looks_like_tree_module_create_agent_task(text):
        return False
    return any(
        marker in text for marker in ("tree module", "модул дерева", "tree модул")
    ) and any(marker in text for marker in ("созд", "create", "сделай", "export"))


def _looks_like_tree_module_freshness_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("tree module", "module", "модул")) and any(
        marker in text
        for marker in ("freshness", "fresh", "stale", "свеж", "устар", "актуаль")
    )


def _looks_like_tree_module_remove_binding_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("tree module", "module", "модул"))
        and any(marker in text for marker in ("привяз", "binding", "registry"))
        and any(marker in text for marker in ("удал", "remove", "отвяж", "unbind"))
    )


def _looks_like_tree_module_bulk_refresh_task(text: str) -> bool:
    if not text:
        return False
    return _looks_like_tree_module_refresh_task(text) and any(
        marker in text for marker in ("все", "all", "stale", "устаревш", "массов")
    )


def _looks_like_tree_module_context_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("tree module", "module", "модул")) and any(
        marker in text
        for marker in ("контекст", "context", "summary", "сводк", "summar")
    )
