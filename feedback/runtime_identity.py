"""Collect bounded facts about the program and the computer; never inspect user files."""

import json
import re
import sys

from ui_common.context_picker.runtime_identity import (
    ARCHITECTURES, MAX_SCREENS, RUNTIME_SCHEMA, RuntimeIdentity, ScreenInfo, _COMPONENT, _LANGUAGE, _OS_VERSION,
    _REVISION, _VERSION)
from utils.runtime_detection import is_packaged_runtime


def _safe_version(value):
    return value if type(value) is str and len(value) <= 64 and _VERSION.fullmatch(value) else None


def _packaged_profile(app_version):
    from utils.app_paths import get_resource_file

    try:
        with get_resource_file("build-identity.json").open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            return "unknown"
        value = json.loads(raw)
        if (type(value) is dict and set(value) == {"schema", "version", "profile", "source_fingerprint"}
                and value["schema"] == "screph-build-identity.v1"
                and app_version is not None and value["version"] == app_version
                and value["profile"] in ("full", "public")
                and type(value["source_fingerprint"]) is str
                and re.fullmatch(r"[0-9a-f]{64}", value["source_fingerprint"])):
            return value["profile"]
    except (OSError, ValueError, UnicodeError):
        pass
    return "unknown"


def _known(value, pattern):
    return value if type(value) is str and pattern.fullmatch(value) else None


def _product_name(value, maximum):
    value = " ".join(str(value or "").replace("/", " ").replace("\\", " ").split())[:maximum].strip()
    return value if value.isprintable() and value else None


def _operating_system(qt):
    """Qt answers from memory; the platform module may start a slow system query."""
    if qt is None:
        return {}
    system = qt.QSysInfo
    kernel = re.match(r"[0-9]{1,10}(?:\.[0-9]{1,10}){1,3}", system.kernelVersion())
    architecture = system.currentCpuArchitecture()
    return {"os_name": _product_name(system.prettyProductName(), 64),
            "os_version": _known(kernel[0] if kernel else None, _OS_VERSION),
            "architecture": architecture if architecture in ARCHITECTURES else None}


def _screens(application):
    primary = application.primaryScreen()
    found = []
    for screen in application.screens()[:MAX_SCREENS]:
        size, scale = screen.size(), round(screen.devicePixelRatio(), 2)
        try:
            found.append(ScreenInfo(round(size.width() * scale), round(size.height() * scale), scale,
                                    screen is primary or screen == primary))
        except ValueError:
            return None  # A partial list would describe another computer.
    return tuple(found) or None


def _theme(application):
    """The colors a person sees, whichever setting or system produced them."""
    colors = application.palette()
    return "dark" if colors.window().color().lightness() < colors.windowText().color().lightness() else "light"


def _interface_language():
    module = sys.modules.get("i18n.translation_manager")
    if module is None:
        return None
    try:
        return _known(module.get_translation_manager().current_language, _LANGUAGE)
    except ValueError:
        return None  # The program has not selected a language yet.


def _gpu_name():
    """The adapter of the main screen, from the display list that Windows already holds."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class DisplayDevice(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("name", wintypes.WCHAR * 32), ("description", wintypes.WCHAR * 128),
                    ("state", wintypes.DWORD), ("identifier", wintypes.WCHAR * 128), ("key", wintypes.WCHAR * 128)]

    primary_device = 4
    user32 = ctypes.WinDLL("user32")
    for index in range(16):
        device = DisplayDevice(size=ctypes.sizeof(DisplayDevice))
        if not user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
            break
        if device.state & primary_device:
            return _product_name(device.description, 128)
    return None


def _source_revision():
    from runtime.program_changes.store import tree_revision
    from utils.app_paths import get_project_root

    return _known(tree_revision(get_project_root()), _REVISION)


def collect_runtime_identity() -> RuntimeIdentity:
    """Call in the GUI thread: the screens and colors belong to it."""
    from utils.app_version import get_app_version

    packaged = is_packaged_runtime(module_globals=globals())
    try:
        app_version = _safe_version(get_app_version())
    except (OSError, ValueError, RuntimeError):
        app_version = None
    profile = _packaged_profile(app_version) if packaged else "source"
    # These modules are already present in the GUI; collection never imports
    # optional engines, probes runtimes or starts a worker/application.
    pyside = sys.modules.get("PySide6")
    qt = sys.modules.get("PySide6.QtCore")
    gui = sys.modules.get("PySide6.QtGui")
    qt_version = _safe_version(qt.qVersion()) if qt is not None else None
    components = ()
    status = "not_applicable" if not packaged else "unavailable"
    if packaged:
        from utils.update_service import get_installed_package_versions

        try:
            inventory = get_installed_package_versions()
            rows = sorted((name, item.version) for name, item in inventory.items()
                          if type(name) is str and len(name) <= 160 and _COMPONENT.fullmatch(name)
                          and _safe_version(item.version))
            if inventory and len(rows) <= 64:
                components, status = tuple(rows), "available"
        except (OSError, ValueError, RuntimeError):
            pass
    application = gui.QGuiApplication.instance() if gui is not None else None
    seen = ({"screens": _screens(application), "theme": _theme(application)}
            if gui is not None and isinstance(application, gui.QGuiApplication) else {})
    return RuntimeIdentity(app_version, profile, "packaged" if packaged else "source",
                           ".".join(map(str, sys.version_info[:3])), qt_version,
                           _safe_version(getattr(pyside, "__version__", None)), status, components,
                           schema=RUNTIME_SCHEMA, **_operating_system(qt), **seen,
                           gpu_name=_gpu_name(), ui_language=_interface_language(),
                           revision=None if packaged else _source_revision())
