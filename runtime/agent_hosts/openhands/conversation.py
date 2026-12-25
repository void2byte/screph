"""Explicit SDK composition instead of ambient user/project agent discovery."""

import atexit
import os
from pathlib import Path


def native_storage_path(path: str | Path) -> Path:
    """Keep SDK atomic history writes within Windows' extended path namespace."""
    value = os.path.abspath(path)
    if os.name == "nt" and not value.startswith("\\\\?\\"):
        value = "\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value
    return Path(value)


def scoped_local_conversation_class(base_class: type) -> type:
    """Isolate SDK discovery overrides in the OpenHands integration owner.

    Callers may register their own agents explicitly. An application agent
    never acquires coding agents, hooks or filesystem tools from user files.
    """
    if not isinstance(base_class, type):
        raise TypeError("OpenHands LocalConversation primitive must be a class.")

    class ScrephLocalConversation(base_class):
        @staticmethod
        def get_persistence_dir(persistence_base_dir, conversation_id):
            # Event filenames include UUIDs and atomic-write suffixes. A normal
            # session directory can exceed MAX_PATH only when an event is saved.
            return str(native_storage_path(base_class.get_persistence_dir(persistence_base_dir, conversation_id)))

        def _ensure_plugins_loaded(self) -> None:
            # SDK 1.47 automatically discovers user/project plugins, MCP servers
            # and hooks even with plugins=[]. Screph composes these explicitly
            # through its owners; ambient files must never grant new tools.
            if self._plugin_specs or self._pending_hook_config:
                raise ValueError("Screph requires explicitly scoped plugin/hook adapters")
            self._plugins_loaded = True

        def _register_file_based_agents(self) -> None:
            return None

        def close(self) -> None:
            try:
                super().close()
            finally:
                # The SDK registers a bound callback on every construction.
                # Explicitly closed turns must not retain tools and GUI leases.
                atexit.unregister(self.close)

    return ScrephLocalConversation
