from __future__ import annotations

from dataclasses import dataclass
import logging

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtWidgets import QMainWindow

from screen_selector.canvas_workspace_state_schema import (
    CANVAS_WORKSPACE_SCHEMA_VERSION,
)
from screen_selector.local_state_schema import (
    SELECTOR_CAPTURE_MIN_HEIGHT,
    SELECTOR_DOCK_MIN_WIDTH,
    SELECTOR_LAYOUT_VERSION,
)
from screen_selector.local_state_service import (
    LAYOUT_CAPTURE_HEIGHT_KEY,
    LAYOUT_GEOMETRY_KEY,
    LAYOUT_INFO_WIDTH_KEY,
    LAYOUT_STATE_KEY,
    LAYOUT_TOOLS_WIDTH_KEY,
    LAYOUT_VERSION_KEY,
    SelectorLocalStateService,
    SelectorCanvasWorkspaceState,
    SelectorWindowLayoutState,
)
from settings_modules.settings_fallback_notifier import (
    report_settings_default_fallback,
)
from screen_selector.selector.application.canvas.workspace.state_restorer import (CanvasWorkspaceStateRestorer)


logger = logging.getLogger(__name__)


_LAYOUT_VERSION = SELECTOR_LAYOUT_VERSION

_KEY_GEOMETRY = LAYOUT_GEOMETRY_KEY
_KEY_STATE = LAYOUT_STATE_KEY
_KEY_LAYOUT_VERSION = LAYOUT_VERSION_KEY
_KEY_TOOLS_WIDTH = LAYOUT_TOOLS_WIDTH_KEY
_KEY_INFO_WIDTH = LAYOUT_INFO_WIDTH_KEY
_KEY_CAPTURE_HEIGHT = LAYOUT_CAPTURE_HEIGHT_KEY

_MIN_DOCK_WIDTH = SELECTOR_DOCK_MIN_WIDTH
_MIN_CAPTURE_HEIGHT = SELECTOR_CAPTURE_MIN_HEIGHT
_MIN_CENTER_WIDTH = 220
_MIN_CENTER_HEIGHT = 180


@dataclass(frozen=True)
class _DockSizeResolution:
    tools_width: int
    info_width: int
    capture_height: int | None
    reset_saved_sizes: bool = False
    reset_details: tuple[str, ...] = ()


def _safe_main_window_width(mw):
    try:
        return int(mw.width())
    except Exception:
        return 0


def _safe_main_window_height(mw):
    try:
        return int(mw.height())
    except Exception:
        return 0


def _minimum_center_width(mw):
    width = _safe_main_window_width(mw)
    if width <= 0:
        return _MIN_CENTER_WIDTH
    return max(_MIN_CENTER_WIDTH, min(360, int(width * 0.3)))


def _minimum_center_height(mw):
    height = _safe_main_window_height(mw)
    if height <= 0:
        return _MIN_CENTER_HEIGHT
    return max(_MIN_CENTER_HEIGHT, min(320, int(height * 0.35)))


def _default_tools_width(mw):
    try:
        return int(mw.tools_panel.sizeHint().width())
    except Exception:
        return 200


def _default_info_width(mw):
    try:
        return int(mw.info_panel_widget.sizeHint().width())
    except Exception:
        return 320


def _default_capture_height(mw):
    window_height = _safe_main_window_height(mw)
    if window_height <= 0:
        return _MIN_CAPTURE_HEIGHT * 2
    preferred_height = max(
        _MIN_CAPTURE_HEIGHT,
        int(window_height * 0.3),
    )
    maximum_height = max(
        _MIN_CAPTURE_HEIGHT,
        window_height - _minimum_center_height(mw),
    )
    return min(preferred_height, maximum_height)


