"""QUndoCommand implementations for image measurement objects."""

from __future__ import annotations

from PySide6.QtGui import QUndoCommand

from screen_selector.selector.application.measurement_store import (
    MeasurementStore,
)
from screen_selector.selector.domain.measurement import LineMeasurement


class AddMeasurementCommand(QUndoCommand):
    def __init__(
        self,
        store: MeasurementStore,
        measurement: LineMeasurement,
    ) -> None:
        super().__init__("Add line measurement")
        self._store = store
        self._measurement = measurement
        self._index = len(store.measurements)
        self._previous_selection = store.selected_id

    def redo(self) -> None:
        self._store.insert(self._index, self._measurement, select=True)

    def undo(self) -> None:
        self._store.remove(self._measurement.measurement_id)
        self._store.select(self._previous_selection)


class DeleteMeasurementCommand(QUndoCommand):
    def __init__(
        self,
        store: MeasurementStore,
        measurement_id: str,
    ) -> None:
        measurement = store.find(measurement_id)
        if measurement is None:
            raise ValueError(f"Measurement not found: {measurement_id!r}")
        super().__init__("Delete line measurement")
        self._store = store
        self._measurement = measurement
        self._index = store.index_of(measurement_id)

    def redo(self) -> None:
        self._store.remove(self._measurement.measurement_id)

    def undo(self) -> None:
        self._store.insert(self._index, self._measurement, select=True)
