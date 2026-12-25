from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class TaskUIControls:
    chat_send_btn: Optional[object] = None
    chat_regen_btn: Optional[object] = None
    chat_apply_edit_btn: Optional[object] = None


class TaskUIState:
    def __init__(self, controls: TaskUIControls) -> None:
        self._c = controls

    def set_busy(self, busy: bool) -> None:
        enabled = not bool(busy)
        if self._c.chat_send_btn is not None:
            self._c.chat_send_btn.set_busy(busy)
            self._c.chat_send_btn.set_available(True)
        if self._c.chat_regen_btn is not None:
            self._c.chat_regen_btn.setEnabled(enabled)
        if self._c.chat_apply_edit_btn is not None:
            self._c.chat_apply_edit_btn.setEnabled(enabled)
