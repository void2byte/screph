"""Connect the known application windows without sharing chat permissions."""
from __future__ import annotations

from PySide6.QtWidgets import QWidget
from ui_common.application_surfaces import application_surface_registry, live_window


def register_application_surface(kind, owner):
    if not isinstance(owner, QWidget):
        return
    registry = application_surface_registry()
    if registry is not None:
        registry.register(kind, owner, owner.settings_manager)


def _scope_is_fixed(runtime):
    # A Workbench entry is explicitly bound to one Runtime session. Do not
    # borrow an unrelated Selector merely because it is the only open window.
    return getattr(runtime, "_application_scope_fixed", False) or "runtime_workbench" in runtime._attachments


def shown_selector_window(runtime):
    """The Selector the person has open now, also one opened or reopened during the turn.

    Only a look at the screen may use it: the commands of a turn keep the
    window they were captured for.
    """
    window = live_window(runtime.selector_window)
    if window is not None or _scope_is_fixed(runtime):
        return window
    registry = application_surface_registry()
    windows = [] if registry is None else [
        surface.owner() for surface in registry.surfaces(runtime.settings_manager) if surface.kind == "selector"]
    if len(windows) > 1:
        raise ValueError("workspace.selector_ambiguous")
    return windows[0] if windows else None


def attach_application_surfaces(runtime):
    """Refresh before a turn; never exchange a live turn's captured adapters."""
    if _scope_is_fixed(runtime):
        return
    from .application_bindings import ApplicationBinding

    registry = application_surface_registry()
    if registry is None:
        return
    surfaces = registry.surfaces(runtime.settings_manager)
    desired = []
    for kind in ("settings", "selector"):
        candidates = [surface for surface in surfaces if surface.kind == kind]
        # Native host attachments retain their owner; do not guess between peers.
        if len(candidates) == 1 and getattr(candidates[0].owner(), "ai_agent_runtime", None) is not runtime:
            desired.append(candidates[0])
    previous = getattr(runtime, "_application_bindings", ())
    if [binding.surface.surface_ref for binding in previous] == [surface.surface_ref for surface in desired]:
        return
    for binding in reversed(previous):
        binding.detach(runtime)
    runtime._application_bindings = []
    for surface in desired:
        runtime._application_bindings.append(ApplicationBinding.attach(runtime, surface))
