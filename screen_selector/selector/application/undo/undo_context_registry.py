"""Registry that maps focus ownership to project or panel-local histories."""

from __future__ import annotations

from dataclasses import dataclass
import weakref

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from .history_contracts import HistoryAdapter, HistoryKey, HistoryScope


@dataclass(slots=True)
class _Registration:
    adapter: HistoryAdapter
    root_ref: weakref.ReferenceType[QWidget] | None
    history_slot: object
    destroyed_slot: object | None

    def root_widget(self) -> QWidget | None:
        return None if self.root_ref is None else self.root_ref()


class UndoContextRegistry(QObject):
    """Own the active routed history without owning the underlying state."""

    active_context_changed = Signal(object, str)
    active_history_changed = Signal()
    registry_changed = Signal()

    def __init__(self, *, project_generation: int = 0, parent=None) -> None:
        super().__init__(parent)
        self._project_generation = int(project_generation)
        self._registrations: dict[HistoryKey, _Registration] = {}
        self._project_key: HistoryKey | None = None
        self._active_key: HistoryKey | None = None
        self._generation_reset_plan = None

    @property
    def project_generation(self) -> int:
        return self._project_generation

    @property
    def active_key(self) -> HistoryKey | None:
        return self._active_key

    @property
    def active_adapter(self) -> HistoryAdapter | None:
        registration = self._registrations.get(self._active_key)
        return None if registration is None else registration.adapter

    @property
    def project_adapter(self) -> HistoryAdapter | None:
        registration = self._registrations.get(self._project_key)
        return None if registration is None else registration.adapter

    def adapter(self, key: HistoryKey) -> HistoryAdapter | None:
        registration = self._registrations.get(key)
        return None if registration is None else registration.adapter

    def keys(self) -> tuple[HistoryKey, ...]:
        return tuple(self._registrations)

    def register(
        self,
        adapter: HistoryAdapter,
        *,
        root_widget: QWidget | None = None,
        project_fallback: bool | None = None,
    ) -> HistoryKey:
        self._require_no_generation_reset()
        key = adapter.key
        if key.project_generation != self._project_generation:
            raise ValueError(
                "history generation does not match registry generation: "
                f"{key.project_generation} != {self._project_generation}"
            )
        self.unregister(key)

        # Panels/adapters can outlive the registry's native QObject during
        # Selector teardown. A Python closure is not a Qt receiver context:
        # keep no strong owner and never emit from a deleted registry wrapper.
        registry_ref = weakref.ref(self)

        def history_slot(key=key):
            registry = registry_ref()
            if registry is not None and isValid(registry):
                registry._on_history_changed(key)

        adapter.history_changed.connect(history_slot)
        destroyed_slot = None
        root_ref = None
        if root_widget is not None:
            root_ref = weakref.ref(root_widget)

            def destroyed_slot(*_args, key=key):
                registry = registry_ref()
                if registry is not None and isValid(registry):
                    if registry._generation_reset_plan is None:
                        registry.unregister(key)

            root_widget.destroyed.connect(destroyed_slot)
        self._registrations[key] = _Registration(
            adapter=adapter,
            root_ref=root_ref,
            history_slot=history_slot,
            destroyed_slot=destroyed_slot,
        )

        is_project = (
            key.scope is HistoryScope.PROJECT
            if project_fallback is None
            else bool(project_fallback)
        )
        if is_project:
            if self._project_key is not None and self._project_key != key:
                raise ValueError("only one project history may be registered")
            self._project_key = key
        if self._active_key is None:
            self._set_active(key if is_project else self._project_key, "register")
        self.registry_changed.emit()
        return key

    def unregister(self, key: HistoryKey) -> bool:
        self._require_no_generation_reset()
        registration = self._registrations.pop(key, None)
        if registration is None:
            return False
        self._disconnect_registration(registration)
        if self._project_key == key:
            self._project_key = None
        if self._active_key == key:
            self._set_active(self._project_key, "unregister")
        self.registry_changed.emit()
        return True

    @staticmethod
    def _disconnect_registration(registration):
        try:
            registration.adapter.history_changed.disconnect(
                registration.history_slot
            )
        except (RuntimeError, TypeError):
            pass
        root = registration.root_widget()
        if root is not None and registration.destroyed_slot is not None:
            try:
                root.destroyed.disconnect(registration.destroyed_slot)
            except (RuntimeError, TypeError):
                pass

    def activate(self, key: HistoryKey, *, reason: str = "explicit") -> bool:
        if self._generation_reset_plan is not None:
            return False
        if key not in self._registrations:
            return False
        self._set_active(key, reason)
        return True

    def activate_project(self, *, reason: str = "fallback") -> bool:
        if self._generation_reset_plan is not None:
            return False
        if self._project_key is None:
            self._set_active(None, reason)
            return False
        self._set_active(self._project_key, reason)
        return True

    def activate_for_widget(self, widget: QWidget | None) -> HistoryAdapter | None:
        """Activate the nearest registered root in the widget ancestry."""

        if self._generation_reset_plan is not None:
            return None
        current = widget
        while current is not None:
            for key, registration in tuple(self._registrations.items()):
                if key == self._project_key:
                    continue
                if registration.root_widget() is current:
                    self._set_active(key, "focus")
                    return registration.adapter
            try:
                current = current.parentWidget()
            except RuntimeError:
                current = None
        self.activate_project(reason="focus-fallback")
        return self.active_adapter

    def reset_for_project_generation(self, generation: int) -> None:
        """Invalidate every adapter from the previous document generation."""

        plan = self.prepare_project_generation_reset(generation)
        try:
            plan.commit()
        except BaseException:
            plan.rollback()
            raise
        plan.publish()

    def prepare_project_generation_reset(self, generation: int):
        from .registry_generation_reset import PreparedRegistryGenerationReset
        self._require_generation_reset_available()
        return PreparedRegistryGenerationReset(self, generation)

    def _require_no_generation_reset(self):
        if self._generation_reset_plan is not None:
            raise RuntimeError("History registry generation reset is awaiting publication")

    def _require_generation_reset_available(self):
        if QThread.currentThread() is not self.thread():
            raise RuntimeError("History registry reset requires its Qt owner thread")
        self._require_no_generation_reset()

    def _generation_reset_signature(self):
        return (self._project_generation, self._registrations, self._project_key, self._active_key,
                tuple((key, id(registration)) for key, registration in self._registrations.items()))

    def _set_active(self, key: HistoryKey | None, reason: str) -> None:
        if key is not None and key not in self._registrations:
            key = None
        if self._active_key == key:
            return
        self._active_key = key
        self.active_context_changed.emit(self.active_adapter, str(reason))
        self.active_history_changed.emit()

    def _on_history_changed(self, key: HistoryKey) -> None:
        if self._generation_reset_plan is None and key == self._active_key:
            self.active_history_changed.emit()