class _CaptureDockShare(QObject):
    """Let the lower panel give height back to Canvas in a short window.

    Qt shrinks only the central area when the window gets smaller, so a dock
    height chosen in a large window left Canvas about 250 px at 1366×768.
    The dock keeps the user's height as a preference and shows
    ``min(preference, half of the height it shares with Canvas)``; it returns
    to the preference when the window grows. Only a separator drag (mouse
    events on the main window itself) changes the preference.
    """

    def __init__(self, main_window):
        super().__init__(main_window)
        self.setObjectName("captureDockShare")
        self._window = main_window
        self._preferred: int | None = None
        self._press_height: int | None = None
        main_window.installEventFilter(self)

    def preferred_height(self) -> int | None:
        return self._preferred

    def set_preferred(self, height: int) -> None:
        self._preferred = max(_MIN_CAPTURE_HEIGHT, int(height))
        self.fit()

    def _dock(self):
        dock = getattr(self._window, "capture_dock", None)
        # isHidden, not isVisible: before the first show the saved height
        # still applies, as it did when sizes were restored without this owner.
        if dock is None or dock.isFloating() or dock.isHidden():
            return None
        area = self._window.dockWidgetArea(dock)
        if area not in (Qt.DockWidgetArea.BottomDockWidgetArea, Qt.DockWidgetArea.TopDockWidgetArea):
            return None
        return dock

    def fit(self) -> None:
        dock = self._dock()
        if dock is None or self._preferred is None:
            return
        target = self._preferred
        central = self._window.centralWidget()
        if self._window.isVisible() and central is not None:
            shared = central.height() + dock.height()
            floor = max(_MIN_CAPTURE_HEIGHT, dock.minimumHeight())
            target = min(target, max(floor, shared // 2))
        if target != dock.height():
            self._window.resizeDocks([dock], [target], Qt.Orientation.Vertical)

    def eventFilter(self, watched, event):
        if watched is not self._window:
            return False
        event_type = event.type()
        if event_type == QEvent.Type.Resize:
            if event.size().height() != event.oldSize().height():
                QTimer.singleShot(0, self, self.fit)
        elif event_type == QEvent.Type.MouseButtonPress:
            dock = self._dock()
            self._press_height = dock.height() if dock is not None else None
        elif event_type == QEvent.Type.MouseButtonRelease:
            dock = self._dock()
            if (dock is not None and self._press_height is not None
                    and dock.height() != self._press_height):
                self._preferred = dock.height()
            self._press_height = None
        return False


def _capture_dock_share(mw):
    if not isinstance(mw, QMainWindow) or getattr(mw, "capture_dock", None) is None:
        return None
    share = getattr(mw, "_capture_dock_share", None)
    if share is None:
        share = _CaptureDockShare(mw)
        mw._capture_dock_share = share
    return share


def _mark_window_maximized(mw):
    try:
        current_state = mw.windowState()
    except Exception:
        current_state = Qt.WindowState.WindowNoState
    try:
        mw.setWindowState(current_state | Qt.WindowState.WindowMaximized)
    except Exception:
        pass


def _cap_combined_side_dock_widths(mw, tools_width, info_width):
    tools_width = max(_MIN_DOCK_WIDTH, int(tools_width))
    info_width = max(_MIN_DOCK_WIDTH, int(info_width))

    window_width = _safe_main_window_width(mw)
    if window_width <= 0:
        return tools_width, info_width

    max_side_total = max(
        _MIN_DOCK_WIDTH * 2,
        window_width - _minimum_center_width(mw),
    )
    combined = tools_width + info_width
    if combined <= max_side_total:
        return tools_width, info_width

    scale = max_side_total / float(combined)
    tools_width = max(_MIN_DOCK_WIDTH, int(tools_width * scale))
    info_width = max(_MIN_DOCK_WIDTH, int(info_width * scale))

    overflow = (tools_width + info_width) - max_side_total
    if overflow > 0:
        if tools_width >= info_width:
            tools_width = max(_MIN_DOCK_WIDTH, tools_width - overflow)
        else:
            info_width = max(_MIN_DOCK_WIDTH, info_width - overflow)

    return tools_width, info_width


def _report_layout_default_fallback(key, message, details=""):
    report_settings_default_fallback(
        key=f"selector.layout.{key}",
        message=message,
        details=details,
    )


def _central_widget_looks_usable(mw):
    try:
        central_widget = mw.centralWidget()
    except Exception:
        return True
    if central_widget is None:
        return False
    try:
        return (
            int(central_widget.width()) >= 120
            and int(central_widget.height()) >= 120
        )
    except Exception:
        return True


def _restore_default_dock_layout(mw):
    tools_dock = getattr(mw, "tools_dock", None)
    info_dock = getattr(mw, "info_dock", None)
    capture_dock = getattr(mw, "capture_dock", None)

    for dock in (tools_dock, info_dock, capture_dock):
        if dock is None:
            continue
        try:
            dock.setFloating(False)
        except Exception:
            pass

    try:
        if tools_dock is not None:
            mw.addDockWidget(
                Qt.DockWidgetArea.LeftDockWidgetArea,
                tools_dock,
            )
            tools_dock.setVisible(True)
        if info_dock is not None:
            mw.addDockWidget(
                Qt.DockWidgetArea.RightDockWidgetArea,
                info_dock,
            )
            info_dock.setVisible(True)
        if capture_dock is not None:
            mw.addDockWidget(
                Qt.DockWidgetArea.BottomDockWidgetArea,
                capture_dock,
            )
            capture_dock.setVisible(True)
    except Exception:
        pass


def _resolve_saved_tools_width(mw, width):
    if width is None:
        return None, None
    if width < _MIN_DOCK_WIDTH:
        return None, (
            "tools_dock.width",
            (
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сохраненная ширина панели инструментов меньше допустимого минимума "
                    "({min_dock_width}).",
                ).format(min_dock_width=_MIN_DOCK_WIDTH)
            ),
        )

    window_width = _safe_main_window_width(mw)
    if window_width > 0 and width > max(200, int(window_width * 0.9)):
        return None, (
            "tools_dock.width",
            (
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сохраненная ширина панели инструментов не помещается в текущее окно.",
                )
            ),
        )
    return int(width), None


