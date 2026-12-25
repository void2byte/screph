"""Exclusive ownership of DXcam's process-wide output camera singletons."""

from __future__ import annotations

import threading

from .contracts import CaptureBackendError
from screph_process.messages import translate

_LOCK = threading.RLock()
_OWNERS: dict[tuple[object, int, int], object] = {}


def create_camera(module, *, owner: object, **kwargs):
    key = (module, kwargs["device_idx"], kwargs["output_idx"])
    with _LOCK:
        if key in _OWNERS:
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "DXcam output уже используется другой сессией захвата: device={value}, "
                    "output={value2}. Остановите её перед запуском.",
                ).format(value=key[1], value2=key[2])
            )
        camera = module.create(**kwargs)
        if getattr(camera, "is_capturing", False):
            raise CaptureBackendError(translate(
                "CaptureMessages",
                "DXcam вернул камеру, используемую другим потребителем.",
            ))
        _OWNERS[key] = owner
        return camera, key


def release_claim(key, *, owner: object) -> None:
    with _LOCK:
        if _OWNERS.get(key) is owner:
            del _OWNERS[key]


def reload_factory(module, reload):
    # Reloading DXcam changes the global factory, including its camera cache.
    with _LOCK:
        if any(key[0] is module for key in _OWNERS):
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "Нельзя обновить DXcam factory, пока другой capture session владеет "
                    "outputs.",
                )
            )
        return reload(module)
