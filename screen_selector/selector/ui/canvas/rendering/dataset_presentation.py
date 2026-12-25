"""Dataset presentation data for Learning areas on the selector Canvas."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.creation_tools import (
    learning_handoff_route_from_properties,
)
from screen_selector.selector.domain.dataset_relations import dataset_binding
from screen_selector.selector.domain.dataset_annotations import dataset_annotation


@dataclass(frozen=True, slots=True)
class DatasetPresentation:
    dataset_id: str = ""
    dataset_name: str = ""
    class_id: str = ""
    class_name: str = ""
    route: str = ""

    @property
    def imported(self) -> bool:
        return bool(self.dataset_id)

    @property
    def caption(self) -> str:
        if not self.imported:
            return QCoreApplication.translate(
                "DatasetAreaPresentation",
                "Датасет · ожидает импорта",
            )
        dataset = self.dataset_name or self.dataset_id
        class_name = self.class_name or self.class_id
        return (
            QCoreApplication.translate(
                "DatasetAreaPresentation",
                "Датасет: {dataset}\nКласс: {class_name}",
            ).format(dataset=dataset, class_name=class_name)
            if class_name
            else QCoreApplication.translate(
                "DatasetAreaPresentation",
                "Датасет: {dataset}",
            ).format(dataset=dataset)
        )

    @property
    def compact_caption(self) -> str:
        """One-line identity retained when nearby captions are crowded."""
        if not self.imported:
            return QCoreApplication.translate(
                "DatasetAreaPresentation", "Ожидает импорта"
            )
        dataset = self.dataset_name or self.dataset_id
        class_name = self.class_name or self.class_id
        return f"{dataset} · {class_name}" if class_name else dataset


def dataset_presentation(element: object) -> DatasetPresentation | None:
    """Resolve strict annotation metadata without changing the domain object."""

    properties = getattr(element, "properties", {})
    route = learning_handoff_route_from_properties(properties)
    binding = dataset_binding(element)
    if not route and binding is None:
        return None

    annotation = dataset_annotation(element)
    annotation = annotation or {}
    dataset_id = str(
        annotation.get("dataset_id") or (binding or {}).get("dataset_id") or ""
    ).strip()
    dataset_name = str((binding or {}).get("name") or "").strip()
    return DatasetPresentation(
        dataset_id=dataset_id,
        dataset_name=dataset_name,
        class_id=str(annotation.get("class_id") or "").strip(),
        class_name=str(annotation.get("class_name") or "").strip(),
        route=route,
    )