def _resolve_saved_info_width(mw, width):
    if width is None:
        return None, None
    if width < _MIN_DOCK_WIDTH:
        return None, (
            "info_dock.width",
            (
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сохраненная ширина информационной панели меньше допустимого минимума "
                    "({min_dock_width}).",
                ).format(min_dock_width=_MIN_DOCK_WIDTH)
            ),
        )

    window_width = _safe_main_window_width(mw)
    if window_width > 0 and width > max(200, int(window_width * 0.9)):
        return None, (
            "info_dock.width",
            (
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сохраненная ширина информационной панели не помещается в текущее окно.",
                )
            ),
        )
    return int(width), None


def _resolve_saved_capture_height(mw, height):
    if height is None:
        return None, None
    if height < _MIN_CAPTURE_HEIGHT:
        return None, (
            "capture_dock.height",
            (
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сохраненная высота панели работы с изображениями меньше допустимого "
                    "минимума ({min_capture_height}).",
                ).format(min_capture_height=_MIN_CAPTURE_HEIGHT)
            ),
        )

    window_height = _safe_main_window_height(mw)
    if window_height <= 0:
        return int(height), None

    max_capture_height = max(
        _MIN_CAPTURE_HEIGHT,
        window_height - _minimum_center_height(mw),
    )
    if height > max_capture_height:
        return None, (
            "capture_dock.height",
            (
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сохраненная высота панели работы с изображениями не помещается в "
                    "текущее окно.",
                )
            ),
        )
    return int(height), None


def _resolve_dock_sizes(
    mw,
    layout_state: SelectorWindowLayoutState,
    *,
    use_saved_sizes=True,
):
    issues: list[str] = []
    tools_width = None
    info_width = None
    capture_height = None

    if use_saved_sizes:
        tools_width, tools_issue = _resolve_saved_tools_width(
            mw,
            layout_state.tools_width,
        )
        info_width, info_issue = _resolve_saved_info_width(
            mw,
            layout_state.info_width,
        )
        capture_height, capture_issue = _resolve_saved_capture_height(
            mw,
            layout_state.capture_height,
        )
        for issue in (tools_issue, info_issue, capture_issue):
            if issue is not None:
                issues.append(f"{issue[0]}: {issue[1]}")

    requested_tools_width = tools_width or _default_tools_width(mw)
    requested_info_width = info_width or _default_info_width(mw)
    requested_capture_height = (
        capture_height
        if capture_height is not None
        else _default_capture_height(mw)
    )
    tools_width, info_width = _cap_combined_side_dock_widths(
        mw,
        requested_tools_width,
        requested_info_width,
    )
    if use_saved_sizes and (
        tools_width != requested_tools_width
        or info_width != requested_info_width
    ):
        issues.append(
            QCoreApplication.translate(
                "SelectorMessages",
                "side_docks.combined_width: суммарная ширина боковых панелей не оставляла "
                "места для области скриншота.",
            )
        )

    return _DockSizeResolution(
        tools_width=tools_width,
        info_width=info_width,
        capture_height=requested_capture_height,
        reset_saved_sizes=bool(issues),
        reset_details=tuple(issues),
    )


