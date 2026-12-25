"""Owned Explorer perturbations and read-only mirrors for the Test Lab journey.

This helper creates no recognition algorithm and never actuates the generated
program. COM/UIA values are independent oracle evidence, not model context.
Blocking fixture operations should run in the journey's existing worker.
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
from traceback import clear_frames
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget


class ExplorerOwnershipError(RuntimeError):
    """The original fixture window is absent or no longer at the fixture path."""


def _shell_call(operation):
    """Keep every Shell proxy in this apartment; return only plain values."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    shell = None
    try:
        shell = win32com.client.Dispatch("Shell.Application")
        return operation(shell)
    except BaseException as error:
        # An exception traceback otherwise retains callback-local COM proxies
        # until after CoUninitialize. Clear only already-unwound frames.
        clear_frames(error.__traceback__)
        raise
    finally:
        shell = None
        pythoncom.CoUninitialize()


def _location_path(url):
    parsed = urlsplit(str(url))
    if parsed.scheme.casefold() != "file" or parsed.netloc not in {"", "localhost"}:
        return ""
    path = unquote(parsed.path).replace("/", "\\")
    if len(path) > 2 and path[0] == "\\" and path[2] == ":":
        path = path[1:]
    return os.path.normcase(os.path.abspath(path))


def _window_identity(hwnd):
    import win32gui
    import win32process

    if not win32gui.IsWindow(hwnd):
        raise ExplorerOwnershipError("Owned native window is no longer present")
    return win32process.GetWindowThreadProcessId(hwnd)[1], win32gui.GetClassName(hwnd)


