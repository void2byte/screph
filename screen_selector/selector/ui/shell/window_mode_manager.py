from PySide6.QtCore import Qt


class WindowModeManager:
    def toggle_fullscreen(self, mw):
        if not mw.is_true_fullscreen:
            if mw.tools_dock:
                mw.dock_widgets_visibility_before_fullscreen["tools"] = (
                    mw.tools_dock.isVisible()
                )
            if mw.info_dock:
                mw.dock_widgets_visibility_before_fullscreen["info"] = (
                    mw.info_dock.isVisible()
                )
            if mw.capture_dock:
                mw.dock_widgets_visibility_before_fullscreen["capture"] = (
                    mw.capture_dock.isVisible()
                )
            action_cv_review_dock = getattr(mw, "action_cv_review_dock", None)
            if action_cv_review_dock:
                mw.dock_widgets_visibility_before_fullscreen["action_cv_review"] = (
                    action_cv_review_dock.isVisible()
                )
            if mw.tools_dock:
                mw.tools_dock.hide()
            if mw.info_dock:
                mw.info_dock.hide()
            if mw.capture_dock:
                mw.capture_dock.hide()
            if action_cv_review_dock:
                action_cv_review_dock.hide()
            mw.menuBar().hide()
            mw.setWindowFlags(Qt.WindowType.FramelessWindowHint)
            mw.showFullScreen()
            mw.is_true_fullscreen = True
            fullscreen_hud = getattr(mw, "fullscreen_inspection_hud", None)
            if fullscreen_hud is not None:
                fullscreen_hud.set_fullscreen_active(True)
        else:
            fullscreen_hud = getattr(mw, "fullscreen_inspection_hud", None)
            if fullscreen_hud is not None:
                fullscreen_hud.set_fullscreen_active(False)
            mw.setWindowFlags(mw.original_window_flags)
            mw.showNormal()
            if mw.tools_dock:
                mw.tools_dock.setVisible(
                    mw.dock_widgets_visibility_before_fullscreen.get("tools", True)
                )
            if mw.info_dock:
                mw.info_dock.setVisible(
                    mw.dock_widgets_visibility_before_fullscreen.get("info", True)
                )
            if mw.capture_dock:
                mw.capture_dock.setVisible(
                    mw.dock_widgets_visibility_before_fullscreen.get("capture", True)
                )
            action_cv_review_dock = getattr(mw, "action_cv_review_dock", None)
            if action_cv_review_dock:
                action_cv_review_dock.setVisible(
                    mw.dock_widgets_visibility_before_fullscreen.get(
                        "action_cv_review", False
                    )
                )
            mw.menuBar().show()
            mw.showNormal()
            mw.is_true_fullscreen = False

        panel = getattr(mw, "tools_panel", None)
        if panel is not None:
            from ..tools.panel_components.translation import refresh_fullscreen_action

            refresh_fullscreen_action(panel)