def _apply_resolved_dock_sizes(mw, resolution: _DockSizeResolution):
    tools_dock = getattr(mw, "tools_dock", None)
    info_dock = getattr(mw, "info_dock", None)
    capture_dock = getattr(mw, "capture_dock", None)

    try:
        if hasattr(mw, "resizeDocks"):
            horizontal_docks = []
            horizontal_sizes = []
            if tools_dock is not None:
                horizontal_docks.append(tools_dock)
                horizontal_sizes.append(int(resolution.tools_width))
            if info_dock is not None:
                horizontal_docks.append(info_dock)
                horizontal_sizes.append(int(resolution.info_width))
            if horizontal_docks:
                mw.resizeDocks(
                    horizontal_docks,
                    horizontal_sizes,
                    Qt.Orientation.Horizontal,
                )
    except Exception:
        pass

    if resolution.capture_height is not None and capture_dock is not None:
        try:
            share = _capture_dock_share(mw)
            if share is not None:
                share.set_preferred(int(resolution.capture_height))
            elif hasattr(mw, "resizeDocks"):
                mw.resizeDocks(
                    [capture_dock],
                    [int(resolution.capture_height)],
                    Qt.Orientation.Vertical,
                )
            else:
                capture_dock.resize(
                    capture_dock.width(),
                    int(resolution.capture_height),
                )
        except Exception:
            pass


def _apply_dock_sizes(
    mw,
    service: SelectorLocalStateService,
    layout_state: SelectorWindowLayoutState,
    *,
    use_saved_sizes=True,
):
    resolution = _resolve_dock_sizes(
        mw,
        layout_state,
        use_saved_sizes=use_saved_sizes,
    )
    if use_saved_sizes and resolution.reset_saved_sizes:
        _report_layout_default_fallback(
            "saved_sizes_reset",
            QCoreApplication.translate(
                "SelectorMessages",
                "Сохраненные размеры панелей селектора больше не подходят к текущему окну. "
                "Размеры будут восстановлены по умолчанию.",
            ),
            "\n".join(resolution.reset_details),
        )
        service.clear_window_layout_sizes()
        resolution = _resolve_dock_sizes(
            mw,
            layout_state,
            use_saved_sizes=False,
        )
    _apply_resolved_dock_sizes(mw, resolution)


def _ensure_usable_layout(mw, service: SelectorLocalStateService):
    if _central_widget_looks_usable(mw):
        return
    _report_layout_default_fallback(
        "central_widget_hidden",
        QCoreApplication.translate(
            "SelectorMessages",
            "Сохраненное расположение панелей селектора скрыло область скриншота. "
            "Расположение будет восстановлено по умолчанию.",
        ),
        QCoreApplication.translate(
            "SelectorMessages",
            "Центральный виджет селектора получил слишком маленький размер.",
        ),
    )
    _restore_default_dock_layout(mw)
    _apply_dock_sizes(
        mw,
        service,
        SelectorWindowLayoutState(),
        use_saved_sizes=False,
    )
    service.clear_window_layout_state(keep_geometry=True)


def finalize_window_state_after_show(mw) -> None:
    """Finalize dock sizing only after the selector has become visible."""

    pending = getattr(mw, "_pending_window_layout_restore", None)
    if pending is None:
        return
    delattr(mw, "_pending_window_layout_restore")
    service, layout_state, restore_saved_layout = pending

    def _apply_visible_layout() -> None:
        if not mw.isVisible():
            logger.debug("Selector closed before window layout finalization")
            return
        _apply_dock_sizes(
            mw,
            service,
            layout_state,
            use_saved_sizes=restore_saved_layout,
        )

    def _ensure_visible_layout() -> None:
        if mw.isVisible():
            _ensure_usable_layout(mw, service)

    QTimer.singleShot(0, mw, _apply_visible_layout)
    QTimer.singleShot(100, mw, _ensure_visible_layout)


