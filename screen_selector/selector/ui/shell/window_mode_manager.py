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
            if mw.tools_dock:
                mw.tools_dock.hide()
            if mw.info_dock:
                mw.info_dock.hide()
            if mw.capture_dock:
                mw.capture_dock.hide()
            mw.menuBar().hide()
            mw.statusBar().hide()
            mw.setWindowFlags(Qt.WindowType.FramelessWindowHint)
            mw.showFullScreen()
            mw.is_true_fullscreen = True
        else:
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
            mw.menuBar().show()
            mw.statusBar().show()
            mw.showNormal()
            mw.is_true_fullscreen = False

    def toggle_all_panels(self, mw):
        if mw.is_true_fullscreen:
            return
        should_hide = (
            (mw.tools_dock and mw.tools_dock.isVisible())
            or (mw.info_dock and mw.info_dock.isVisible())
            or (mw.capture_dock and mw.capture_dock.isVisible())
        )
        if should_hide:
            if mw.tools_dock:
                mw.tools_dock.setVisible(False)
            if mw.info_dock:
                mw.info_dock.setVisible(False)
            if mw.capture_dock:
                mw.capture_dock.setVisible(False)
        else:
            if mw.tools_dock:
                mw.tools_dock.setVisible(True)
            if mw.info_dock:
                mw.info_dock.setVisible(True)
            if mw.capture_dock:
                mw.capture_dock.setVisible(True)
