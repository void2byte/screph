from __future__ import annotations

import importlib
import logging
import pkgutil
from types import ModuleType

logger = logging.getLogger(__name__)

_EXTENSION_CACHE: list[ModuleType] | None = None


def iter_extension_entries() -> list[ModuleType]:
    global _EXTENSION_CACHE
    if _EXTENSION_CACHE is not None:
        return list(_EXTENSION_CACHE)

    loaded: list[ModuleType] = []
    package_name = __name__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    for module_info in pkgutil.iter_modules(package.__path__):
        if not module_info.ispkg:
            continue
        entry_name = f"{package_name}.{module_info.name}.entry"
        try:
            loaded.append(importlib.import_module(entry_name))
        except ModuleNotFoundError:
            continue
        except Exception:
            logger.exception("Failed to load extension entry: %s", entry_name)
    _EXTENSION_CACHE = loaded
    return list(_EXTENSION_CACHE)