def load_window_state(mw):
    try:
        service = SelectorLocalStateService()
        layout_state = service.load_window_layout_state()
        canvas_state = service.load_canvas_workspace_state()
        workspace = getattr(mw, "canvas_workspace", None)
        presentations = getattr(mw, "canvas_presentation_controller", None)
        if workspace is not None and presentations is not None:
            logger.info(
                "Canvas workspace local state restore started: schema=%s "
                "layout=%s active_pane=%s descriptors=%s assignments=%s "
                "canonical_source_ref=%s migration_issues=%s",
                canvas_state.schema_version,
                canvas_state.layout,
                canvas_state.active_pane_id,
                len(canvas_state.presentation_descriptors),
                dict(canvas_state.assignments),
                canvas_state.canonical_source_ref,
                tuple(issue.code for issue in service.canvas_workspace_issues),
            )
            evidence = getattr(
                getattr(mw, "image_analysis_widget", None),
                "compare_evidence_widget",
                None,
            )
            restore_result = CanvasWorkspaceStateRestorer(
                workspace=workspace,
                presentation_controller=presentations,
                evidence_widget=evidence,
                navigator_controller=getattr(mw, "navigator_controller", None),
            ).restore(canvas_state)
            mw.canvas_workspace_restore_result = restore_result
            if restore_result.issues:
                primary_issue = restore_result.primary_issue
                issue_codes = tuple(
                    issue.code for issue in restore_result.issues
                )
                logger.warning(
                    "Canvas workspace restore diagnostic: primary_code=%s "
                    "codes=%s degraded=%s context=%s",
                    primary_issue.code,
                    issue_codes,
                    restore_result.degraded,
                    dict(primary_issue.context),
                )
                report_settings_default_fallback(
                    key=f"selector.canvas_workspace.{primary_issue.code}",
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Не удалось восстановить рабочую область Canvas. Сохранена "
                            "безопасная конфигурация Source.",
                        )
                    ),
                    details="; ".join(
                        f"{issue.code}: {issue.message}; "
                        f"context={dict(issue.context)}"
                        for issue in restore_result.issues
                    ),
                )

        if layout_state.info_tab is not None:
            mw.info_dock_tabs.set_current(layout_state.info_tab)

        # Restore docks before restoreGeometry can maximize the hidden window.
        # Otherwise Qt replays the saved corners on first show, undoing setCorner.
        restore_saved_layout = layout_state.version == _LAYOUT_VERSION
        if restore_saved_layout and layout_state.state is not None:
            try:
                restored_state = mw.restoreState(layout_state.state)
                if restored_state is False:
                    raise ValueError("Qt rejected the saved dock layout state.")
            except Exception as exc:
                _report_layout_default_fallback(
                    "state_restore_failed",
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Не удалось восстановить расположение панелей селектора. "
                        "Расположение будет восстановлено по умолчанию.",
                    ),
                    str(exc),
                )
                service.clear_window_layout_state(keep_geometry=True)
                restore_saved_layout = False
            # Qt restores corner ownership together with the dock layout.
            from . import dock_corners

            dock_corners.apply(mw)
        elif layout_state.has_saved_layout_data():
            _report_layout_default_fallback(
                "state_version_mismatch",
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сохраненное расположение панелей селектора устарело. Расположение "
                    "будет восстановлено по умолчанию.",
                ),
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Ожидаемая версия layout: {layout_version}",
                ).format(layout_version=_LAYOUT_VERSION),
            )
            service.clear_window_layout_state(keep_geometry=True)
            restore_saved_layout = False

        if layout_state.geometry is not None:
            try:
                restored_geometry = mw.restoreGeometry(layout_state.geometry)
                if restored_geometry is False:
                    raise ValueError("Qt rejected the saved window geometry.")
            except Exception as exc:
                _report_layout_default_fallback(
                    "geometry_restore_failed",
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Не удалось восстановить геометрию окна селектора. Используется "
                        "геометрия по умолчанию.",
                    ),
                    str(exc),
                )
                _mark_window_maximized(mw)
        else:
            _mark_window_maximized(mw)

        _apply_dock_sizes(
            mw,
            service,
            layout_state,
            use_saved_sizes=restore_saved_layout,
        )
        mw._pending_window_layout_restore = (
            service,
            layout_state,
            restore_saved_layout,
        )
    except Exception:
        logger.exception("Selector window local state restore failed")
        _mark_window_maximized(mw)


