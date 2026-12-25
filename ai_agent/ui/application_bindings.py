"""Lifetime of explicitly borrowed application owners in another chat runtime."""
from dataclasses import dataclass


_ABSENT = object()


@dataclass
class ApplicationBinding:
    surface: object
    adapters: dict
    attachments: dict
    frames: tuple
    llm_host: tuple

    @classmethod
    def attach(cls, runtime, surface):
        owner = surface.owner()
        before = dict(runtime.action_router.adapters)
        attachments = dict(runtime._attachments)
        frames = runtime.canvas_frame_attachment
        llm = before.get("llm_diagnostics")
        host = getattr(llm, "host_main_window", None)
        if surface.kind == "settings":
            runtime.attach("settings_main_window", owner)
        else:
            runtime.attach("selector_main_window", owner)
            canvas = getattr(owner, "canvas_controller", None)
            if canvas is not None:
                runtime.attach("selector_canvas", canvas)
            capture = getattr(owner, "screen_capture_widget", None)
            if capture is not None:
                runtime.attach("screen_capture_widget", capture)
            panel = getattr(owner, "cv_panel_widget", None)
            if panel is not None:
                runtime.attach("cv", panel)
        return cls(surface, _changed(before, runtime.action_router.adapters),
                   _changed(attachments, runtime._attachments),
                   (frames, runtime.canvas_frame_attachment),
                   (llm, host, getattr(llm, "host_main_window", None)))

    def detach(self, runtime):
        # Restore only values installed by this link; preserve later explicit
        # host attachments. Replacing adapters also invalidates pending previews.
        _restore(runtime.action_router.adapters, self.adapters)
        _restore(runtime._attachments, self.attachments)
        before, installed = self.frames
        if runtime.canvas_frame_attachment is installed:
            runtime.canvas_frame_attachment = before
        llm, before, installed = self.llm_host
        if llm is not None and getattr(llm, "host_main_window", None) is installed:
            llm.attach_host_main_window(before)

    def owns_adapter(self, runtime, key):
        pair = self.adapters.get(key)
        if pair and runtime.action_router.adapters.get(key) is pair[1]:
            return True
        llm, before, installed = self.llm_host
        return (key == "llm_diagnostics" and before is not installed
                and runtime.action_router.adapters.get(key) is llm
                and getattr(llm, "host_main_window", None) is installed)


def _changed(before, after):
    return {key: (before.get(key, _ABSENT), value) for key, value in after.items()
            if before.get(key, _ABSENT) is not value}


def _restore(target, changes):
    for key, (before, installed) in changes.items():
        if target.get(key) is installed:
            if before is _ABSENT:
                target.pop(key, None)
            else:
                target[key] = before


def unavailable_application_owner(runtime, adapter_key):
    from ui_common.application_surfaces import application_surface_registry

    for binding in getattr(runtime, "_application_bindings", ()):
        if not binding.owns_adapter(runtime, adapter_key):
            continue
        registry = application_surface_registry()
        try:
            if registry is None:
                return True
            registry.resolve(binding.surface.surface_ref, runtime.settings_manager)
        except ValueError:
            return True
    return False
