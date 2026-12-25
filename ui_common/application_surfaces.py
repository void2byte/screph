"""Explicit, application-owned window references; no ambient widget discovery."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import uuid
import weakref

from PySide6.QtCore import QObject, QThread, Qt
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid


def live_window(owner):
    """The window, or None once Qt destroyed it or its closing was accepted."""
    return (owner if owner is not None and isValid(owner)
            and not getattr(owner, "_selector_close_accepted", False)
            and not getattr(owner, "_cleanup_started", False) else None)


def bring_forward(window) -> None:
    """Show a window over the others; a maximized one stays maximized."""
    window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()


@dataclass(frozen=True)
class ApplicationSurface:
    surface_ref: str
    kind: str
    owner_ref: weakref.ReferenceType
    settings_ref: weakref.ReferenceType

    def owner(self):
        return live_window(self.owner_ref())


class ApplicationSurfaceRegistry(QObject):
    """Qt lifetime and explicit registration define the reachable application."""

    def __init__(self, parent):
        super().__init__(parent)
        self._surfaces: dict[str, ApplicationSurface] = {}
        self._screen_refs = {}

    def _screens(self):
        return QApplication.screens()

    @staticmethod
    def _rect(rect):
        return [rect.x(), rect.y(), rect.width(), rect.height()]

    def screen_catalog(self):
        """Ephemeral QScreen identity and a bounded, exact DIP catalog revision."""
        self._require_thread()
        screens = tuple(self._screens())
        if not 0 < len(screens) <= 32:
            raise ValueError("application.screen_catalog_unavailable")
        primary = QApplication.primaryScreen()
        entries, names, live = [], set(), {}
        for screen in screens:
            name = screen.name()
            if len(name) > 512 or name in names:
                raise ValueError("application.screen_catalog_ambiguous")
            names.add(name)
            old = self._screen_refs.get(id(screen))
            ref = old[1] if old is not None and old[0] is screen else uuid.uuid4().hex
            # Keep wrappers for the finite current QScreen snapshot. PySide may
            # recreate an unreferenced wrapper for the same native screen;
            # weak wrapper identity would invalidate every subsequent request.
            # Qt owns QScreen lifetime; the next catalog prunes removed screens.
            live[id(screen)] = (screen, ref)
            ratio = float(screen.devicePixelRatio())
            geometry, available = screen.geometry(), screen.availableGeometry()
            if not math.isfinite(ratio) or ratio <= 0 or geometry.isEmpty() or available.isEmpty():
                raise ValueError("application.screen_geometry_unavailable")
            entries.append({"screen_ref": ref, "name": name, "geometry": self._rect(geometry),
                            "available_geometry": self._rect(available), "device_pixel_ratio": ratio,
                            "primary": screen is primary})
        self._screen_refs = live
        entries.sort(key=lambda item: item["screen_ref"])
        revision = hashlib.sha256(json.dumps(entries, sort_keys=True, allow_nan=False,
                                            separators=(",", ":")).encode()).hexdigest()
        return {"screens": entries, "screen_revision": revision,
                "coordinate_space": "qt_device_independent_px"}

    def _resolve_screen(self, screen_ref, expected_revision):
        catalog = self.screen_catalog()
        if catalog["screen_revision"] != expected_revision:
            raise ValueError("application.screen_revision_changed")
        matches = [(entry, screen) for entry in catalog["screens"] for screen in self._screens()
                   if entry["screen_ref"] == screen_ref
                   and self._screen_refs.get(id(screen), (None, None))[1] == screen_ref]
        if len(matches) != 1:
            raise ValueError("application.screen_unavailable")
        return matches[0]

    def describe(self, surface):
        self._require_thread()
        owner = surface.owner()
        if owner is None:
            raise ValueError("application.surface_unavailable")
        screen = owner.screen()
        entry = self._screen_refs.get(id(screen))
        return {"surface_ref": surface.surface_ref, "kind": surface.kind,
                "title": owner.windowTitle()[:240], "visible": owner.isVisible(),
                "minimized": owner.isMinimized(), "maximized": owner.isMaximized(),
                "fullscreen": owner.isFullScreen(), "geometry": self._rect(owner.geometry()),
                "coordinate_space": "qt_device_independent_px",
                "current_screen_name": screen.name() if screen is not None else None,
                "current_screen_ref": entry[1] if entry is not None and entry[0] is screen else None}

    def plan_screen_move(self, surface_ref, settings_manager, screen_ref, expected_revision):
        entry, _screen = self._resolve_screen(screen_ref, expected_revision)
        surface = self.resolve(surface_ref, settings_manager)
        owner = surface.owner()
        if not owner.isWindow():
            raise ValueError("application.surface_not_window")
        minimum = owner.minimumSize().expandedTo(owner.minimumSizeHint())
        current = owner.normalGeometry() if (owner.isMaximized() or owner.isFullScreen() or owner.isMinimized()) else owner.geometry()
        if current.isEmpty():
            current = owner.geometry()
        frame, client = owner.frameGeometry(), owner.geometry()
        margins = [max(0, client.x() - frame.x()), max(0, client.y() - frame.y()),
                   max(0, frame.right() - client.right()), max(0, frame.bottom() - client.bottom())]
        x, y, width, height = entry["available_geometry"]
        usable_w, usable_h = width - margins[0] - margins[2], height - margins[1] - margins[3]
        min_w, min_h = max(1, minimum.width()), max(1, minimum.height())
        if usable_w < min_w or usable_h < min_h:
            raise ValueError("application.surface_minimum_exceeds_screen")
        target_w, target_h = max(min_w, min(current.width(), usable_w)), max(min_h, min(current.height(), usable_h))
        return {"screen_revision": expected_revision, "target_screen": entry,
                "geometry": [x + (width - target_w - margins[0] - margins[2]) // 2 + margins[0],
                             y + (height - target_h - margins[1] - margins[3]) // 2 + margins[1], target_w, target_h],
                "coordinate_space": "qt_device_independent_px", "preserve_maximized": owner.isMaximized(),
                "preserve_fullscreen": owner.isFullScreen(), "minimum_size": [min_w, min_h]}

    def move_to_screen(self, surface_ref, settings_manager, screen_ref, expected_revision, expected_plan):
        self._require_thread()
        plan = self.plan_screen_move(surface_ref, settings_manager, screen_ref, expected_revision)
        if plan != expected_plan:
            raise ValueError("application.surface_move_plan_changed")
        surface = self.resolve(surface_ref, settings_manager)
        owner = surface.owner()
        _entry, screen = self._resolve_screen(screen_ref, expected_revision)
        original_state = owner.windowState()
        try:
            if owner.isMinimized() or owner.isMaximized() or owner.isFullScreen():
                owner.showNormal()
            # Restoring can deliver callbacks: revalidate authority and sizing.
            if self.resolve(surface_ref, settings_manager).owner() is not owner:
                raise ValueError("application.surface_unavailable")
            entry, screen = self._resolve_screen(screen_ref, expected_revision)
            minimum = owner.minimumSize().expandedTo(owner.minimumSizeHint())
            x, y, width, height = plan["geometry"]
            frame, client = owner.frameGeometry(), owner.geometry()
            left, top = max(0, client.x() - frame.x()), max(0, client.y() - frame.y())
            right, bottom = max(0, frame.right() - client.right()), max(0, frame.bottom() - client.bottom())
            ax, ay, aw, ah = entry["available_geometry"]
            if (width < max(1, minimum.width()) or height < max(1, minimum.height()) or
                    x - left < ax or y - top < ay or x + width + right > ax + aw or y + height + bottom > ay + ah):
                raise ValueError("application.surface_move_sizing_changed")
            handle = owner.windowHandle()
            if handle is not None:
                handle.setScreen(screen)
            owner.setGeometry(*plan["geometry"])
            owner.setWindowState(original_state & ~Qt.WindowState.WindowMinimized)
        except Exception as exc:
            # Even a revoked registry entry may leave its original widget alive.
            # Restore presentation state without reopening a closed owner.
            if surface.owner() is owner:
                try:
                    owner.setWindowState(original_state)
                except RuntimeError as restore_error:
                    exc.add_note("Window-state restoration failed: " + str(restore_error))
            raise
        return surface

    def register(self, kind: str, owner: QWidget, settings_manager) -> str:
        self._require_thread()
        if not isinstance(owner, QWidget) or not isValid(owner):
            raise ValueError("application.surface_owner_unavailable")
        for surface in self._surfaces.values():
            if surface.owner() is owner and surface.kind == kind:
                if surface.settings_ref() is not settings_manager:
                    raise ValueError("application.surface_scope_changed")
                return surface.surface_ref
        surface_ref = uuid.uuid4().hex
        self._surfaces[surface_ref] = ApplicationSurface(
            surface_ref, kind, weakref.ref(owner), weakref.ref(settings_manager))
        owner.destroyed.connect(lambda *_: self.unregister(surface_ref))
        return surface_ref

    def unregister(self, surface_ref: str):
        self._surfaces.pop(surface_ref, None)

    def surfaces(self, settings_manager):
        self._require_thread()
        return tuple(surface for surface in self._surfaces.values()
                     if surface.settings_ref() is settings_manager and surface.owner() is not None)

    def windows(self, kind: str) -> list[QWidget]:
        """The live windows of this kind, whichever settings they use."""
        self._require_thread()
        return [owner for surface in self._surfaces.values()
                if surface.kind == kind and (owner := surface.owner()) is not None]

    def resolve(self, surface_ref: str, settings_manager) -> ApplicationSurface:
        self._require_thread()
        surface = self._surfaces.get(surface_ref)
        if (surface is None or surface.owner() is None
                or surface.settings_ref() is not settings_manager):
            raise ValueError("application.surface_unavailable")
        return surface

    def _require_thread(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("Application surfaces require the GUI thread")


def application_surface_registry() -> ApplicationSurfaceRegistry | None:
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return None
    if QThread.currentThread() != app.thread():
        raise RuntimeError("Application surfaces require the GUI thread")
    registry = getattr(app, "_screph_application_surfaces", None)
    if registry is None:
        registry = ApplicationSurfaceRegistry(app)
        app._screph_application_surfaces = registry
    return registry