@contextmanager
def _physical_pixels():
    """Use native window pixels without changing the application's DPI policy."""
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    set_context = user32.SetThreadDpiAwarenessContext
    set_context.argtypes = [ctypes.c_void_p]
    set_context.restype = ctypes.c_void_p
    previous = set_context(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    if previous is None:
        raise RuntimeError("Could not enter physical-pixel window capture context")
    try:
        yield
    finally:
        set_context(previous)


def _window_bounds(hwnd):
    import win32gui

    with _physical_pixels():
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    if not (1 <= width <= 8192 and 1 <= height <= 8192 and width * height <= 32_000_000):
        raise RuntimeError("Native window capture bounds are invalid")
    return [left, top, width, height]


def _native_frame(hwnd, ownership_predicate):
    """PrintWindow reads exactly the authorized HWND, never the whole desktop."""
    with _physical_pixels():
        return _printwindow_frame(hwnd, ownership_predicate)


def _printwindow_frame(hwnd, ownership_predicate):
    import ctypes
    import win32gui
    from .explorer_window_capture import capture_window_bgra

    hwnd = int(hwnd)
    if not hwnd or not ownership_predicate(hwnd):
        raise ExplorerOwnershipError("Native window ownership check failed")
    if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
        raise RuntimeError("Owned native window is not visible")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsHungAppWindow.argtypes = [ctypes.c_void_p]
    user32.IsHungAppWindow.restype = ctypes.c_bool
    user32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    user32.PrintWindow.restype = ctypes.c_bool
    if user32.IsHungAppWindow(hwnd):
        raise RuntimeError("Owned native window is not responding")
    identity = _window_identity(hwnd)
    bounds = _window_bounds(hwnd)
    _, _, width, height = bounds
    data = capture_window_bgra(hwnd, width, height)
    image = QImage(data, width, height, width * 4, QImage.Format.Format_RGB32).copy()
    if image.isNull() or image.width() != width or image.height() != height:
        raise RuntimeError("Native capture image is invalid")
    if (not ownership_predicate(hwnd) or _window_identity(hwnd) != identity
            or _window_bounds(hwnd) != bounds):
        raise ExplorerOwnershipError("Owned window changed during capture")
    return image, bounds


class OwnedExplorerFixture:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.folder = self.root / "ExplorerDemo"
        self.names = tuple(f"{index:02d} Demo folder" for index in range(1, 31))
        self.hwnd = 0
        self._identity = None

    def _find(self, shell, hwnd):
        expected = os.path.normcase(str(self.folder))
        for window in shell.Windows():
            try:
                if int(window.HWND) == int(hwnd) and _location_path(window.LocationURL) == expected:
                    return window
            except Exception:
                continue
        return None

    def owns_window(self, hwnd):
        if not self.hwnd or int(hwnd) != self.hwnd:
            return False
        try:
            if _window_identity(self.hwnd) != self._identity:
                return False
            return _shell_call(lambda shell: self._find(shell, self.hwnd) is not None)
        except Exception:
            return False

    def _require_owned(self):
        if not self.owns_window(self.hwnd):
            raise ExplorerOwnershipError("Explorer HWND no longer owns the exact fixture path")
        return self.hwnd

    def open(self):
        if self.hwnd:
            self._require_owned()
            return self.identity()
        if os.name != "nt":
            raise RuntimeError("Owned Explorer fixture requires Windows")
        self.root.mkdir(parents=True, exist_ok=True)
        self.folder.mkdir(exist_ok=True)
        if self.folder.resolve() != self.folder:
            raise ExplorerOwnershipError("Explorer fixture folder redirects outside its root")
        for name in self.names:
            target = self.folder / name
            target.mkdir(exist_ok=True)
            if target.resolve() != target:
                raise ExplorerOwnershipError("Explorer demo subfolder redirects outside its fixture")
        def launch(shell):
            before = {int(window.HWND) for window in shell.Windows()}
            shell.Explore(str(self.folder))
            return before

        before = _shell_call(launch)
        deadline = monotonic() + 10

        def discover(shell):
            for window in shell.Windows():
                try:
                    hwnd = int(window.HWND)
                    if hwnd in before or _location_path(window.LocationURL) != os.path.normcase(str(self.folder)):
                        continue
                    identity = _window_identity(hwnd)
                    if identity[1] not in {"CabinetWClass", "ExploreWClass"}:
                        continue
                    self.hwnd, self._identity = hwnd, identity
                    window.Document.CurrentViewMode = 4  # FVM_DETAILS
                    if int(window.Document.CurrentViewMode) != 4:
                        raise RuntimeError("Explorer did not accept Details view")
                    return self.identity()
                except ExplorerOwnershipError:
                    continue
                except Exception:
                    if self.hwnd:
                        self.close()
                        raise
            return None

        while monotonic() < deadline:
            identity = _shell_call(discover)
            if identity is not None:
                return identity
            sleep(0.05)
        raise RuntimeError("No new Explorer window opened at the exact fixture path")

    def identity(self):
        hwnd = self._require_owned()
        return {"hwnd": hwnd, "pid": self._identity[0], "path": str(self.folder),
                "bounds": _window_bounds(hwnd), "view": "details"}

    def capture(self, path: Path):
        hwnd = self._require_owned()
        image, bounds = _native_frame(hwnd, self.owns_window)
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        if not image.save(str(path), "PNG"):
            raise RuntimeError("Could not save owned Explorer PNG")
        reloaded = QImage(str(path))
        if reloaded.isNull() or [reloaded.width(), reloaded.height()] != bounds[2:]:
            raise RuntimeError("Saved Explorer PNG does not match native capture bounds")
        return {"path": str(path), "hwnd": hwnd, "bounds": bounds,
                "sha256": sha256(path.read_bytes()).hexdigest()}

    def resize(self, width, height):
        import win32gui

        if not (320 <= int(width) <= 4096 and 240 <= int(height) <= 4096):
            raise ValueError("Explorer fixture size is outside supported limits")
        hwnd = self._require_owned()
        x, y, _, _ = _window_bounds(hwnd)
        with _physical_pixels():
            win32gui.MoveWindow(hwnd, x, y, int(width), int(height), True)
        return self.identity()

    def scroll(self, amount):
        """Perturb only the owned folder view; positive values scroll down."""
        import win32con
        import win32gui

        if not isinstance(amount, int) or not -20 <= amount <= 20:
            raise ValueError("Explorer fixture scroll amount must be -20..20")
        hwnd = self._require_owned()
        views = []

        def collect(child, _):
            if win32gui.GetClassName(child) != "DirectUIHWND" or not win32gui.IsWindowVisible(child):
                return
            ancestor = win32gui.GetParent(child)
            while ancestor and ancestor != hwnd:
                if win32gui.GetClassName(ancestor) == "SHELLDLL_DefView":
                    views.append(child)
                    return
                ancestor = win32gui.GetParent(ancestor)

        win32gui.EnumChildWindows(hwnd, collect, None)
        if not views:
            raise RuntimeError("Owned Explorer folder view is unavailable")
        target = views[-1]
        if not win32gui.IsChild(hwnd, target):
            raise ExplorerOwnershipError("Explorer scroll target no longer belongs to fixture")
        with _physical_pixels():
            left, top, right, bottom = win32gui.GetWindowRect(target)
        point = ((left + right) // 2, (top + bottom) // 2)
        self._require_owned()
        with _physical_pixels():
            win32gui.SendMessageTimeout(target, win32con.WM_MOUSEWHEEL,
                                       ((-amount * 120) & 0xFFFF) << 16,
                                       (point[0] & 0xFFFF) | ((point[1] & 0xFFFF) << 16),
                                       win32con.SMTO_ABORTIFHUNG, 1000)

    def selected_names(self):
        hwnd = self._require_owned()

        def selected(shell):
            window = self._find(shell, hwnd)
            if window is None:
                raise ExplorerOwnershipError("Explorer selection oracle lost its fixture window")
            return [str(item.Name) for item in window.Document.SelectedItems()]

        names = _shell_call(selected)
        self._require_owned()
        return names

    def visible_item_bounds(self):
        """Independent UIA oracle; unavailable providers return an explicit status.

        Success is a list of {name, box:[x,y,w,h]} in whole-window pixels.
        This data is evaluation-only and must never enter the model prompt.
        """
        hwnd = self._require_owned()
        bounds = _window_bounds(hwnd)
        try:
            rows = _uia_folder_bounds(hwnd, self.names)
        except Exception:
            self._require_owned()
            return {"status": "not_supported", "reason": "owned_explorer_uia_unavailable", "items": []}
        self._require_owned()
        if _window_bounds(hwnd) != bounds:
            raise ExplorerOwnershipError("Explorer moved during oracle observation")
        result = []
        for name, rectangle in rows:
            x, y, width, height = rectangle
            # Accept only complete visible rows inside the captured HWND.
            if (name in self.names and width > 0 and height > 0 and x >= bounds[0] and y >= bounds[1]
                    and x + width <= bounds[0] + bounds[2] and y + height <= bounds[1] + bounds[3]):
                result.append({"name": name, "box": [round(x - bounds[0]), round(y - bounds[1]), round(width), round(height)]})
        return result

    def close(self):
        if not self.hwnd:
            return
        import win32con
        import win32gui

        hwnd = self._require_owned()
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        self.hwnd, self._identity = 0, None


def _uia_folder_bounds(hwnd, names):
    with _physical_pixels():
        return _query_uia_folder_bounds(hwnd, names)


def _query_uia_folder_bounds(hwnd, names):
    import comtypes.client
    import pythoncom

    pythoncom.CoInitialize()
    automation = root = condition = items = item = parent = None
    try:
        api = comtypes.client.GetModule("UIAutomationCore.dll")
        automation = comtypes.client.CreateObject("{FF48DBA4-60EF-4201-AA87-54103EEF594E}", interface=api.IUIAutomation)
        root = automation.ElementFromHandle(hwnd)
        condition = automation.CreateOrCondition(
            automation.CreatePropertyCondition(30003, 50007),  # ControlType.ListItem
            automation.CreatePropertyCondition(30003, 50029),  # ControlType.DataItem
        )
        items = root.FindAll(4, condition)  # TreeScope.Descendants
        rows = []
        for index in range(min(int(items.Length), 200)):
            item = items.GetElement(index)
            name = str(item.CurrentName)
            if name not in names or item.CurrentIsOffscreen:
                continue
            rectangle = item.CurrentBoundingRectangle
            left, top, right, bottom = (rectangle.left, rectangle.top, rectangle.right, rectangle.bottom)
            # Details rows may extend beyond the visible horizontally scrolled
            # viewport. Intersect actual UIA ancestor rectangles, not guessed
            # navigation/header dimensions, so the oracle certifies visible pixels.
            parent = item
            for _ in range(12):
                parent = automation.ControlViewWalker.GetParentElement(parent)
                if not parent:
                    break
                clip = parent.CurrentBoundingRectangle
                if clip.right > clip.left and clip.bottom > clip.top:
                    left, top = max(left, clip.left), max(top, clip.top)
                    right, bottom = min(right, clip.right), min(bottom, clip.bottom)
                if int(parent.CurrentNativeWindowHandle) == hwnd:
                    break
            if right > left and bottom > top:
                rows.append((name, [float(left), float(top), float(right - left), float(bottom - top)]))
        return rows
    finally:
        # comtypes.Release must run while its creating apartment is still live.
        parent = item = items = condition = root = automation = None
        pythoncom.CoUninitialize()


class _FrameJob:
    def __init__(self, generation, hwnd, predicate):
        self.generation, self.hwnd, self.predicate = generation, hwnd, predicate
        self.cancelled = Event()
        self.done = Event()
        self.result = None

    def run(self):
        if self.cancelled.is_set():
            self.done.set()
            return
        image, bounds, error = None, None, ""
        try:
            image, bounds = _native_frame(self.hwnd, self.predicate)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        if not self.cancelled.is_set():
            self.result = (image, bounds, error)
        self.done.set()


class NativeWindowPreview(QWidget):
    """A passive live mirror. No desktop capture, input, or recognition occurs."""
    frame_ready = Signal(object)

    def __init__(self, parent=None, *, interval_ms=250):
        super().__init__(parent)
        self.setObjectName("nativeWindowPreview")
        self.image_label = QLabel(self)
        self.image_label.setObjectName("nativeWindowPreviewImage")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumSize(320, 240)
        self.status = QLabel(self)
        self.status.setObjectName("nativeWindowPreviewStatus")
        self.status.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.image_label, 1)
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setInterval(max(100, int(interval_ms)))
        self.timer.timeout.connect(self.refresh)
        self._hwnd = 0
        self._predicate = None
        self._generation = 0
        self._job = None
        self._image = QImage()
        self._error = ""
        self.retranslate_ui()

    def _gui(self):
        app = QApplication.instance()
        from PySide6.QtCore import QThread
        if app is None or QThread.currentThread() != app.thread():
            raise RuntimeError("NativeWindowPreview must be used on the GUI thread")

    def set_source(self, hwnd, ownership_predicate):
        self._gui()
        if not int(hwnd) or not callable(ownership_predicate):
            raise ValueError("Native preview requires an exact HWND and ownership predicate")
        self.stop()
        self._hwnd, self._predicate = int(hwnd), ownership_predicate
        self._image = QImage()
        self.image_label.clear()
        self._error = ""
        self.timer.start()
        self.retranslate_ui()
        self.refresh()

    @Slot()
    def refresh(self):
        self._gui()
        if self._job is not None:
            if not self._job.done.is_set():
                return
            job = self._job
            if job.result is not None:
                self._received(job.generation, *job.result)
        if not self._hwnd or self._job is not None:
            return
        self._generation += 1
        job = _FrameJob(self._generation, self._hwnd, self._predicate)
        self._job = job
        self.destroyed.connect(job.cancelled.set)
        # The daemon owns only plain Python state/QImage values. It never owns,
        # emits from or deletes a GUI-affine QObject, even after cancellation.
        Thread(target=job.run, name="owned-native-preview", daemon=True).start()

    def _received(self, generation, image, bounds, error):
        self._gui()
        job = self._job
        if job is None or generation != self._generation:
            return
        self.destroyed.disconnect(job.cancelled.set)
        self._job = None
        self._error = error
        if error:
            self._image = QImage()
            self.image_label.clear()
        else:
            self._image = image.copy()
            self._display()
            self.frame_ready.emit({"hwnd": self._hwnd, "bounds": list(bounds)})
        self.retranslate_ui()

    def _display(self):
        if not self._image.isNull():
            self.image_label.setPixmap(QPixmap.fromImage(self._image).scaled(
                self.image_label.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))

    def image_point(self, point: QPoint, source_size: QSize) -> QPoint:
        """Project a source window pixel into the centered image label (local)."""
        self._gui()
        if self._image.isNull() or self._image.size() != source_size:
            raise ValueError("Native preview source dimensions are absent or changed")
        if not (0 <= point.x() < source_size.width() and 0 <= point.y() < source_size.height()):
            raise ValueError("Source point is outside the owned window image")
        pixmap = self.image_label.pixmap()
        if pixmap.isNull():
            raise ValueError("Native preview has no displayed image")
        width = pixmap.width() / pixmap.devicePixelRatioF()
        height = pixmap.height() / pixmap.devicePixelRatioF()
        contents = self.image_label.contentsRect()
        left = contents.x() + (contents.width() - width) / 2
        top = contents.y() + (contents.height() - height) / 2
        return QPoint(round(left + point.x() * width / source_size.width()),
                      round(top + point.y() * height / source_size.height()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_image"):
            self._display()

    def stop(self):
        self._gui()
        self.timer.stop()
        self._generation += 1
        if self._job is not None:
            self._job.cancelled.set()
            self.destroyed.disconnect(self._job.cancelled.set)
            self._job = None
        self._hwnd, self._predicate = 0, None

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)

    def retranslate_ui(self):
        self._gui()
        self.setWindowTitle(self.tr("Живое окно"))
        self.image_label.setAccessibleName(self.tr("Снимок выбранного окна"))
        self.status.setText(self.tr("Снимок недоступен: %1").replace("%1", self._error) if self._error else
                            self.tr("Живой снимок окна") if not self._image.isNull() else
                            self.tr("Ожидание снимка окна") if self._hwnd else self.tr("Окно не выбрано"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "_image"):
            self.retranslate_ui()
