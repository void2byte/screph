"""Central host for one or more canvas presentation panes."""

from __future__ import annotations

from collections.abc import Callable
import logging
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QEvent, QSize, Qt, QT_TRANSLATE_NOOP, Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QMenu,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.canvas_duplicate_settings import (
    CanvasCropSourceMode,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssueCategory,
    CanvasIssueCode,
    CanvasOperationResult,
    canvas_issue,
)
from screen_selector.selector.domain.canvas_workspace_commit import (
    CanvasWorkspaceCommitEnvelope,
    CanvasWorkspaceStateSnapshot,
)
from screen_selector.selector.domain.canvas_workspace_layout import (
    CanvasWorkspaceLayoutPolicy,
)
from ui_common.assets import load_icon

from .pane_widget import CanvasPaneWidget

logger = logging.getLogger(__name__)

_CANVAS_PANE_LABELS = (
    QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "View A"),
    QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "View B"),
    QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "View C"),
    QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "View D"),
)


PaneFactory = Callable[[str, str], CanvasPaneWidget]
PaneAttach = Callable[[CanvasPaneWidget], None]
PaneDetach = Callable[[str], None]
PaneInitializer = Callable[[CanvasPaneWidget], None]


class CanvasWorkspaceWidget(QWidget):
    """Host one canonical canvas and up to three same-geometry projections."""

    active_pane_changed = Signal(object)
    layout_changed = Signal(str)
    pane_added = Signal(object)
    pane_removed = Signal(str)
    pane_attached = Signal(object)
    pane_detached = Signal(str)
    workspace_committed = Signal(object)
    pane_linked_changed = Signal(str, bool)
    fit_all_requested = Signal()
    reset_requested = Signal()
    navigator_toggled = Signal(bool)
    crop_source_mode_changed = Signal(str, str)
    command_failed = Signal(object)

    SINGLE_LAYOUT = CanvasWorkspaceLayoutPolicy.SINGLE
    SPLIT_VERTICAL_LAYOUT = CanvasWorkspaceLayoutPolicy.SPLIT_VERTICAL
    SPLIT_HORIZONTAL_LAYOUT = CanvasWorkspaceLayoutPolicy.SPLIT_HORIZONTAL
    THREE_PANE_LAYOUT = CanvasWorkspaceLayoutPolicy.THREE_PANE
    GRID_LAYOUT = CanvasWorkspaceLayoutPolicy.GRID_2X2
    PRIMARY_PANE_ID = CanvasWorkspaceLayoutPolicy.PRIMARY_PANE_ID
    LAYOUTS = CanvasWorkspaceLayoutPolicy.layout_ids()
    _PANE_SPECS = CanvasWorkspaceLayoutPolicy.PANE_SPECS

    def __init__(
        self,
        *,
        primary_pane: CanvasPaneWidget,
        pane_factory: PaneFactory | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if primary_pane is None:
            raise ValueError("primary_pane is required")
        if primary_pane.pane_id != self.PRIMARY_PANE_ID:
            raise ValueError("primary pane must use pane_id='primary'")

        self._primary_pane = primary_pane
        self._panes: dict[str, CanvasPaneWidget] = {primary_pane.pane_id: primary_pane}
        self._automatic_pane_labels: dict[str, tuple[str, str]] = {}
        self._active_pane = primary_pane
        self._layout_mode = self.SINGLE_LAYOUT
        self._pane_factory = pane_factory
        self._default_crop_source_mode = CanvasCropSourceMode.ACTIVE_PANE
        self._crop_source_modes: dict[str, CanvasCropSourceMode] = {
            primary_pane.pane_id: self._default_crop_source_mode
        }
        self._activation_guard: Callable[[CanvasPaneWidget], bool] | None = None
        self._activation_guard_owner: object | None = None
        self._atomic_update_token = ""
        self._atomic_update_operation = ""
        self._atomic_update_before: CanvasWorkspaceStateSnapshot | None = None
        self._workspace_commit_revision = 0
        self._pane_attach: PaneAttach | None = None
        self._pane_detach: PaneDetach | None = None
        self._pane_initializers: list[tuple[object, PaneInitializer]] = []
        self._content_widget: QWidget = primary_pane

        self.setObjectName("canvasWorkspace")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFocusProxy(primary_pane)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        # Compatibility placeholder for integrations that still inspect the old
        # central header.  Workspace controls now live in ``controls_widget`` and
        # are mounted into the menu-bar toolbar by the main-window composition.
        self.header = QWidget(self)
        self.header.setObjectName("canvasWorkspaceHeader")
        self.header.hide()

        self.controls_widget = QFrame(self)
        self.controls_widget.setObjectName("canvasWorkspaceControls")
        self.controls_widget.setAccessibleName(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget", "Управление представлениями изображения"
            )
        )
        self.controls_widget.setFixedHeight(24)
        controls_layout = QHBoxLayout(self.controls_widget)
        controls_layout.setContentsMargins(4, 0, 0, 0)
        controls_layout.setSpacing(3)
        self.controls_separator = QFrame(self.controls_widget)
        self.controls_separator.setObjectName("canvasWorkspaceControlsSeparator")
        self.controls_separator.setFrameShape(QFrame.Shape.VLine)
        self.controls_separator.setFrameShadow(QFrame.Shadow.Sunken)
        controls_layout.addWidget(self.controls_separator)

        self.fit_all_button = QToolButton(self.controls_widget)
        self.fit_all_button.setObjectName("canvasWorkspaceFitAll")
        self.fit_all_button.setIcon(load_icon("workspace_fit.svg"))
        self.fit_all_button.setIconSize(QSize(16, 16))
        self.fit_all_button.setFixedSize(24, 22)
        self.fit_all_button.setToolTip(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget",
                "Вписать изображения во все открытые представления",
            )
        )
        self.fit_all_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget", "Вписать все представления"
            )
        )
        self.fit_all_button.setAutoRaise(True)
        self.fit_all_button.clicked.connect(self.fit_all_requested.emit)
        controls_layout.addWidget(self.fit_all_button)

        self.layout_button = QToolButton(self.controls_widget)
        self.layout_button.setObjectName("canvasWorkspaceLayoutMenuButton")
        self.layout_button.setIcon(load_icon("workspace_layout.svg"))
        self.layout_button.setIconSize(QSize(16, 16))
        self.layout_button.setFixedSize(28, 22)
        self.layout_button.setToolTip(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget",
                "Выбрать число и расположение областей изображения; "
                "при уменьшении последние области будут закрыты",
            )
        )
        self.layout_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget", "Разделение рабочей области изображения"
            )
        )
        self.layout_button.setAutoRaise(True)
        self.layout_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.layout_menu = QMenu(self.layout_button)
        self.layout_menu.setObjectName("canvasWorkspaceLayoutMenu")
        self._layout_action_group = QActionGroup(self.layout_menu)
        self._layout_action_group.setExclusive(True)
        self.layout_actions = {}
        for mode, label, tooltip in (
            (
                self.SINGLE_LAYOUT,
                QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "1 — одна область"),
                QT_TRANSLATE_NOOP(
                    "CanvasWorkspaceWidget",
                    "Показать одно представление изображения",
                ),
            ),
            (
                self.SPLIT_VERTICAL_LAYOUT,
                QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "A | B — слева и справа"),
                QT_TRANSLATE_NOOP(
                    "CanvasWorkspaceWidget",
                    "Разделить рабочую область на две части слева и справа",
                ),
            ),
            (
                self.SPLIT_HORIZONTAL_LAYOUT,
                QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "A / B — сверху и снизу"),
                QT_TRANSLATE_NOOP(
                    "CanvasWorkspaceWidget",
                    "Разделить рабочую область на две части сверху и снизу",
                ),
            ),
            (
                self.THREE_PANE_LAYOUT,
                QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "3 — одна слева, две справа"),
                QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "Показать три представления изображения"),
            ),
            (
                self.GRID_LAYOUT,
                QT_TRANSLATE_NOOP("CanvasWorkspaceWidget", "2 × 2 — четыре области"),
                QT_TRANSLATE_NOOP(
                    "CanvasWorkspaceWidget",
                    "Разделить рабочую область на четыре части сеткой",
                ),
            ),
        ):
            action = self.layout_menu.addAction(
                QCoreApplication.translate("CanvasWorkspaceWidget", label)
            )
            action.setObjectName(f"canvasWorkspaceLayout_{mode}")
            action.setData(mode)
            action.setToolTip(
                QCoreApplication.translate("CanvasWorkspaceWidget", tooltip)
            )
            action.setStatusTip(
                QCoreApplication.translate("CanvasWorkspaceWidget", tooltip)
            )
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, value=mode: self._request_layout(value)
            )
            self._layout_action_group.addAction(action)
            self.layout_actions[mode] = action
        self.layout_actions[self.SINGLE_LAYOUT].setChecked(True)
        self.layout_button.setMenu(self.layout_menu)
        controls_layout.addWidget(self.layout_button)

        self.reset_button = QToolButton(self.controls_widget)
        self.reset_button.setObjectName("canvasWorkspaceReset")
        self.reset_button.setIcon(load_icon("workspace_reset.svg"))
        self.reset_button.setIconSize(QSize(16, 16))
        self.reset_button.setFixedSize(24, 22)
        self.reset_button.setToolTip(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget", "Вернуть представления к исходному изображению"
            )
        )
        self.reset_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget",
                "Сбросить представления к исходному изображению",
            )
        )
        self.reset_button.setAutoRaise(True)
        self.reset_button.clicked.connect(self.reset_requested.emit)
        controls_layout.addWidget(self.reset_button)

        self.navigator_button = QToolButton(self.controls_widget)
        self.navigator_button.setObjectName("canvasWorkspaceNavigatorToggle")
        self.navigator_button.setIcon(load_icon("workspace_minimap.svg"))
        self.navigator_button.setIconSize(QSize(16, 16))
        self.navigator_button.setFixedSize(24, 22)
        self.navigator_button.setToolTip(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget",
                "Показать или скрыть миникарту активного изображения; "
                "размер меняется за левый нижний угол",
            )
        )
        self.navigator_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasWorkspaceWidget", "Показать или скрыть миникарту"
            )
        )
        self.navigator_button.setCheckable(True)
        self.navigator_button.setChecked(True)
        self.navigator_button.setAutoRaise(True)
        self.navigator_button.toggled.connect(self.navigator_toggled.emit)
        controls_layout.addWidget(self.navigator_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(primary_pane, 1)

        primary_pane.title_label.setText(
            QCoreApplication.translate("CanvasWorkspaceWidget", "View A")
        )
        self._connect_pane(primary_pane)
        primary_pane.set_active(True)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            for pane_id, (source, previous) in tuple(self._automatic_pane_labels.items()):
                pane = self._panes.get(pane_id)
                if pane is None or pane.title_label.text() != previous:
                    self._automatic_pane_labels.pop(pane_id, None)
                    continue
                label = QCoreApplication.translate("CanvasWorkspaceWidget", source)
                self._automatic_pane_labels[pane_id] = (source, label)
                pane.title_label.setText(label)

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    @property
    def workspace_commit_revision(self) -> int:
        return int(self._workspace_commit_revision)

    def set_pane_factory(self, factory: PaneFactory) -> None:
        if not callable(factory):
            raise TypeError("pane factory must be callable")
        self._pane_factory = factory

    def set_pane_lifecycle(
        self,
        *,
        attach: PaneAttach,
        detach: PaneDetach,
    ) -> None:
        """Install the sole mandatory external lifecycle for replica panes."""

        if not callable(attach) or not callable(detach):
            raise TypeError("pane lifecycle attach/detach must be callable")
        if self._pane_attach is not None or self._pane_detach is not None:
            raise RuntimeError("Canvas pane lifecycle is already installed")
        if len(self._panes) != 1:
            raise RuntimeError(
                "Canvas pane lifecycle must be installed before replica panes exist"
            )
        self._pane_attach = attach
        self._pane_detach = detach

    def register_pane_initializer(
        self,
        owner: object,
        initializer: PaneInitializer,
    ) -> None:
        """Install one view contribution before panes join the projection hub."""

        if owner is None or not callable(initializer):
            raise TypeError("pane initializer requires an owner and callable")
        if any(existing is owner for existing, _callback in self._pane_initializers):
            raise RuntimeError("Canvas pane initializer owner is already registered")
        for pane in self.panes():
            initializer(pane)
        self._pane_initializers.append((owner, initializer))

    def unregister_pane_initializer(self, owner: object) -> None:
        for index, (existing, _callback) in enumerate(self._pane_initializers):
            if existing is owner:
                self._pane_initializers.pop(index)
                return
        raise RuntimeError("Canvas pane initializer owner is not registered")

    def set_activation_guard(
        self,
        guard: Callable[[CanvasPaneWidget], bool] | None,
        *,
        owner: object | None = None,
    ) -> None:
        if guard is not None and not callable(guard):
            raise TypeError("activation guard must be callable")
        requested_owner = owner if owner is not None else guard
        if self._activation_guard is not None:
            if requested_owner is not self._activation_guard_owner:
                raise RuntimeError("Canvas activation guard already has an owner")
        elif guard is None:
            return
        self._activation_guard = guard
        self._activation_guard_owner = requested_owner if guard is not None else None

    @property
    def activation_guard_owner(self) -> object | None:
        return self._activation_guard_owner

    def primary_pane(self) -> CanvasPaneWidget:
        return self._primary_pane

    def active_pane(self) -> CanvasPaneWidget:
        return self._active_pane

    @property
    def crop_source_mode(self) -> str:
        return self.crop_source_mode_for(self._active_pane.pane_id)

    def crop_source_mode_for(self, pane_id: str) -> str:
        return self._crop_source_modes.get(
            str(pane_id or ""),
            self._default_crop_source_mode,
        ).value

    def crop_source_modes(self) -> dict[str, str]:
        return {
            pane.pane_id: self.crop_source_mode_for(pane.pane_id)
            for pane in self.panes()
        }

    def set_crop_source_mode_for(
        self,
        pane_id: str,
        mode: str,
    ) -> CanvasOperationResult[str]:
        pane = self.pane(pane_id)
        if pane is None:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_PANE_MISSING,
                "Canvas crop source targets a missing pane.",
                CanvasIssueCategory.STALE_INPUT,
                **self._command_context(
                    "set_crop_source_mode",
                    pane_id=str(pane_id or ""),
                ),
            )
            logger.warning(
                "Canvas workspace crop source change rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        normalized = CanvasCropSourceMode.normalize(mode)
        if self._crop_source_modes.get(pane.pane_id) is normalized:
            return CanvasOperationResult.success(normalized.value)
        previous = self.crop_source_mode_for(pane.pane_id)
        self._crop_source_modes[pane.pane_id] = normalized
        self.crop_source_mode_changed.emit(pane.pane_id, normalized.value)
        logger.info(
            "Canvas workspace crop source changed: pane=%s previous=%s current=%s",
            pane.pane_id,
            previous,
            normalized.value,
        )
        return CanvasOperationResult.success(normalized.value)

    def set_crop_source_mode(self, mode: str) -> CanvasOperationResult[str]:
        normalized = CanvasCropSourceMode.normalize(mode)
        self._default_crop_source_mode = normalized
        for pane in self.panes():
            result = self.set_crop_source_mode_for(
                pane.pane_id,
                normalized.value,
            )
            if not result.ok:
                return result
        return CanvasOperationResult.success(normalized.value)

    def pane(self, pane_id: str) -> CanvasPaneWidget | None:
        return self._panes.get(str(pane_id or "").strip())

    def panes(self) -> tuple[CanvasPaneWidget, ...]:
        return tuple(self._panes.values())

    def authored_pane_labels(self) -> dict[str, str]:
        """Return the pane names that were given, without the generated ones.

        A generated name follows the interface language, so it is never saved:
        stored as text it would keep the language of the session that saved it.
        """

        return {
            pane_id: pane.title_label.text()
            for pane_id, pane in self._panes.items()
            if pane_id not in self._automatic_pane_labels
        }

    def splitters(self) -> tuple[QSplitter, ...]:
        if not isinstance(self._content_widget, QSplitter):
            return ()
        return tuple(self._splitters_by_path().values())

    def splitter_size_state(self) -> dict[str, tuple[int, ...]]:
        """Return stable structural splitter sizes for local UI persistence."""

        return {
            path: tuple(int(value) for value in splitter.sizes())
            for path, splitter in self._splitters_by_path().items()
        }

    def restore_splitter_size_state(self, state: object) -> int:
        """Restore matching splitter paths and ignore obsolete layout entries."""

        if not isinstance(state, dict):
            return 0
        applied = 0
        for path, splitter in self._splitters_by_path().items():
            raw_sizes = state.get(path)
            if not isinstance(raw_sizes, (list, tuple)):
                continue
            try:
                sizes = tuple(int(value) for value in raw_sizes)
            except (TypeError, ValueError):
                continue
            if (
                len(sizes) != splitter.count()
                or any(value < 0 for value in sizes)
                or not any(sizes)
            ):
                continue
            splitter.setSizes(list(sizes))
            applied += 1
        return applied

    def set_single_layout(self) -> CanvasOperationResult[str]:
        return self.set_layout(self.SINGLE_LAYOUT)

    def set_split_vertical_layout(self) -> CanvasOperationResult[str]:
        return self.set_layout(self.SPLIT_VERTICAL_LAYOUT)

    def set_split_horizontal_layout(self) -> CanvasOperationResult[str]:
        return self.set_layout(self.SPLIT_HORIZONTAL_LAYOUT)

    def set_three_pane_layout(self) -> CanvasOperationResult[str]:
        return self.set_layout(self.THREE_PANE_LAYOUT)

    def set_grid_2x2_layout(self) -> CanvasOperationResult[str]:
        return self.set_layout(self.GRID_LAYOUT)

    def begin_atomic_update(self, operation: str) -> str:
        """Suppress public transient state signals until one final commit."""

        if self._atomic_update_token:
            raise RuntimeError("Canvas workspace already has an active atomic update.")
        token = uuid4().hex
        self._atomic_update_token = token
        self._atomic_update_operation = str(operation or "canvas_workspace_mutation")
        self._atomic_update_before = self._commit_state_snapshot()
        logger.debug(
            "Canvas workspace atomic update started: operation=%s token=%s",
            self._atomic_update_operation,
            token,
        )
        return token

    def commit_atomic_update(
        self,
        token: str,
        *,
        assignments_before: tuple[tuple[str, str], ...] = (),
        assignments_after: tuple[tuple[str, str], ...] = (),
        registered_presentation_ids: tuple[str, ...] = (),
        updated_presentation_ids: tuple[str, ...] = (),
        material_refs: tuple[str, ...] = (),
    ) -> CanvasWorkspaceCommitEnvelope:
        """Publish the successful final state of an atomic workspace update."""

        return self._finish_atomic_update(
            token,
            assignments_before=assignments_before,
            assignments_after=assignments_after,
            registered_presentation_ids=registered_presentation_ids,
            updated_presentation_ids=updated_presentation_ids,
            material_refs=material_refs,
            rolled_back=False,
            publish_unchanged=True,
        )

    def rollback_atomic_update(
        self,
        token: str,
        *,
        assignments_before: tuple[tuple[str, str], ...] = (),
        assignments_after: tuple[tuple[str, str], ...] = (),
        rollback_errors: tuple[str, ...] = (),
    ) -> CanvasWorkspaceCommitEnvelope | None:
        """End an atomic update and publish only an incomplete rollback."""

        return self._finish_atomic_update(
            token,
            assignments_before=assignments_before,
            assignments_after=assignments_after,
            rollback_errors=rollback_errors,
            rolled_back=True,
            publish_unchanged=False,
        )

    def _finish_atomic_update(
        self,
        token: str,
        *,
        assignments_before: tuple[tuple[str, str], ...],
        assignments_after: tuple[tuple[str, str], ...],
        registered_presentation_ids: tuple[str, ...] = (),
        updated_presentation_ids: tuple[str, ...] = (),
        material_refs: tuple[str, ...] = (),
        rollback_errors: tuple[str, ...] = (),
        rolled_back: bool,
        publish_unchanged: bool,
    ) -> CanvasWorkspaceCommitEnvelope | None:
        normalized_token = str(token or "")
        if not self._atomic_update_token:
            raise RuntimeError("Canvas workspace has no active atomic update.")
        if normalized_token != self._atomic_update_token:
            raise RuntimeError("Canvas workspace atomic update token mismatch.")

        before = self._atomic_update_before
        operation = self._atomic_update_operation
        after = self._commit_state_snapshot()
        self._atomic_update_token = ""
        self._atomic_update_operation = ""
        self._atomic_update_before = None
        if before is None:
            raise RuntimeError("Canvas workspace atomic update has no snapshot.")

        self._workspace_commit_revision += 1
        envelope = CanvasWorkspaceCommitEnvelope(
            revision=self._workspace_commit_revision,
            operation=operation,
            before=before,
            after=after,
            assignments_before=tuple(assignments_before),
            assignments_after=tuple(assignments_after),
            registered_presentation_ids=tuple(registered_presentation_ids),
            updated_presentation_ids=tuple(updated_presentation_ids),
            material_refs=tuple(material_refs),
            rollback_errors=tuple(rollback_errors),
            rolled_back=bool(rolled_back),
        )
        if publish_unchanged or envelope.changed:
            try:
                self.workspace_committed.emit(envelope)
            except Exception:
                logger.exception(
                    "Canvas workspace final-state observer failed: "
                    "operation=%s revision=%s rolled_back=%s",
                    operation,
                    envelope.revision,
                    envelope.rolled_back,
                )
        logger.info(
            "Canvas workspace atomic update finished: operation=%s revision=%s "
            "changed=%s rolled_back=%s",
            operation,
            envelope.revision,
            envelope.changed,
            envelope.rolled_back,
        )
        return envelope if publish_unchanged or envelope.changed else None

    def _commit_state_snapshot(self) -> CanvasWorkspaceStateSnapshot:
        return CanvasWorkspaceStateSnapshot(
            layout=str(self._layout_mode),
            active_pane_id=str(self._active_pane.pane_id),
            pane_ids=tuple(str(pane_id) for pane_id in self._panes),
        )

    def _legacy_state_notifications_enabled(self) -> bool:
        return not bool(self._atomic_update_token)

    def set_layout(
        self,
        layout_mode: str,
        *,
        close_excess_panes: bool = False,
    ) -> CanvasOperationResult[str]:
        normalized = str(layout_mode or "").strip().lower()
        template = CanvasWorkspaceLayoutPolicy.template(normalized)
        if template is None:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_UNSUPPORTED,
                f"Unsupported Canvas workspace layout: {layout_mode!r}.",
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context(
                    "set_layout",
                    requested_layout=str(layout_mode or ""),
                ),
            )
            logger.warning(
                "Canvas workspace layout change rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)

        requested_count = template.pane_capacity
        current_count = len(self._panes)
        if current_count > requested_count and not close_excess_panes:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                (
                    f"Canvas layout {normalized!r} has {requested_count} places "
                    f"for {current_count} existing panes. Close panes explicitly."
                ),
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context(
                    "set_layout",
                    requested_layout=normalized,
                    pane_count=current_count,
                    capacity=requested_count,
                ),
            )
            logger.warning(
                "Canvas workspace layout change rejected without pane removal: "
                "code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        retained_ids = tuple(self._panes)[:requested_count]
        if (
            current_count > requested_count
            and self._active_pane.pane_id not in retained_ids
            and self._activation_guard is not None
            and not self._activation_guard(self._primary_pane)
        ):
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                ("Canvas layout reduction requires activation of the " "primary pane."),
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context(
                    "set_layout",
                    requested_layout=normalized,
                    pane_count=current_count,
                    capacity=requested_count,
                ),
            )
            logger.warning(
                "Canvas workspace layout reduction rejected before pane removal: "
                "code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        if normalized == self._layout_mode and current_count == requested_count:
            return CanvasOperationResult.success(normalized)

        previous_mode = self._layout_mode
        previous_count = current_count
        removed_ids = tuple(self._panes)[requested_count:]
        if removed_ids:
            self._remove_panes_atomically(removed_ids)
        else:
            self._ensure_pane_count(requested_count)
        self._apply_layout_projection(
            normalized,
            previous_mode=previous_mode,
            previous_count=previous_count,
        )
        if removed_ids:
            logger.info(
                "Canvas workspace layout selection closed excess panes: "
                "layout=%s removed=%s remaining=%s",
                normalized,
                removed_ids,
                tuple(self._panes),
            )
        return CanvasOperationResult.success(normalized)

    def _apply_layout_projection(
        self,
        layout_mode: str,
        *,
        previous_mode: str | None = None,
        previous_count: int | None = None,
        force_notification: bool = False,
    ) -> None:
        normalized = str(layout_mode or "").strip().lower()
        capacity = CanvasWorkspaceLayoutPolicy.capacity(normalized)
        ordered = list(self._panes.values())
        if capacity is None or len(ordered) != capacity:
            raise RuntimeError(
                f"Canvas layout {normalized!r} cannot project {len(ordered)} panes."
            )
        previous_mode = self._layout_mode if previous_mode is None else previous_mode
        previous_count = len(ordered) if previous_count is None else int(previous_count)
        self._detach_content()
        if normalized == self.SINGLE_LAYOUT:
            content: QWidget = ordered[0]
        elif normalized == self.SPLIT_VERTICAL_LAYOUT:
            content = self._make_splitter(Qt.Orientation.Horizontal, ordered)
        elif normalized == self.SPLIT_HORIZONTAL_LAYOUT:
            content = self._make_splitter(Qt.Orientation.Vertical, ordered)
        elif normalized == self.THREE_PANE_LAYOUT:
            right = self._make_splitter(Qt.Orientation.Vertical, ordered[1:])
            content = self._make_splitter(
                Qt.Orientation.Horizontal,
                [ordered[0], right],
            )
        else:
            top = self._make_splitter(Qt.Orientation.Horizontal, ordered[:2])
            bottom = self._make_splitter(Qt.Orientation.Horizontal, ordered[2:])
            content = self._make_splitter(Qt.Orientation.Vertical, [top, bottom])

        self._content_widget = content
        self.layout().addWidget(content, 1)
        multi = len(ordered) > 1
        for pane in ordered:
            pane.set_header_visible(multi)
            pane.show()
        self._layout_mode = normalized
        action = self.layout_actions.get(normalized)
        if action is not None:
            action.setChecked(True)
        changed = (
            force_notification
            or previous_mode != normalized
            or previous_count != len(ordered)
        )
        if changed and self._legacy_state_notifications_enabled():
            self.layout_changed.emit(normalized)
        if changed:
            logger.info(
                "Canvas workspace layout projected: previous=%s current=%s "
                "pane_count=%s pane_ids=%s",
                previous_mode,
                normalized,
                len(ordered),
                tuple(self._panes),
            )

    def activate_pane(self, pane_id: str) -> CanvasOperationResult[str]:
        pane = self.pane(pane_id)
        if pane is None:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_PANE_MISSING,
                "Canvas pane activation targets a missing pane.",
                CanvasIssueCategory.STALE_INPUT,
                **self._command_context(
                    "activate_pane",
                    pane_id=str(pane_id or ""),
                ),
            )
            logger.warning(
                "Canvas workspace pane activation rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        if self._activation_guard is not None and not self._activation_guard(pane):
            status = getattr(pane, "presentation_status", None)
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_ACTIVATION_REJECTED,
                "Canvas pane is not eligible for interaction activation.",
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context(
                    "activate_pane",
                    pane_id=pane.pane_id,
                    presentation_status=getattr(
                        getattr(status, "status", None),
                        "value",
                        "",
                    ),
                    stale=bool(getattr(status, "stale", False)),
                    read_only=bool(getattr(status, "canvas_read_only", False)),
                    unmapped=bool(getattr(status, "unmapped", False)),
                ),
            )
            logger.warning(
                "Canvas workspace pane activation rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        if pane is self._active_pane:
            return CanvasOperationResult.success(pane.pane_id)
        previous_pane_id = self._active_pane.pane_id
        self._active_pane.set_active(False)
        self._active_pane = pane
        pane.set_active(True)
        self.setFocusProxy(pane)
        if self._legacy_state_notifications_enabled():
            self.active_pane_changed.emit(pane)
        logger.info(
            "Canvas workspace active pane changed: previous=%s current=%s",
            previous_pane_id,
            pane.pane_id,
        )
        return CanvasOperationResult.success(pane.pane_id)

    def close_pane(self, pane_id: str) -> CanvasOperationResult[str]:
        normalized = str(pane_id or "").strip()
        if normalized == self.PRIMARY_PANE_ID or normalized not in self._panes:
            primary = normalized == self.PRIMARY_PANE_ID
            issue = canvas_issue(
                (
                    CanvasIssueCode.WORKSPACE_PRIMARY_PANE_CLOSE_REJECTED
                    if primary
                    else CanvasIssueCode.WORKSPACE_PANE_MISSING
                ),
                (
                    "The primary Canvas pane cannot be closed."
                    if primary
                    else "Canvas pane close targets a missing pane."
                ),
                (
                    CanvasIssueCategory.USER_REJECTION
                    if primary
                    else CanvasIssueCategory.STALE_INPUT
                ),
                **self._command_context(
                    "close_pane",
                    pane_id=normalized,
                ),
            )
            logger.warning(
                "Canvas workspace pane close rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        pane = self._panes[normalized]
        if (
            pane is self._active_pane
            and self._activation_guard is not None
            and not self._activation_guard(self._primary_pane)
        ):
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_PANE_CLOSE_REJECTED,
                "Canvas pane close requires activation of the primary pane.",
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context(
                    "close_pane",
                    pane_id=normalized,
                ),
            )
            logger.warning(
                "Canvas workspace pane close rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        previous_mode = self._layout_mode
        previous_count = len(self._panes)
        self._remove_pane(normalized)
        next_layout = CanvasWorkspaceLayoutPolicy.layout_for_count(
            len(self._panes),
            preferred=previous_mode,
        )
        self._apply_layout_projection(
            next_layout,
            previous_mode=previous_mode,
            previous_count=previous_count,
        )
        logger.info(
            "Canvas workspace pane closed without collateral removal: pane=%s "
            "remaining=%s",
            normalized,
            tuple(self._panes),
        )
        return CanvasOperationResult.success(normalized)

    def add_pane(self, pane_id: str = "") -> CanvasOperationResult[str]:
        """Add one stable pane identity without replacing existing panes."""

        allowed = tuple(candidate for candidate, _label in self._PANE_SPECS)
        normalized = str(pane_id or "").strip()
        if not normalized:
            normalized = next(
                (candidate for candidate in allowed if candidate not in self._panes),
                "",
            )
        if (
            not normalized
            or normalized == self.PRIMARY_PANE_ID
            or normalized not in allowed
            or normalized in self._panes
        ):
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                "Canvas pane cannot be added with the requested identity.",
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context(
                    "add_pane",
                    pane_id=normalized,
                    pane_count=len(self._panes),
                ),
            )
            return CanvasOperationResult.failure(issue)

        previous_mode = self._layout_mode
        previous_count = len(self._panes)
        self._ensure_pane_ids((normalized,))
        next_layout = CanvasWorkspaceLayoutPolicy.layout_for_count(
            len(self._panes),
            preferred=previous_mode,
        )
        self._apply_layout_projection(
            next_layout,
            previous_mode=previous_mode,
            previous_count=previous_count,
        )
        return CanvasOperationResult.success(normalized)

    def reorder_panes(
        self,
        pane_ids: object,
    ) -> CanvasOperationResult[tuple[str, ...]]:
        """Change placement order while preserving every pane identity/state."""

        try:
            order = CanvasWorkspaceLayoutPolicy.validate_pane_order(pane_ids)
        except ValueError as exc:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                str(exc),
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context("reorder_panes"),
            )
            return CanvasOperationResult.failure(issue)
        if set(order) != set(self._panes):
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                "Canvas pane reorder must contain the current pane collection.",
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context(
                    "reorder_panes",
                    requested_pane_ids=order,
                    pane_ids=tuple(self._panes),
                ),
            )
            return CanvasOperationResult.failure(issue)
        if order == tuple(self._panes):
            return CanvasOperationResult.success(order)

        self._panes = {pane_id: self._panes[pane_id] for pane_id in order}
        self._apply_layout_projection(
            self._layout_mode,
            force_notification=True,
        )
        return CanvasOperationResult.success(order)

    def retain_panes(
        self,
        pane_ids: object,
    ) -> CanvasOperationResult[tuple[str, ...]]:
        """Explicitly remove all panes outside ``pane_ids`` and project the rest."""

        try:
            order = CanvasWorkspaceLayoutPolicy.validate_pane_order(pane_ids)
        except ValueError as exc:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                str(exc),
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context("retain_panes"),
            )
            return CanvasOperationResult.failure(issue)
        if any(pane_id not in self._panes for pane_id in order):
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_PANE_MISSING,
                "Canvas pane retention targets a missing pane.",
                CanvasIssueCategory.STALE_INPUT,
                **self._command_context(
                    "retain_panes",
                    requested_pane_ids=order,
                ),
            )
            return CanvasOperationResult.failure(issue)
        if (
            self._active_pane.pane_id not in order
            and self._activation_guard is not None
            and not self._activation_guard(self._primary_pane)
        ):
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_PANE_CLOSE_REJECTED,
                "Canvas pane retention requires activation of the primary pane.",
                CanvasIssueCategory.USER_REJECTION,
                **self._command_context("retain_panes"),
            )
            return CanvasOperationResult.failure(issue)

        previous_mode = self._layout_mode
        previous_count = len(self._panes)
        removed_ids = tuple(pane_id for pane_id in self._panes if pane_id not in order)
        self._remove_panes_atomically(removed_ids)
        self._panes = {pane_id: self._panes[pane_id] for pane_id in order}
        next_layout = CanvasWorkspaceLayoutPolicy.layout_for_count(
            len(order),
            preferred=previous_mode,
        )
        self._apply_layout_projection(
            next_layout,
            previous_mode=previous_mode,
            previous_count=previous_count,
        )
        return CanvasOperationResult.success(order)

    def restore_pane_collection(
        self,
        pane_ids: object,
    ) -> CanvasOperationResult[tuple[str, ...]]:
        """Recreate a validated saved collection before restoring its layout."""

        try:
            order = CanvasWorkspaceLayoutPolicy.validate_pane_order(pane_ids)
        except ValueError as exc:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                str(exc),
                CanvasIssueCategory.STALE_INPUT,
                **self._command_context("restore_pane_collection"),
            )
            return CanvasOperationResult.failure(issue)
        missing = tuple(pane_id for pane_id in order if pane_id not in self._panes)
        if missing:
            self._ensure_pane_ids(missing)
        try:
            retained = self.retain_panes(order)
        except Exception:
            self._discard_created_panes(missing)
            raise
        if not retained.ok:
            self._discard_created_panes(missing)
            return retained
        return CanvasOperationResult.success(order)

    def set_pane_linked(
        self,
        pane_id: str,
        linked: bool,
    ) -> CanvasOperationResult[bool]:
        pane = self.pane(pane_id)
        if pane is None:
            issue = canvas_issue(
                CanvasIssueCode.WORKSPACE_PANE_MISSING,
                "Canvas link change targets a missing pane.",
                CanvasIssueCategory.STALE_INPUT,
                **self._command_context(
                    "set_pane_linked",
                    pane_id=str(pane_id or ""),
                ),
            )
            logger.warning(
                "Canvas workspace link change rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        previous = bool(pane.linked)
        pane.set_linked(True if pane.pane_id == self.PRIMARY_PANE_ID else linked)
        if previous != bool(pane.linked):
            logger.info(
                "Canvas workspace pane link changed: pane=%s previous=%s current=%s",
                pane.pane_id,
                previous,
                bool(pane.linked),
            )
        return CanvasOperationResult.success(bool(pane.linked))

    def _command_context(self, operation: str, **context) -> dict[str, object]:
        return {
            "operation": str(operation),
            "workspace_revision": int(self._workspace_commit_revision),
            "layout": str(self._layout_mode),
            "active_pane_id": str(self._active_pane.pane_id),
            **context,
        }

    def set_navigator_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.navigator_button.isChecked() == enabled:
            return
        self.navigator_button.blockSignals(True)
        self.navigator_button.setChecked(enabled)
        self.navigator_button.blockSignals(False)

    def _connect_pane(self, pane: CanvasPaneWidget) -> None:
        source = CanvasWorkspaceLayoutPolicy.label_for_pane(pane.pane_id)
        default = QCoreApplication.translate("CanvasWorkspaceWidget", source)
        if pane.title_label.text() == default:
            self._automatic_pane_labels[pane.pane_id] = (source, default)
        pane.title_label.textEdited.connect(
            lambda _text, pane_id=pane.pane_id: self._automatic_pane_labels.pop(pane_id, None)
        )
        pane.title_label.textChanged.connect(
            lambda text, pane_id=pane.pane_id: self._pane_label_changed(pane_id, text)
        )
        pane.activated.connect(self._request_pane_activation)
        pane.close_requested.connect(self._request_pane_close)
        pane.linked_changed.connect(self.pane_linked_changed.emit)

    def _pane_label_changed(self, pane_id: str, text: str) -> None:
        automatic = self._automatic_pane_labels.get(pane_id)
        if automatic is not None and text != automatic[1]:
            self._automatic_pane_labels.pop(pane_id, None)

    def _request_layout(self, layout_mode: str) -> None:
        result = self.set_layout(layout_mode, close_excess_panes=True)
        if result.ok:
            return
        current = self.layout_actions.get(self._layout_mode)
        if current is not None:
            current.setChecked(True)
        self._publish_command_failure(result)

    def _request_pane_activation(self, pane_id: str) -> None:
        self._publish_command_failure(self.activate_pane(pane_id))

    def _request_pane_close(self, pane_id: str) -> None:
        self._publish_command_failure(self.close_pane(pane_id))

    def _publish_command_failure(self, result: CanvasOperationResult) -> None:
        if result.ok or result.primary_issue is None:
            return
        self.command_failed.emit(result.primary_issue)

    def _ensure_pane_count(self, count: int) -> None:
        if count > len(self._PANE_SPECS):
            raise ValueError("Canvas workspace supports at most four panes")
        target_order = CanvasWorkspaceLayoutPolicy.fill_pane_order(
            tuple(self._panes),
            count,
        )
        missing = tuple(
            pane_id for pane_id in target_order if pane_id not in self._panes
        )
        self._ensure_pane_ids(missing)

    def _discard_created_panes(self, pane_ids: object) -> None:
        """Best-effort cleanup for panes created by an uncommitted operation."""

        cleanup_errors: list[str] = []
        for pane_id in reversed(tuple(pane_ids)):
            try:
                self._remove_pane(pane_id)
            except Exception:
                cleanup_errors.append(str(pane_id))
                logger.exception(
                    "Canvas workspace created-pane cleanup failed: pane=%s",
                    pane_id,
                )
        if cleanup_errors:
            raise RuntimeError(
                "Canvas workspace could not clean up created panes: "
                + ", ".join(cleanup_errors)
            )

    def _ensure_pane_ids(self, pane_ids: object) -> None:
        created_ids: list[str] = []
        try:
            for pane_id in tuple(pane_ids):
                if pane_id in self._panes:
                    continue
                label = CanvasWorkspaceLayoutPolicy.label_for_pane(pane_id)
                label = QCoreApplication.translate("CanvasWorkspaceWidget", label)
                pane = self._create_replica_pane(pane_id, label)
                self._panes[pane_id] = pane
                created_ids.append(pane_id)
                self._crop_source_modes.setdefault(
                    pane_id,
                    self._default_crop_source_mode,
                )
                self.pane_attached.emit(pane)
                if self._legacy_state_notifications_enabled():
                    self.pane_added.emit(pane)
                logger.info(
                    "Canvas workspace pane created: pane=%s label=%s",
                    pane_id,
                    label,
                )
        except Exception:
            self._discard_created_panes(created_ids)
            logger.exception(
                "Canvas workspace pane creation rolled back: requested=%s created=%s",
                tuple(pane_ids),
                tuple(created_ids),
            )
            raise

    def _remove_panes_atomically(self, pane_ids: object) -> None:
        """Run external detach for a batch before mutating the pane collection."""

        ids = tuple(str(pane_id) for pane_id in pane_ids)
        panes = tuple(
            self._panes[pane_id]
            for pane_id in ids
            if pane_id in self._panes and self._panes[pane_id] is not self._primary_pane
        )
        externally_detached: list[CanvasPaneWidget] = []
        try:
            if self._pane_detach is not None:
                for pane in panes:
                    self._pane_detach(pane.pane_id)
                    externally_detached.append(pane)
        except Exception:
            if self._pane_attach is not None:
                for pane in reversed(externally_detached):
                    try:
                        self._pane_attach(pane)
                    except Exception:
                        logger.exception(
                            "Canvas pane lifecycle rollback failed: pane=%s",
                            pane.pane_id,
                        )
            logger.exception(
                "Canvas pane batch detach rejected before collection mutation: panes=%s",
                ids,
            )
            raise
        for pane in panes:
            self._remove_pane(pane.pane_id, lifecycle_detached=True)

    def _remove_pane(
        self,
        pane_id: str,
        *,
        lifecycle_detached: bool = False,
    ) -> None:
        pane = self._panes.get(pane_id)
        if pane is None or pane is self._primary_pane:
            return
        if not lifecycle_detached and self._pane_detach is not None:
            self._pane_detach(pane_id)
        self._panes.pop(pane_id, None)
        self._automatic_pane_labels.pop(pane_id, None)
        self._crop_source_modes.pop(pane_id, None)
        if self._active_pane is pane:
            self._active_pane = self._primary_pane
            self._primary_pane.set_active(True)
            if self._legacy_state_notifications_enabled():
                self.active_pane_changed.emit(self._primary_pane)
        self.pane_detached.emit(pane_id)
        if self._legacy_state_notifications_enabled():
            self.pane_removed.emit(pane_id)
        logger.info("Canvas workspace pane removed: pane=%s", pane_id)
        pane.hide()
        pane.setParent(None)
        pane.deleteLater()

    def _create_replica_pane(
        self,
        pane_id: str,
        label: str,
    ) -> CanvasPaneWidget:
        if self._pane_factory is None:
            raise RuntimeError("Canvas workspace has no replica pane factory")
        pane = self._pane_factory(pane_id, label)
        attach_attempted = False
        try:
            if not isinstance(pane, CanvasPaneWidget):
                raise TypeError("Pane factory must return CanvasPaneWidget")
            if pane.pane_id != pane_id:
                raise ValueError("Pane factory returned an unexpected pane_id")
            pane.title_label.setText(label)
            for _owner, initializer in self._pane_initializers:
                initializer(pane)
            self._connect_pane(pane)
            if self._pane_attach is not None:
                attach_attempted = True
                self._pane_attach(pane)
            return pane
        except Exception:
            if attach_attempted and self._pane_detach is not None:
                try:
                    self._pane_detach(pane_id)
                except Exception:
                    logger.exception(
                        "Canvas pane lifecycle cleanup failed: pane=%s",
                        pane_id,
                    )
            hide = getattr(pane, "hide", None)
            if callable(hide):
                hide()
            set_parent = getattr(pane, "setParent", None)
            if callable(set_parent):
                set_parent(None)
            delete_later = getattr(pane, "deleteLater", None)
            if callable(delete_later):
                delete_later()
            raise

    def _detach_content(self) -> None:
        content = self._content_widget
        self.layout().removeWidget(content)
        for pane in self._panes.values():
            pane.setParent(None)
        if isinstance(content, QSplitter):
            content.hide()
            content.setParent(None)
            content.deleteLater()

    def _make_splitter(
        self,
        orientation: Qt.Orientation,
        widgets: list[QWidget],
    ) -> QSplitter:
        splitter = QSplitter(orientation, self)
        splitter.setChildrenCollapsible(False)
        for widget in widgets:
            splitter.addWidget(widget)
            splitter.setStretchFactor(splitter.count() - 1, 1)
        return splitter

    def _splitters_by_path(self) -> dict[str, QSplitter]:
        result: dict[str, QSplitter] = {}

        def visit(widget: QWidget, path: str) -> None:
            if not isinstance(widget, QSplitter):
                return
            result[path] = widget
            for index in range(widget.count()):
                child = widget.widget(index)
                if child is not None:
                    visit(child, f"{path}/{index}")

        visit(self._content_widget, "root")
        return result
