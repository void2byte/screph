"""Bounded tray notification policy; no ownership of module operations."""

from __future__ import annotations

import time
from collections import OrderedDict


class TrayNotificationPolicy:
    def __init__(self, settings_manager, *, clock=time.monotonic):
        self.settings = settings_manager
        self.clock = clock
        self._recent: OrderedDict[tuple, float] = OrderedDict()

    def allows(self, *, title: str, message: str, category: str, severity: str,
               hidden: bool, available: bool, force: bool = False) -> bool:
        if not available:
            return False
        if force:
            return True
        attention = severity in {"warning", "error"}
        if not attention:
            if self.settings.get_setting("notifications.tray_mode", "selected") == "attention":
                return False
            if self.settings.get_setting("notifications.only_when_hidden", True) and not hidden:
                return False
            key = {"startup": "show_on_startup", "capture": "show_on_capture",
                   "save": "show_on_save", "recording": "show_on_recording",
                   "updates": "show_on_updates"}.get(category)
            if key and not self.settings.get_setting("notifications." + key, True):
                return False
        identity = (category, severity, title, message)
        now = self.clock()
        previous = self._recent.get(identity)
        if previous is not None and now - previous < 10:
            return False
        self._recent[identity] = now
        self._recent.move_to_end(identity)
        while len(self._recent) > 64:
            self._recent.popitem(last=False)
        return True
