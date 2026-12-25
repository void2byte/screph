"""Selection owner and immutable request preparation for WindowCommander."""

import threading

from .input_contract import InputFailure, InputOptions, InputRequest, InputStatus
from .input_executor import InputExecutor, validate_request
from .native_windows import NativeWindows
from ..settings_access import default_window_commander_settings


class WindowManager:
    def __init__(self, logger, *, native=None):
        self.logger = logger
        self.native = native if native is not None else NativeWindows()
        self.executor = InputExecutor(self.native, logger)
        self.settings = default_window_commander_settings()
        self.window_info = None
        self._target = None

    def select_window(self):
        from .window_selector import WindowSelector

        selection = WindowSelector(self.logger).select_window()
        if selection:
            self.accept_selection(*selection)
        return self.get_window_info() if selection else None

    def set_window_info(self, info):
        target = self.native.bind(info["hwnd"])
        self.accept_selection(info, target)

    def accept_selection(self, info, target):
        try:
            self.native.check_target(target)
            if any(
                info.get(key) != value
                for key, value in (
                    ("hwnd", target.hwnd),
                    ("pid", target.pid),
                    ("class_name", target.class_name),
                )
            ):
                raise InputFailure(InputStatus.TARGET_CHANGED)
        except Exception:
            self.native.unbind(target)
            raise
        self.clear_window_info()
        self._target, self.window_info = target, dict(info)

    def get_window_info(self):
        return dict(self.window_info) if self.window_info is not None else None

    def clear_window_info(self):
        if self._target is not None:
            self.native.unbind(self._target)
        self._target = self.window_info = None

    def prepare(self, kind, value, *, with_focus=False):
        if self._target is None:
            raise InputFailure(InputStatus.TARGET_CHANGED)
        self.native.check_target(self._target)
        request = InputRequest(
            self._target,
            kind,
            value,
            InputOptions(
                self.settings["char_delay"],
                self.settings["click_duration"],
                self.settings["message_timeout_ms"],
                self.settings["operation_timeout_s"],
            ),
            with_focus,
        )
        validate_request(request)
        return request

    def execute(self, request, cancel=None):
        return self.executor.execute(
            request, cancel if cancel is not None else threading.Event()
        )

    def apply_settings(self, settings):
        merged = {**self.settings, **settings}
        InputOptions(
            merged["char_delay"],
            merged["click_duration"],
            merged["message_timeout_ms"],
            merged["operation_timeout_s"],
        )
        self.settings = merged
