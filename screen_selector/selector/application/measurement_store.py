"""Runtime store and selection state for image measurements."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from screen_selector.selector.domain.measurement import LineMeasurement


class MeasurementStore(QObject):
    measurements_changed = Signal(object)
    selection_changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._measurements: list[LineMeasurement] = []
        self._selected_id = ""

    @property
    def measurements(self) -> tuple[LineMeasurement, ...]:
        return tuple(self._measurements)

    @property
    def selected_id(self) -> str:
        return self._selected_id

    @property
    def selected(self) -> LineMeasurement | None:
        return self.find(self._selected_id) if self._selected_id else None

    def find(self, measurement_id: str) -> LineMeasurement | None:
        normalized_id = str(measurement_id or "").strip()
        for measurement in self._measurements:
            if measurement.measurement_id == normalized_id:
                return measurement
        return None

    def index_of(self, measurement_id: str) -> int:
        normalized_id = str(measurement_id or "").strip()
        for index, measurement in enumerate(self._measurements):
            if measurement.measurement_id == normalized_id:
                return index
        raise ValueError(f"Measurement not found: {measurement_id!r}")

    def insert(
        self,
        index: int,
        measurement: LineMeasurement,
        *,
        select: bool,
    ) -> None:
        if self.find(measurement.measurement_id) is not None:
            raise ValueError(
                f"Duplicate measurement id: {measurement.measurement_id!r}"
            )
        resolved_index = max(0, min(len(self._measurements), int(index)))
        self._measurements.insert(resolved_index, measurement)
        self.measurements_changed.emit(self.measurements)
        if select:
            self.select(measurement.measurement_id)

    def remove(self, measurement_id: str) -> LineMeasurement:
        index = self.index_of(measurement_id)
        measurement = self._measurements.pop(index)
        was_selected = self._selected_id == measurement.measurement_id
        self.measurements_changed.emit(self.measurements)
        if was_selected:
            replacement = ""
            if self._measurements:
                replacement_index = min(index, len(self._measurements) - 1)
                replacement = self._measurements[
                    replacement_index
                ].measurement_id
            self.select(replacement)
        return measurement

    def select(self, measurement_id: str) -> None:
        normalized_id = str(measurement_id or "").strip()
        if normalized_id and self.find(normalized_id) is None:
            raise ValueError(f"Measurement not found: {measurement_id!r}")
        if normalized_id == self._selected_id:
            return
        self._selected_id = normalized_id
        self.selection_changed.emit(normalized_id)

    def clear(self) -> None:
        if not self._measurements and not self._selected_id:
            return
        self._measurements.clear()
        self._selected_id = ""
        self.measurements_changed.emit(self.measurements)
        self.selection_changed.emit("")
