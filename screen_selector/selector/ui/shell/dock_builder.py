from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDockWidget,
    QFrame,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screen_selector.capture.widget import ScreenCaptureWidget
from screen_selector.selector.ui.cv_panel import CVPanel


class DockBuilder:
    def build(self, mw):
        mw.tools_dock = QDockWidget(mw)
        try:
            mw.tools_dock.setObjectName("tools_dock")
        except Exception:
            pass

        tools_scroll = QScrollArea(mw)
        tools_scroll.setWidget(mw.tools_panel)
        tools_scroll.setWidgetResizable(True)
        tools_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        try:
            tools_scroll.setFrameShape(QFrame.Shape.NoFrame)
        except Exception:
            pass

        mw.tools_dock.setWidget(tools_scroll)
        mw.tools_dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        try:
            mw.tools_panel.setMinimumHeight(50)
            mw.tools_dock.setMinimumHeight(50)
            mw.tools_dock.setFeatures(
                QDockWidget.DockWidgetFeature.DockWidgetMovable
                | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            )
        except Exception:
            pass
        mw.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, mw.tools_dock)

        mw.info_dock = QDockWidget(mw.tr("Информация"), mw)
        try:
            mw.info_dock.setObjectName("info_dock")
        except Exception:
            pass
        info_scroll = QScrollArea(mw)
        info_scroll.setWidget(mw.info_panel_widget)
        info_scroll.setWidgetResizable(True)
        info_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        info_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        try:
            info_scroll.setFrameShape(QFrame.Shape.NoFrame)
        except Exception:
            pass
        mw.info_panel_scroll = info_scroll
        mw.info_dock.setWidget(info_scroll)
        mw.info_dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        mw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, mw.info_dock)

        mw.capture_container = QWidget()
        mw.capture_layout = QVBoxLayout(mw.capture_container)
        mw.capture_layout.setContentsMargins(5, 5, 5, 5)
        mw.capture_tabs = QTabWidget(mw.capture_container)
        mw.screen_capture_widget = ScreenCaptureWidget(mw.translation_manager)
        mw.capture_tabs.addTab(mw.screen_capture_widget, mw.tr("Захват"))

        mw.cv_panel_widget = CVPanel(mw)
        cv_scroll = QScrollArea(mw.capture_container)
        cv_scroll.setWidget(mw.cv_panel_widget)
        cv_scroll.setWidgetResizable(True)
        mw.capture_tabs.addTab(cv_scroll, mw.tr("Анализ ROI"))
        mw.capture_layout.addWidget(mw.capture_tabs)

        mw.capture_container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        mw.capture_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        try:
            mw.screen_capture_widget.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
            )
        except Exception:
            pass

        capture_dock = QDockWidget(mw.tr("Работа с изображениями"), mw)
        try:
            capture_dock.setObjectName("capture_dock")
        except Exception:
            pass
        capture_dock.setWidget(mw.capture_container)
        capture_dock.setAllowedAreas(
            Qt.DockWidgetArea.BottomDockWidgetArea | Qt.DockWidgetArea.TopDockWidgetArea
        )
        try:
            capture_dock.setFeatures(
                QDockWidget.DockWidgetFeature.DockWidgetMovable
                | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            )
            tab_heights = []
            try:
                for i in range(mw.capture_tabs.count()):
                    widget = mw.capture_tabs.widget(i)
                    if widget is None:
                        continue
                    height_min = widget.minimumHeight()
                    try:
                        height_hint = widget.minimumSizeHint().height()
                    except Exception:
                        height_hint = 0
                    height = max(height_min, height_hint)
                    if height > 0:
                        tab_heights.append(height)
            except Exception:
                tab_heights = []
            default_height = max(tab_heights) if tab_heights else 280
            capture_dock.setMinimumHeight(default_height)
        except Exception:
            pass

        mw.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, capture_dock)
        mw.capture_dock = capture_dock
        mw.cv_dock = None
        try:
            mw.cv_panel_widget._load_recent_sessions()
        except Exception:
            pass

        mw.tools_dock.setVisible(True)
        mw.info_dock.setVisible(True)
        mw.capture_dock.setVisible(True)
