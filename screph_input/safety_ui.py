"""Native safety presentation for both CLI and embedded input consumers.

This module holds what every desktop shares and the Windows presentation, whose
HWND work belongs to its message-pump thread; ``safety_x11`` is the Linux one.
Input core remains Qt-free; no QApplication is created in a generated program's
worker thread.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
from uuid import uuid4
from screph_input.input_devices.windows_coordinates import physical_coordinates
from screph_process.messages import translate


INDICATOR_WIDTH, INDICATOR_HEIGHT = 560, 96


def _play_admission_tone():
    """Bounded native-lane tone; successful API return cannot prove audibility."""
    import winsound
    winsound.Beep(880, 120)


def warning_monitor_info(device=None):
    """Explicit identity has no fallback; presentation never selects input."""
    if sys.platform.startswith("linux"):
        from .safety_x11 import warning_monitor_info as x11_monitor_info
        return x11_monitor_info(device)
    import win32api
    import win32con
    import win32gui
    with physical_coordinates():
        if device is not None:
            if not isinstance(device, str) or not device or len(device) > 128 or "\0" in device:
                raise ValueError("An exact warning monitor device identity is required")
            for monitor, _dc, _rect in win32api.EnumDisplayMonitors():
                info = win32api.GetMonitorInfo(monitor)
                if info["Device"] == device:
                    return info
            raise RuntimeError("The requested warning monitor is unavailable: " + device)
        foreground = win32gui.GetForegroundWindow()
        return win32api.GetMonitorInfo(win32api.MonitorFromWindow(foreground, win32con.MONITOR_DEFAULTTOPRIMARY))


def exclude_window_from_capture(hwnd):
    """Reject unsupported OS/DWM/readback; never replace capture pixels."""
    if sys.platform != "win32" or sys.getwindowsversion().build < 19041:
        raise RuntimeError("Capture-safe input indicator requires Windows 10 version 2004 or newer")
    dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
    enabled = wintypes.BOOL()
    if dwm.DwmIsCompositionEnabled(ctypes.byref(enabled)) != 0 or not enabled.value:
        raise RuntimeError("DWM composition is required for capture exclusion")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user.SetWindowDisplayAffinity.restype = wintypes.BOOL
    user.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowDisplayAffinity.restype = wintypes.BOOL
    if not user.SetWindowDisplayAffinity(hwnd, 0x11):
        raise ctypes.WinError(ctypes.get_last_error())
    actual = wintypes.DWORD()
    if not user.GetWindowDisplayAffinity(hwnd, ctypes.byref(actual)) or actual.value != 0x11:
        raise RuntimeError("Capture exclusion could not be confirmed for the input safety window")
    return actual.value


def indicator_label(status, label_idle):
    """What the operator reads on the warning: the state of input and, if any, the time left."""
    if status.state != "ready":
        return translate("InputEmergencySafety", "Screph · ввод остановлен")
    if status.phase == "stopped_idle":
        return translate("InputEmergencySafety", "Screph · ввод остановлен")
    if status.phase == "idle" and label_idle is not None:
        return label_idle
    if status.phase == "operator_active":
        return translate("InputEmergencySafety", "Screph · управление у пользователя")
    if status.phase == "waiting_control":
        return translate("InputEmergencySafety", "Screph · ожидание управления")
    if status.phase == "control_unavailable":
        return translate("InputEmergencySafety", "Screph · восстановление связи")
    if status.phase == "manual_pause":
        return translate("InputEmergencySafety", "Screph · пауза Ctrl+Alt+S+T")
    if status.phase == "restoring_focus":
        return translate("InputEmergencySafety", "Screph · восстанавливаю фокус приложения")
    if status.phase == "waiting_target":
        return translate("InputEmergencySafety", "Screph · вернитесь в исходное окно")
    seconds = max(1, (status.remaining_ms + 999) // 1000)
    if status.phase == "resume_wait":
        if not status.remaining_ms:
            return translate("InputEmergencySafety", "Screph · управление у пользователя")
        return translate("InputEmergencySafety", "Screph · продолжение через {0} с покоя").format(seconds)
    if status.phase in {"preparing", "warning"} and status.remaining_ms:
        return translate("InputEmergencySafety", "Screph · ввод через {0} с").format(seconds)
    return translate("InputEmergencySafety", "Screph · ввод активен")


class InputSafetyHost:
    """Startup and admission order shared by the native presentations of every desktop.

    A subclass owns the native windows and the emergency keyboard observer on the
    thread that runs ``_run``; it sets ``_ready`` once both work.
    """

    def __init__(self, coordinator, *, monitor_device=None, session_view=None, startup_timeout_s=5.0):
        from .settings_specs import SAFETY_STARTUP_SPEC
        self.startup_timeout_s = float(SAFETY_STARTUP_SPEC.validate(startup_timeout_s))
        self.coordinator = coordinator
        self._monitor_device = monitor_device
        self._session_view = session_view
        self._presented_device = None
        self._ready = threading.Event()
        self._thread = None
        self._error = None
        self._stop = threading.Event()
        self._observer = None
        self.indicator_hwnd = self.dialog_hwnd = 0
        self._dialog_generation = None
        self._presentation_generation = None
        self._warning_audio_generation = None
        self.monitor_rect = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="input-safety-native-ui", daemon=True)
        self._thread.start()
        if not self._ready.wait(self.startup_timeout_s):
            from .input_log import note
            note("safety presentation not ready after %.1f s", self.startup_timeout_s, level=40)
            self._stop.set()
            self.close()
            raise RuntimeError("Input safety presentation startup timed out")
        if self._error is not None:
            raise RuntimeError("Input safety presentation is unavailable: " + str(self._error)) from self._error

    def _run(self):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def _play_tone(self):
        raise NotImplementedError

    def _announce_warning(self, generation):
        """Always acknowledge the visible indicator. Only timed admissions play a tone.

        This runs only on the existing native message-pump thread, never Qt.
        The separate keyboard observer remains available during the 120ms tone.
        Ending an admission (last receiver closes) advances owner generation.
        """
        if threading.current_thread() is not self._thread:
            raise RuntimeError("Input warning audio requires the native presentation thread")
        def current():
            status = self.coordinator.status()
            return (not self._stop.is_set() and status.state == "ready" and
                    status.phase == "preparing" and status.generation == generation)
        if not current():
            return
        if self._warning_audio_generation != generation and self.coordinator.status().remaining_ms:
            self._warning_audio_generation = generation
            self._play_tone()
        # Audio is bounded but synchronous on this non-Qt lane. A keyboard
        # panic, last-client cancellation or Continue may revoke it meanwhile.
        if current():
            self.coordinator.publish_warning_visible(generation)


class WindowsInputSafetyHost(InputSafetyHost):
    def __init__(self, coordinator, **options):
        super().__init__(coordinator, **options)
        self.dpi_receipt = None
        self._class_name = "ScrephInputSafety-" + uuid4().hex

    def start(self):
        if sys.platform != "win32":
            raise RuntimeError("Capture-safe input presentation is unsupported on this platform")
        super().start()

    def _play_tone(self):
        _play_admission_tone()

    def _run(self):
        import win32api
        import win32con as c
        import win32gui as g
        from screph_input.input_devices.emergency_windows import WindowsEscapeObserver
        from .safety_overlay import NativeWarningSurface, WARNING_COLOR_KEY
        surface = None
        dpi_context, dpi_active = physical_coordinates(), False
        indicator, dialog = 0, 0
        try:
            self.dpi_receipt = dpi_context.__enter__()
            dpi_active = True
            # Windows 10 DWM refuses capture exclusion for per-pixel layered
            # windows. A color-keyed layered window still allows native readback.
            surface = NativeWarningSurface(color_keyed=sys.getwindowsversion().build < 22000)
            def refresh():
                self.coordinator.service_latch()
                if not self._observer.running:
                    self.coordinator.platform_failed("Emergency keyboard observer stopped")
                status = self.coordinator.status()
                label_idle, device = self._session_view() if self._session_view else (None, self._monitor_device)
                if status.phase == "idle" and label_idle is None:
                    g.ShowWindow(indicator, c.SW_HIDE)
                else:
                    if (self.monitor_rect is None or device != self._presented_device or
                            (status.state == "ready" and self._presentation_generation != status.generation)):
                        monitor = warning_monitor_info(device)
                        self.monitor_rect = monitor["Monitor"]
                        _wl, wt, wr, _wb = monitor["Work"]
                        g.SetWindowPos(dialog, c.HWND_TOPMOST, wr - 500, wt + 62, 480, 170, c.SWP_NOACTIVATE)
                        self._presentation_generation = status.generation
                        self._presented_device = device
                    label = indicator_label(status, label_idle)
                    controls = translate("InputEmergencySafety", "Пауза Ctrl+Alt+S+T · Стоп Esc ×3")
                    # A small click-through plaque, never a full-screen layer: a topmost window over
                    # an exclusive fullscreen application makes Windows minimize it.
                    ml, mt, mr, _mb = self.monitor_rect
                    width = min(mr - ml, INDICATOR_WIDTH)
                    left = ml + (mr - ml - width) // 2
                    surface.update(indicator, (left, mt, left + width, mt + INDICATOR_HEIGHT), label, controls)
                    accessible_label = label + " · " + controls
                    if g.GetWindowText(indicator) != accessible_label:
                        g.SetWindowText(indicator, accessible_label)
                    if not g.IsWindowVisible(indicator):
                        g.ShowWindow(indicator, c.SW_SHOWNOACTIVATE)
                    if status.state == "ready" and status.phase == "preparing":
                        if ctypes.WinDLL("dwmapi").DwmFlush() != 0:
                            raise RuntimeError("Input warning compositor completion failed")
                        self._announce_warning(status.generation)
                if status.state in {"latched", "finished"}:
                    description = self.coordinator.describe_dialog()
                    g.SetWindowText(dialog, translate("InputEmergencySafety", "Аварийная остановка ввода") + " — " + status.execution_name)
                    g.SetWindowText(self._continue_button, description["buttons"][0]["label"])
                    if not description["presentation_requested"]:
                        g.ShowWindow(dialog, c.SW_HIDE)
                        self.coordinator.publish_dialog_visibility(status.generation, False)
                    elif self._dialog_generation != status.generation:
                        self._dialog_generation = status.generation
                        self._description = description
                        g.ShowWindow(dialog, c.SW_SHOWNOACTIVATE)
                        self.coordinator.publish_dialog_visibility(status.generation, True)
                    g.EnableWindow(self._continue_button, description["buttons"][0]["enabled"])
                    g.EnableWindow(self._finish_button, description["buttons"][1]["enabled"])
                    g.SetWindowText(self._finish_button, description["buttons"][1]["label"])
                    g.SetWindowText(self._detail, translate("InputEmergencySafety", "Esc ×3 или Ctrl+Alt+Pause. Освобождение ввода:") + " " + status.release_status + "\n" + status.finish_status)
                else:
                    g.ShowWindow(dialog, c.SW_HIDE)
                    self.coordinator.publish_dialog_visibility(status.generation, False)
            def procedure(hwnd, message, wparam, lparam):
                if message == 0x401:
                    g.PostQuitMessage(0)
                    return 0
                if message == c.WM_CLOSE:
                    if hwnd == dialog:
                        description = self.coordinator.describe_dialog()
                        if description["state"] in {"latched", "finished"}:
                            self.coordinator.resolve_dialog(dialog_id=description["dialog_id"],
                                generation=description["generation"], button="close")
                        g.ShowWindow(hwnd, c.SW_HIDE)  # Dismissal is not Continue.
                        self.coordinator.publish_dialog_visibility(description["generation"], False)
                    return 0
                if message == c.WM_NCHITTEST and hwnd == indicator:
                    return c.HTTRANSPARENT
                if message == c.WM_MOUSEACTIVATE and hwnd == indicator:
                    return c.MA_NOACTIVATE
                if hwnd == indicator and surface.color_keyed:
                    if message == c.WM_ERASEBKGND:
                        return 1
                    if message == c.WM_PAINT:
                        try:
                            surface.paint(hwnd)
                        except BaseException as exc:
                            self._error = exc
                            self.coordinator.platform_failed(str(exc))
                            self.coordinator.service_latch()
                        return 0
                if message in (c.WM_TIMER, 0x402):
                    try:
                        refresh()
                    except BaseException as exc:
                        self._error = exc
                        self.coordinator.platform_failed(str(exc))
                        self.coordinator.service_latch()
                    return 0
                if message == c.WM_COMMAND and hwnd == dialog and (wparam & 0xFFFF) in (1001, 1002):
                    description = self._description
                    try:
                        self.coordinator.resolve_dialog(dialog_id=description["dialog_id"],
                            generation=description["generation"], button="continue" if (wparam & 0xFFFF) == 1001 else "finish")
                    except Exception as exc:
                        g.SetWindowText(self._detail, str(exc)[:300])
                    return 0
                return g.DefWindowProc(hwnd, message, wparam, lparam)
            instance = win32api.GetModuleHandle(None)
            cls = g.WNDCLASS()
            cls.hInstance, cls.lpszClassName, cls.lpfnWndProc = instance, self._class_name, procedure
            cls.hbrBackground = c.COLOR_WINDOW + 1
            cls.hCursor = g.LoadCursor(0, c.IDC_ARROW)
            g.RegisterClass(cls)
            monitor = warning_monitor_info(self._monitor_device)
            left, top, right, bottom = monitor["Work"]
            base = c.WS_EX_TOPMOST | c.WS_EX_TOOLWINDOW | c.WS_EX_LAYERED
            indicator = g.CreateWindowEx(base | c.WS_EX_NOACTIVATE | c.WS_EX_TRANSPARENT,
                self._class_name, "", c.WS_POPUP,
                left, top, 1, 1, 0, 0, instance, None)
            dialog = g.CreateWindowEx(base, self._class_name, translate("InputEmergencySafety", "Аварийная остановка ввода"),
                c.WS_OVERLAPPED | c.WS_CAPTION | c.WS_SYSMENU, right - 500, top + 62, 480, 170,
                0, 0, instance, None)
            self.indicator_hwnd, self.dialog_hwnd = indicator, dialog
            if surface.color_keyed:
                g.SetLayeredWindowAttributes(indicator, WARNING_COLOR_KEY, 0, c.LWA_COLORKEY)
            # On the per-pixel path SetLayeredWindowAttributes would break the
            # indicator's UpdateLayeredWindow calls.
            g.SetLayeredWindowAttributes(dialog, 0, 255, c.LWA_ALPHA)
            for hwnd in (indicator, dialog):
                exclude_window_from_capture(hwnd)
            self._detail = g.CreateWindow("STATIC", translate("InputEmergencySafety", "Ввод остановлен"), c.WS_CHILD | c.WS_VISIBLE,
                                         12, 12, 450, 45, dialog, 0, instance, None)
            self._continue_button = g.CreateWindow("BUTTON", translate("InputEmergencySafety", "Продолжить принимать данные"),
                c.WS_CHILD | c.WS_VISIBLE | c.BS_PUSHBUTTON, 12, 72, 242, 30, dialog, 1001, instance, None)
            self._finish_button = g.CreateWindow("BUTTON", translate("InputEmergencySafety", "Завершить выполнение ввода"),
                c.WS_CHILD | c.WS_VISIBLE | c.BS_PUSHBUTTON, 260, 72, 200, 30, dialog, 1002, instance, None)
            self._observer = WindowsEscapeObserver(self.coordinator.latch_by_keys, self.coordinator.toggle_pause)
            if self._stop.is_set():
                return
            self._observer.start()
            ctypes.WinDLL("user32").SetTimer(wintypes.HWND(indicator), 1, 50, None)
            refresh()
            self._ready.set()
            g.PumpMessages()
        except BaseException as exc:
            self._error = exc
            self.coordinator.platform_failed(str(exc))
            self._ready.set()
        finally:
            self.coordinator.platform_failed("Input safety presentation stopped")
            self.coordinator.service_latch()
            if self._observer is not None:
                self._observer.close()
            if surface is not None:
                surface.close()
            for hwnd in (dialog, indicator):
                if hwnd and g.IsWindow(hwnd):
                    g.DestroyWindow(hwnd)
            try:
                g.UnregisterClass(self._class_name, win32api.GetModuleHandle(None))
            except Exception:
                pass
            if dpi_active:
                dpi_context.__exit__(None, None, None)

    def close(self):
        import win32gui
        self._stop.set()
        if self.indicator_hwnd and win32gui.IsWindow(self.indicator_hwnd):
            win32gui.PostMessage(self.indicator_hwnd, 0x401, 0, 0)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(3)
            if self._thread.is_alive():
                raise RuntimeError("Input safety presentation is still stopping")
        # This host is process-scoped, not owned by one input client. Ordinary
        # client close never destroys the safety surface or clears the latch.

    def request_warning(self, generation):
        import win32gui
        if self._error is not None or (self._ready.is_set() and not win32gui.IsWindow(self.indicator_hwnd)):
            raise RuntimeError("Input warning native owner is unavailable")
        if self.indicator_hwnd and win32gui.IsWindow(self.indicator_hwnd):
            win32gui.PostMessage(self.indicator_hwnd, 0x402, 0, 0)

    def assert_dispatch_ready(self):
        if self._error is not None or self._thread is None or not self._thread.is_alive() or self._observer is None:
            raise RuntimeError("Input safety native presentation is unavailable")
        self._observer.assert_registration_owned()
        import win32gui
        if not win32gui.IsWindowVisible(self.indicator_hwnd):
            raise RuntimeError("Input warning is not visible")
        user = ctypes.WinDLL("user32", use_last_error=True)
        user.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user.GetWindowDisplayAffinity.restype = wintypes.BOOL
        affinity = wintypes.DWORD()
        if not user.GetWindowDisplayAffinity(self.indicator_hwnd, ctypes.byref(affinity)) or affinity.value != 0x11:
            raise RuntimeError("Input warning capture exclusion is unavailable")


def native_safety_host(coordinator, **options):
    """Apply the same startup budget to standalone and supervised indicators."""
    from .settings import load_input_emulation_settings
    from .timeout_profile import effective_settings
    settings = effective_settings(load_input_emulation_settings(allow_missing=True))
    options["startup_timeout_s"] = settings["safety_startup_timeout_s"]
    if sys.platform.startswith("linux"):
        from .safety_x11 import X11InputSafetyHost
        return X11InputSafetyHost(coordinator, **options)
    return WindowsInputSafetyHost(coordinator, **options)


def create_input_safety_host(coordinator):
    from .safety_presentation import child_presentation
    shared = child_presentation(coordinator)
    if shared is not None:
        return shared
    return native_safety_host(coordinator)
