"""IDE interaction package with lazy top-level exports."""

from __future__ import annotations


__all__ = ["CodeInteractionBase", "CodeInteractionManager"]


def __getattr__(name: str):
    if name in {"CodeInteractionBase", "CodeInteractionManager"}:
        from .code_interaction import CodeInteractionBase, CodeInteractionManager

        return {
            "CodeInteractionBase": CodeInteractionBase,
            "CodeInteractionManager": CodeInteractionManager,
        }[name]
    raise AttributeError(name)
