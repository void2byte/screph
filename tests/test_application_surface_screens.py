"""Screen navigation uses explicit scoped owners, never native/global discovery."""
from dataclasses import replace
from types import SimpleNamespace
import threading

import pytest
from PySide6.QtCore import QObject, QRect, QSize, Qt
from PySide6.QtWidgets import QWidget

from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.adapters.application_surfaces import ApplicationSurfacesAgentAdapter, application_surface_specs
from ui_common.application_surfaces import ApplicationSurfaceRegistry


class Screen(QObject):
    def __init__(self, name, rect, available=None, dpr=1.0):
        super().__init__()
        self.label, self.rect, self.available, self.ratio = name, QRect(*rect), QRect(*(available or rect)), dpr

    def name(self): return self.label
    def geometry(self): return QRect(self.rect)
    def availableGeometry(self): return QRect(self.available)
    def devicePixelRatio(self): return self.ratio


class Owner(QWidget):
    """Real Qt sizing/lifetime; presentation effects are finite fakes, no SHOW."""
    def __init__(self, screen):
        super().__init__()
        self.current = screen
        self.state = Qt.WindowState.WindowNoState
        self.calls = []
        self.minimum_hint = QSize(200, 120)
        self.setGeometry(20, 40, 800, 500)

    def screen(self): return self.current
    def minimumSizeHint(self): return self.minimum_hint
    def isMinimized(self): return bool(self.state & Qt.WindowState.WindowMinimized)
    def isMaximized(self): return bool(self.state & Qt.WindowState.WindowMaximized)
    def isFullScreen(self): return bool(self.state & Qt.WindowState.WindowFullScreen)
    def windowState(self): return self.state
    def setWindowState(self, state): self.state = state
    def windowHandle(self): return SimpleNamespace(setScreen=self._set_screen)
    def _set_screen(self, screen):
        self.current = screen
        self.calls.append("setScreen")
    def showNormal(self):
        self.state = Qt.WindowState.WindowNoState
        self.calls.append("showNormal")
    def show(self): self.calls.append("show")
    def raise_(self): self.calls.append("raise")
    def activateWindow(self): self.calls.append("activate")


@pytest.fixture
def setup(qtbot, qapp, monkeypatch):
    import ui_common.application_surfaces as owners
    registry = ApplicationSurfaceRegistry(qapp)
    primary = Screen("DISPLAY4", [0, 0, 1920, 1080])
    secondary = Screen("DISPLAY1", [-1280, 0, 1280, 1024], [-1280, 0, 1280, 984], 1.25)
    screens = [primary, secondary]
    monkeypatch.setattr(registry, "_screens", lambda: list(screens))
    monkeypatch.setattr(owners.QApplication, "primaryScreen", staticmethod(lambda: primary))
    monkeypatch.setattr(owners, "application_surface_registry", lambda: registry)
    # Scope must support weak references.
    class Settings: pass
    settings = Settings()
    owner = Owner(primary)
    qtbot.addWidget(owner)
    ref = registry.register("selector", owner, settings)
    adapter = ApplicationSurfacesAgentAdapter(settings_manager=settings)
    specs = {spec.kind: spec for spec in application_surface_specs()}
    catalog = registry.screen_catalog()
    target = next(item for item in catalog["screens"] if item["name"] == "DISPLAY1")
    request = ActionRequest("application.open_surface", {"surface_ref": ref, "screen_ref": target["screen_ref"],
        "expected_screen_revision": catalog["screen_revision"]})
    return SimpleNamespace(**locals())


def preview(s):
    result = s.adapter.preview(s.request, s.specs[s.request.kind])
    assert result.status is ActionStatus.PREVIEW
    return result, replace(s.request, preview_token=result.preview_token)


def test_catalog_and_preview_are_exact_and_effect_free(setup):
    s = setup
    listing = s.adapter.preview(ActionRequest("application.list_surfaces", {}), s.specs["application.list_surfaces"])
    data = listing.preview_payload
    assert data["screen_revision"] == s.catalog["screen_revision"]
    assert next(row for row in data["screens"] if row["name"] == "DISPLAY4")["primary"]
    assert data["coordinate_space"] == "qt_device_independent_px"
    assert data["surfaces"][0]["current_screen_name"] == "DISPLAY4"
    assert data["surfaces"][0]["current_screen_ref"]
    result, _ = preview(s)
    plan = result.preview_payload["screen_move"]
    assert plan["target_screen"] == s.target
    assert plan["geometry"] == [-1040, 242, 800, 500]
    assert not s.owner.calls
    assert s.owner.geometry() == QRect(20, 40, 800, 500)


def test_move_secondary_and_single_use_readback(setup):
    s = setup
    _, request = preview(s)
    result = s.adapter.apply(request, s.specs[request.kind])
    assert result.status is ActionStatus.APPLIED
    assert s.owner.geometry() == QRect(-1040, 242, 800, 500)
    assert result.output_payload["current_screen_ref"] == s.target["screen_ref"]
    assert s.owner.calls == ["setScreen", "show", "raise", "activate"]
    assert s.adapter.apply(request, s.specs[request.kind]).status is ActionStatus.BLOCKED
    assert len(s.owner.calls) == 4


