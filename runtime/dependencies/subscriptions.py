"""In-process subscriptions for runtime dependency state updates."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from threading import RLock
from typing import Callable

from .state_store import RuntimeDependencySnapshot


logger = logging.getLogger(__name__)

RuntimeDependencyCallback = Callable[[RuntimeDependencySnapshot], None]


@dataclass(frozen=True)
class RuntimeDependencySubscription:
    """Handle returned to UI modules that subscribe to dependency updates."""

    _hub: "RuntimeDependencySubscriptionHub"
    _callback: RuntimeDependencyCallback

    def unsubscribe(self) -> None:
        self._hub.unsubscribe(self._callback)


class RuntimeDependencySubscriptionHub:
    """Small callback hub shared by dependency-aware UI surfaces."""

    def __init__(self) -> None:
        self._callbacks: list[RuntimeDependencyCallback] = []
        self._lock = RLock()

    def subscribe(
        self,
        callback: RuntimeDependencyCallback,
    ) -> RuntimeDependencySubscription:
        with self._lock:
            if callback not in self._callbacks:
                self._callbacks.append(callback)
        return RuntimeDependencySubscription(self, callback)

    def unsubscribe(self, callback: RuntimeDependencyCallback) -> None:
        with self._lock:
            self._callbacks = [
                existing for existing in self._callbacks if existing is not callback
            ]

    def notify(self, snapshot: RuntimeDependencySnapshot) -> None:
        with self._lock:
            callbacks = list(self._callbacks)
        for callback in callbacks:
            try:
                callback(snapshot)
            except Exception:
                logger.exception("Runtime dependency subscriber failed")


_DEFAULT_HUB = RuntimeDependencySubscriptionHub()


def get_runtime_dependency_subscription_hub() -> RuntimeDependencySubscriptionHub:
    return _DEFAULT_HUB
