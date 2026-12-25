"""Keep incidental new-ROI delegation outside the ROS film's recorded request."""

from PySide6.QtCore import QSignalBlocker


ENABLED = "cv.autotune.new_regions.enabled"


class AutomaticRegionScope:
    """Install before ROI creation; restore after later playback scopes drain.

    This scope never cancels existing work. Awaiting descriptions are work too:
    accepting one later could otherwise invoke a provider outside the recording.
    """

    def __init__(self, ex):
        self.ex, self.panel = ex, ex.panel
        self.installed = False

    def cleanup_ready(self):
        from screen_selector.cv.auto_tune.llm_dialog import LLMProgressDialog

        if self.panel.context_ports.jobs.is_running:
            return False
        background = getattr(self.panel, "background_auto_tune", None)
        if background is not None and (background.busy or background.is_running):
            return False
        workflow = getattr(self.panel, "new_region_auto_tune", None)
        if workflow is not None and workflow.pending:
            return False
        # Once a pending ROI opens its ordinary Agent window, that window owns
        # provider work and approval. Queue emptiness alone does not mean idle.
        windows = getattr(self.panel.mw, "ai_agent_roi_workspaces", {})
        for window in windows.values():
            if window.is_chat_busy() or window._delegated_execution.waiter.active:
                return False
            target = getattr(window.runtime, "roi_target", None)
            if target is not None and target.busy:
                return False
        dispatcher = getattr(self.panel, "_auto_tune_request_dispatcher", None)
        if dispatcher is not None and (dispatcher.active_count or dispatcher.queued_count):
            return False
        provider = getattr(getattr(self.panel, "_auto_tuner", None), "_bound_provider", None)
        if getattr(provider, "busy", False) or getattr(
            getattr(provider, "runtime", None), "in_flight", False
        ):
            return False
        for dialog in self.panel.findChildren(LLMProgressDialog):
            thread = getattr(dialog, "_thread", None)
            if thread is not None and thread.isRunning():
                return False
        return True

    def install(self):
        from screen_selector.cv.auto_tune.ui import _settings_manager_for_panel

        if self.installed:
            raise ValueError("ROS automatic-region scope is already installed")
        if not self.cleanup_ready():
            raise ValueError("ROS automatic-region scope requires idle CV and description owners")
        self.settings = _settings_manager_for_panel(self.panel)
        self.original_enabled = self.settings.get_setting(ENABLED, False)
        self.checkbox = self.panel.auto_tune_new_regions_chk
        self.original_checked = self.checkbox.isChecked()
        if self.original_enabled:
            self.settings.set_setting(ENABLED, False)
        if self.settings.get_setting(ENABLED, False):
            raise RuntimeError("Automatic new-region delegation could not be disabled")
        # The checkbox's original connection belongs to the base manager; avoid
        # emitting it through a later owner-local playback settings context.
        with QSignalBlocker(self.checkbox):
            self.checkbox.setChecked(False)
        self.installed = True
        self.ex.defer(self.close)
        return self

    def close(self):
        from screen_selector.cv.auto_tune.ui import _settings_manager_for_panel

        if not self.installed:
            return
        if not self.cleanup_ready():
            raise RuntimeError("Drain CV work and pending descriptions before restoring automatic delegation")
        if _settings_manager_for_panel(self.panel) is not self.settings:
            raise RuntimeError("Restore later playback settings scopes before automatic delegation")
        if self.settings.get_setting(ENABLED, False) != self.original_enabled:
            self.settings.set_setting(ENABLED, self.original_enabled)
        if self.settings.get_setting(ENABLED, False) != self.original_enabled:
            raise RuntimeError("Automatic new-region delegation setting could not be restored")
        with QSignalBlocker(self.checkbox):
            self.checkbox.setChecked(self.original_checked)
        self.installed = False