@pytest.mark.parametrize("change", ["geometry", "available", "dpr", "removed", "replacement", "duplicate"])
def test_changed_catalog_blocks_before_any_effect(setup, change):
    s = setup
    _, request = preview(s)
    if change == "geometry": s.secondary.rect.translate(1, 0)
    elif change == "available": s.secondary.available.setHeight(800)
    elif change == "dpr": s.secondary.ratio = 2.0
    elif change == "removed": s.screens.remove(s.secondary)
    elif change == "replacement": s.screens[1] = Screen("DISPLAY1", [-1280, 0, 1280, 1024])
    else: s.screens.append(Screen("DISPLAY1", [1920, 0, 800, 600]))
    result = s.adapter.apply(request, s.specs[request.kind])
    assert result.status is ActionStatus.BLOCKED
    assert not s.owner.calls


@pytest.mark.parametrize("state", [Qt.WindowState.WindowMaximized, Qt.WindowState.WindowFullScreen,
                                   Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized])
def test_maximized_fullscreen_preserved(setup, state):
    s = setup
    s.owner.state = state
    _, request = preview(s)
    assert s.adapter.apply(request, s.specs[request.kind]).status is ActionStatus.APPLIED
    assert s.owner.state == state & ~Qt.WindowState.WindowMinimized
    assert s.owner.current is s.secondary


def test_legitimate_minimum_blocks_without_shrinking(setup):
    s = setup
    s.owner.setMinimumSize(1400, 1000)
    result = s.adapter.preview(s.request, s.specs[s.request.kind])
    assert result.status is ActionStatus.BLOCKED
    assert s.owner.minimumSize() == QSize(1400, 1000)
    assert not s.owner.calls


def test_changed_owner_plan_and_revoked_scope_block(setup):
    s = setup
    _, request = preview(s)
    s.owner.minimum_hint = QSize(900, 600)
    assert s.adapter.apply(request, s.specs[request.kind]).status is ActionStatus.BLOCKED
    assert not s.owner.calls
    s.registry.unregister(s.ref)
    assert s.adapter.preview(s.request, s.specs[s.request.kind]).status is ActionStatus.BLOCKED


def test_pair_required_and_unknown_screen_never_fallback(setup):
    s = setup
    for arguments in ({"screen_ref": s.target["screen_ref"]}, {"expected_screen_revision": s.catalog["screen_revision"]},
                      {"screen_ref": "0" * 32, "expected_screen_revision": s.catalog["screen_revision"]}):
        request = replace(s.request, input_payload={"surface_ref": s.ref, **arguments})
        assert s.adapter.preview(request, s.specs[request.kind]).status is ActionStatus.BLOCKED
    assert not s.owner.calls


def test_ordinary_open_preserves_existing_path_and_discard_blocks(setup):
    s = setup
    request = replace(s.request, input_payload={"surface_ref": s.ref})
    prepared = s.adapter.preview(request, s.specs[request.kind])
    assert s.adapter.apply(replace(request, preview_token=prepared.preview_token), s.specs[request.kind]).status is ActionStatus.APPLIED
    assert s.owner.calls == ["show", "raise", "activate"]
    _, move = preview(s)
    s.adapter.discard_preview_token(move.preview_token)
    assert s.adapter.apply(move, s.specs[move.kind]).status is ActionStatus.BLOCKED
    assert "setScreen" not in s.owner.calls


def test_foreign_thread_catalog_rejected(setup):
    errors = []
    def read():
        try: setup.registry.screen_catalog()
        except RuntimeError as exc: errors.append(str(exc))
    thread = threading.Thread(target=read)
    thread.start()
    thread.join()
    assert errors == ["Application surfaces require the GUI thread"]


def test_real_hidden_qscreen_catalog_stable_across_collection(qapp):
    import gc
    registry = ApplicationSurfaceRegistry(qapp)
    first = registry.screen_catalog()
    gc.collect()
    assert registry.screen_catalog() == first


def test_owner_revocation_during_restore_blocks_relocation(setup, monkeypatch):
    s = setup
    s.owner.state = Qt.WindowState.WindowMaximized
    _, request = preview(s)
    def restore():
        s.owner.state = Qt.WindowState.WindowNoState
        s.registry.unregister(s.ref)
    monkeypatch.setattr(s.owner, "showNormal", restore)
    assert s.adapter.apply(request, s.specs[request.kind]).status is ActionStatus.BLOCKED
    assert "setScreen" not in s.owner.calls
    assert s.owner.state == Qt.WindowState.WindowMaximized


def test_large_window_clamped_with_legitimate_hint(setup):
    s = setup
    s.owner.resize(1800, 1300)
    s.owner.minimum_hint = QSize(500, 400)
    result, request = preview(s)
    assert result.preview_payload["screen_move"]["geometry"] == [-1280, 0, 1280, 984]
    assert s.adapter.apply(request, s.specs[request.kind]).status is ActionStatus.APPLIED
    assert s.owner.geometry() == QRect(-1280, 0, 1280, 984)


def test_restore_callback_minimum_change_blocks_and_restores_state(setup, monkeypatch):
    s = setup
    s.owner.state = Qt.WindowState.WindowFullScreen
    _, request = preview(s)
    def restore():
        s.owner.state = Qt.WindowState.WindowNoState
        s.owner.setMinimumSize(1500, 1100)
    monkeypatch.setattr(s.owner, "showNormal", restore)
    assert s.adapter.apply(request, s.specs[request.kind]).status is ActionStatus.BLOCKED
    assert s.owner.state == Qt.WindowState.WindowFullScreen
    assert "setScreen" not in s.owner.calls
    assert s.owner.minimumSize() == QSize(1500, 1100)
