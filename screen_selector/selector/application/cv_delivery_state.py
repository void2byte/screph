"""One observable CV delivery profile for a Selector project."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from screen_selector.cv.delivery_contracts import CVDeliveryProfile


class CVDeliveryState(QObject):
    changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._profile = CVDeliveryProfile()

    @property
    def profile(self) -> CVDeliveryProfile:
        return self._profile

    def restore(self, payload: dict) -> None:
        profile = CVDeliveryProfile.from_dict(payload)
        if profile != self._profile:
            self._profile = profile
            self.changed.emit(profile)

    def set_mode(self, mode: str) -> None:
        self.restore(self._profile.with_mode(mode).to_dict())

    def reset(self) -> None:
        self.restore(CVDeliveryProfile().to_dict())