def save_window_state(mw):
    try:
        tools_dock = getattr(mw, "tools_dock", None)
        info_dock = getattr(mw, "info_dock", None)
        capture_dock = getattr(mw, "capture_dock", None)

        tools_width = None
        info_width = None
        capture_height = None

        if tools_dock is not None:
            try:
                tools_width = int(getattr(mw, "tools_panel").width())
            except Exception:
                tools_width = int(tools_dock.width())
        info_tab = None
        if info_dock is not None:
            info_width = int(info_dock.width())  # the properties have no present width behind the chat
            info_tab = mw.info_dock_tabs.current()
        if capture_dock is not None:
            # A short window shows less than the user's height; keep the choice.
            share = getattr(mw, "_capture_dock_share", None)
            preferred = share.preferred_height() if share is not None else None
            capture_height = int(preferred if preferred is not None else capture_dock.height())

        service = SelectorLocalStateService()
        service.save_window_layout_state(
            SelectorWindowLayoutState(
                geometry=bytes(mw.saveGeometry()),
                state=bytes(mw.saveState()),
                version=_LAYOUT_VERSION,
                tools_width=tools_width,
                info_width=info_width,
                capture_height=capture_height,
                info_tab=info_tab,
            )
        )
        workspace = getattr(mw, "canvas_workspace", None)
        presentations = getattr(mw, "canvas_presentation_controller", None)
        if workspace is not None and presentations is not None:
            splitters = workspace.splitters()
            splitter_sizes = tuple(splitters[0].sizes()) if splitters else ()
            splitter_size_state = getattr(
                workspace,
                "splitter_size_state",
                lambda: {},
            )()
            evidence = getattr(
                getattr(mw, "image_analysis_widget", None),
                "compare_evidence_widget",
                None,
            )
            evidence_tab = "summary"
            if evidence is not None:
                evidence_tab = ("summary", "diagnostics", "provenance")[
                    max(0, min(2, evidence.tabs.currentIndex()))
                ]
            navigator = getattr(mw, "navigator_controller", None)
            navigator_size = (
                navigator.navigator_size()
                if navigator is not None
                else QSize(180, 120)
            )
            service.save_canvas_workspace_state(
                SelectorCanvasWorkspaceState(
                    schema_version=CANVAS_WORKSPACE_SCHEMA_VERSION,
                    canonical_source_ref=str(
                        getattr(
                            getattr(
                                getattr(mw, "canvas_controller", None),
                                "image_source",
                                None,
                            ),
                            "source_ref",
                            "",
                        )
                        or ""
                    ),
                    layout=workspace.layout_mode,
                    splitter_sizes=splitter_sizes,
                    splitter_sizes_by_path=splitter_size_state,
                    linked={pane.pane_id: pane.linked for pane in workspace.panes()},
                    active_pane_id=workspace.active_pane().pane_id,
                    pane_order=tuple(pane.pane_id for pane in workspace.panes()),
                    labels=workspace.authored_pane_labels(),
                    presentation_descriptors=tuple(presentations.export_safe_descriptors()),
                    assignments={pane.pane_id: presentations.assignment(pane.pane_id) for pane in workspace.panes()},
                    display_modes={
                        pane.pane_id: str(
                            getattr(pane, "presentation_display_mode", "result")
                            or "result"
                        )
                        for pane in workspace.panes()
                    },
                    crop_source_mode=str(
                        getattr(workspace, "crop_source_mode", "active_pane")
                        or "active_pane"
                    ),
                    crop_source_modes=(
                        workspace.crop_source_modes()
                        if callable(getattr(workspace, "crop_source_modes", None))
                        else {}
                    ),
                    evidence_tab=evidence_tab,
                    navigator_enabled=(
                        navigator.is_enabled() if navigator is not None else True
                    ),
                    navigator_width=navigator_size.width(),
                    navigator_height=navigator_size.height(),
                )
            )
    except Exception:
        logger.exception("Selector window/local canvas state save failed")
