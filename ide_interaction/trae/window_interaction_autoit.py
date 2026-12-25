"""AutoIt-based window interaction helpers for Trae integration."""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional

try:
    import autoit
except Exception:  # pragma: no cover - optional dependency
    autoit = None

from ide_interaction.runtime_paths import get_trae_config_file

try:
    import win32gui
except Exception:  # pragma: no cover - optional dependency
    win32gui = None


CONFIG_FILE = str(get_trae_config_file())


def load_window_info() -> Optional[Dict[str, Any]]:
    """Load the previously selected window from the Trae config file."""
    try:
        if not os.path.exists(CONFIG_FILE):
            return None
        with open(CONFIG_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _normalize_window_info(window: Any) -> Optional[Dict[str, Any]]:
    if isinstance(window, dict):
        return dict(window)
    if isinstance(window, int):
        return {"hwnd": int(window)}
    text = str(window or "").strip()
    if text:
        return {"title": text}
    return None


def _window_spec(window_info: Dict[str, Any]) -> str:
    hwnd = window_info.get("hwnd")
    if hwnd:
        return f"[HANDLE:{int(hwnd)}]"
    return str(window_info.get("title") or "").strip()


def _resolve_hwnd(window_info: Dict[str, Any]) -> Optional[int]:
    if autoit is None:
        return None
    hwnd = window_info.get("hwnd")
    if hwnd:
        try:
            return int(hwnd)
        except Exception:
            return None
    title = str(window_info.get("title") or "").strip()
    if not title:
        return None
    try:
        handle = autoit.win_get_handle(title)
    except Exception:
        return None
    try:
        return int(handle)
    except Exception:
        return None


def _resolve_title(window_info: Dict[str, Any]) -> str:
    title = str(window_info.get("title") or "").strip()
    if title:
        return title
    hwnd = _resolve_hwnd(window_info)
    if hwnd and win32gui is not None:
        try:
            return str(win32gui.GetWindowText(hwnd) or "").strip()
        except Exception:
            return ""
    return ""


def window_exists(window: Any) -> bool:
    if autoit is None:
        return False
    window_info = _normalize_window_info(window)
    if not window_info:
        return False
    spec = _window_spec(window_info)
    if not spec:
        return False
    try:
        return autoit.win_exists(spec) != 0
    except Exception:
        return False


def get_window_pos(window: Any) -> Optional[tuple[int, int, int, int]]:
    if autoit is None:
        return None
    window_info = _normalize_window_info(window)
    if not window_info or not window_exists(window_info):
        return None
    try:
        pos = autoit.win_get_pos(_window_spec(window_info))
    except Exception:
        return None
    if not pos or len(pos) < 4:
        return None
    x1 = int(pos[0])
    y1 = int(pos[1])
    x2 = x1 + int(pos[2])
    y2 = y1 + int(pos[3])
    return (x1, y1, x2, y2)


def activate_window(window: Any) -> bool:
    if autoit is None:
        return False
    window_info = _normalize_window_info(window)
    if not window_info or not window_exists(window_info):
        return False
    spec = _window_spec(window_info)
    try:
        autoit.win_activate(spec)
        time.sleep(0.3)
        return bool(autoit.win_active(spec))
    except Exception:
        return False


def send_text_to_window(
    window: Any,
    text: str,
    with_focus: bool = False,
    press_enter: bool = True,
) -> bool:
    if autoit is None:
        return False
    window_info = _normalize_window_info(window)
    message = str(text or "")
    if not window_info or not message.strip():
        return False
    if not window_exists(window_info):
        return False
    if with_focus and not activate_window(window_info):
        return False
    spec = _window_spec(window_info)
    hwnd = _resolve_hwnd(window_info)
    if not spec or hwnd is None:
        return False
    try:
        try:
            autoit.win_set_state(spec, flag=0)
        except TypeError:
            autoit.win_set_state(spec, 0)
    except Exception:
        pass
    try:
        result = autoit.control_send_by_handle(hwnd, 0, message)
        if press_enter:
            autoit.control_send_by_handle(hwnd, 0, "{ENTER}")
    except Exception:
        return False
    return bool(result or result is None)


def send_text_to_target_window(text: str, with_focus: bool = False) -> bool:
    window_info = load_window_info()
    if not window_info:
        return False
    return send_text_to_window(window_info, text, with_focus=with_focus)


def main() -> None:
    window_info = load_window_info()
    if not window_info:
        print("First select a window using window_selector.py")
        return
    for remaining in range(3, 0, -1):
        print(f"Sending the text in {remaining}...")
        time.sleep(1)
    if send_text_to_window(window_info, "Это тестовое сообщение отправлено через PyAutoIt", with_focus=True):
        print("Text sent successfully")
    else:
        print("Failed to send the text")


class WindowInteraction:
    """Stateful helper around the selected Trae target window."""

    def __init__(self, hwnd: int | None = None):
        self.window_info = load_window_info() or {}
        if hwnd:
            self.window_info["hwnd"] = int(hwnd)
        resolved_title = _resolve_title(self.window_info)
        if resolved_title:
            self.window_info["title"] = resolved_title

    def load_config(self) -> bool:
        self.window_info = load_window_info() or {}
        resolved_title = _resolve_title(self.window_info)
        if resolved_title:
            self.window_info["title"] = resolved_title
        return bool(self.window_info)

    def set_window_info(self, window_info: Dict[str, Any]) -> None:
        self.window_info = dict(window_info or {})
        resolved_title = _resolve_title(self.window_info)
        if resolved_title:
            self.window_info["title"] = resolved_title

    def send_text(self, text: str, with_focus: bool = False) -> bool:
        return send_text_to_window(self.window_info, text, with_focus=with_focus)

    def window_exists(self, title: str | None = None) -> bool:
        target = {"title": title} if title else self.window_info
        return window_exists(target)

    def activate_window(self, title: str | None = None) -> bool:
        target = {"title": title} if title else self.window_info
        return activate_window(target)

    def update_window_info(self) -> bool:
        if not self.window_info or not self.window_exists():
            return False
        rect = get_window_pos(self.window_info)
        if rect is None:
            return False
        self.window_info["rect"] = rect
        resolved_title = _resolve_title(self.window_info)
        if resolved_title:
            self.window_info["title"] = resolved_title
        return True

    def get_window_info(self) -> dict:
        return dict(self.window_info or {})

    def send_text_with_countdown(self, text: str, delay: int = 3) -> bool:
        if not self.window_info or not self.window_exists():
            return False
        for remaining in range(max(0, int(delay)), 0, -1):
            print(f"{remaining}...")
            time.sleep(1)
        return self.send_text(text, with_focus=True)


if __name__ == "__main__":
    main()
