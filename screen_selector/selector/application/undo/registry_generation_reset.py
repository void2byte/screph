"""Prepared reset of history routing, independently of the history service."""
from PySide6.QtCore import QThread
from shiboken6 import isValid


class PreparedRegistryGenerationReset:
    def __init__(self, registry, generation):
        generation = int(generation)
        if generation < 0:
            raise ValueError("project generation must be non-negative")
        self.generation = generation
        self._registry = registry
        self._before = (registry._project_generation, registry._registrations,
                        registry._project_key, registry._active_key)
        self._after = ((generation, {}, None, None)
                       if generation != registry.project_generation else self._before)
        self._signature = registry._generation_reset_signature()
        self._state = "prepared"
        self._publication_errors = ()
        self.check_current()

    def _require_thread(self):
        if QThread.currentThread() is not self._registry.thread():
            raise RuntimeError("History registry reset requires its Qt owner thread")

    def _require_old_owners(self):
        for registration in self._before[1].values():
            root = registration.root_widget()
            if (not isValid(registration.adapter)
                    or (registration.root_ref is not None and (root is None or not isValid(root)))):
                raise RuntimeError("Prepared history registry owner was destroyed")

    def check_current(self):
        self._require_thread()
        registry = self._registry
        if self._state == "prepared":
            registry._require_generation_reset_available()
            self._require_old_owners()
        elif self._state == "committed":
            if registry._generation_reset_plan is not self:
                raise RuntimeError("History registry reset owner changed")
        else:
            raise RuntimeError("History registry reset is no longer active")
        if registry._generation_reset_signature() != self._signature:
            raise RuntimeError("History registry changed during project preparation")

    def _install(self, state):
        (self._registry._project_generation, self._registry._registrations,
         self._registry._project_key, self._registry._active_key) = state

    def commit(self):
        if self._state == "published":
            return
        self.check_current()
        if self._state == "committed":
            return
        self._install(self._after)
        self._registry._generation_reset_plan = self
        self._signature = self._registry._generation_reset_signature()
        self._state = "committed"

    def rollback(self):
        self._require_thread()
        if self._state == "rolled_back":
            return
        if self._state == "published":
            raise RuntimeError("Published history registry cannot be rolled back")
        if self._state == "committed":
            self.check_current()
            self._require_old_owners()
            self._install(self._before)
            self._registry._generation_reset_plan = None
        self._state = "rolled_back"

    def publish(self):
        self._require_thread()
        if self._state == "published":
            return self._publication_errors
        self.check_current()
        if self._state != "committed":
            raise RuntimeError("History registry reset was not accepted")
        self._state = "published"
        errors = []
        changed = self._after is not self._before
        if changed:
            for registration in self._before[1].values():
                try:
                    self._registry._disconnect_registration(registration)
                except Exception as error:
                    errors.append(error)
        self._registry._generation_reset_plan = None
        if changed:
            callbacks = []
            if self._before[3] is not None:
                callbacks.extend((
                    lambda: self._registry.active_context_changed.emit(None, "generation-reset"),
                    self._registry.active_history_changed.emit,
                ))
            callbacks.append(self._registry.registry_changed.emit)
            for callback in callbacks:
                try:
                    callback()
                except Exception as error:
                    errors.append(error)
        self._publication_errors = tuple(errors)
        return self._publication_errors
