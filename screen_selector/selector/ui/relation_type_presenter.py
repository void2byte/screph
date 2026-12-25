"""Localized labels for the canonical built-in relation catalog."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.domain.models import EdgeType


def relation_type_label(edge_type: EdgeType) -> str:
    if edge_type == EdgeType.DATASET_MODEL:
        return QCoreApplication.translate("RelationTypes", "Датасет → основная модель")
    if edge_type == EdgeType.ASSOCIATION:
        return QCoreApplication.translate("RelationTypes", "Ассоциация")
    if edge_type == EdgeType.HIERARCHY:
        return QCoreApplication.translate("RelationTypes", "Иерархия")
    raise ValueError(f"Unsupported relation type: {edge_type!r}")


def relation_type_description(edge_type: EdgeType) -> str:
    if edge_type == EdgeType.DATASET_MODEL:
        return QCoreApplication.translate(
            "RelationTypes",
            "Связь с датасетом как источником будущей основной модели. "
            "Изображение служит только точкой привязки на конвасе.",
        )
    if edge_type == EdgeType.ASSOCIATION:
        return QCoreApplication.translate(
            "RelationTypes",
            "Объекты связаны, но не управляют друг другом.",
        )
    if edge_type == EdgeType.HIERARCHY:
        return QCoreApplication.translate(
            "RelationTypes",
            "Источник становится родителем цели в дереве элементов.",
        )
    raise ValueError(f"Unsupported relation type: {edge_type!r}")


__all__ = ["relation_type_description", "relation_type_label"]
