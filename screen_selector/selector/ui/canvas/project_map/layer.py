"""Canvas project map: one zoomable world that shares the camera with the image.

The world unit is one frame width. The current frame's world rectangle is laid
exactly over the Canvas image, so the Canvas zoom and pan move the map too
("bound" camera). Below the smallest Canvas zoom the map takes the camera over
("free" camera) and draws the current frame itself; zooming back into a frame
hands the camera back with the image where its card was. The controller owns
the view and every command; this widget only keeps presentation state:
world positions remembered for the session, the free camera and the history.
"""

from __future__ import annotations

import logging
from bisect import bisect_left, bisect_right
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, replace
from functools import partial
from math import ceil, cos, exp, floor, log, pi, sin
from zlib import crc32
from time import perf_counter

import numpy as np
from PySide6.QtCore import (
    QEasingCurve, QEvent, QObject, QPoint, QPointF, QRectF, QSize, QSizeF, Qt, QTimer, QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap, QRadialGradient, QRegion
from PySide6.QtWidgets import QMenu, QToolButton, QToolTip, QWidget

from screen_selector.cv.timeline.clip_colors import clip_color
from screen_selector.cv.timeline.frame_projection import TimelineFrameProjection
from screen_selector.selector.application.canvas.project_map.model import Ref
from screen_selector.selector.application.canvas.project_map.walk import SHARED
from screen_selector.selector.application.canvas.project_map.whole import gathers
from screen_selector.selector.application.canvas.workspace.viewport_update import (
    canvas_viewport_update, place_canvas_point_at_viewport_position,
)
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM

from ui_common.agent_ui_hooks import add_message_action
from ui_common.compact_icons import set_compact_icon
from ui_common.icons import themed_icon

from screen_selector.selector.ui.zoom.smooth_wheel import SmoothWheelZoom, is_notch

from .appearance import MapAppearance
from .clouds import TURNS, fitting, picture_cells, united
from .deck_view import DeckView
from .detail import LIST_ROWS, TITLE_ROWS, DetailTransitions, OccupiedRows, title_line
from .hud import AgentBanner, MapHud, MiniMap
from .layout import CHIP, Item, Request, columns
from .layout_jobs import LayoutJobs
from .names import MethodTitles, state_label, tracking_state_label
from .overview_links import OverviewLinks
from .settings_panel import MapSettingsPanel
from .presets import PRESETS, active_preset, preset_view
from .sheets import AccentLinks, MapDrawing, MarkerPoints, SheetJob, Silhouettes, ZoomNeighbours, finish, sheet_pixmap
from .stacks import FrameStack
from .style import (
    CATEGORY, SPLIT_MARK, Palette, arrow, arrow_polygon, covering_rect, depth_factor, depth_opacity,
    picture_rect, proposal_label_rect,
)
from .thumbnails import MapThumbnails
from screen_selector.selector.ui.authoring.presentation import cv_state_label
from ui_common.keyboard_keys import command_key

logger = logging.getLogger(__name__)

HIDE_SHARE, SHOW_SHARE = 0.62, 0.48   # image share of the pane where the bound map fades
FREE_SHARE = 0.25   # two wheel levels out from fitting the focused image
_MEMORY_LIMIT = 6000
_PICTURE_PIXELS = 8 * 1024 * 1024  # 32 MiB for 32-bit display pixmaps
_DRAG = 5
# What a node consists of. Along the other relations stand its neighbours, with pictures of their own.
_CONTENTS = frozenset({
    "in_clip", "in_section", "on_frame", "observed_on", "track_observation", "member", "assigned_dataset",
    "assigned_class", "imported_as", "sample_of", "annotation_of", "project_image",
})
_CLOUD_PICTURES = 12


@dataclass(frozen=True, slots=True)
class _Entry:
    frame: Ref | None
    started: float
    source: tuple
    index: int | None
    drawn: QRectF | None
    scale: float
    centre: QPointF
    chip: tuple[Ref, Ref] | None
    edit: bool


@dataclass(frozen=True, slots=True)
class _PictureAnchor:
    frame: Ref
    chip: tuple[Ref, Ref] | None
    point: QPointF
    fraction: QPointF
    gap: float


def _rotate(offset: QPointF, degrees: float) -> QPointF:
    if not degrees:
        return offset
    radians = degrees * pi / 180
    c, s = cos(radians), sin(radians)
    return QPointF(c * offset.x() - s * offset.y(), s * offset.x() + c * offset.y())


def _inside_picture(point, rect, angle):
    if not angle:
        return rect.contains(point)
    # Most cards in a distant cloud are nowhere near the pointer. Reject
    # their bounding squares before rotating a point for each one.
    x, y, w, h = rect.getRect()
    reach = (w + h) * 0.5
    if abs(point.x() - x - w / 2) > reach or abs(point.y() - y - h / 2) > reach:
        return False
    centre = rect.center()
    return rect.contains(centre + _rotate(point - centre, -angle))


def _ease(t: float) -> float:
    return 1 - (1 - t) ** 3


def _gaps(x, y, rows=slice(None)):
    """How far each of ``rows`` (all by default) is from every point: 0.75 of the Manhattan length."""
    return (np.abs(x[rows, None] - x) + np.abs(y[rows, None] - y)) * 0.75


def _edges(boxes):
    return np.array([box.getCoords() for box in boxes]).reshape(-1, 4).T.copy()


def _overlap(edges, rect):
    left, top, right, bottom = edges
    return (left < rect.right()) & (right > rect.left()) & (top < rect.bottom()) & (bottom > rect.top())


class _Overlay(QWidget):
    """Links that start on the image are drawn over it; never takes input."""

    def __init__(self, layer):
        super().__init__(layer.parentWidget())
        self.layer = layer
        self.setObjectName("canvasProjectMapOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            self.layer.paint_overlay(painter)
        except Exception as error:
            self.layer.paint_failed(error)
        finally:
            painter.end()


class CanvasMapLayer(QWidget):
    """Draw and steer the map. Never resize or transform the image widget itself."""

    def __init__(self, window):
        self.appearance = MapAppearance()
        super().__init__(window.canvas_controller.primary_view.parentWidget())
        self.owner = window.canvas_controller.project_map
        self.canvas = window.canvas_controller
        self.view = self.owner.canvas.primary_view
        self.workspace = window.canvas_workspace
        self._zoom = window.zoom_manager
        self._fit_canvas = window.fit_zoom
        self._view_transform = window.view_transform
        self._status = window.update_status_bar
        self._main_window = window
        self.setObjectName("canvasProjectMap")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.hide()
        # presentation state
        self._memory: OrderedDict[Ref, tuple[float, float]] = OrderedDict()
        self._placed: set[Ref] = set()   # nodes the user has dragged to the place in ``_memory``
        self._centres: dict[Ref, tuple[float, float]] = {}   # CV -> its place as the centre of the map
        self._anew = False   # places are being computed afresh, nothing on screen is kept
        self.drawing = MapDrawing()
        self._whole = False  # the scene on screen is the whole project, not a neighbourhood
        self._scene = None   # that scene; None when it has to be applied again even if it is the same
        self._late = False   # it is out of date and nobody sees it: brought up to date when the map shows
        self._wanted: dict | None = None   # pictures to ask for when the map shows
        self._pile_frames: dict[int, list[int]] = {}   # hub -> the frames that hang on it, the open one too
        self._target: dict[Ref, tuple[float, float]] = {}
        # Spring physics: current position, velocity, wake and birth time per node index.
        self._p: list = []
        self._v: list = []
        self._wake: list = []
        self._born: list = []
        self._tick = 0
        self._last_step = 0.0
        self._rows: dict = {}
        self._links: tuple = ()
        self._link_rows: list = []
        self._overview_rows: list[int] = []
        self._links_by_pair: dict = {}
        self._incident: dict = {}
        self._clouds: dict = {}
        self._piles: dict = {}
        self._pile_of: dict = {}
        self._chip_images: dict = {}
        self._folded_cells = {}
        self._folded_key = None
        self._cloud_distances = None
        self._chip_rest: dict = {}   # node -> how many frames it has past those pictures
        self._aimed: tuple | None = None   # (node, picture) in whose cloud the wheel is turned
        self._picture_anchor: _PictureAnchor | None = None
        self._approach_revision: str | None = None
        self._clip_covers: dict[Ref, Ref] = {}
        self._frame_clips: dict = {}
        self._clip_colors: dict[Ref, QColor] = {}
        self._clip_tints: dict[int, QPixmap] = {}
        self._titles: list[tuple[str, QSizeF]] = []
        self._title_width = 0
        self._method_title = MethodTitles()
        self._implied: frozenset = frozenset()   # link rows that repeat the link of their frame
        self._inner: frozenset = frozenset()     # link rows between boxes of one frame
        self._node_order: list = []
        self._pictures: OrderedDict = OrderedDict()   # scaled images and small folded cards
        self._seen: dict = {}   # Ref -> when last on screen, read from the Canvas image history
        self._picture_pixels = 0
        self._cache = None        # (content key, scale, origin, pixmap) of the last full drawing
        self._last_camera = None
        self._pan_sample = None
        self._pan_lead = QPointF()
        self._zoom_pivot = None
        self._sheet_job: SheetJob | None = None
        self._sheet_timer = QTimer(self)
        self._sheet_timer.setSingleShot(True)
        self._sheet_timer.timeout.connect(self._advance_sheet)
        self._neighbours = ZoomNeighbours(self)
        self._accent_links: AccentLinks | None = None
        self._accent_timer = QTimer(self)
        self._accent_timer.setSingleShot(True)
        self._accent_timer.timeout.connect(self._advance_accents)
        self._silhouettes = None
        self._previous_sheet = None
        self._reveal = QTimer(self)
        self._reveal.setTimerType(Qt.TimerType.PreciseTimer)
        self._reveal.setInterval(16)
        self._reveal.timeout.connect(self._reveal_step)
        self._refine = False
        self._fresh_pictures = False
        self._picture_epoch = 0
        self._pending_open = None
        self._last_visible_state = None
        self._overlay_last = QRectF()
        self._shown_epoch = 0
        self.render_ms = 0.0
        self.renders = 0
        self.paints = 0
        self._hub_of: dict = {}
        self._spos: list = []
        self._refs: list = []
        self._ix: dict = {}
        self._node_kind, self._node_depth, self._node_size, self._node_host = [], [], [], []
        self._target_list: list = []
        self._geometry_epoch = 0
        self._cur = None
        self._sizes: dict[Ref, tuple[float, float]] = {}
        self._hosts: dict[Ref, Ref] = {}
        self._anchors: dict[Ref, tuple[float, float]] = {}   # markup -> its middle in the frame, 0..1
        self._shown_clip: dict[Ref, Ref] = {}   # frame -> the clip of one image it stands for
        self._decks = DeckView(self, FREE_SHARE)
        self._inside: dict[int, list[int]] = {}   # frame -> its markup, the largest box first
        self._marker_positions: list[tuple[int, float, float] | None] = []
        self._columns: dict[int, list[int]] = {}  # frame -> its CV, which stands and moves with it
        self._extent: dict[Ref, tuple[float, float]] = {}
        self._indices: dict[Ref, tuple[int, ...]] = {}
        self._agent_only: frozenset = frozenset()
        self._focus: Ref | None = None
        self._scene_state = ("", False, None, ())  # revision, truncated, next_offset, issues
        self._project = None
        self._scene_project = None   # the project of the scene on screen
        self._timeline_source = None
        self._free = False
        self._free_by_display = False
        self._fit_pending = False
        self._scale = 100.0
        self._centre = QPointF()
        self._slide = QPointF()
        self._driving = False
        # A seek may publish its image before navigate returns, or seconds later.
        self._entering: _Entry | None = None
        # Canvas zoom and image position last seen: only a change of these is a camera command.
        self._canvas_seen = None
        self._bound_rect: QRectF | None = None   # the current frame's place while its scene is being built
        self._history: list[tuple] = []
        self._hover: Ref | None = None
        self._hover_links: tuple = ()
        self._selected: Ref | None = None
        self._chosen: tuple[Ref, ...] = ()   # the set of Ctrl and Shift, for the chat with an agent
        self._press = None   # (point, node, map centre, hub of the cloud whose picture was hit)
        self._drag = None
        self._dropped = ()
        self._clicked: tuple | None = None   # (node or None,) of the last click, for a double click
        self._paint_errors: set = set()
        self._pointer = QPointF()
        self.depth_mode = "perspective"
        self.strategy = "clouds"
        self.layout_ms = 0.0
        self.paint_ms = 0.0
        self._revision = ""
        self._palette = Palette(self.palette())
        # collaborators
        self.hud = MapHud(self.parentWidget())
        self.banner = AgentBanner(self.parentWidget())
        self.minimap = MiniMap(self.parentWidget())
        self._minimap_stamp = None
        for widget in (self.hud, self.banner, self.minimap):
            widget.hide()
        self._overlay = _Overlay(self)
        self._jobs = LayoutJobs(self)
        self._jobs.ready.connect(self._layout_ready)
        self._thumbs = MapThumbnails(self.owner, self.view, self)
        self._thumbs.changed.connect(self._pictures_changed)
        # None follows the Canvas zoom. An explicit selection lasts until the next editing zoom.
        self._expanded: set[str] | None = None
        self._folded: set[str] = set()
        self._sides: dict[str, list] = {}
        self._side_of: dict = {}
        self._shown_node: list[bool] = []
        self.stacks = {side: FrameStack(self.parentWidget(), side, self._thumbs.image)
                       for side in ("before", "after", "other")}
        for stack in self.stacks.values():
            stack.activated.connect(self._open_preview)
            stack.edit_requested.connect(partial(self._open, edit=True))
            stack.expand_requested.connect(self.expand)
            stack.menu_requested.connect(self._menu_for)
            self._thumbs.changed.connect(stack.update)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self._free_wheel = SmoothWheelZoom(self)
        self._notch_base = None
        self._continued_turn = False
        self._zoom_finished_at = None
        self._bounds_cache = None
        self.signals_enabled = True
        self._signal_timer = QTimer(self)
        self._signal_timer.setInterval(33)
        self._signal_timer.timeout.connect(self._tick_signals)
        self._rerender = QTimer(self)
        self._rerender.setSingleShot(True)
        self._rerender.setInterval(150)
        self._rerender.timeout.connect(self._redraw)
        self._zoom_rest = QTimer(self)
        self._zoom_rest.setSingleShot(True)
        self._zoom_rest.setInterval(50)
        self._zoom_rest.timeout.connect(self.update)
        self._arrivals = QTimer(self)   # pictures of a whole project arrive by hundreds
        self._arrivals.setSingleShot(True)
        self._arrivals.timeout.connect(self._show_pictures)
        self._detail_timer = QTimer(self)
        self._detail_timer.setInterval(16)
        self._detail_timer.timeout.connect(self._follow_camera)
        self._physics = QTimer(self)
        self._physics.setInterval(16)
        self._physics.timeout.connect(self._simulate)
        self._flight = QVariantAnimation(self)
        self._flight.setDuration(320)
        self._flight.setStartValue(0.0)
        self._flight.setEndValue(1.0)
        self._flight.valueChanged.connect(self._fly_step)
        self._flight.finished.connect(self._repaint)  # smooth pictures once the camera stops
        self._flight.finished.connect(self._decks.landed)
        self._flight_path = None
        self._slider = QVariantAnimation(self)
        self._slider.setDuration(300)
        self._slider.setStartValue(1.0)
        self._slider.setEndValue(0.0)
        self._slider.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slider.valueChanged.connect(self._slide_step)
        self._slide_from = QPointF()
        self._view_transform.camera_commanded.append(self._camera_commanded)
        self._connections = [
            self.owner.changed.connect(self.schedule),
            self.owner.proposals_changed.connect(self._repaint),
            self.view.view_state_changed.connect(self._camera_changed),
            self._view_transform.smooth_wheel.turn_finished.connect(self._canvas_wheel_finished),
            self._free_wheel.turn_finished.connect(self._map_wheel_finished),
            self._free_wheel.turn_finished.connect(self._wheel_settled),
            self._view_transform.smooth_wheel.turn_finished.connect(self._wheel_settled),
            self.workspace.active_pane_changed.connect(self.schedule),
            self.owner.capture.timeline_presentation_host_changed.connect(self._bind_timeline),
            self.canvas.source_image_changed.connect(self._image_changed),
            self.hud.back.connect(self.go_back),
            self.hud.home.connect(self.go_home),
            self.hud.fit.connect(self.fit_all),
            self.hud.collapse.connect(self.collapse),
            self.hud.overview.connect(self._toggle_overview),
            self.hud.status_button.clicked.connect(self._status_action),
            self.banner.restore.connect(self._restore_current),
            self.minimap.jump.connect(self._minimap_jump),
        ]
        self.parentWidget().installEventFilter(self)
        self.view.installEventFilter(self)
        self.button = QToolButton(self.workspace.controls_widget)
        self.button.setObjectName("canvasProjectMapOptions")
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.button.setAutoRaise(True)
        menu = QMenu(self.button)
        menu.setToolTipsVisible(True)
        menu.aboutToShow.connect(self._options)
        self.button.setMenu(menu)
        # One switch back to the plain one-image Canvas; the choice is remembered on this machine.
        from screen_selector.local_state_service import SelectorLocalStateService

        self._local_state = SelectorLocalStateService()
        try:
            self.enabled = self._local_state.load_project_map_enabled()
        except Exception:  # a broken local state must not take Canvas down
            self.enabled = True
        self.toggle = QToolButton(self.workspace.controls_widget)
        self.toggle.setObjectName("canvasProjectMapToggle")
        self.toggle.setAutoRaise(True)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(self.enabled)
        self.toggle.toggled.connect(self.set_enabled)
        try:
            self.appearance = MapAppearance.from_payload(self._local_state.load_project_map_appearance())
        except Exception:
            self.appearance = MapAppearance()
        self.strategy = self.appearance.strategy
        self.depth_mode = self.appearance.depth_mode
        self.signals_enabled = self.appearance.signals
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)   # a dragged slider is written once, when it rests
        self._save_timer.timeout.connect(self._save_appearance)
        # The gear: how the map looks. Next to the map switch and the map menu.
        self.settings_button = QToolButton(self.workspace.controls_widget)
        self.settings_button.setObjectName("canvasProjectMapSettings")
        self.settings_button.setAutoRaise(True)
        self.settings_button.setIcon(themed_icon("settings"))
        self.settings_button.setIconSize(QSize(16, 16))
        self.settings_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.settings_button.clicked.connect(self.show_settings)
        self.settings: MapSettingsPanel | None = None
        self.workspace.controls_widget.layout().addWidget(self.toggle)
        self.workspace.controls_widget.layout().addWidget(self.button)
        self.workspace.controls_widget.layout().addWidget(self.settings_button)
        self.button.setVisible(self.enabled)
        self.settings_button.setVisible(self.enabled)
        # One minimap switch for Canvas: the image navigator button also shows or hides
        # the minimap of the project map (NavigatorController owns that choice).
        self._navigator = getattr(window, "navigator_controller", None)
        self.minimap_enabled = self._navigator.is_enabled() if self._navigator is not None else True
        if self._navigator is not None:
            self._connections.append(self._navigator.enabled_changed.connect(self.set_minimap_enabled))
        views = QMenu(self.hud.view_button)
        views.aboutToShow.connect(partial(self._fill_views, views))
        self.hud.view_button.setMenu(views)
        self._translate()
        self._timeline_connection = None
        self._bind_timeline(self.owner.capture.get_timeline_presentation_host())
        self._thumbs.remember_current()

    # --- lifecycle --------------------------------------------------------

    def cleanup(self):
        self._release_picture()
        self._entering = None
        self._reset_sheets()
        if self._timeline_connection is not None:
            QObject.disconnect(self._timeline_connection)
            self._timeline_connection = None
        for connection in self._connections:
            QObject.disconnect(connection)
        self._connections.clear()
        self.view.removeEventFilter(self)
        self.parentWidget().removeEventFilter(self)
        if self._camera_commanded in self._view_transform.camera_commanded:
            self._view_transform.camera_commanded.remove(self._camera_commanded)
        self._jobs.cancel()
        self._decks.stop()
        self._free_wheel.stop()
        self._view_transform.smooth_wheel.stop()
        self._physics.stop()
        self._detail_timer.stop()
        self._rerender.stop()
        self._zoom_rest.stop()
        self._arrivals.stop()
        self._signal_timer.stop()
        for animation in (self._flight, self._slider):
            animation.stop()
        self._timer.stop()
        if self._save_timer.isActive():   # the last change in the gear was made just before closing
            self._save_timer.stop()
            self._save_appearance()
        self._thumbs.close()
        for widget in (self.hud, self.banner, self.minimap, self._overlay, *self.stacks.values()):
            widget.hide()
        self.hide()

    def _translate(self):
        self._method_title.clear()
        set_compact_icon(self.toggle, self.tr("Карта проекта на холсте"), glyph="link",
                         tooltip=self.tr("Показывать соседние кадры, ветки и связи вокруг изображения.\n"
                                         "Выключите, чтобы работать с простым покадровым холстом."))
        self.button.setText(self.tr("Карта"))
        self.settings_button.setToolTip(self.tr("Вид карты: форма связей, раскладка графа, подписи, охват"))
        self.settings_button.setAccessibleName(self.tr("Вид карты"))
        self.button.setToolTip(self.tr("Карта проекта на холсте"))
        self.setAccessibleName(self.tr("Карта проекта на холсте"))
        self._link_titles = {
            "project_image": self.tr("Изображения проекта"),
            "next_frame": self.tr("Соседние кадры"),
            "cross_frame": self.tr("Связи между кадрами"),
            "on_frame": self.tr("Разметка кадра"),
            "association": self.tr("Ассоциации"),
            "hierarchy": self.tr("Иерархия"),
            "owns": self.tr("Владелец признака"),
            "member": self.tr("Состав группы разметки"),
            "in_clip": self.tr("Кадры клипа"),
            "next_clip": self.tr("Соседние клипы"),
            "derived_from": self.tr("Происхождение клипа"),
            "in_section": self.tr("Клипы раздела"),
            "branch": self.tr("Ветка раздела"),
            "dataset_model": self.tr("Связь с моделью датасета"),
            "model_for": self.tr("Датасет модели"),
            "assigned_dataset": self.tr("Назначенный датасет"),
            "assigned_class": self.tr("Назначенный класс"),
            "class_of": self.tr("Классы датасета"),
            "imported_as": self.tr("Импорт разметки"),
            "sample_of": self.tr("Образцы датасета"),
            "annotation_of": self.tr("Аннотации образца"),
            "bound_to": self.tr("Назначение CV"),
            "uses": self.tr("Методы CV"),
            "result": self.tr("Сохранённые результаты CV"),
            "observed_on": self.tr("Кадр наблюдения"),
            "track_observation": self.tr("Наблюдения трека"),
            "confirmed_member": self.tr("Подтверждённое участие в треке"),
            "same_track": self.tr("Один объект в нескольких кадрах"),
            "track_origin": self.tr("Происхождение трека"),
            "version_of": self.tr("Версии датасета"),
            "train": self.tr("Обучающая выборка"),
            "validation": self.tr("Валидационная выборка"),
            "test": self.tr("Тестовая выборка"),
            "run_version": self.tr("Версия для обучения"),
            "published_model": self.tr("Выпущенная модель"),
            "active_model": self.tr("Активная модель"),
        }
        self._kind_titles = {
            "frame": self.tr("Кадр"), "element": self.tr("Элемент"), "feature": self.tr("Признак"),
            "group": self.tr("Группа разметки"), "clip": self.tr("Клип"), "clip_group": self.tr("Раздел"),
            "project": self.tr("Изображения проекта"), "dataset": self.tr("Датасет"),
            "dataset_model": self.tr("Модель датасета"), "class": self.tr("Класс"), "sample": self.tr("Образец"),
            "annotation": self.tr("Аннотация"), "cv_binding": self.tr("Назначение CV"),
            "method": self.tr("Метод CV"), "cv_result": self.tr("Результат CV"), "track": self.tr("Трек"),
            "observation": self.tr("Наблюдение"), "dataset_version": self.tr("Версия датасета"),
            "training_run": self.tr("Запуск обучения"), "trained_model": self.tr("Обученная модель"),
        }
        self._preset_titles = {
            "frames": self.tr("Только кадры"),
            "markup": self.tr("Разметка и связи между кадрами"),
            "timeline": self.tr("Монтаж и таймлайн"),
            "tracking": self.tr("Трекинг объектов"),
            "learning": self.tr("Датасеты и обучение"),
            "cv": self.tr("Методы компьютерного зрения"),
            "all": self.tr("Все объекты и связи"),
        }
        for side, text in (("before", self.tr("Кадры раньше текущего")), ("after", self.tr("Кадры позже текущего")),
                           ("other", self.tr("Связанные изображения"))):
            self.stacks[side].setToolTip(text + "\n" + self.tr("Наведите, чтобы раскрыть; нажатие открывает кадр"))
            self.stacks[side].expand_text = self.tr("Развернуть ветку")
        self._depth_titles = {"perspective": self.tr("Перспектива"), "scale": self.tr("Только размер"),
                              "flat": self.tr("Плоская карта")}
        self._strategy_titles = {"clouds": self.tr("Облака вокруг центров"),
                                 "strata": self.tr("Слои вокруг таймлайна"),
                                 "radial": self.tr("Кольца вокруг центра"),
                                 "force": self.tr("Силовая раскладка")}
        if self.settings is not None:
            self.settings.retranslate(self._short_strategy_titles(), self._short_depth_titles())

    def changeEvent(self, event):
        super().changeEvent(event)
        kind = event.type()
        if kind == QEvent.Type.LanguageChange and hasattr(self, "button"):
            self._translate()
            self._rebuild()
        elif kind == QEvent.Type.FontChange and hasattr(self, "_titles"):
            self._titles.clear()
            self._geometry_epoch += 1
            self._redraw()
        elif kind == QEvent.Type.PaletteChange:
            self._palette = Palette(self.palette())
            self._group_links()

    # --- scene ------------------------------------------------------------

    def schedule(self, *_):
        if not self._timer.isActive():
            self._timer.start(30)

    def _rebuild(self):
        """Apply the scene again although the project has not changed."""
        self._scene = None
        self.schedule()

    def set_enabled(self, enabled: bool):
        """Turn the whole map on Canvas on or off and remember the choice."""
        enabled = bool(enabled)
        if self.toggle.isChecked() != enabled:
            self.toggle.setChecked(enabled)
            return
        self.enabled = enabled
        self.button.setVisible(enabled)
        self.settings_button.setVisible(enabled)
        if not enabled and self.settings is not None:
            self.settings.hide()
        try:
            self._local_state.save_project_map_enabled(enabled)
        except Exception:
            self._status(self.tr("Не удалось запомнить выбор карты на холсте."))
        if not enabled:
            self._leave_free()
            self._conceal()
        self.schedule()

    def _available(self) -> bool:
        return (self.enabled and self.workspace.active_pane() is self.workspace.primary_pane()
                and self.owner.canvas.document_tool_handler is None
                and self.view.presentation_id in {"", "source"}
                and self.owner.current is not None
                and self.view.base_image is not None and not self.view.base_image.isNull()
                and self.view.image_crop_rect() is None)

    def refresh(self):
        project = (self.canvas._project_generation, str(self.canvas.current_project_file_path or ""))
        if self._entering is not None:
            self._opening()   # discard a request invalidated by a source change, even without a new image
        if project != self._project:
            self._release_picture()
            self._project = project
            self._bound_rect = None
            self._forget_places()
            self._history.clear()
            self._expanded = None
            self._target = {}
            # Thumbnails stay: frame keys name content (asset, revision, ordinal or SHA-256).
            self._thumbs.remember_current()
        frames = self.owner.frames
        source = (frames.timeline_id, frames.external_source_generation)
        if source != self._timeline_source:
            self._release_picture()
            # A seek or capture append keeps the coordinates. Reordering source
            # clips invalidates the temporal directions used by the cloud layout.
            # Decks compare the order itself: another image in a clip leaves them in place.
            self._timeline_source = source
            if not self._decks.active:
                self._forget_places()
        available = self._available()
        self.button.setEnabled(available)
        display = self.owner.view.display
        if not available or display == "hide" or not self.view.isVisible():
            self._jobs.cancel()
            self._leave_free()
            self._conceal()
            return
        if display == "show" and not self._free:
            self._enter_free(by_display=True)
        elif display == "auto" and self._free and self._free_by_display:
            self._leave_free()
        whole = self._wants_whole()
        if whole and self._playing():
            self._timer.start(self.STILL_MS)   # every frame of a playback is another open frame
            self._sync_visibility()
            return
        if whole and self._whole and self._scene_project == project and self._fade() <= 0.0:
            # Every recorded edit comes here, and the whole project is long to lay out.
            self.owner.prepare()
            self._late = True
            self._sync_visibility()
            return
        self._late = False
        if not whole:
            scene = self.owner.scene()
        elif self.appearance.clips == "decks":
            scene = self.owner.whole_scene(decks=True)
        else:
            scene = self.owner.whole_scene()
        if self.owner.index_state == "building" and self._rows and self._scene_project == project:
            # Every recorded edit rebuilds the index. The map shown stays until the new one is
            # ready, with its selection and keyboard focus; its old revision refuses commands.
            self._update_hud()
            self._sync_visibility()
            return
        revision = self.owner.revision
        if self._revision != revision:
            self._release_picture()
            if self._press is not None and self._press[1] is not None:
                self._press = self._drag = None   # panning holds no node and goes on
            self._hover_links = ()
        self._revision = revision
        self._scene_state = (self._revision, scene.truncated, scene.next_offset, scene.issues)
        self._scene_project = project
        if whole and self._whole and scene is self._scene and self._keeps_shape(self.owner.current):
            self._follow_frame()
        else:
            self._scene = scene
            self._apply_scene(scene, whole=whole)
        self._sync_visibility()

    STILL_MS = 400   # how soon after a playback the whole map looks at the open frame again

    def _wants_whole(self) -> bool:
        """The choice in the gear. What an agent shows is always the part it has chosen."""
        return self.appearance.extent == "whole" and not self.owner.presenting

    def _keeps_shape(self, ref) -> bool:
        """The card of a frame has the proportions known now. They come with its picture."""
        size = self._sizes.get(ref)
        return size is None or abs(self._aspect(ref) * size[0] / size[1] - 1) <= 0.02

    def _follow_frame(self):
        """Another frame is open on the same whole map: every node stays where it is."""
        self._cur = self.owner.current
        self._form_piles()
        self._decks.plan()   # the pane may have another size
        self._geometry_epoch += 1
        self._update_hud()
        self._repaint()

    def _apply_scene(self, scene, *, whole=False):
        # A tooltip or a release can arrive between publication and the next paint.
        # Every hit region and every cached path belongs to the old node indices.
        self._reset_sheets()
        self.drawing = MapDrawing()
        self._titles.clear()
        self._hover_links = ()
        self._cache = None
        rows = {row.node.ref: row for row in scene.nodes}
        if self._press is not None and self._press[1] is not None and rows.keys() != self._rows.keys():
            self._press = self._drag = None   # it may hold a node that is gone, as when an agent shows its view
        self._clip_colors = {ref: QColor(clip_color(row.node.clip_order)) for ref, row in rows.items()
                             if row.node.clip_order is not None}
        self._whole = whole and bool(rows)
        in_decks = self._whole and bool(scene.clips)
        if in_decks and not self._decks.keeps_order(scene):
            self._forget_places()
        # The whole map only starts its layout from the focus of the scene, nobody has chosen it.
        self._rows, self._links, self._focus = rows, scene.links, None if self._whole else scene.focus
        self._hover = self._hover if self._hover in rows else None
        self._selected = self._selected if self._selected in rows else None
        self._chosen = tuple(ref for ref in self._chosen if ref in rows)
        current = self.owner.current
        hosts, extent, anchors = {}, {}, {}
        for link in scene.links:
            if link.kind in ("on_frame", "observed_on") and link.target in rows and link.source in rows:
                hosts[link.source] = link.target
        for ref, host in hosts.items():
            box = self._box(ref, self._source_size(host))
            if box:
                (cx, cy), size = box
                anchors[ref], extent[ref] = (cx, cy), size
        # Observations sit on their confirmed element, others stack in the frame corner.
        corner = defaultdict(int)
        for link in scene.links:
            if link.kind == "confirmed_member" and link.source in anchors and link.target in hosts:
                x, y = anchors[link.source]
                anchors[link.target] = (min(0.97, x + extent[link.source][0] / 2), max(0.03, y - extent[link.source][1] / 2))
                extent[link.target] = (0.06, 0.06)
        for ref, host in hosts.items():
            if ref not in anchors:
                n = corner[host]
                corner[host] += 1
                anchors[ref] = (0.93, min(0.9, 0.1 + 0.14 * n))
                extent[ref] = (0.08, 0.08)
        self._hosts = {ref: host for ref, host in hosts.items() if ref in anchors}
        self._extent, self._anchors = extent, anchors
        shown = self._positions_by_ref()  # where the previous scene left its nodes
        refs = list(rows)
        index = {ref: i for i, ref in enumerate(refs)}
        self._refs, self._ix = refs, index
        self._decks.apply(scene, in_decks)
        self._shown_clip = {node: clip for clip, node in scene.clips if node.kind == "frame"} if in_decks else {}
        for frame, clip in self._shown_clip.items():   # another image of the same clip
            if frame not in self._memory and clip in self._memory:
                self._memory[frame] = self._memory[clip]
                self._placed |= {frame} if clip in self._placed else set()
        indices = {}
        for ref in refs:
            if ref.kind == "frame" and not ref.scope:
                try:
                    indices[ref] = self.owner.placements(ref, self._revision, limit=4).indices
                except ValueError:
                    indices[ref] = ()
        self._indices = indices
        sizes, items = {}, []
        for i, ref in enumerate(refs):
            deck = self._decks.members.get(i)
            if deck is not None or in_decks and ref.kind == "frame":
                size = self._decks.size(i, self._aspect(ref))
            else:
                size = (1.0, self._aspect(ref)) if ref.kind == "frame" else CHIP
            sizes[ref] = size
            host = self._hosts.get(ref)
            first = ref if deck is None else refs[deck[0]]
            items.append(Item(ref, ref.kind, rows[ref].hops, size,
                              order=indices[first][0] if indices.get(first) else None,
                              host=index[host] if host is not None else self._decks.deck_of.get(i, -1),
                              anchor=anchors.get(ref) if host is not None else None,
                              time=rows[ref].node.entry if self._whole else None))
        self._sizes = sizes
        self._node_kind = [ref.kind for ref in refs]
        self._node_depth = [rows[ref].depth for ref in refs]
        self._node_size = [sizes[ref] for ref in refs]
        self._node_host = [index[self._hosts[ref]] if ref in self._hosts else -1 for ref in refs]
        inside = defaultdict(list)
        for ref in sorted(self._hosts, key=lambda ref: -extent[ref][0] * extent[ref][1]):
            inside[index[self._hosts[ref]]].append(index[ref])
        self._inside = dict(inside)
        self._marker_positions = [(host, *anchors[refs[i]]) if host >= 0 else None
                                  for i, host in enumerate(self._node_host)]
        self._node_order = [indices[ref][0] if indices.get(ref) else None for ref in refs]
        self._target_list = [shown.get(ref) or self._memory.get(ref) for ref in refs]
        self._target = {ref: p for ref, p in zip(refs, self._target_list) if p is not None}
        self._p = list(self._target_list)
        self._v = [(0.0, 0.0)] * len(refs)
        self._wake = [0.0] * len(refs)
        self._born = [0.0] * len(refs)
        self._geometry_epoch += 1
        edges = tuple((index[link.source], index[link.target]) for link in scene.links
                      if link.source in index and link.target in index and (not self._whole or gathers(link)))
        centre = index.get(scene.focus, index.get(current, -1))
        memory = dict(self._memory)
        uses = ()
        if self._whole and not in_decks and self.strategy == "clouds":
            uses = tuple((index[link.source], index[link.target]) for link in scene.links
                         if link.kind == "uses" and link.source in index and link.target in index)
        request = Request(tuple(items), edges, centre, memory, self.strategy, spread=self.appearance.spread,
                          placed=frozenset(self._placed), parts=self._whole, page=in_decks, uses=uses)
        self._columns = columns(request) if items else {}
        for frame, nodes in self._columns.items():
            for i in nodes:   # in perspective a column stays right under its frame
                self._node_depth[i] = self._node_depth[frame]
        if self.strategy == "clouds":
            # CV apart from its frame (a method in the centre, frames filtered out) stays where it was
            # seen. A centre one comes back to stands where its frames were laid out around it.
            by_frame = {i for nodes in self._columns.values() for i in nodes}
            for i, ref in enumerate(refs):
                if CATEGORY[ref.kind] == "cv" and i not in by_frame and ref not in memory and not self._anew:
                    place = ref == scene.focus and self._centres.get(ref) or shown.get(ref)
                    if place:
                        memory[ref] = place
        self._anew = False
        if items:
            self._jobs.request(request)
        else:
            self._jobs.cancel()
        wanted = {ref: places[0] for ref, places in indices.items() if places}
        self._clip_covers.clear()
        if (not in_decks and "frame" not in self.owner.view.hidden_nodes
                and "in_clip" not in self.owner.view.hidden_links):
            represented = {link.target for link in scene.links if link.kind == "in_clip"}
            for ref in self._clip_colors.keys() - represented:
                cover = self.owner.clip_cover(ref, self._revision)
                self._clip_covers[ref] = cover
                wanted[cover] = rows[ref].node.entry
        self._wanted = wanted
        self._ask_pictures()
        self._agent_only = frozenset()
        if self.owner.presenting:
            try:
                mine = self.owner.preview(self.owner.user_view.widened(self.owner.widening), self._revision)
                self._agent_only = frozenset(rows) - {row.node.ref for row in mine.nodes}
            except ValueError:
                pass
        cur_order = indices[current][0] if indices.get(current) else None
        sides = {"before": [], "after": [], "other": []}
        for ref in refs if not self._whole else ():   # no branches there, nothing folds into stacks
            if ref.kind != "frame" or ref == current:
                continue
            order = indices.get(ref, ())
            if order and cur_order is not None:
                sides["before" if order[0] < cur_order else "after"].append(ref)
            else:
                sides["other"].append(ref)
        # The most recently viewed frame lies on top of a stack; the rest nearest first.
        viewed = self._viewed()
        for side in ("before", "after"):
            sides[side].sort(key=lambda ref: (viewed.get(ref, 0.0), -abs(indices[ref][0] - cur_order)), reverse=True)
        sides["other"].sort(key=lambda ref: (-viewed.get(ref, 0.0), rows[ref].hops, str(ref.id)))
        self._sides = sides
        self._side_of = {ref: side for side, members in sides.items() for ref in members}
        self._update_shown()
        self._decks.plan()   # until the layout is ready what is known stays on the map
        self._group_links()
        self._update_hud()
        self._repaint()

    def _full(self) -> bool:
        """No branch is folded: the whole project, the free map, an explicit show or an agent's view."""
        return self._whole or self._free or self.owner.view.display == "show" or self.owner.presenting

    def _open_sides(self):
        return {side for side, members in self._sides.items()
                if members and (self._expanded is None or side in self._expanded)}

    def _update_shown(self):
        full = self._full() or self._expanded is None
        open_sides = self._open_sides()
        current = self.owner.current
        shown = []
        for ref, kind in zip(self._refs, self._node_kind):
            if full or ref == current:
                shown.append(True)
            elif kind == "frame":
                shown.append(self._side_of.get(ref) in open_sides)
            else:
                shown.append(bool(open_sides))
        for i, host in enumerate(self._node_host):
            if host >= 0:
                shown[i] = shown[host]
        for frame, nodes in self._columns.items():
            if not shown[frame]:
                for i in nodes:
                    shown[i] = False
        # A method stands under one of its frames. Folding that one away leaves it to the others.
        for link in self._links:
            if link.kind == "uses" and link.source in self._ix and link.target in self._ix:
                shown[self._ix[link.target]] |= shown[self._ix[link.source]]
        self._shown_node = shown
        self._shown_epoch += 1
        self._bounds_cache = None

    def _has_open_content(self) -> bool:
        return self._full() or (self._expanded is None and len(self._rows) > 1) or bool(self._open_sides())

    def expand(self, side: str, *_):
        """Open a folded branch on the map; zoom Canvas out if it would stay off screen."""
        if side not in self.stacks:
            return
        if self._expanded is None:
            self._expanded = set()
        self._expanded.add(side)
        stack = self.stacks[side]
        source = QRectF(stack.geometry()).center() if stack.isVisible() else None
        stack.fold()
        self._update_shown()
        share = self._share()
        if share > 0.42 and not self._free:
            self._view_transform.apply_zoom_at_viewport_center(self.view.scale_factor * 0.38 / share)
            source = None  # the stack moved with the zoom; bloom from the image edge instead
        self._bloom(self._sides.get(side, ()), source)
        self._update_hud()
        self._sync_visibility()

    def _bloom(self, refs, screen_point):
        """The branch's frames fly out of the stack (or the current frame) to their places."""
        scale, origin = self._camera()
        if screen_point is None:
            rect = self._world_rect(self.owner.current)
            start = (rect.center().x(), rect.center().y()) if rect is not None else None
        else:
            world = (screen_point - origin) / scale
            start = (world.x(), world.y())
        if start is None:
            return
        now = perf_counter()
        for rank, ref in enumerate(refs):
            i = self._ix.get(ref)
            if i is None or self._target_list[i] is None:
                continue
            self._p[i] = start
            self._v[i] = (0.0, 0.0)
            self._wake[i] = self._born[i] = now + min(0.5, 0.035 * rank)
        self._geometry_epoch += 1
        self._start_physics()

    def expand_all(self, *_):
        self._expanded = None
        self._update_shown()
        self._update_hud()
        self._sync_visibility()

    def collapse(self, side: str | None = None, *_):
        if side is None or side is False:
            self._expanded = set()
        else:
            self._expanded = self._open_sides() - {side}
        self._update_shown()
        self._update_hud()
        self._sync_visibility()

    def _update_stacks(self, available: bool):
        """Folded branches as small stacks beside the image, at every Canvas zoom."""
        fade = self._fade()
        anchor = self.view.geometry()
        pane = self.parentWidget().rect()
        open_sides = self._open_sides()
        self._folded.clear()
        for side, stack in self.stacks.items():
            members = self._sides.get(side, ()) if available and not self._full() else ()
            # An open branch fades in as the image gets smaller; its stack stands in until then.
            if side in open_sides and fade >= 1.0:
                members = ()
            if not members:
                stack.fold()
                stack.hide()
                continue
            self._folded.add(side)
            stack.set_opacity(1.0 - fade if side in open_sides else 1.0)
            entries = [(ref, self._label(ref)) for ref in members]
            stack.set_entries(entries, self._aspect(members[0]))   # the shape of the picture on top
            stack.dock(anchor, pane)
            if stack.placed:
                stack.show()
                stack.raise_()
            else:
                stack.hide()

    def _stacked_refs(self) -> frozenset:
        return frozenset(entry[0] for stack in self.stacks.values() if stack.isVisible() for entry in stack.entries)

    def _layout_ready(self, epoch, positions, elapsed):
        # The revision changes with the open frame, the places on the whole map do not.
        if epoch != self._jobs.epoch or not self._whole and self._revision != self.owner.revision:
            return
        self.layout_ms = elapsed
        self._target = positions
        self._target_list = [positions.get(ref) for ref in self._refs]
        # Newcomers bloom out of a neighbour that is already on the map, one after another.
        now = perf_counter()
        neighbours = defaultdict(list)
        for row in self._link_rows:
            a, b = row[5], row[6]
            neighbours[a].append(b)
            neighbours[b].append(a)
        rank = 0
        for i, goal in enumerate(self._target_list):
            if goal is None or self._p[i] is not None or self._node_host[i] >= 0:
                continue
            hub = self._hub_of.get(i, -1)
            if hub >= 0 and self._p[hub] is not None:
                origin = self._p[hub]  # a member blooms out of its centre
            else:
                origin = next((self._p[j] for j in neighbours.get(i, ()) if self._p[j] is not None), None)
            if origin is not None:
                # Gource's pseudo-random nudge: newcomers leave the source in different directions.
                angle = (crc32(self._refs[i].id.encode()) % 3600) / 3600 * 2 * pi
                origin = (origin[0] + 0.15 * cos(angle), origin[1] + 0.15 * sin(angle))
            self._p[i] = origin or goal
            self._v[i] = (0.0, 0.0)
            self._wake[i] = self._born[i] = now + min(0.45, 0.022 * rank)
            rank += 1
        self._geometry_epoch += 1
        # A part an agent shows of a whole map does not move the places on it.
        under = {self._refs[i] for nodes in self._columns.values() for i in nodes}
        for ref, point in positions.items() if self._whole or self.appearance.extent == "part" else ():
            if ref in self._hosts:
                continue
            # In clouds CV goes by its frame. Only a place the user gave it is kept. On the whole map
            # a method stands by itself and comes back to its place after it was hidden.
            if self.strategy != "clouds" or CATEGORY[ref.kind] != "cv" or self._whole and ref not in under:
                for known in {ref, self._shown_clip.get(ref, ref)}:
                    self._memory[known] = point
                    self._memory.move_to_end(known)
            elif ref == self._focus:
                self._centres[ref] = point
        while len(self._memory) > _MEMORY_LIMIT:
            self._placed.discard(self._memory.popitem(last=False)[0])
        self._decks.plan()
        if self._free:
            self._centre = self._bounded_centre(self._centre)
        if self._fit_pending and self._free:
            self._fit_pending = False
            self._settle()
            self.fit_all(remember=False)
        elif self._whole or self._free and self.owner.widening:
            # Widening at the limit is a continuation of the wheel gesture.
            # Don't run spring physics and redraw every single new neighbour.
            self._settle()
        else:
            self._start_physics()
        self._sync_visibility()

    def _put(self, i: int, middle: tuple[float, float], size: tuple[float, float]):
        """Place a frame of a deck with its markup."""
        self._node_size[i] = self._sizes[self._refs[i]] = size
        inside = ((m, self._anchors[self._refs[m]]) for m in self._inside.get(i, ()))
        for node, (x, y) in ((i, (0.5, 0.5)), *inside):
            spot = middle[0] + (x - 0.5) * size[0], middle[1] + (y - 0.5) * size[1]
            self._target_list[node] = self._p[node] = self._target[self._refs[node]] = spot

    # Motion as in Gource: no momentum, an exponential approach to the place.
    # Centres move slower than the members of their cloud, which follow the
    # centre's current position, so a cloud travels and settles as one body.
    _CENTRE_RATE = 4.5
    _MEMBER_RATE = 8.0
    _EDGE_RATE = 3.0
    _REST = 0.01  # a hundredth of a frame width: under a pixel at ordinary zoom

    def _start_physics(self):
        if not self._physics.isActive():
            self._last_step = perf_counter()
            self._physics.start()

    def _settle(self):
        self._p = list(self._target_list)
        self._v = [(0.0, 0.0)] * len(self._p)
        self._wake = [0.0] * len(self._p)
        self._born = [0.0] * len(self._p)
        self._spos = [None] * len(self._link_rows)
        self._physics.stop()
        self._geometry_epoch += 1

    def _goal_of(self, i, p):
        """Where node ``i`` heads now: a cloud member keeps its offset from the moving centre."""
        goal = self._target_list[i]
        hub = self._hub_of.get(i, -1)
        if goal is None or hub < 0 or p[hub] is None or self._target_list[hub] is None:
            return goal
        centre_goal = self._target_list[hub]
        return (p[hub][0] + goal[0] - centre_goal[0], p[hub][1] + goal[1] - centre_goal[1])

    def _simulate(self):
        """One motion step; runs only while something moves."""
        now = perf_counter()
        dt = min(0.05, max(0.001, now - self._last_step))
        self._last_step = now
        centre_step = 1 - exp(-self._CENTRE_RATE * dt)
        member_step = 1 - exp(-self._MEMBER_RATE * dt)
        moving = any(now < born + 0.22 for born in self._born)
        p, wake, hosts, hub_of = self._p, self._wake, self._node_host, self._hub_of
        # Centres first, then the members that follow them.
        for pass_members in (False, True):
            for i, goal in enumerate(self._target_list):
                if goal is None or hosts[i] >= 0 or p[i] is None or (i in hub_of) != pass_members:
                    continue
                if now < wake[i]:
                    moving = True
                    continue
                target = self._goal_of(i, p)
                x, y = p[i]
                dx, dy = target[0] - x, target[1] - y
                if abs(dx) + abs(dy) < self._REST * 0.2:
                    p[i] = target
                    continue
                step = member_step if pass_members else centre_step
                p[i] = (x + dx * step, y + dy * step)
                moving = True
        # Edges trail behind: their middle follows the moving ends with a lag.
        positions = self._positions()
        edge_step = min(1.0, dt * self._EDGE_RATE)
        spos = self._spos
        for r, row in enumerate(self._link_rows):
            a, b = positions[row[5]], positions[row[6]]
            if a is None or b is None:
                spos[r] = None
                continue
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            current = spos[r]
            if current is None:
                spos[r] = mid
                continue
            dx, dy = mid[0] - current[0], mid[1] - current[1]
            half = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 / 2
            lag = (dx * dx + dy * dy) ** 0.5
            x, y = current
            if lag > half > 0:  # never more than half the edge behind
                x, y = x + dx / lag * (lag - half), y + dy / lag * (lag - half)
                dx, dy = mid[0] - x, mid[1] - y
            if abs(dx) + abs(dy) < self._REST:
                spos[r] = mid
            else:
                spos[r] = (x + dx * edge_step, y + dy * edge_step)
                moving = True
        self._tick += 1
        if not moving:
            self._physics.stop()
        self._repaint()

    def _positions_by_ref(self) -> dict:
        if not getattr(self, "_refs", None):
            return {}
        return {ref: p for ref, p in zip(self._refs, self._positions()) if p is not None}

    def _pos(self, ref) -> tuple[float, float] | None:
        i = self._ix.get(ref)
        if i is None or i >= len(self._p):
            return self._memory.get(ref)
        host = self._node_host[i] if i < len(self._node_host) else -1
        if host >= 0:  # markup rides on its frame: one node, not the whole list
            p, goals = self._p, self._target_list
            if p[host] is not None and goals[i] is not None and goals[host] is not None:
                position = (p[host][0] + goals[i][0] - goals[host][0], p[host][1] + goals[i][1] - goals[host][1])
            else:
                position = goals[i]
        else:
            position = self._p[i]
        return position if position is not None else self._memory.get(ref)

    def _aspect(self, ref) -> float:
        """Height of a frame's card for the width of one."""
        width, height = self.view.width(), self.view.height()
        # Whole pixels of the image on screen change with the zoom, and what stands under a frame
        # of the whole map would move by a part of a pixel.
        if ref == self.owner.current and width > 0 and height > 0 and not self._whole:
            return height / width
        size = self._source_size(ref) or self._thumbs.likely_shape(ref)
        return size[1] / size[0] if size else 9 / 16

    def _preview_aspect(self, ref) -> float:
        """The same for a picture without markup: its own proportions, not those of the frame."""
        size = self._thumbs.shape(ref)
        return size[1] / size[0] if size else self._aspect(ref)

    def _source_size(self, ref) -> tuple[int, int] | None:
        """Pixels of a frame as its image was shown on Canvas, else as recorded with its markup."""
        if ref is None:
            return None
        if ref == self.owner.current:
            image = self.view.base_image
            if image is not None and not image.isNull():
                return image.width(), image.height()
        row = self._rows.get(ref)
        return self._thumbs.source_size(ref) or (row.node.size if row is not None else None)

    def _box(self, ref, size):
        """Centre and extent of authored geometry in the host frame, 0..1, cut by its edges."""
        if not size:
            return None
        if ref.kind == "element":
            item = self.canvas.elements_cache.get(ref.id)
            if item is None:
                return None
            x1, y1, x2, y2 = item.x1, item.y1, item.x2, item.y2
        elif ref.kind == "feature":
            item = self.canvas.features_cache.get(ref.id)
            bbox = getattr(item, "bbox", None) if item is not None else None
            if not isinstance(bbox, dict) or not bbox:
                return None
            x1, y1 = bbox.get("x", 0), bbox.get("y", 0)
            x2, y2 = x1 + bbox.get("w", bbox.get("width", 0)), y1 + bbox.get("h", bbox.get("height", 0))
        else:
            return None
        left, right = sorted(min(1.0, max(0.0, x / size[0])) for x in (x1, x2))
        top, bottom = sorted(min(1.0, max(0.0, y / size[1])) for y in (y1, y2))
        return ((left + right) / 2, (top + bottom) / 2), (right - left, bottom - top)

    # --- camera and levels ------------------------------------------------

    def _world_rect(self, ref) -> QRectF | None:
        pos = self._pos(ref)
        if pos is None:
            return None
        w, h = self._sizes.get(ref) or (1.0, self._aspect(ref))
        return QRectF(pos[0] - w / 2, pos[1] - h / 2, w, h)

    def _origin(self, centre: QPointF, scale: float) -> QPointF:
        """Where the zero of the world lies on screen when the pane looks at ``centre``."""
        return QPointF(self.width() / 2, self.height() / 2) - centre * scale

    def _camera(self) -> tuple[float, QPointF]:
        if self.drawing.camera is not None:
            return self.drawing.camera
        if self._free:
            return self._scale, self._origin(self._centre, self._scale)
        image = self.view.geometry()
        current = self.owner.current
        rect = self._world_rect(current)
        if rect is not None:
            self._bound_rect = rect
        else:   # a new frame is not on the map yet: the map stays where it was around the image
            rect = self._bound_rect or QRectF(-0.5, -self._aspect(current) / 2, 1.0, self._aspect(current))
        scale = image.width() / rect.width() if rect.width() else 1.0
        origin = QPointF(image.left() - rect.left() * scale, image.top() - rect.top() * scale)
        return scale, origin + self._slide

    def _share(self) -> float:
        area, image = self.parentWidget().rect(), self.view.geometry()
        return max(image.width() / max(1, area.width()), image.height() / max(1, area.height()))

    def _fade(self) -> float:
        """How far the map has come up around the image, 0..1. Stacks go as it comes."""
        if self._free or self.owner.view.display == "show":
            return 1.0
        if self._whole and self._playing():
            return 0.0   # it would jump from frame to frame under the image
        share = self._share()
        if share <= SHOW_SHARE:
            return 1.0
        if share >= HIDE_SHARE:
            return 0.0
        return (HIDE_SHARE - share) / (HIDE_SHARE - SHOW_SHARE)

    def _alpha(self) -> float:
        # The gear's brightness: how strongly the map shows around the image being edited.
        return 1.0 if self._free else self.appearance.map_opacity * self._fade()

    def _handoff_scale(self, share=FREE_SHARE) -> float:
        """Fit the focused image into a fraction of this pane, on its limiting axis."""
        image, pane = self.view.base_image, self.parentWidget()
        return CANVAS_ZOOM.fit_scale(
            content_width=image.width(), content_height=image.height(),
            viewport_width=max(1, pane.width()) * share, viewport_height=max(1, pane.height()) * share,
        )

    def _can_take_wheel(self) -> bool:
        return (not self._free and self._available() and self.owner.view.display != "hide"
                and self._has_open_content() and self.view.scale_factor <= self._handoff_scale() * 1.0001
                and self._world_rect(self.owner.current) is not None)

    def _canvas_wheel_finished(self, delta, _anchor):
        # Wait for the final placement of the image, including a burst of notches.
        if delta < 0 and self._can_take_wheel():
            self._enter_free()

    # A frame opened from the map that never arrives releases the camera after this long.
    # Not seconds-short: before Canvas shows a frame it reads the image and computes its
    # identity, which can take several seconds on a busy computer.
    ENTER_TIMEOUT = 30.0

    def _opening(self) -> bool:
        """A frame opened from the map is still loading into Canvas."""
        entry = self._entering
        if entry is not None and (perf_counter() - entry.started >= self.ENTER_TIMEOUT
                                  or entry.source != self.owner.entry_source):
            self._entering = self._decks.landing = None
        return self._entering is not None

    def _arrived(self, current) -> bool:
        return (self._opening() and self._entering.frame == current and current is not None
                and (self._entering.index is None or self.owner.at_placement(self._entering.index)))

    def _canvas_place(self) -> tuple:
        return self.view.scale_factor, self.view.pos()

    def _camera_changed(self, *_):
        # Canvas publishes its state for a new image, the pixel grid or interpolation too.
        # Only another zoom or position is a camera command.
        place = self._canvas_place()
        moved, self._canvas_seen = place != self._canvas_seen, place
        if moved and self._free and not self._driving and not self._opening():
            # Fit, 100% or another zoom of the Canvas itself: give the camera back.
            # Not while a frame opened from the map loads: Canvas places a new image
            # at its own zoom, and that is not the user's choice (_arrive places it).
            if self.owner.view.display != "show":
                self._leave_free()
        self._follow_camera()

    def _camera_commanded(self):
        """Fit, 100 % or a zoom button: Canvas takes the camera back, also where its zoom stays the same."""
        if self._free and not self._driving and not self._opening() and self.owner.view.display != "show":
            self._leave_free()

    def _visible_state(self) -> tuple:
        fade = self._fade()
        return (self._free, fade > 0.0, fade >= 1.0, self._available(), bool(self._rows),
                self.owner.view.display, self.owner.presenting)

    def _follow_camera(self):
        """The Canvas moved or zoomed: move what is drawn, rebuild nothing.

        Panning and wheel frames arrive every few milliseconds. Only a change of
        what is visible (the map fades in or out, a stack swaps with its branch)
        needs the full synchronisation with raises, layouts and stack contents.
        """
        state = self._visible_state()
        if state != self._last_visible_state:
            self._sync_visibility()
            return
        anchor, pane = self.view.geometry(), self.parentWidget().rect()
        for side in self._folded:
            stack = self.stacks[side]
            if self._expanded is None or side in self._expanded:
                stack.set_opacity(1.0 - self._fade())
            placed = stack.placed
            stack.dock(anchor, pane)
            if stack.placed != placed:
                self._sync_visibility()
                return
        if not self.isVisible():
            return
        if self._free:
            self.update()
            return
        # The opaque image hides the map under it. Invalidating that area would make
        # Qt repaint the Canvas image above the map on every pan or zoom step.
        self.update(QRegion(self.rect()) - QRegion(anchor))
        if self._overlay.isVisible():
            bounds = self._overlay_bounds()
            region = bounds.united(self._overlay_last) if not self._overlay_last.isNull() else bounds
            self._overlay_last = bounds
            if not region.isNull():
                self._overlay.update(region.toAlignedRect().adjusted(-6, -6, 6, 6))

    def _bind_timeline(self, host):
        if self._timeline_connection is not None:
            QObject.disconnect(self._timeline_connection)
        self._timeline_connection = (host.frame_activated.connect(self._timeline_activated)
                                     if host is not None else None)
        self.schedule()

    def _timeline_activated(self, index):
        if not (self._free or self.isVisible() or self._opening()):
            return
        # The timeline owns the seek. Fit the requested image on publication,
        # not the differently sized one still on Canvas. A repeated pick of
        # the current frame may publish no image at all.
        frame = self.owner.timeline_frame(index)
        self._close_overview()
        self._entering = None
        if frame == self.owner.current and self.owner.at_placement(index):
            self._fit_canvas()
        else:
            self._entering = self._begin_entering(frame, edit=True, index=index)

    def _image_changed(self, *_):
        previous = getattr(self, "_last_current", None)
        self._thumbs.remember_current()
        current = self.owner.current
        self._last_current = current
        if previous is not None and current is not None and previous != current and not self._free and not self._whole:
            old, new = self._world_rect(previous), self._world_rect(current)
            if old is not None and new is not None and self.isVisible():
                scale, _ = self._camera()
                self._slide_from = (new.center() - old.center()) * scale
                self._slide = QPointF(self._slide_from)
                self._slider.stop()
                self._slider.start()
        if self._arrived(current):
            self._arrive(current)
        elif self._free and self._playing() and self.owner.view.display != "show":
            # Playback is watched on Canvas, and a map rebuilt for every frame would starve it.
            # Explicit choices on the timeline are handled by _timeline_activated.
            self._leave_free()
        self.schedule()

    def _playing(self) -> bool:
        playback = getattr(getattr(self.owner.capture, "controller", None), "playback_controller", None)
        return bool(getattr(playback, "is_playing", False))

    def _slide_step(self, value):
        self._slide = self._slide_from * float(value)
        self._repaint()

    def _sync_visibility(self):
        if self._late and self._fade() > 0.0:
            self._late = False
            self.refresh()
            return
        self._ask_pictures()
        state = self._visible_state()
        if self._expanded is not None and self._fade() == 0 and self._last_visible_state:
            was_free, was_visible, *_ = self._last_visible_state
            if was_visible and not was_free:
                self._expanded = None
                self._update_shown()
                self._update_hud()
        self._last_visible_state = state
        available = bool(self._rows) and self._available() and self.owner.view.display != "hide"
        self._update_stacks(available)
        if not available:
            if not self._rows and self._available() and self.owner.view.display != "hide":
                state = self.owner.index_state
                # A failed index says so where the map would be, with the button to retry.
                if state == "building" and self._full() or state == "failed" and self._fade() > 0.0:
                    self._show_hud_only()
                    return
            self._conceal()
            return
        if self._fade() <= 0.0 or not self._has_open_content():
            self._conceal(keep_stacks=True)
            return
        self.setGeometry(self.parentWidget().rect())
        self._overlay.setGeometry(self.parentWidget().rect())
        if self._free:
            self.raise_()
        else:
            self.lower()
        self.show()
        self._overlay.setVisible(not self._free)
        if not self._free:
            self._overlay.raise_()
        self._place_hud()
        self._repaint()

    def _show_hud_only(self):
        self._stop_details()
        self.hide()
        self._overlay.hide()
        self._update_hud()
        self._place_hud()

    def _conceal(self, keep_stacks=False):
        self._stop_details()
        if not keep_stacks:
            self._folded.clear()
            for stack in self.stacks.values():
                stack.hide()
        stacked = self._stacked_refs()
        if self.owner.viewport != stacked and (not stacked or self._revision == self.owner.revision):
            self.owner.viewport = stacked
        self.hide()
        self._overlay.hide()
        for widget in (self.hud, self.banner, self.minimap):
            widget.hide()

    def _stop_details(self):
        self._release_picture()
        self._reset_sheets()
        self._detail_timer.stop()
        self.drawing.details = DetailTransitions()
        self._cache = None

    def _place_hud(self):
        area = self.parentWidget().rect()
        self.hud.adjustSize()
        self.hud.move(area.left() + 8, area.top() + 8)
        self.hud.show()
        self.hud.raise_()
        if self.owner.presenting:
            self.banner.adjustSize()
            self.banner.move(area.center().x() - self.banner.width() // 2, area.top() + 8 + self.hud.height() + 6)
            self.banner.show()
            self.banner.raise_()
        else:
            self.banner.hide()
        self._place_minimap(self._minimap_wanted())

    def _minimap_wanted(self) -> bool:
        area = self.parentWidget().rect()
        # It would lie over the cards of an open deck, and any of them can be the one to go to.
        return (self._free and self.minimap_enabled and area.width() > 520 and area.height() > 360
                and all(t <= 0.5 for _, t in self._decks.open()))

    def _place_minimap(self, wanted: bool):
        if wanted:
            area = self.parentWidget().rect()
            self.minimap.move(area.right() - self.minimap.width() - 10, area.bottom() - self.minimap.height() - 10)
            self.minimap.show()
            self.minimap.raise_()
        else:
            self.minimap.hide()

    def _ask_pictures(self):
        """Pictures of a whole project are read when its map is looked at."""
        if self._wanted is not None and (not self._whole or self._fade() > 0.0):
            wanted, self._wanted = self._wanted, None
            self._thumbs.want(wanted)

    def _show_pictures(self):
        """The pictures that have arrived in a while, all at once."""
        self._picture_epoch += 1
        self._neighbours.pictures_changed()
        if any(not self._keeps_shape(ref) for ref in self._sizes if ref.kind == "frame"):
            self._rebuild()
        # New pixels alone do not move cards, link endpoints or labels.
        if self._free:
            self._fresh_pictures = True
        else:
            self._cache = None
        self._decks.invalidate_picture()
        self._repaint()

    def _pictures_changed(self):
        if self._whole or self._free:
            if not self._arrivals.isActive():
                self._arrivals.start(350 if self._whole else 120)
            return
        current = self.owner.current
        if any(ref.kind == "frame" and ref != current and abs(self._aspect(ref) / size[1] - 1) > 0.02
               for ref, size in self._sizes.items()):
            self.schedule()   # the picture shows that its frame has another shape than assumed
        self._geometry_epoch += 1
        self._repaint()

    def _repaint(self, *_):
        if self.isVisible():
            self.update()
            if self._overlay.isVisible():
                self._overlay.update()
            if self._decks.active and self._free and self.minimap.isHidden() == self._minimap_wanted():
                self._place_minimap(self.minimap.isHidden())
            if self.minimap.isVisible():
                self._feed_minimap()

    @property
    def covers_image(self) -> bool:
        """The map has the camera: the image and its objects are under it."""
        return self._free

    def _enter_free(self, by_display=False):
        if self._free:
            return
        self.setGeometry(self.parentWidget().rect())
        scale, origin = self._camera()
        self._scale = max(1e-3, scale)
        self._centre = (QPointF(self.width() / 2, self.height() / 2) - origin) / self._scale
        self._view_transform.smooth_wheel.stop()  # the Canvas zoom must not keep moving under the map
        self._entering = None   # a frame clicked beside the image does not end the overview opened since
        self._rerender.stop()
        self._free = True
        # The overview fills the entire pane. Repainting the image and all its
        # editable markup behind every step of the camera is unnecessary.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        if self._navigator is not None:
            self._navigator.set_covered_view(self.view)
        self._decks.hold(self.owner.current)
        self._canvas_seen = self._canvas_place()
        self._update_shown()
        self._centre = self._bounded_centre(self._centre)
        self._free_by_display = by_display
        self._fit_pending = by_display
        self._slide = QPointF()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._sync_visibility()
        if not (by_display and self.owner.presenting):
            # A map the agent shows must not take the keys the user is typing elsewhere.
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._update_hud()

    def _leave_free(self):
        if not self._free:
            return
        self._free_wheel.stop()
        self._zoom_rest.stop()
        self._reset_sheets()
        self._free = False
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        if self._navigator is not None:
            self._navigator.set_covered_view(None)
        self._decks.leave()
        try:
            self.owner.widen(0, self.owner.revision)   # only the overview was wider
        except ValueError:   # the project is closing
            pass
        self._update_shown()
        self._free_by_display = False
        self._entering = None
        self._release_picture()
        self._flight.stop()
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        if self.hasFocus():
            self.view.setFocus(Qt.FocusReason.OtherFocusReason)
        self._sync_visibility()
        self._update_hud()

    def _hand_back(self, screen_rect: QRectF):
        """Give the camera to Canvas with the image exactly at ``screen_rect``."""
        image = self.view.base_image
        if image is None or image.isNull():
            self._leave_free()
            return
        scale = CANVAS_ZOOM.clamp(screen_rect.width() / image.width())
        area = self.view.parentWidget().parentWidget()
        self._driving = True
        try:
            if abs(scale - self.view.scale_factor) > 1e-6:
                self._zoom.apply_zoom_at_viewport_position(self.view, area, scale, QPointF(0, 0),
                                                           screen_rect.topLeft())
            else:
                with canvas_viewport_update(self.view):
                    place_canvas_point_at_viewport_position(self.view, area, QPointF(0, 0), screen_rect.topLeft())
        finally:
            self._driving = False
        self._close_overview()

    def _close_overview(self):
        """Leave the overview for good: a map set to stay open would bring it back at the next refresh."""
        if self.owner.view.display == "show":
            self._apply(self.owner.revision, display="auto")
        self._leave_free()

    def _show_for_markup(self):
        self._close_overview()
        self._fit_canvas()

    def _begin_entering(self, ref, drawn: QRectF | None = None, chip: tuple | None = None,
                        edit: bool = False, *, index: int | None = None) -> _Entry:
        """Remember the card (or cloud picture) as the user sees it when the frame starts to load."""
        if drawn is None and not edit:
            rects = self._geometry()[0]
            i = self._ix.get(ref, -1)
            drawn = QRectF(rects[i]) if 0 <= i < len(rects) and rects[i] is not None else None
        return _Entry(ref, perf_counter(), self.owner.entry_source, index, drawn, self._scale,
                      QPointF(self._centre), chip, edit)

    def _arrival_rect(self, entry) -> QRectF | None:
        """The card as drawn now; else the one drawn at the start of loading, moved with the camera.

        In perspective a neighbour is drawn smaller and pulled to the centre; once it is
        current it would be drawn at full size. The user zoomed on the drawn card, so the
        image takes that card's place and size.
        """
        ref, drawn, scale, centre, chip = entry.frame, entry.drawn, entry.scale, entry.centre, entry.chip
        # Best: where the card is drawn now, at the camera the user ended on (exact also in
        # perspective, where moving a remembered rect with the camera is off by tens of px).
        rects = self._geometry()[0]
        if chip is not None:
            # Zoomed on a picture in another node's cloud: the image replaces that picture,
            # not the frame's own card elsewhere on the map.
            cloud = self.drawing.chip_cells.get(self._ix.get(chip[0], -1))
            if cloud is not None and self._clip_covers.get(chip[1], chip[1]) == ref:
                for card, key, _, alpha in cloud[1]:
                    if key == chip[1] and alpha > 0.5:
                        return QRectF(card)
        else:
            i = self._ix.get(ref, -1)
            if i >= 0 and rects[i] is not None:
                return QRectF(rects[i])
        if drawn is None or not scale:
            return self._screen_rect(ref)
        middle = QPointF(self.width() / 2, self.height() / 2)
        ratio = self._scale / scale
        before, now = middle - centre * scale, middle - self._centre * self._scale
        return QRectF(now + (drawn.topLeft() - before) * ratio, drawn.size() * ratio)

    def _arrive(self, ref):
        """A frame opened from the free map: hand back the camera where its card is.

        The zoom stays as it was when the frame began to load. A card that drifted
        out of the pane while the user zoomed is moved just enough to stay in sight,
        not centred.
        """
        if self._free and self._decks.active:
            self._decks.arrived(ref)
            return
        entry, self._entering = self._entering, None
        if entry is not None and entry.frame == ref and entry.edit:
            self._show_for_markup()
            return
        rect = self._arrival_rect(entry) if entry is not None and entry.frame == ref else self._screen_rect(ref)
        if rect is not None and self._free:
            self._hand_back(rect.translated(self._nudge(rect)))

    ARRIVAL_KEEP = 0.35   # share of the card (or of the pane, if smaller) kept on screen

    def _nudge(self, rect: QRectF) -> QPointF:
        """Smallest shift that keeps a part of ``rect`` on screen on both axes."""
        pane = QRectF(self.rect())
        shift = []
        for low, high, start, end in ((pane.left(), pane.right(), rect.left(), rect.right()),
                                      (pane.top(), pane.bottom(), rect.top(), rect.bottom())):
            keep = min(end - start, high - low) * self.ARRIVAL_KEEP
            if end < low + keep:
                shift.append(low + keep - end)
            elif start > high - keep:
                shift.append(high - keep - start)
            else:
                shift.append(0.0)
        return QPointF(*shift)

    def _screen_rect(self, ref) -> QRectF | None:
        rect = self._world_rect(ref)
        if rect is None:
            return None
        scale, origin = self._camera()
        return QRectF(origin + rect.topLeft() * scale, rect.size() * scale)

    def zoom_free(self, factor: float, anchor: QPointF):
        if not self._free:
            return
        if self._decks.active:
            self._decks.turn(factor, anchor)
            return
        self._aim_picture(anchor, factor - 1.0)
        self._scale_free(self._clamp_free(self._scale * factor), anchor)
        if factor > 1.0:
            self._open_zoomed_frame(anchor)

    def _scale_free(self, scale: float, anchor: QPointF):
        if not self._free:
            return
        self._refine = True
        if not self._free_wheel.running:
            # Fine wheel deltas apply immediately. As with animated notches, keep
            # stretching the sheet until the stream stops, then draw it sharply.
            self._zoom_rest.start()
        if self._decks.active:
            self._decks.zoom(scale, anchor)
            return
        self._centre = self._zoom_centre(scale, anchor)
        self._scale = scale
        self._repaint()

    def _release_picture(self):
        self._aimed = self._picture_anchor = self._pending_open = self._approach_revision = None

    def _displayed_picture(self, anchor):
        point = self._hit_point(anchor)
        for ref in reversed(self.drawing.draw_refs):
            rect = self.drawing.cards.get(ref)
            if rect is not None:
                found = self._picture_at(point, self._ix[ref], rect, self.drawing)
                if found is not None:
                    return found

    def _aim_picture(self, anchor, delta):
        self._pending_open = None
        if delta <= 0:
            self._release_picture()
            self._entering = None
            return
        aim = self._picture_anchor
        if aim is not None and aim.point == anchor and self._approach_revision == self._revision:
            return
        self._release_picture()
        self._approach_revision = self._revision
        found = self._displayed_picture(anchor)
        if self._opening() and (found is None or (found[0], found[2]) != (self._entering.frame, self._entering.chip)):
            self._entering = None
        if found is None:
            return
        frame, rect, chip, angle = found
        local = _rotate(self._hit_point(anchor) - rect.center(), -angle)
        fraction = QPointF(local.x() / rect.width(), local.y() / rect.height())
        gap = float("inf")
        if chip is not None and self.drawing.geometry_cache is not None:
            stamp, (rects, _, _) = self.drawing.geometry_cache
            centre = rects[self._ix[chip[0]]].center()
            gaps = ((other.center() - centre).manhattanLength() * 0.75 for other in rects if other is not None)
            gap = min((d for d in gaps if d >= 1e-6), default=float("inf")) / stamp[0]
        elif self._ix.get(frame) in self._pile_of:
            hub = self._pile_of[self._ix[frame]]
            centre = self._zoom_position(hub)[0]
            gap = min(((self._zoom_position(h)[0] - centre).manhattanLength() * 0.75 for h in self._piles
                       if h != hub and self._p[h] is not None and self._shown_node[h]), default=float("inf"))
        self._aimed = chip
        self._picture_anchor = _PictureAnchor(frame, chip, QPointF(anchor), fraction, gap)

    def _zoom_position(self, i):
        """A single node in the free projection used by _projection_steps."""
        position = QPointF(*self._p[i])
        current = self._ix.get(self._cur, -1)
        if self._whole or i == current or i in self._columns.get(current, ()):
            return position, 1.0
        factor = depth_factor(self._node_depth[i], self.depth_mode)
        if self.depth_mode == "perspective" and self._node_depth[i] > 0:
            pivot = self._p[current] if current >= 0 else None
            origin = QPointF(*pivot) if pivot else QPointF()
            position = origin + (position - origin) * (0.55 + 0.45 * factor)
        return position, factor

    def _zoom_centre(self, scale, anchor):
        """Only the aimed cloud needs laying out during a turn. Its title has a fixed pixel height."""
        middle = QPointF(self.width() / 2, self.height() / 2)
        aim = self._picture_anchor
        if aim is not None and aim.chip is not None:
            hub, key = aim.chip
            i = self._ix.get(hub)
            if i in self._chip_images and self._p[i] is not None:
                nominal = 0.42 * scale * self.appearance.thumb_scale
                width, spread, _ = self._cloud_extent(i, nominal, aim.gap * scale)
                images, cells = self._cloud_cells(i, 0, -self._title_sizes[i][1] / 2 - 8, width, spread)
                if key in images[:len(cells)]:
                    rect, angle, _ = cells[images.index(key)]
                    offset = self._anchor_offset(aim, rect, angle)
                    return self._bounded_centre(self._zoom_position(i)[0] + (middle + offset - anchor) / scale)
        centre = self._bounded_centre(self._centre + (anchor - middle) * (1 / self._scale - 1 / scale))
        if aim is not None and aim.chip is None and self._ix.get(aim.frame) in self._pile_of:
            i = self._ix[aim.frame]
            hub = self._pile_of[i]
            # Only this pile, with no markup, collision matrix or other clouds.
            rects = defaultdict(lambda: None)
            for m in (hub, *self._piles[hub]):
                if self._p[m] is None or not self._shown_node[m]:
                    continue
                position, factor = self._zoom_position(m)
                width, height = self._node_size[m]
                rects[m] = QRectF(0, 0, width * scale * factor, height * scale * factor)
                rects[m].moveCenter(middle + (position - centre) * scale)
            if rects[hub] is not None and rects[i] is not None:
                drawing = MapDrawing()
                self._fold_piles(rects, {hub: self._piles[hub]}, {hub: aim.gap * scale}, drawing)
                angle = drawing.pile_turn.get(i, (0.0, 1.0))[0]
                offset = self._anchor_offset(aim, rects[i], angle)
                return self._bounded_centre(centre + (offset - anchor) / scale)
        return centre

    @staticmethod
    def _anchor_offset(aim, rect, angle):
        local = QPointF(aim.fraction.x() * rect.width(), aim.fraction.y() * rect.height())
        return rect.center() + _rotate(local, angle)

    # One notch is x2: like web maps, stretch through the whole notch and redraw at rest.
    WHEEL_STRETCH = (0.5, 2.0)

    def _wheel_settled(self, *_):
        """The turn has ended: draw the map crisp at its final scale."""
        self._notch_base = None
        self._continued_turn = False
        self._zoom_finished_at = perf_counter()
        if self._sheet_job is not None and self._sheet_job.ready:
            # Let _advance_sheet discard the draft if the window was hidden.
            self._sheet_timer.start(0)
        if self.isVisible():
            self.update()

    def _map_wheel_finished(self, delta, anchor):
        if self._decks.active:
            if self._free and delta > 0:
                self._decks.settle(anchor)
        elif self._free and delta > 0 and self._approach_revision == self._revision:
            # A touchpad delivers dozens of tiny turns. Test the finished geometry
            # once, without forcing a complete projection from inside each event.
            if self._cache is not None and (abs(self._cache[1] / self._scale - 1) > 1e-9
                                            or self._cache[0] != self._content_key()):
                self._pending_open = QPointF(anchor)
            else:
                self._open_zoomed_frame(anchor)
        elif self._free and delta < 0:
            self._widen_at_limit()

    def _finish_approach(self, drawing=None):
        if self._pending_open is not None and self._free and not self._free_wheel.running:
            if drawing is not None and drawing.camera[0] != self._scale:
                return
            anchor, self._pending_open = self._pending_open, None
            if self._approach_revision == self._revision:
                self._open_zoomed_frame(anchor, drawing)

    OPEN_AT_LIMIT = 96.0   # px along the longer side at the closest zoom of the map

    def _widen_at_limit(self):
        """Zooming out past the whole scene shows more of the project, never just a branch.

        After a jump to a frame in another part of the project the scene around it is that
        part only (a few steps from the centre, a limited count), and zooming out stopped at
        its edges. At that limit the overview looks past a chosen centre and reaches further.
        The view the user set stays: Back, Home and the image return to it.
        """
        owner = self.owner
        if (self._whole or owner.presenting or owner.index_state != "ready"
                or self._scale > self._min_free_scale() * 1.02):
            return
        step = self._step()
        if not owner.widen(owner.widening + 1, owner.revision):
            return
        self._remember(step)
        self._status(self.tr("Карта расширена: {hops} шагов от центра, до {limit} объектов")
                     .format(hops=owner.view.hops, limit=owner.view.limit))

    def _open_zoomed_frame(self, anchor, drawing=None):
        if not self._available() or self._revision != self.owner.revision:
            return
        current = self.owner.current
        # By geometry at the current camera: the last drawn hit regions may belong to the
        # picture stretched during the wheel, and markup, titles or a pile may lie over the card.
        if drawing is None:
            target, card, chip = self._frame_under(anchor)
        else:
            # A prepared zoom level may have a different pivot from this turn.
            shift = self._camera()[1] - drawing.camera[1]
            target, card, chip = self._projected_frame(anchor - shift, drawing)
            if card is not None:
                card = card.translated(shift)
        aim = self._picture_anchor
        if target is None or aim is not None and (target, chip) != (aim.frame, aim.chip):
            self._release_picture()
            return
        if target == current and chip is None:
            if card.width() >= self.view.base_image.width() * self._handoff_scale() - 0.5:
                self._hand_back(card)
            return
        # In perspective a far node and its cloud stay smaller than the pane allows even at the
        # closest zoom (a picture of 372 px against 399 px live): at that limit the next notch
        # over a picture opens it.
        at_limit = self._scale >= self._clamp_free(float("inf")) * 0.999
        if (card.width() >= 0.42 * self.width() or card.height() >= 0.86 * self.height()
                or (at_limit and max(card.width(), card.height()) >= self.OPEN_AT_LIMIT)):
            key = chip[1] if chip else target
            index = self._picture_index(chip)
            if target == current and (index is None or self.owner.at_placement(index)):
                self._hand_back(card)
                return
            if self._opening() and (self._entering.frame, self._entering.chip) == (target, chip):
                return   # already loading: asking again would only restart its preparation
            self._open(key, edit=False, nearest=index is None, index=index, drawn=card, chip=chip)

    def _picture_index(self, chip):
        if chip is None or chip[0].kind != "clip":
            return None
        hub, key = chip
        if key.kind == "clip":
            return self._rows[key].node.entry
        # _group_links keeps the first occurrence of each picture in a clip.
        return min((link.index for r in self._links_by_pair.get(frozenset(chip), ())
                    if (link := self._link_rows[r][1]).kind == "in_clip"
                    and link.target == hub and link.index >= 0), default=None)

    def _frame_under(self, point: QPointF):
        """Return the uppermost picture at the current camera, including folded clouds."""
        self._geometry()
        return self._projected_frame(point, self.drawing)

    def _projected_frame(self, point, drawing):
        # Use the same collision pass as the raster. A direct, synchronous
        # zoom can reach this point before any painting has run.
        rects, depths, _ = drawing.geometry_cache[1]
        indices = drawing.picture_indices
        if indices is None:
            order = self._picture_order([i for i, rect in enumerate(rects) if rect is not None], depths)
            pictures, _ = self._picture_targets(order, rects, drawing)
            indices = [i for i in order if i in pictures]
        for i in reversed(indices):
            found = self._picture_at(point, i, rects[i], drawing)
            if found is not None:
                return found[:3]
        return None, None, None

    def _picture_at(self, point, i, rect, drawing):
        ref = self._refs[i]
        if ref.kind == "frame":
            angle, alpha = drawing.pile_turn.get(i, (0.0, 1.0))
            if alpha > 0.5 and _inside_picture(point, rect, angle):
                return ref, rect, None, angle
        elif i in drawing.chip_cells:
            for card, key, angle, alpha in drawing.chip_cells[i][1]:
                if alpha > 0.5 and _inside_picture(point, card, angle):
                    return self._clip_covers.get(key, key), card, (ref, key), angle

    def _scene_bounds(self) -> QRectF:
        """Extremes of the shown layout in world coordinates, independent of pan and parallax."""
        if self._bounds_cache is None or self._bounds_cache[0] != self._geometry_epoch:
            bounds = QRectF()
            for i, goal in enumerate(self._target_list):
                if goal is None or self._node_host[i] >= 0 or not self._shown_node[i] or i in self._decks.deck_of:
                    continue
                w, h = self._node_size[i]
                bounds = bounds.united(QRectF(goal[0] - w / 2, goal[1] - h / 2, w, h))
            self._bounds_cache = (self._geometry_epoch, bounds)
        return self._bounds_cache[1]

    def _bounded_centre(self, point: QPointF) -> QPointF:
        """Each outer edge can reach the pane centre, including an off-centre branch."""
        bounds = self._scene_bounds()
        if bounds.isEmpty():
            return point
        bounds = bounds.united(self._decks.bounds())
        return QPointF(max(bounds.left(), min(point.x(), bounds.right())),
                       max(bounds.top(), min(point.y(), bounds.bottom())))

    def _min_free_scale(self) -> float:
        """Keep at least half the pane filled along the limiting axis. There is nothing beyond the whole
        project, and the smaller it gets the more its names hide."""
        bounds = self._scene_bounds()
        if bounds.isEmpty():
            return 6.0
        share = 0.8 if self._whole else 0.5
        return max(self._least_scale(), share * min(self.width() / bounds.width(), self.height() / bounds.height()))

    def _least_scale(self) -> float:
        """Pixels of a frame width below which a part of the project says nothing. All of it still has a shape."""
        return 1.5 if self._whole else 6.0

    def _clamp_free(self, scale: float) -> float:
        lowest = min(self._min_free_scale(), self._scale)
        return min(max(scale, lowest), max(1.0, float(self.width())) * 1.6)

    def _reverse_notch(self, scale):
        """The first reversed step returns to the boundary we just crossed."""
        if abs(self._scale / self._notch_base - 1) < 1e-9:
            # Opposite detents can arrive together before Qt presents even
            # one animation frame. Cancel just those pending detents.
            return self._clamp_free(self._free_wheel.target * (scale / self._scale))
        factor = CANVAS_ZOOM.wheel_factor
        # The wheel has already applied the delta to the visible scale.
        # Round towards that scale so reversing early cannot skip a level.
        step = log(scale / self._notch_base, factor)
        level = ceil(step - 1e-9) if scale < self._scale else floor(step + 1e-9)
        return self._clamp_free(self._notch_base * factor ** level)

    def _wheel_free(self, event, anchor: QPointF):
        """Map-like wheel in the free camera: a notch is one eased zoom level."""
        pixel = event.pixelDelta().y()
        delta = event.angleDelta().y() or pixel
        if not delta:
            return
        self._pending_open = None
        self._zoom_finished_at = None
        self._previous_sheet = None
        self._reveal.stop()
        wheel = self._free_wheel
        if (self._whole and not self._decks.active and wheel.running and self._sheet_job is not None
                and self._neighbours.pause(self._sheet_job)):
            self._sheet_timer.stop()
            self._sheet_job = None
        else:
            self._cancel_sheet()
        if self._decks.active:
            if delta < 0:
                self._entering = None
            self._decks.wheel(event, anchor)
            return
        self._flight.stop()
        self._aim_picture(anchor, delta)
        clamp = self._clamp_free
        self._zoom_pivot = QPointF(anchor)
        notch = is_notch(delta, pixel)
        self._continued_turn = wheel.running and self._whole and notch
        if notch:
            self._zoom_rest.stop()
        if self._whole and notch:
            if not wheel.running:
                self._notch_base = self._scale
            elif self._notch_base is not None and (wheel.target - self._scale) * delta < 0:
                # Start at the visible scale, never at the queued destination.
                # Only the end of a reversed notch can land on a nearby level.
                clamp = self._reverse_notch
        wheel.turn(self._scale, delta, anchor, self._scale_free, pixel_delta=pixel, clamp=clamp)
        # Start on the input event, without waiting for the first animation repaint.
        if self._whole and wheel.running and self._cache is not None and not self._physics.isActive():
            key = self._content_key()
            if self._positions_changed(key) or self._cache[0] == key and wheel.target != self._cache[1]:
                self._start_wheel_sheet(key, self._scale)

    def _fly(self, centre: QPointF, scale: float | None = None):
        self._release_picture()
        if not self._decks.active:
            self._entering = None
        if not self._free:
            self._enter_free()
        self._free_wheel.stop()
        self._flight.stop()
        self._flight_path = (QPointF(self._centre), self._scale, QPointF(centre), scale or self._scale)
        self._decks.head_for(centre, scale or self._scale)
        self._flight.start()

    def _fly_step(self, value):
        if self._flight_path is None:
            return
        c0, s0, c1, s1 = self._flight_path
        t = _ease(float(value))
        self._centre = self._bounded_centre(c0 + (c1 - c0) * t)
        self._scale = exp(log(s0) + (log(s1) - log(s0)) * t)
        self._repaint()

    def _toggle_overview(self, checked):
        if checked:
            self._remember()   # before entering: Back returns to the image as it was
            self._enter_free()
            self.fit_all(remember=False)
        else:
            self.go_home()

    def fit_all(self, *_, remember=True):
        rects = []
        if self._whole:
            bounds = self._scene_bounds()
        else:
            rects = [self._world_rect(ref) for ref in self._refs]
            bounds = QRectF()
            for rect in rects:
                if rect is not None:
                    bounds = bounds.united(rect)
        if bounds.isEmpty():
            self._fit_pending = self._free   # the first layout is still being computed
            return
        bounds = bounds.adjusted(-0.4, -0.4, 0.4, 0.4)
        # A zoom shrinks neither the bar above the map nor names: the lowest need two lines, the list
        # of CV under a frame all of its own, but no more than half of the pane.
        top = max((bar.geometry().bottom() for bar in (self.hud, self.banner) if not bar.isHidden()), default=0)
        room = self.height() - top
        line = self.fontMetrics().height() + 6
        more = 0.0
        while True:
            low = [(bounds.bottom(), 2 * line)]
            if not self._whole:
                low += [(rects[frame].bottom(), min((len(nodes) + 2) * line + more, room / 2))
                        for frame, nodes in self._columns.items() if rects[frame] is not None]
            scale = max(self._least_scale(), min(self.width() / bounds.width(),
                                                 *((room - names) / (y - bounds.top()) for y, names in low)))
            view = QRectF(bounds.left(), bounds.top() - top / scale, bounds.width(), 0.0)
            view.setBottom(max(y + names / scale for y, names in low))
            if self._whole:
                break
            # The lists of neighbouring frames that meet go one under another, the farther the smaller the scene.
            seen = self._geometry((scale, self._origin(view.center(), scale)))[0]
            lowest = max((seen[i].bottom() for nodes in self._columns.values() for i in nodes if seen[i] is not None),
                         default=0.0)
            if lowest <= self.height() or more >= room / 2:
                break
            more += max(line, lowest - self.height())
        if remember:
            self._remember()
        self._fly(view.center(), scale)

    def go_home(self, *_):
        """Back to the frame open on Canvas, in the user's own camera."""
        if self._base_view().focus is not None or self.owner.widening or self.owner.presenting:
            self._remember()
            if self.owner.presenting:
                self._restore_current()
            self._apply(self.owner.revision, focus=None)
        if self._free:
            rect = self._world_rect(self.owner.current)
            if rect is not None:
                width = self.view.base_image.width() * self._handoff_scale()
                self._fly(rect.center(), max(self._scale, width / rect.width()))

    def _step(self) -> tuple:
        """What Back returns to: the centre of the user's own view, the camera (the map's own, or the
        place and zoom of the Canvas image) and how far the overview was widened."""
        focus, widening = self.owner.user_view.focus, self.owner.widening
        if self._free:
            return focus, True, QPointF(self._centre), self._scale, widening
        return focus, False, QPointF(self.view.pos()), self.view.scale_factor, widening

    @staticmethod
    def _same_step(a, b) -> bool:
        if (a[:2], a[4]) != (b[:2], b[4]) or abs(a[3] - b[3]) > 0.01 * b[3]:
            return False
        return (a[2] - b[2]).manhattanLength() * (b[3] if b[1] else 1.0) < 3   # screen pixels

    def _remember(self, entry: tuple | None = None):
        entry = entry or self._step()
        if not self._history or not self._same_step(self._history[-1], entry):
            self._history.append(entry)
            del self._history[:-32]
        self._update_hud()

    def go_back(self, *_):
        here = self._step()
        while self._history:
            focus, free, place, scale, widening = entry = self._history.pop()
            if not self._same_step(entry, here):
                break
        else:   # nothing left but the view on screen
            self._update_hud()
            return
        owner, own = self.owner, self.owner.user_view
        if owner.presenting or (focus, widening) != (own.focus, owner.widening):
            for centre in dict.fromkeys((focus, None)):
                try:
                    owner.present(replace(own, focus=centre, offset=0), owner.revision, widening=widening)
                    break
                except ValueError:   # the node is gone or its kind is hidden
                    self._status(self.tr("Прежний центр карты недоступен."))
        if free:
            self._fly(place, scale)
        elif self.view.base_image is not None and not self.view.base_image.isNull():
            self._view_transform.smooth_wheel.stop()
            self._hand_back(QRectF(place, QSizeF(self.view.base_image.size()) * scale))
        self._update_hud()

    # --- HUD --------------------------------------------------------------

    def _label(self, ref, *, short: bool = False) -> str:
        """``short``: a frame only by its number, for a small card."""
        row = self._rows.get(ref)
        node = row.node if row else None
        if self._decks.active and ref in self._decks.totals:
            name = node.label if node is not None and node.label else self._kind_titles[ref.kind]
            total, shown = self._decks.totals[ref], len(self._decks.members[self._ix[ref]])
            count = str(total) if shown >= total else self.tr("{shown} из {count}").format(shown=shown, count=total)
            return f"{name} · {count}"
        if ref.kind == "frame":
            if ref.scope == "material":
                return self.tr("Изображение {id}").format(id=node.label if node and node.label else ref.id[:6])
            indices = self._indices.get(ref, ())
            if indices:
                text = self.tr("Кадр {number}").format(number=indices[0] + 1)
                if len(indices) > 1:
                    text += " " + self.tr("(повторов: {count})").format(
                        count=f"{len(indices) - 1}+" if len(indices) >= 4 else len(indices) - 1)
                return f"{text} · {node.label}" if node is not None and node.label and not short else text
            ordinal = ref.id.rpartition(":")[2]
            if ordinal.isdecimal():
                return self.tr("Кадр источника {number}, нет на таймлайне").format(number=int(ordinal) + 1)
            return self._kind_titles["frame"]
        if ref.kind == "project":
            return self._kind_titles["project"]
        if node is not None and CATEGORY[ref.kind] == "cv":
            return self._cv_label(node)
        if node is not None and node.label:
            return node.label
        if ref.kind == "observation" and node is not None and node.observation is not None:
            return self.tr("Наблюдение · {state}").format(
                state=tracking_state_label(node.observation.tracking_state))
        return f"{self._kind_titles.get(ref.kind, ref.kind)} {ref.id[:6]}"

    def _cv_label(self, node) -> str:
        """A processing by its method or number of steps, a method by where it is used."""
        if node.ref.kind == "method":
            return self._counted(self._method_title(node.ref.id), frames=node.frames)
        name = self._kind_titles[node.ref.kind]
        if len(node.steps) == 1:
            name = self._method_title(node.steps[0])
        elif node.steps:
            name = (self.tr("Граф, шагов: {count}") if node.label == "pipeline_graph"
                    else self.tr("Цепочка, шагов: {count}")).format(count=len(node.steps))
        return self._counted(name, elements=node.members) if node.members else name

    def _counted(self, name: str, *, frames: int = 0, elements: int = 0) -> str:
        if frames:
            name = self.tr("{name} · кадров: {count}").format(name=name, count=frames)
        return self.tr("{name} · элементов: {count}").format(name=name, count=elements) if elements else name

    def _update_hud(self):
        if not hasattr(self, "_kind_titles"):
            return
        revision, truncated, next_offset, issues = self._scene_state
        view = self.owner.view
        if self._free or self._whole:
            place = self.tr("Карта проекта")
        else:
            place = self.tr("Окрестность кадра")
        current = self.owner.current
        if current is not None and current in self._rows:
            place += " · " + self._label(current)
        if view.focus is not None and view.focus in self._rows and not self._whole:
            place += " · " + self.tr("центр: {name}").format(name=self._label(view.focus))
        if self.owner.presenting:
            place = self.tr("Вид агента") + " · " + place
        self.hud.set_place(place)
        preset = active_preset(view)
        self.hud.set_view_title(self._preset_titles[preset] if preset else self.tr("Своё представление"))
        self.hud.back_button.setEnabled(bool(self._history))
        self.hud.collapse_button.setVisible(bool(self._open_sides()) and not self._full())
        self.hud.overview_button.setChecked(self._free)
        state = self.owner.index_state
        if state == "building":
            self.hud.set_status(self.tr("Карта строится…"))
        elif state == "failed":
            self.hud.set_status(self.tr("Карта не построена."), self.tr("Повторить"))
        elif self.owner.pending_source is not None:
            self.hud.set_status(self.tr("Связь от «{name}»: выберите второй элемент").format(
                name=self._label(self.owner.pending_source)), self.tr("Отменить"))
        elif truncated and self._whole:
            self.hud.set_status(self.tr("Часть карты"), tooltip=self.tr(
                "В проекте больше объектов, чем помещается на карту. Скройте лишние виды объектов в меню карты."))
        elif truncated and next_offset is not None:
            self.hud.set_status(self.tr("Показана часть связей"), self.tr("Ещё"))
        elif truncated:
            self.hud.set_status(self.tr("Часть карты"), tooltip=self.tr(
                "Показаны не все связи этого центра. Сделайте центром другой узел "
                "(правая кнопка → «В центр карты») или увеличьте «Число объектов» в меню карты."))
        else:
            self.hud.set_status("")
        self.banner.set_text(self.tr("Агент показывает свой вид карты"))

    def _status_action(self, *_):
        state = self.owner.index_state
        if state == "failed":
            self.owner.invalidate()
        elif self.owner.pending_source is not None:
            self._start(None, self.owner.revision)
        else:
            _, truncated, next_offset, _ = self._scene_state
            if next_offset is not None:
                self._apply(self.owner.revision, offset=next_offset)
        self._update_hud()

    def _feed_minimap(self):
        stamp = self._geometry_epoch, self._tick, self._shown_epoch
        if stamp != self._minimap_stamp:
            self._minimap_stamp = stamp
            self.minimap.set_points((QPointF(*pos), self._node_kind[i]) for i, pos in enumerate(self._p)
                                    if pos is not None and self._node_host[i] < 0 and i not in self._decks.deck_of)
        scale, origin = self._camera()
        view = QRectF((QPointF(0, 0) - origin) / scale, QSizeF(self.width() / scale, self.height() / scale))
        self.minimap.set_view(view)

    def _minimap_jump(self, world):
        if self._free:
            self._release_picture()
            self._entering = None
            self._free_wheel.stop()
            self._flight.stop()
            self._decks.release_aim()
            self._centre = self._bounded_centre(world)
            self._repaint()

    def _restore_current(self, *_):
        if self.owner.presenting:
            try:
                self.owner.restore_user_view(self.owner.revision)
            except ValueError:
                self._status(self.tr("Карта изменилась. Повторите действие."))

    # --- painting ---------------------------------------------------------

    def _positions(self) -> list:
        """World centres aligned with ``self._refs``; markup rides on its frame."""
        p, goals, hosts = self._p, self._target_list, self._node_host
        out = list(p)
        for i, host in enumerate(hosts):
            if host >= 0:
                if p[host] is not None and goals[i] is not None and goals[host] is not None:
                    out[i] = (p[host][0] + goals[i][0] - goals[host][0], p[host][1] + goals[i][1] - goals[host][1])
                else:
                    out[i] = goals[i]
        return out

    def _spawn_alpha(self, i, now) -> float:
        born = self._born[i] if i < len(self._born) else 0.0
        return 1.0 if not born or now >= born + 0.22 else max(0.0, (now - born) / 0.22)

    def _geometry(self, camera: tuple[float, QPointF] | None = None):
        """Screen rectangles of nodes and points of hosted markup, by node index.

        Computed once per camera and animation step; the overlay reuses it.
        """
        return finish(self._projection_steps(camera))

    def _projection_steps(self, camera=None):
        scale, origin = camera or self._camera()
        stamp = (scale, origin.x(), origin.y(), self._tick, self.depth_mode, self.width(), self.height(),
                 self._geometry_epoch, self._shown_epoch, self._aimed, self._decks.stamp())
        if self.drawing.geometry_cache is not None and self.drawing.geometry_cache[0] == stamp:
            return self.drawing.geometry_cache[1]
        ox, oy = origin.x(), origin.y()
        # A world-space vanishing point makes the perspective translate
        # exactly like the cached crop, including on the next small zoom.
        current = self._ix.get(self._cur, -1)
        if self._free and not self._whole and self.depth_mode == "perspective":
            pivot = self._p[current] if current >= 0 else None
            vx, vy = (ox + pivot[0] * scale, oy + pivot[1] * scale) if pivot else (ox, oy)
        else:
            vx, vy = self.width() / 2, self.height() / 2
        near = {current, *self._columns.get(current, ())}   # the open frame and the CV under it
        mode = self.depth_mode
        positions = self._p
        count = len(self._refs)
        if not self._titles or self._title_width != self.width():
            self._title_width = self.width()
            metrics = self.fontMetrics()
            self._titles = [title_line(metrics, self._label(ref), self.width()) for ref in self._refs]
            self._title_sizes = [(size.width(), size.height()) for _, size in self._titles]
        rects = [None] * count
        depths = [0.0] * count
        hosts, sizes, kinds, node_depth = self._node_host, self._node_size, self._node_kind, self._node_depth
        for i in range(count):
            if i % 256 == 0:
                yield
            pos = positions[i]
            if pos is None or hosts[i] >= 0 or not self._shown_node[i]:
                continue
            w, h = sizes[i]
            x, y = ox + pos[0] * scale, oy + pos[1] * scale
            if self._whole or i in near:
                depth, factor = 0.0, 1.0
            else:
                depth = node_depth[i]
                factor = depth_factor(depth, mode)
                if mode == "perspective" and depth > 0:
                    pull = 0.55 + 0.45 * factor
                    x, y = vx + (x - vx) * pull, vy + (y - vy) * pull
            width, height = w * scale * factor, h * scale * factor
            if kinds[i] != "frame":
                width, height = self._title_sizes[i]
            rects[i] = QRectF(x - width / 2, y - height / 2, width, height)
            depths[i] = depth
        if self._decks.active:
            self._decks.place(rects, scale)
        else:
            self._part_columns(rects, positions)
            self._compress_piles(rects)
            yield from self._spread_chip_clouds(rects, scale)
        # Markup is rooted in the displayed card, including while a deck fans out.
        # A folded deck routes all links to its cover and has no individual handles.
        folded = {host for host, deck in self._decks.deck_of.items() if not self.drawing.pile_spread.get(deck)}
        points = MarkerPoints(rects, self._marker_positions, folded)
        result = (rects, depths, points)
        self.drawing.aimed = self._aimed
        self.drawing.geometry_cache = (stamp, result)
        self.drawing.picture_indices = None
        return result

    def _part_columns(self, rects, positions):
        """Names keep their size on screen, so seen from far the CV of a frame is listed line by line.

        A list that meets the one of a frame nearer to the centre goes on below it. When that is
        too far from its frame it stays there, and names without room become dots. On the whole map
        hundreds of lists would push one another down: they stay in place, as dots when seen from far.
        """
        if self._whole:
            return
        listed = []
        for frame, nodes in self._columns.items():
            # One the user has put elsewhere is not a part of the list.
            own = [] if rects[frame] is None else [
                rects[i] for i in nodes if rects[i] is not None and positions[i][1] > positions[frame][1]
                and abs(positions[i][0] - positions[frame][0]) <= 0.5]
            if not own:
                continue
            free = rects[frame].bottom() + 5 + self._titles[frame][1].height()
            for line in own:
                line.moveTop(max(free, line.top()))
                free = line.bottom() + 2
            reach = len(LIST_ROWS) * (own[0].height() + 2)
            room = united(own).adjusted(0, 0, 0, reach)
            near = [other for other in listed if other.intersects(room)]
            down = 0.0
            while down <= reach:
                met = next((other.bottom() + 2 - line.top() - down for line in own for other in near
                            if other.intersects(line.translated(0, down))), None)
                if met is None:
                    for line in own:
                        line.translate(0, down)
                    listed += own
                    break
                down += met

    PILE_NAMED = 0.65   # how far a pile is open when its pictures get names, markup and CV
    # A pile opens between these card widths (px): a stack below, a cloud above.
    PILE_CLOSED, PILE_OPEN = 46.0, 150.0
    # Around the chosen centre: its frames are what one came to see, also when the whole map is in view.
    CENTRE_CLOSED, CENTRE_OPEN = 16.0, 24.0

    def _around_centre(self, hub: int) -> bool:
        return self._refs[hub] == self._focus and self._node_kind[hub] != "frame"

    def _compress_piles(self, rects):
        """Fold each pile towards a stack by how much room its cloud has on screen.

        Room is the size of the pictures (zoom) and the distance to the nearest
        other pile: a crowded cloud stays a stack, a free one spreads out.
        """
        self.drawing.pile_spread, self.drawing.pile_turn = {}, {}
        self.drawing.crowded = set()
        centres = {hub: rects[hub].center() for hub in self._piles if rects[hub] is not None}
        coords = np.array([point.toTuple() for point in centres.values()]).reshape(-1, 2)
        gaps = _gaps(*coords.T)
        np.fill_diagonal(gaps, np.inf)
        nearest_pile = dict(zip(centres, gaps.min(axis=1, initial=np.inf).tolist()))
        self._fold_piles(rects, self._piles, nearest_pile, self.drawing)

    def _fold_piles(self, rects, piles, nearest_pile, drawing):
        for hub, members in piles.items():
            if hub not in nearest_pile:
                continue
            shown = [m for m in members if rects[m] is not None]
            if not shown:
                continue
            centre = rects[hub].center()
            reach = max(((rects[m].center() - centre).manhattanLength() * 0.75 + rects[m].width() / 2) for m in shown)
            card = sum(rects[m].width() for m in shown) / len(shown)
            closed, opened = self.PILE_CLOSED, self.PILE_OPEN
            room = max(0.0, min(1.0, nearest_pile[hub] / (2.2 * max(reach, 1.0))))
            if self._around_centre(hub):
                closed, opened, room = self.CENTRE_CLOSED, self.CENTRE_OPEN, 1.0
            spread = min(1.0, max(0.0, (card - closed) / (opened - closed)))
            if room <= spread:
                drawing.crowded.add(hub)
            spread = min(spread, room)
            spread = spread * spread * (3 - 2 * spread)  # smoothstep: settles at both ends
            drawing.pile_spread[hub] = spread
            if spread >= 0.999:
                continue
            hub_rect = rects[hub]
            if self._node_kind[hub] == "frame":
                # Beside a frame, towards its cloud, so the stack never covers the picture.
                middle = sum((rects[m].center() for m in shown), QPointF()) / len(shown)
                direction = middle - centre
                length = (direction.x() ** 2 + direction.y() ** 2) ** 0.5 or 1.0
                anchor = centre + direction / length * (0.5 * (hub_rect.width() ** 2 + hub_rect.height() ** 2) ** 0.5 + 40)
            else:
                anchor = centre
            if self._seen.get(self._refs[shown[0]]) and not self._whole:
                # A viewed frame lies on top: the folded pile sits where that picture will be
                # when it spreads, so zooming on the pile keeps it under the pointer.
                anchor = rects[shown[0]].center()
            stack_width = min(64.0, card)
            for k, member in enumerate(shown):
                full = rects[member]
                aspect = full.height() / full.width() if full.width() else 0.56
                step = min(k, 4) * 4.0
                stacked = QRectF(anchor.x() - stack_width / 2 + step, anchor.y() - stack_width * aspect / 2 - step,
                                 stack_width, stack_width * aspect)
                rects[member] = QRectF(
                    stacked.left() + (full.left() - stacked.left()) * spread,
                    stacked.top() + (full.top() - stacked.top()) * spread,
                    stacked.width() + (full.width() - stacked.width()) * spread,
                    stacked.height() + (full.height() - stacked.height()) * spread)
                drawing.pile_turn[member] = (TURNS[k % len(TURNS)] * (1 - spread), 1.0 if k < 5 else spread)
                for i in self._columns.get(member, ()):   # its CV goes along and is put away with the pile
                    if rects[i] is not None:
                        rects[i] = (rects[i].translated(rects[member].center() - full.center())
                                    if spread >= self.PILE_NAMED else None)
            if self._node_kind[hub] != "frame":
                # The name of the pile sits under the stack until it spreads out.
                below = anchor + QPointF(0, stack_width * 0.45 + hub_rect.height() / 2 + 6)
                target = below + (centre - below) * spread
                rects[hub] = QRectF(target.x() - hub_rect.width() / 2, target.y() - hub_rect.height() / 2,
                                    hub_rect.width(), hub_rect.height())

    CLOUD_CLOSED, CLOUD_OPEN = 30.0, 120.0   # thumbnail width (px) of a folded and an open cloud
    # Frame width (px) from which a node shows the pile of its pictures: low enough that the
    # whole-graph overview is pictures, not a field of names.
    CHIP_PICTURES = 20.0
    WHOLE_PICTURES = 8.0   # the overview of the whole map is made of small pictures, not of dots
    WHOLE_DETAILS = 60.0   # and from this one the names of CV and the links inside a part of the project

    def _nearest_clouds(self, rects, hubs, scale):
        """Keep only the minima. The temporary matrix is at most 32 rows.

        On the rigid whole map distances scale with the camera. Piles,
        deck fans and neighbourhood columns instead need projected centres.
        """
        rigid = self._whole and not self._piles and not self._decks.active
        key = self._geometry_epoch, self._shown_epoch, self._tick, tuple(hubs)
        if rigid and self._cloud_distances is not None and self._cloud_distances[0] == key:
            return dict(zip(hubs, (self._cloud_distances[1] * scale).tolist()))
        indices = [i for i, rect in enumerate(rects) if rect is not None]
        place = {i: n for n, i in enumerate(indices)}
        centres = [self._p[i] if rigid else rects[i].center().toTuple() for i in indices]
        x, y = np.asarray(centres).T
        nearest = np.empty(len(hubs))
        reusable = rigid
        for start in range(0, len(hubs), 32):
            yield
            rows = [place[i] for i in hubs[start:start + 32]]
            gaps = _gaps(x, y, rows)
            # A nonzero world gap smaller than the screen tolerance can
            # cross the threshold on another turn. Do not cache that case.
            if rigid and ((gaps > 0) & (gaps < 1e-6)).any():
                reusable = False
            gaps[gaps < (1e-6 / scale if rigid else 1e-6)] = np.inf
            nearest[start:start + len(rows)] = gaps.min(axis=1)
        if reusable:
            self._cloud_distances = key, nearest
        return dict(zip(hubs, (nearest * scale if rigid else nearest).tolist()))

    def _spread_chip_clouds(self, rects, scale):
        """Pictures of a node above its name: a pile far away, a cloud closer, readable pictures near.

        The cloud opens with the zoom and as far as the neighbours leave room. Pictures that would
        still cover a frame at work size or those of a node nearer to the centre stay out (alpha 0).
        """
        self.drawing.chip_cells = {}
        current, least = self._ix.get(self._cur, -1), self.PILE_OPEN if self._free or self._whole else 60.0
        self.drawing.large = {i for i, kind in enumerate(self._node_kind) if kind == "frame" and rects[i] is not None
                       and (rects[i].width() >= least or i == current and not self._free)}
        hubs = [i for i in self._chip_images if rects[i] is not None and i not in self._piles]
        if not hubs:
            return
        # A closed cloud cannot spread however much space it has. Its only
        # distance query is for the hub actually clicked (see _cloud_crowded).
        thumb_scale = self.appearance.thumb_scale
        nominal = 0.42 * scale * thumb_scale
        closed = self._whole and nominal <= self.CLOUD_CLOSED
        if closed:
            width = min(46.0, max(26.0, nominal * 1.6)) * thumb_scale
            key = width, self._shown_epoch, self._picture_epoch
            if self._folded_key != key:
                self._folded_key = key
                self._folded_cells.clear()
        else:
            distances = yield from self._nearest_clouds(rects, hubs, scale)
        obstacles = OccupiedRows(rects[i] for i in self.drawing.large)
        aimed_hub, aimed = self._aimed or (None, None)
        pane_area = self.width() * self.height()
        for n, i in enumerate(sorted(hubs, key=lambda i: (self._node_depth[i], i))):
            if n % 24 == 0:
                yield
            name = rects[i]
            x, y = name.center().x(), name.top() - 8
            if closed:
                spread = 0.0
                if i not in self._folded_cells:
                    self._folded_cells[i] = self._cloud_cells(i, 0, 0, width, spread)
                images, template = self._folded_cells[i]
                cells = [(card.translated(x, y), turn, alpha) for card, turn, alpha in template]
            else:
                width, spread, crowded = self._cloud_extent(i, nominal, distances[i])
                if crowded:
                    self.drawing.crowded.add(i)
                images, cells = self._cloud_cells(i, x, y, width, spread)
            if not cells:
                continue
            under = images.index(aimed) if self._refs[i] == aimed_hub and aimed in images[:len(cells)] else -1
            if len(cells) == 1:
                card, turn, alpha = cells[0]
                if under == 0 or not obstacles.overlaps(*card.getCoords()):
                    obstacles.add(card)
                else:
                    alpha = 0.0
                self.drawing.chip_cells[i] = spread, [(card, images[0], turn, alpha)]
                continue
            cards = [card for card, _, _ in cells]
            kept = fitting(cards, pane_area, obstacles, under)
            self.drawing.chip_cells[i] = spread, [(card, images[k], turn, alpha if k in kept else 0.0)
                                           for k, (card, turn, alpha) in enumerate(cells)]
            for k in kept:
                obstacles.add(cards[k])

    def _cloud_extent(self, i, nominal, distance):
        thumb = nominal * depth_factor(self._node_depth[i], self.depth_mode)
        spread = min(1.0, max(0.0, (thumb - self.CLOUD_CLOSED) / (self.CLOUD_OPEN - self.CLOUD_CLOSED)))
        room = max(0.0, min(1.0, distance / max(1.0, 2.4 * thumb) - 0.2))
        crowded = room <= spread
        spread = min(spread, room)
        spread = spread * spread * (3 - 2 * spread)
        folded = min(46.0, max(26.0, thumb * 1.6)) * self.appearance.thumb_scale
        return folded + (max(folded, thumb) - folded) * spread, spread, crowded

    def _cloud_cells(self, i, x, y, width, spread):
        images = [ref for ref in self._chip_images[i] if self._shown_node[self._ix[ref]]]
        if not spread:
            images = images[:4]
        aspects = [self._preview_aspect(self._clip_covers.get(ref, ref)) for ref in images]
        return images, picture_cells(x, y, width, aspects, spread)

    def _cloud_crowded(self, i):
        if i in self.drawing.crowded:
            return True
        if not self._whole or self.drawing.geometry_cache is None:
            return False
        stamp, (rects, _, _) = self.drawing.geometry_cache
        nominal = 0.42 * stamp[0] * self.appearance.thumb_scale
        if nominal > self.CLOUD_CLOSED or self._node_depth[i]:
            return False
        centre = rects[i].center()
        limit = max(1.0, 2.4 * nominal) * 0.2
        return any(1e-6 <= (rect.center() - centre).manhattanLength() * 0.75 <= limit
                   for rect in rects if rect is not None)

    def _content_key(self):
        """Everything except the camera that changes the picture of the map."""
        # In free view a hover never invalidates the raster under the pointer.
        # A neighbourhood updates its highlights in the back buffer.
        over = None if self._whole else (self._selected, self._chosen,
                                        None if self._free else (self._hover, self._hover_links),
                                        self._drag is not None and self._drag[0] != "pan")
        return (self._geometry_epoch, self._tick, self._shown_epoch, self.depth_mode, over,
                self._focus, self._cur, self._free, self.owner.presenting, self.owner.proposals,
                self.owner.pending_source, self.width(), self.height(), self.devicePixelRatioF(),
                self.appearance, id(self._palette))

    def _accents(self) -> tuple:
        return self._hover, self._selected, self._hover_links, self._chosen

    def _positions_changed(self, key):
        """Only coordinates changed. The old frame and its hits still describe the same nodes."""
        if not (self._whole and self._free and not self._decks.active and self._cache is not None
                and not self._physics.isActive()):
            return False
        old = self._cache[0]
        return old[0] != key[0] and old[1:] == key[1:]

    def _moving(self) -> bool:
        return (self._detail_timer.isActive() or self._camera_or_nodes_moving()
                or self._sheet_job is not None or self._reveal.isActive() or self._zoom_rest.isActive()
                or self._accent_links is not None and self._accent_links.steps is not None)

    def _camera_or_nodes_moving(self) -> bool:
        """Motion itself, without the detail fades it causes (those would feed back into it)."""
        return (self._physics.isActive() or self._free_wheel.running or self._decks.moving
                or (not self._free and self._view_transform.smooth_wheel.running)
                or self._flight.state() == QVariantAnimation.State.Running
                or self._slider.state() == QVariantAnimation.State.Running)

    def paintEvent(self, event):
        started = perf_counter()
        self.paints += 1
        painter = QPainter(self)
        try:
            self._paint_map(painter, event.region())
        except Exception as error:
            self.paint_failed(error)
        finally:
            painter.end()
        self.paint_ms = (perf_counter() - started) * 1000

    def paint_failed(self, error: Exception):
        """Log a drawing error once: repaints repeat the same one many times a second."""
        trace = error.__traceback__
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        key = (type(error), trace.tb_frame.f_code.co_name, trace.tb_lineno) if trace is not None else type(error)
        if key not in self._paint_errors:
            self._paint_errors.add(key)
            logger.error("Canvas project map drawing failed", exc_info=error)

    def _render_on(self, pixmap, sheet: QRectF | None = None) -> bool:
        """Draw the map on ``pixmap``, which shows ``sheet`` or the pane; False if it is incomplete.

        A pixmap destroyed with its painter still active takes the whole process down,
        so the painter is ended whatever happens and an error keeps what is drawn so far.
        """
        painter = QPainter(pixmap)
        try:
            if sheet is not None:
                painter.translate(-sheet.topLeft())
            finish(self._render_steps(painter, sheet))
        except Exception as error:
            self.paint_failed(error)
            return False
        finally:
            painter.end()
        return True

    def _paint_map(self, painter, region):
        """Pan a cached picture. Zoom always uses the current layout and screen-size titles."""
        self._cur = self.owner.current
        scale, origin = self._camera()
        key = self._content_key()
        if not self._free and self._covered_by_image(region):
            return
        if self._free:
            # A shifted or shrunk picture leaves margins, and the Canvas image lies under this widget.
            painter.fillRect(self.rect(), self.palette().mid())
        painter.setOpacity(self._alpha())
        if self._whole or self._free:
            self._paint_sheet(painter, key, scale, origin)
            return
        cache = self._cache
        offset = QPointF()
        moving = self._moving()
        # A wheel gesture over a still scene: stretch the last picture between redraws.
        wheel = self._view_transform.smooth_wheel.running and not self._physics.isActive()
        ratio = scale / cache[1] if cache is not None and cache[1] else 0.0
        if (cache is not None and not moving and cache[0] == key and cache[1] == scale
                and (origin - cache[2]).manhattanLength() <= max(self.width(), self.height()) / 6):
            offset = origin - cache[2]
            painter.drawPixmap(offset, cache[3])
            camera = (scale, origin.x(), origin.y())
            if camera != self._last_camera:
                self._rerender.start()
                self._last_camera = camera
        elif wheel and cache is not None and cache[0] == key and self.WHEEL_STRETCH[0] <= ratio <= self.WHEEL_STRETCH[1]:
            # Measured on a real project: a full overview frame took 36-50 ms, a stretched
            # picture about 1 ms. The picture is redrawn crisp when the turn ends
            # (_wheel_settled) or when a run of notches leaves the stretch range.
            target = QRectF(origin - cache[2] * ratio, QSizeF(self.size()) * ratio)
            painter.drawPixmap(target, cache[3], QRectF(cache[3].rect()))
            return
        elif moving and not wheel and painter.opacity() == 1.0:
            self._cache = None
            finish(self._render_steps(painter))
        else:
            # Apply the bound map's opacity to the composited layer, including during zoom.
            ratio = self.devicePixelRatioF()
            pixmap = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.GlobalColor.transparent)
            complete = self._render_on(pixmap)
            painter.drawPixmap(0, 0, pixmap)
            self._cache = (key, scale, QPointF(origin), pixmap) if complete else None
            self._last_camera = (scale, origin.x(), origin.y())
        self._paint_signals(painter, offset)
        self._paint_drag(painter)

    SHEET_MARGIN = 0.5   # of the pane, drawn past each of its edges
    ZOOM_MARGIN = 0.025   # first sharp picture when there is no prepared level
    SHEET_BORDER = 200   # px around the outermost cards for names and lists of CV

    def _sheet(self, scale: float, origin: QPointF, margin: float, lead=QPointF()) -> QRectF:
        """The area to draw on the pane: ``margin`` past its edges, as far as there is a map."""
        pane = QRectF(self.rect()).translated(lead)
        bounds, border = self._scene_bounds(), self.SHEET_BORDER
        there = QRectF(origin + bounds.topLeft() * scale, bounds.size() * scale).adjusted(-border, -border, border, border)
        dx, dy = margin * pane.width(), margin * pane.height()
        return QRectF((there & pane.adjusted(-dx, -dy, dx, dy)).toAlignedRect())

    def _cancel_sheet(self):
        self._sheet_timer.stop()
        if self._sheet_job is not None:
            self._sheet_job.close()
            self._sheet_job = None

    REVEAL_SECONDS = 0.14
    REFINE_SECONDS = 0.04
    REFINE_DEADLINE = 0.06   # measured from the last animated wheel frame
    PREPARE_REMAINING_MS = 145

    def _reveal_step(self):
        # A hidden or minimised window may not receive paint events.
        if self._previous_sheet is None or perf_counter() - self._previous_sheet[1] >= self._previous_sheet[2]:
            self._previous_sheet = None
            self._reveal.stop()
        self.update()

    def _reset_sheets(self, *, keep_key=None):
        self._cancel_sheet()
        self._clear_accents()
        self._dropped = ()
        self._neighbours.clear(keep_key=keep_key)
        self._reveal.stop()
        self._zoom_finished_at = None
        self._previous_sheet = self._silhouettes = None
        self._refine = self._fresh_pictures = False

    def _remember_level(self, key):
        if (self._whole and self._free and not self._decks.active and self._cache is not None
                and self._cache[0] == key and self.drawing.picture_epoch == self._picture_epoch):
            self._neighbours.remember(self._cache, self.drawing)

    def _start_wheel_sheet(self, key, scale):
        wheel = self._free_wheel
        # A distant target is usually superseded within 50–70 ms. The two
        # adjacent levels can make progress even across a run of reversals.
        if (self._continued_turn and wheel.remaining_ms > self.PREPARE_REMAINING_MS
                and wheel.target not in self._neighbours.adjacent(self._cache[1])):
            return
        if self._decks.active:
            pivot = wheel.anchor - QPointF(self.width() / 2, self.height() / 2)
            centre = self._bounded_centre(self._centre + pivot * (1 / scale - 1 / wheel.target))
        else:
            centre = self._zoom_centre(wheel.target, wheel.anchor)
        self._start_sheet(key, wheel.target, self._origin(centre, wheel.target))

    def _neighbour_origin(self, scale):
        """Bias idle prefetch towards the last wheel position, retaining the centre."""
        origin = self._origin(self._centre, scale)
        if self._zoom_pivot is None:
            return origin
        pivot = self._zoom_pivot - QPointF(self.width() / 2, self.height() / 2)
        shift = pivot * (1 - scale / self._scale)
        x, y = self.width() * 0.24, self.height() * 0.24
        return origin + QPointF(max(-x, min(shift.x(), x)), max(-y, min(shift.y(), y)))

    def _start_sheet(self, key, scale, origin):
        """Start ahead of the edge. A continuing pan can use this work at a different origin."""
        if self._sheet_job is not None:
            return
        changed = self._cache[0] != key
        zoom = self._whole and not self._decks.active and (changed or self._cache[1] != scale)
        if changed:
            # The front image can lag behind several turns. Jobs already
            # started for the requested revision still belong to that revision.
            self._neighbours.clear(keep_key=key)
        if zoom:
            self._sheet_job = self._neighbours.take(key, scale, origin)
            if self._sheet_job is not None:
                self._sheet_timer.start(0)
                return
        # Bias the spare space in the direction of travel, retaining enough
        # on the trailing side for a reversal. The raster never grows.
        lead = self._pan_lead if self._drag == ("pan",) and not zoom else QPointF()
        # Do not make a new zoom wait for four panes of ink. Titles and
        # endpoints are still arranged globally. A pan restores the full lead.
        margin = self.ZOOM_MARGIN if zoom else self.SHEET_MARGIN
        if not zoom and self._cache[1] != scale:
            # Leave extra room for deck centring and for partial-map panning.
            margin = self.SHEET_MARGIN / 2
        sheet = self._sheet(scale, origin, margin, lead)
        if sheet.isEmpty():
            return
        # At the same zoom the whole map translates rigidly. Keep the original
        # coordinate system and move the crop instead of projecting every node.
        cache = self._cache
        pan = not changed and cache[1] == scale and self.drawing.geometry_cache is not None
        if pan:
            sheet.translate(cache[2] - origin)
            origin = cache[2]
        self._sheet_job = SheetJob.start(self, key, scale, origin, sheet, placement=self.drawing if pan else None,
                                         reveal=not pan or self._fresh_pictures)
        if pan:
            self._sheet_job.drawing.viewport = QRectF(self.rect()).translated(origin - self._origin(self._centre, scale))
        self._fresh_pictures = False
        self._sheet_timer.start(0)

    def _paint_batch(self, job, budget=0.005):
        """Between batches the displayed picture owns all input and overlay geometry."""
        previous, accents = self.drawing, self._accents()
        self.drawing = job.drawing
        self._decks.still = True
        if self._whole:
            self._hover, self._selected, self._hover_links, self._chosen = None, None, (), ()
        else:
            self._hover, self._hover_links = job.drawing.hover
        try:
            return job.advance(budget)
        finally:
            self.drawing = previous
            self._hover, self._selected, self._hover_links, self._chosen = accents
            self._decks.still = False

    def _advance_sheet(self):
        job = self._sheet_job
        if job is None:
            return
        wheel = self._free_wheel
        if (not self.isVisible() or not self._free or job.key != self._content_key()
                or job.scale != (wheel.target if wheel.running else self._scale) or self._physics.isActive()):
            self._cancel_sheet()
            self.update()
            return
        try:
            # Reserve half a frame for input and the animation. A cold
            # foreground zoom can use the other half rather than queueing
            # dozens of short timers behind every application repaint.
            zoom = (self._whole and (wheel.running or self._refine)
                    and (not self._continued_turn or wheel.remaining_ms <= self.PREPARE_REMAINING_MS))
            complete = self._paint_batch(job, 0.007 if zoom else 0.005)
        except Exception as error:
            self.paint_failed(error)
            self._cancel_sheet()
            return
        if job.drawing.picture_indices is not None and self._pending_open is not None:
            # Enter an image as soon as its projection is known. There is no
            # reason to wait for labels and links on a map we are leaving.
            self._finish_approach(job.drawing)
            if self._sheet_job is not job:
                return
        if not complete:
            self._sheet_timer.start(0)
            return
        if wheel.running:
            # Keep the old hit regions through the last animated frame.
            # The wheel's finished signal schedules publication.
            return
        self._cancel_sheet()
        # Never replace a useful image by a crop that has already scrolled away.
        origin = self._camera()[1]
        offset = job.origin - origin
        view = QRectF(self.rect()).translated(offset)
        if not job.sheet.intersects(view):
            self.update()
            return
        # The same zoom usually adds only off-screen pixels. Avoid blending
        # two screenfuls when everything in the pane is already sharp.
        old = self._cache
        old_target = self._sheet_target(old, job.scale, job.origin)
        if (old[:2] == (job.key, job.scale) and self.drawing.picture_epoch == job.drawing.picture_epoch
                and (self._whole or self.drawing.hover == job.drawing.hover)):
            # An old pan may finish after a reversal. Never trade away useful
            # pixels for fewer of the same version. The next paint retries
            # only if the current viewport still needs more coverage.
            needed = self._sheet(job.scale, origin, 0).translated(offset)
            before, after = needed & old_target, needed & job.sheet
            if before.width() * before.height() > after.width() * after.height() + 1:
                self.update()
                return
        # Empty margins beyond the map do not need fading on every hover.
        uncovered = not old_target.adjusted(-1, -1, 1, 1).contains(view.intersected(job.sheet))
        reveal = job.reveal or uncovered
        refine = old[:2] != (job.key, job.scale)
        duration = self.REFINE_SECONDS if refine else self.REVEAL_SECONDS
        if refine and self._zoom_finished_at is not None:
            # Count the transition from the final wheel frame. A late raster
            # should not spend another full fade behind the stretched one.
            duration = min(duration, self.REFINE_DEADLINE - (perf_counter() - self._zoom_finished_at))
            reveal = reveal and duration >= self._reveal.interval() / 1000
            self._zoom_finished_at = None
        self._previous_sheet = (old, perf_counter(), duration) if reveal else None
        if old[1] != job.scale:
            self._remember_level(job.key)
        self._cache = job.key, job.scale, job.origin, job.pixmap, job.sheet
        self.drawing = job.drawing
        self._last_camera = job.scale, origin.x(), origin.y()
        self.renders += 1
        self.render_ms = job.work * 1000
        self._refine = False
        if reveal:
            self._reveal.start()
        else:
            self._reveal.stop()
        self._publish_viewport(view)
        self._repaint()

    @staticmethod
    def _sheet_target(cache, scale, origin):
        ratio = scale / cache[1]
        sheet = cache[4]
        return QRectF(origin + (sheet.topLeft() - cache[2]) * ratio, sheet.size() * ratio)

    def _paint_sheet(self, painter, key, scale: float, origin: QPointF):
        """Keep the old raster under the pointer until its sharper replacement is ready."""
        cache = self._cache
        dragged = self._whole and self._drag is not None and self._drag[0] == "move"
        if dragged and cache is not None:
            key = cache[0]
        turning = (self._free_wheel.running or self._zoom_rest.isActive()
                   or not self._free and self._view_transform.smooth_wheel.running
                   or self._flight.state() == QVariantAnimation.State.Running)
        changed = self._positions_changed(key)
        valid = cache is not None and (cache[0] == key or changed)
        still = valid and not changed and abs(scale / cache[1] - 1) < 1e-9
        target = self._sheet_target(cache, scale, origin) if valid else QRectF()
        # Live scene edits and animated neighbourhood details must be immediately
        # visible. A pan, wheel or thumbnail refresh can prepare a replacement.
        manual_scale = not still and not turning and not changed and not (self._free and self._refine)
        uncovered_canvas = not self._free and not target.adjusted(-1, -1, 1, 1).contains(self._sheet(scale, origin, 0))
        if not valid or self._detail_timer.isActive() or manual_scale or uncovered_canvas:
            self._cancel_sheet()
            self._neighbours.clear(keep_key=key)
            if manual_scale and valid and self._whole and not self._decks.active and self._free:
                self._remember_level(key)
                self.drawing = MapDrawing()
            self._previous_sheet = None
            self._reveal.stop()
            target = self._draw_sheet(key, scale, origin)
            cache, still = self._cache, True
            if self._pending_open is not None:
                QTimer.singleShot(0, self, self._finish_approach)
        if cache is None:
            return
        wheel = self._free_wheel
        if self._sheet_job is not None and self._sheet_job.scale != (wheel.target if wheel.running else scale):
            self._cancel_sheet()
        if (self._free and wheel.running and self._sheet_job is None and not self._physics.isActive()
                and (changed or wheel.target != cache[1]) and (self._whole or wheel.remaining_ms <= 115)):
            # Work towards the end of the notch while the cached picture moves.
            # Deck centring can shift the final crop inside the padded raster.
            self._start_wheel_sheet(key, scale)
        elif self._free and not turning and not dragged:
            stationary = self._last_camera == (scale, origin.x(), origin.y())
            margin = 0 if stationary else self.SHEET_MARGIN / 2
            reach = self._sheet(scale, origin, margin)
            hover_changed = (not self._whole and self._drag is None
                             and self.drawing.hover != (self._hover, self._hover_links))
            if not still or self._fresh_pictures or hover_changed or (
                    not reach.isEmpty() and not target.adjusted(-1, -1, 1, 1).contains(reach)):
                self._start_sheet(key, scale, origin)
            elif self._sheet_job is None:
                self._refine = False
                if (self._whole and not self._decks.active and self._drag is None
                        and (self._previous_sheet is None or self._previous_sheet[0][1] == scale)):
                    self._neighbours.schedule()
        self._last_camera = scale, origin.x(), origin.y()
        opened = max((t for _, t in self._decks.open()), default=0.0)
        strength = painter.opacity()
        background = strength * (1 - self._decks.FADED * opened)
        painter.setOpacity(background)
        part = 1.0
        if self._previous_sheet is not None and not turning:
            old, since, duration = self._previous_sheet
            part = min(1.0, (perf_counter() - since) / duration)
        if self._free:
            uncovered = QRegion(self.rect()) - QRegion(target.toRect())
            if part < 1:
                uncovered |= QRegion(self.rect()) - QRegion(self._sheet_target(old, scale, origin).toRect())
            if not uncovered.isEmpty() and uncovered.intersects(self._sheet(scale, origin, 0).toRect()):
                stamp = self._geometry_epoch, self._tick, self._shown_epoch, cache[1], cache[2]
                if self._silhouettes is None or self._silhouettes[0] != stamp:
                    self._silhouettes = stamp, Silhouettes(self)
                self._silhouettes[1].paint(painter, uncovered, origin, scale, self._palette)
        if part < 1:
            painter.drawPixmap(self._sheet_target(old, scale, origin), old[3], QRectF(old[3].rect()))
            painter.setOpacity(background * _ease(part))
        painter.drawPixmap(target, cache[3], QRectF(cache[3].rect()))
        painter.setOpacity(strength)
        if opened and not dragged:
            self._decks.paint_open(painter)
        if changed and self._dropped and not turning and self._drag is None:
            # Keep the drop visible while the links and labels catch up.
            painter.save()
            self._paint_dragged(painter, self._dropped)
            painter.restore()
        if not still or turning or self._drag is not None:
            self._clear_accents()
        if not still or turning:
            return
        shift = origin - cache[2]
        if self._drag is None and part == 1 and self._sheet_job is None:
            self._paint_signals(painter, shift)
        if self._whole and self._drag != ("pan",):
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if dragged:
                self._paint_dragged(painter, self._drag[1])
            else:
                painter.translate(shift)
                self._paint_accents(painter, QRectF(self.rect()).translated(-shift))
            painter.restore()
        self._paint_drag(painter, shift)

    def _clear_accents(self):
        self._accent_timer.stop()
        entry, self._accent_links = self._accent_links, None
        if entry is not None and entry.steps is not None:
            entry.steps.close()
        self.drawing.accent_groups = []

    def _accent_key(self, area):
        return (self.drawing, self._cache[3].cacheKey(), self._accents(),
                self._decks.stamp(), self._decks.lying_open(), area)

    def _advance_accents(self):
        entry = self._accent_links
        if entry is None:
            return
        if (self._cache is None or self._drag or not self.isVisible() or self._camera_or_nodes_moving()
                or self._zoom_rest.isActive() or self._cache[0] != self._content_key()
                or entry.key != self._accent_key(QRectF(self.rect()).translated(self._cache[2] - self._camera()[1]))):
            self._clear_accents()
            return
        try:
            entry.advance()
        except Exception as error:
            self._clear_accents()
            self.paint_failed(error)
            return
        # A full window repaint per handful of strokes can cost more than
        # all the paths. Let input through between batches, coalesce paints.
        if entry.steps is not None:
            self._accent_timer.start(0)
        if entry.steps is None or perf_counter() - entry.presented >= 0.032:
            self.update()

    def _accent_paths(self, painter, area, focus, rows):
        _, points, anchors, visible = self.drawing.drawn
        args = dict(overlay=True, only=focus, also=self._hover_links, area=area,
                    chosen=rows, tucked=self._decks.tucked)
        if len(rows) < 16:
            self._clear_accents()
            self.drawing.accent_groups = self._paint_links(painter, anchors, points, visible, **args)
            return
        key = self._accent_key(area)
        entry = self._accent_links
        if entry is None or entry.key != key:
            self._clear_accents()
            entry = self._accent_links = AccentLinks(key, area, self.devicePixelRatioF())
            entry.steps = self._stroke_links(entry.painter, anchors, points, visible, hits=entry.hits, **args)
            entry.advance()
            if entry.steps is not None:
                self._accent_timer.start(0)
        painter.drawPixmap(area.topLeft(), entry.image)
        entry.presented = perf_counter()
        if len(self.drawing.accent_groups) != len(entry.hits):
            self.drawing.accent_groups = entry.hits.copy()

    def _paint_accents(self, painter, area: QRectF):
        """What is pointed at and what is selected, with its links, over the picture of the whole map."""
        self._paint_chosen(painter)
        opened = self._cur if self._free else None   # around the image Canvas shows it
        # An open deck is drawn with its own accents. The open frame has its border in a folded one.
        away = self._decks.lying_open()
        chosen = [ref for ref in dict.fromkeys((opened, self._selected, self._hover)) if ref in self._ix
                  and self._ix[ref] not in away and not (ref == opened and self._ix[ref] in self._decks.deck_of
                                                         and ref != self._hover)]
        if not (chosen or self._hover_links):
            self._clear_accents()
            return
        rects, points, _, visible = self.drawing.drawn
        focus = self._ix.get(self._hover or self._selected, -2)   # -1 stands for markup without a frame
        if focus >= 0 or self._hover_links:
            rows = self._incident.get(focus, ())
            if self._hover_links:
                pairs = (frozenset((link.source, link.target)) for link in self._hover_links)
                rows = sorted(set(rows).union(*(self._links_by_pair[pair] for pair in pairs)))
            if away:
                rows = [r for r in rows if not away.intersection(self._link_rows[r][-2:])]
            self._accent_paths(painter, area, focus, rows)
        else:
            self._clear_accents()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for _, cells in self.drawing.chip_cells.values() if self._selected or self._hover else ():
            for card, ref, turn, alpha in cells:
                if alpha > 0.5 and ref in (self._selected, self._hover):
                    self._outline(painter, card, turn, self._palette.highlight, 2.0)
        for ref in chosen:
            i = self._ix[ref]
            host = self._node_host[i]
            if ref in self.drawing.markers:
                self._paint_marker(painter, ref, points[i], rects[host], float(rects[host].width() >= 220))
            card = rects[i]
            if host >= 0 or card is None or not visible[i]:
                continue
            pictured = self.drawing.picture_alpha.get(ref, 0.0) > 0.5
            if i in self._decks.deck_of:
                if not pictured:
                    continue
                self._decks.paint_raised(painter, i, card)
            elif pictured and ref.kind == "frame":
                self._outline(painter, card, self.drawing.pile_turn.get(i, (0.0, 1.0))[0], *self._frame_border(ref))
            title = self.drawing.title_hits.get(ref)
            if title is None:   # it had no room for its name
                text, size = self._titles[i]
                title = QRectF(QPointF(), size)
                title.moveCenter(card.center())
                if pictured and (ref.kind == "frame" or i in self._decks.members):
                    title.translate(0, (card.height() + size.height()) / 2 + 5)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self._palette.window)
                painter.drawRoundedRect(title, 4, 4)
                self._draw_title(painter, title, text, self._title_color(ref))
            self._underline(painter, title)

    def _paint_chosen(self, painter):
        """The set of Ctrl and Shift, except in an open deck: that one is drawn with its own accents."""
        away = self._decks.lying_open() if self._chosen else ()
        for ref in self._chosen:
            if self._ix.get(ref) in away:
                continue
            card, host = self.drawing.cards.get(ref), self.drawing.cards.get(self._hosts.get(ref))
            if ref in self.drawing.markers and host is not None:
                self._outline_chosen(painter, self._marker_box(ref, self.drawing.markers[ref], host, 5.0))
            elif ref.kind == "frame" and card is not None and self.drawing.picture_alpha.get(ref, 0.0) > 0.5:
                self._outline_chosen(painter, card, 3.0, self.drawing.pile_turn.get(self._ix[ref], (0.0, 1.0))[0])
            elif ref in self.drawing.title_hits:
                self._outline_chosen(painter, self.drawing.title_hits[ref])
            elif ref in self.drawing.dots:
                dot = QRectF(0, 0, 4 * self.DOT, 4 * self.DOT)
                dot.moveCenter(self.drawing.dots[ref])
                self._outline_chosen(painter, dot)
        for _, cells in self.drawing.chip_cells.values() if self._chosen else ():
            for card, ref, turn, alpha in cells:
                if alpha > 0.5 and ref in self._chosen:
                    self._outline_chosen(painter, card, 2.0, turn)

    def _outline_chosen(self, painter, card: QRectF, width: float = 2.0, turn: float = 0.0):
        """A tint tells an object of the set from the open frame, which has a border only."""
        tint = QColor(self._palette.highlight)
        tint.setAlphaF(0.3)
        self._outline(painter, card, turn, self._palette.highlight, width, tint)

    @staticmethod
    def _outline(painter, card: QRectF, turn: float, color: QColor, width: float, fill=Qt.BrushStyle.NoBrush):
        painter.save()
        painter.translate(card.center())
        painter.rotate(turn)
        painter.setPen(QPen(color, width))
        painter.setBrush(fill)
        painter.drawRoundedRect(card.translated(-card.center()), min(4.0, card.height() / 6), min(4.0, card.height() / 6))
        painter.restore()

    def _paint_dragged(self, painter, moved):
        """The nodes under the pointer. The rest of the map is drawn anew when they are dropped."""
        if self._decks.active:
            rects, _, points = self._geometry()
        for ref in moved:
            i = self._ix[ref]
            if self._decks.active:
                card = rects[i]
            else:
                # A drag translates the displayed node. Reprojecting the
                # entire map here would also overwrite the front hit regions.
                card = self._screen_rect(ref) if self._node_host[i] < 0 else None
                if card is not None and ref.kind != "frame":
                    centre = card.center()
                    card.setSize(self._titles[i][1])
                    card.moveCenter(centre)
            if card is None or i in self._decks.deck_of:
                continue
            if i in self._decks.members:
                self._decks.paint(painter, i, rects, points, QRectF(self.rect()))
                continue
            if ref.kind == "frame":
                self._paint_frame(painter, ref, card, 0.0)
                continue
            painter.setPen(QPen(self._palette.highlight, 1.5))
            painter.setBrush(self._palette.window)
            painter.drawRoundedRect(card, 4, 4)
            self._draw_title(painter, card, self._titles[i][0], self._title_color(ref))

    def _draw_sheet(self, key, scale: float, origin: QPointF) -> QRectF:
        sheet = self._sheet(scale, origin, self.SHEET_MARGIN)
        if sheet.isEmpty():
            sheet = QRectF(self.rect())
        pixmap = sheet_pixmap(sheet, self.devicePixelRatioF())
        accents = self._accents()
        if self._whole:
            self._hover, self._selected, self._hover_links, self._chosen = None, None, (), ()
        self._decks.still = self._free
        try:
            complete = self._render_on(pixmap, sheet)
        finally:
            self._hover, self._selected, self._hover_links, self._chosen = accents
            self._decks.still = False
        self._cache = (key, scale, QPointF(origin), pixmap, sheet) if complete else None
        self._refine = self._fresh_pictures = False
        return sheet

    # Direction signals as chosen for the site's map: thin chevrons travelling
    # from source to target (mode 3, speed 0.25, density 0.9, intensity 0.25, width 3).
    SIGNAL_SPEED, SIGNAL_DENSITY, SIGNAL_INTENSITY, SIGNAL_WIDTH = 0.25, 0.9, 0.25, 3.0

    def _paint_signals(self, painter, offset):
        if not self.signals_enabled or not self.drawing.signals or self._alpha() <= 0:
            return
        spacing = 115.0 / self.SIGNAL_DENSITY
        phase = perf_counter() * 80.0 * self.SIGNAL_SPEED
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(offset)
        width = 0.8 * self.SIGNAL_WIDTH
        drawn = 0
        visible = QRectF(self.rect()).adjusted(-10, -10, 10, 10).translated(-offset)
        for row in self.drawing.signals:
            path, color, seed, length = row
            if not path.controlPointRect().intersects(visible):
                continue
            if length is None:
                length = row[3] = path.length()  # once per drawing of the map
            if length < 24:
                continue
            head = (phase + seed * spacing) % spacing
            while head < length and drawn < 2048:
                fade = min(1.0, min(head, length - head) / 10.0)
                # Approximate spacing along shallow curves without walking the
                # entire path for each chevron, including those off screen.
                t = head / length
                tip = path.pointAtPercent(t)
                if fade > 0 and visible.contains(tip):
                    angle = path.angleAtPercent(t) * pi / 180.0
                    ux, uy = cos(angle), -sin(angle)
                    tint = QColor(color)
                    tint.setAlphaF(min(1.0, self.SIGNAL_INTENSITY * 0.75 * fade))
                    painter.setPen(QPen(tint, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    back = QPointF(tip.x() - ux * 5.0, tip.y() - uy * 5.0)
                    normal = QPointF(-uy * 2.6, ux * 2.6)
                    painter.drawLine(back + normal, tip)
                    painter.drawLine(back - normal, tip)
                    drawn += 1
                head += spacing
        painter.restore()

    def _tick_signals(self):
        """Repaint for the moving signals only outside the image: the Canvas above keeps still."""
        if self._drag == ("pan",) or self._sheet_job is not None or self._free_wheel.running:
            return
        if not (self.isVisible() and self.signals_enabled and self.drawing.signals):
            self._signal_timer.stop()
            return
        region = QRegion(self.rect())
        if not self._free:
            region -= QRegion(self.view.geometry())
        self.update(region)

    def _overlay_bounds(self) -> QRectF:
        """Where the links over the image are now, through the picture's transform."""
        if self.drawing.overlay_camera is None:
            return QRectF(self.rect())
        if not self.drawing.overlay_paths:
            return QRectF()
        scale, origin = self._camera()
        _, old_scale, old_origin = self.drawing.overlay_camera
        factor = scale / old_scale
        shift = origin - old_origin * factor
        bounds = QRectF()
        for path, _, _ in self.drawing.overlay_paths:
            rect = path.controlPointRect()
            bounds = bounds.united(QRectF(rect.topLeft() * factor + shift, rect.size() * factor))
        return bounds

    def _covered_by_image(self, region) -> bool:
        """A repaint only under the Canvas image: the image hides the map there."""
        image = self.view.geometry()
        # QRect.contains(QRect) is containment; QRegion.contains(QRect) only means overlap.
        return not image.isEmpty() and image.contains(region.boundingRect()) and \
            self.owner.current is not None and self.view.isVisible()

    def _redraw(self):
        # A repaint at another camera invalidates the front crop. Only a
        # content change invalidates other completed scales of the same scene.
        key = self._content_key()
        if self._positions_changed(key):
            # Keep the old crop as a temporary backdrop. The next wheel
            # event can retarget the pending work before a single batch runs.
            self._reset_sheets(keep_key=key)
            self.update()
            return
        if self._whole and self._free and not self._decks.active:
            self._remember_level(key)
            self.drawing = MapDrawing()
        self._reset_sheets(keep_key=key)
        self._cache = None
        self.update()

    def _picture_order(self, order, depths):
        if self._decks.active:
            return self._decks.order(order)
        if not self._whole or self._piles:
            rank = {member: len(members) - k for members in self._piles.values() for k, member in enumerate(members)}
            pile_of = self._pile_of
            order.sort(key=lambda i: (-depths[pile_of.get(i, i)], i in rank, rank.get(i, 0)))
        return order

    def _picture_targets(self, order, rects, drawing):
        """Resolve photo/preview collisions from this projection, never from visited frames.

        A work-size frame wins over a preview. Further out, keep the stack and
        let a separate frame that would cover it recede to its name.
        """
        scale = self._camera()[0]
        least = self.WHOLE_PICTURES if self._whole else self.CHIP_PICTURES
        frames = [i for i in order if self._node_kind[i] == "frame"]
        targets = drawing.large.intersection(frames)
        occupied = []
        for i in order:
            if i not in drawing.chip_cells or scale * depth_factor(self._node_depth[i], self.depth_mode) < least:
                continue
            spread, cells = drawing.chip_cells[i]
            cards = [card for card, _, _, alpha in cells if alpha > 0.5]
            if cards:
                occupied.extend(cards if spread >= 0.5 or len(cards) == 1 else [united(cards)])
                targets.add(i)
        clouds = OccupiedRows(occupied)
        for i in frames:
            if i in targets:
                continue
            if i in self._pile_of:
                if rects[i].width() >= (least if self._around_centre(self._pile_of[i]) else 36):
                    targets.add(i)
            elif i in self._frame_clips and all(
                    scale * depth_factor(self._node_depth[clip], self.depth_mode) < least
                    for clip in self._frame_clips[i]):
                # The clip is already a title. Do not leave a larger visited frame floating above it.
                continue
            elif rects[i].width() >= least and not clouds.overlaps(*rects[i].getCoords()):
                targets.add(i)
        return targets, occupied

    def _picture_placements(self, rects):
        drawing = self.drawing
        for ref in drawing.draw_refs:
            i = self._ix[ref]
            if ref.kind == "frame":
                yield ref, rects[i]
            elif i in drawing.chip_cells:
                for box, picture, _, alpha in drawing.chip_cells[i][1]:
                    if alpha > 0.5:
                        yield self._clip_covers.get(picture, picture), box

    def _render_steps(self, painter, sheet: QRectF | None = None):
        """``sheet``: the area to draw, when it is not the pane.

        A neighbourhood is arranged from the nodes in sight. On the whole map names and pictures
        find their places among all nodes, and what lies outside the area is only not drawn.
        """
        started = perf_counter()
        whole = self._whole
        self.drawing.hover = self._hover, self._hover_links
        self.drawing.details.begin(started, still=whole or self.drawing.camera is not None)
        field = QRectF(self.rect()) if sheet is None else sheet
        rects, depths, points = yield from self._projection_steps()
        yield
        if not whole:
            area = field.adjusted(-60, -60, 60, 60)
        refs = self._refs
        shown_node = self._shown_node
        visible = [rect is not None and shown_node[i] and (whole or rect.intersects(area)) for i, rect in enumerate(rects)]
        for host, members in self._inside.items():
            if visible[host] and host not in points.folded:
                for i in members:
                    visible[i] = True
        decks = self._decks
        self.drawing.cards = {refs[i]: rects[i] for i in range(len(refs)) if visible[i] and rects[i] is not None
                       and (i not in decks.deck_of or self.drawing.pile_turn[i][1] > 0.5)}
        self.drawing.markers.clear()
        current = self._ix.get(self._cur, -1)
        order = self._picture_order([i for i in range(len(refs)) if visible[i] and rects[i] is not None], depths)
        yield
        opacity, pictures, titles, anchors = yield from self._arrange(
            rects, depths, points, visible, order, current, started)
        yield
        self.drawing.draw_refs = [refs[i] for i in order if self.drawing.picture_alpha.get(refs[i], 0.0) > 0.5]
        if self._thumbs.waiting and (self.drawing.camera is None or
                                    self._sheet_job is not None and self._sheet_job.drawing is self.drawing):
            viewport = self.drawing.viewport or QRectF(self.rect())
            self._thumbs.prioritize(self._picture_placements(rects), viewport, field)
        if whole:
            self.drawing.drawn = rects, points, anchors, visible
            padding = 10 if not decks.active and self._camera()[0] < self.WHOLE_DETAILS else 60
            area = field.adjusted(-padding, -padding, padding, padding)
            order = [i for i in order if (decks.active or i in pictures or i == current and not self._free)
                     and self._spans(i, rects[i]).intersects(area)]
            titles = [title for title in titles if title[1].intersects(area)]
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        palette = self._palette
        if self._free:
            painter.fillRect(field, self.palette().mid())
        yield
        # Halos are background tint and the costliest fill of a frame (gradients over large
        # ellipses): skipped while the camera or nodes move, back in the clean frame at rest.
        # No fade: a fade would keep the map "moving" and defeat the cached pan.
        if decks.active:
            yield from decks.paint_lights(painter, order, rects)
        elif self.appearance.halos and (self.drawing.camera is not None or not self._camera_or_nodes_moving()):
            yield from self._paint_clouds(painter, rects, visible, opacity, area)
        opened = decks.lying_open()   # its links go between the tray and the cards
        rows = self._overview_rows if whole and self._free else range(len(self._link_rows))
        if opened:
            rows = [r for r in rows if not opened.intersection(self._link_rows[r][-2:])]
        yield
        if whole and self._free and not opened and self._camera()[0] < self.WHOLE_DETAILS:
            yield from self._overview_links.paint(painter, self.drawing, anchors, area, self.appearance,
                                                  field=None if decks.active else field)
        else:
            if whole and self._free and not decks.active and len(rows) >= 96:
                rows = yield from self._overview_links.candidates(self.drawing, anchors, points, visible, area)
            yield from self._stroke_links(painter, anchors, points, visible, overlay=False, area=area, chosen=rows)
        self.drawing.picture_epoch = self._picture_epoch
        if whole and self._camera()[0] < self.WHOLE_DETAILS:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for n, i in enumerate(order):
            if n % 6 == 0:
                yield
            ref, rect = refs[i], rects[i]
            if i in decks.deck_of:
                continue   # drawn with its deck
            if i in decks.members:
                decks.paint(painter, i, rects, points, area)
                continue
            if i == current and not self._free:
                self._paint_current_outline(painter, rect)
                # Canvas draws the markup itself. The map only leads links to it.
                self.drawing.markers.update((refs[m], points[m]) for m in self._inside.get(i, ()) if visible[m])
                continue
            picture = self.drawing.picture_alpha.get(ref, 0.0)
            if picture <= 0.0:
                continue
            painter.save()
            painter.setOpacity(opacity[i] * picture)
            angle = self.drawing.pile_turn.get(i, (0.0, 1.0))[0]
            if angle:
                centre = rect.center()
                painter.translate(centre)
                painter.rotate(angle)
                painter.translate(-centre)
            if self._node_kind[i] == "frame":
                self._paint_frame(painter, ref, rect, depths[i])
                if decks.active:
                    decks.paint_pieces(painter, ref, rect)
                self._paint_markup(painter, i, rect, points, i in pictures, picture)
            else:
                self._paint_chip_cloud(painter, i)
            painter.restore()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        yield from self._paint_titles(painter, titles, area)
        self._paint_chosen(painter)
        self._paint_agent(painter)
        if self.drawing.details.active:
            if not self._detail_timer.isActive():
                self._detail_timer.start()
        else:
            self._detail_timer.stop()
        if self.owner.presenting:
            painter.setPen(QPen(palette.category("agent"), 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5))
        if self.drawing.camera is None:
            self.renders += 1
            self.render_ms = (perf_counter() - started) * 1000
            self._publish_viewport(QRectF(self.rect()))

    def _publish_viewport(self, frame):
        self._dropped = ()
        if self.drawing.signals and self.signals_enabled and self.isVisible() and not self._signal_timer.isActive():
            self._signal_timer.start()
        shown = {ref for ref, rect in self.drawing.cards.items() if rect.intersects(frame)}   # dots included
        shown.update(ref for ref, rect in self.drawing.title_hits.items() if rect.intersects(frame))
        shown |= {ref for ref in self.drawing.markers if self._hosts[ref] in shown}
        shown = frozenset(shown) | self._stacked_refs()
        if self.owner.viewport != shown and self._revision == self.owner.revision:
            self.owner.viewport = shown

    def _spans(self, i: int, rect: QRectF) -> QRectF:
        """Everything drawn of a node besides its name: its card or the cloud of its pictures."""
        if i in self._decks.members:
            return self._decks.plate(i, {i: rect}).adjusted(-0.3 * rect.height(), 0, 0.3 * rect.height(), 0)
        cloud = self.drawing.chip_cells.get(i)
        return rect if cloud is None else united([rect, *(card for card, _, _, _ in cloud[1])])

    def _arrange(self, rects, depths, points, visible, order, current, started) -> tuple:
        """What of each node is drawn, where its name stands and where links meet it.

        The whole map is arranged once for each zoom. Under a camera that only moves it is the
        same arrangement in another place.
        """
        scale, origin = self._camera()
        key = self._content_key(), scale
        if self._whole and self.drawing.arranged is not None and self.drawing.arranged[0] == key:
            _, known, opacity, pictures, titles, anchors = self.drawing.arranged
            by = origin - known
            if not by.isNull():
                self.drawing.link_centres = None
                self.drawing.title_hits = {ref: title.translated(by) for ref, title in self.drawing.title_hits.items()}
                self.drawing.dots = {ref: dot + by for ref, dot in self.drawing.dots.items()}
                titles = [(ref, title.translated(by), text, alpha) for ref, title, text, alpha in titles]
                anchors = [None if box is None else box.translated(by) for box in anchors]
            if self.drawing.picture_indices is None:
                self.drawing.picture_indices = [i for i in order if i in pictures]
            self.drawing.arranged = key, QPointF(origin), opacity, pictures, titles, anchors
            return opacity, pictures, titles, anchors
        refs = self._refs
        self.drawing.link_centres = None
        self.drawing.picture_alpha.clear()
        self.drawing.title_hits.clear()
        opacity = {}
        if self._decks.active:
            pictures, occupied = self._decks.pictured(order, rects)
        else:
            pictures, occupied = self._picture_targets(order, rects, self.drawing)
        self.drawing.picture_indices = [i for i in order if i in pictures]
        for i in order:
            if i == current and not self._free:
                continue
            opacity[i] = (1.0 if self._whole and not self._born[i] else
                          depth_opacity(depths[i], self.depth_mode) * self._spawn_alpha(i, started))
            if self._node_kind[i] == "frame" or i in self.drawing.chip_cells or i in self._decks.members:
                alpha = self.drawing.pile_turn.get(i, (0.0, 1.0))[1]
                target = float(i in pictures)
                if not self._whole:
                    target = self.drawing.details.blend((refs[i], "picture"), target)
                self.drawing.picture_alpha[refs[i]] = target * alpha
        yield
        titles, anchors = yield from self._layout_titles(rects, depths, opacity, occupied, pictures)
        # A link to hosted markup contracts to the visible title along with its image.
        for host, members in self._inside.items():
            if not visible[host] or host in points.folded:
                continue
            fraction = self.drawing.picture_alpha.get(refs[host], 1.0)
            if not fraction:
                for i in members:
                    anchors[i] = anchors[host]
            elif fraction < 1:
                box = anchors[host]
                for i in members:
                    point = points[i]
                    anchors[i] = QRectF(box.topLeft() + (point - box.topLeft()) * fraction, box.size() * (1 - fraction))
        self.drawing.arranged = (key, QPointF(origin), opacity, pictures, titles, anchors) if self._whole else None
        return opacity, pictures, titles, anchors

    def _paint_clouds(self, painter, rects, visible, opacity, field: QRectF):
        """A soft halo of the centre's colour under each cloud of nodes."""
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        target, soft = painter, None
        if self._whole or self._free:
            # The padded sheet covers up to four panes even for a neighbourhood.
            # Soft gradients have no sharp detail to lose at a quarter of the size.
            soft = QPixmap((field.size() / 4).toSize())
            soft.fill(Qt.GlobalColor.transparent)
            painter = QPainter(soft)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.scale(soft.width() / field.width(), soft.height() / field.height())
            painter.translate(-field.topLeft())
        try:
            try:
                yield from self._fill_clouds(painter, rects, visible, opacity, field)
            finally:
                if soft is not None:
                    painter.end()
            if soft is not None:
                target.setOpacity(1.0)
                target.drawPixmap(field, soft, QRectF(soft.rect()))
        finally:
            target.restore()

    def _fill_clouds(self, painter, rects, visible, opacity, field: QRectF):
        initial = painter.opacity()
        for n, (ref, color) in enumerate(self._clip_colors.items()):
            if n % 24 == 0:
                yield
            hub = self._ix[ref]
            if not visible[hub]:
                continue
            area = rects[hub]
            # Only include the clip's actual pictures, not arbitrary graph neighbours.
            for member in self._piles.get(hub, ()):
                if visible[member]:
                    area = area.united(rects[member])
            cloud = self.drawing.chip_cells.get(hub)
            if cloud:
                for card, _, _, alpha in cloud[1]:
                    if alpha > 0.0:
                        area = area.united(card)
            if not area.adjusted(-120, -80, 120, 80).intersects(field):
                continue
            fraction = self.drawing.picture_alpha.get(ref, 1.0)
            if fraction < 1:
                title = self.drawing.title_hits.get(ref, rects[hub])
                if not fraction:
                    area = title
                else:
                    area = QRectF(title.topLeft() + (area.topLeft() - title.topLeft()) * fraction,
                                  title.size() + (area.size() - title.size()) * fraction)
            self._clip_glow(painter, area, color, opacity[hub])
        painter.setOpacity(initial)
        for n, (hub, leaves) in enumerate(self._clouds.items()):
            if n % 24 == 0:
                yield
            if rects[hub] is None or not visible[hub] or self._refs[hub] in self._clip_colors:
                continue
            centre = rects[hub].center()
            radius = 0.0
            for leaf in leaves:
                rect = rects[leaf]
                if rect is not None and visible[leaf]:
                    delta = rect.center() - centre
                    radius = max(radius, (delta.x() ** 2 + delta.y() ** 2) ** 0.5 + 0.6 * max(rect.width(), rect.height()))
            if radius < 24 or (hub == self._ix.get(self._cur, -1) and not self._free):
                continue
            # A halo wider than a third of the pane washes the whole view in one tint.
            radius = min(radius, 0.34 * min(self.width(), self.height()))
            if not field.adjusted(-radius, -radius, radius, radius).contains(centre):
                continue
            # Two flat translucent discs read as a soft halo; a gradient over this
            # area cost several milliseconds per frame.
            color = self._palette.kind(self._node_kind[hub])
            color.setAlphaF(0.035)
            painter.setBrush(color)
            painter.drawEllipse(centre, radius, radius)
            painter.drawEllipse(centre, radius * 0.72, radius * 0.72)

    def _clip_glow(self, painter, area, color, opacity):
        # The soft layer is already at quarter resolution. Rasterise the
        # same gradient just once per timeline hue, independently of layout.
        key = color.rgb()
        glow = self._clip_tints.get(key)
        if glow is None:
            glow = QPixmap(64, 64)
            glow.fill(Qt.GlobalColor.transparent)
            gradient = QRadialGradient(32, 32, 32)
            tint = QColor(color)
            for stop, alpha in ((0.0, 0.30), (0.5, 0.16), (1.0, 0.0)):
                tint.setAlphaF(alpha)
                gradient.setColorAt(stop, tint)
            with QPainter(glow) as brush:
                brush.fillRect(glow.rect(), gradient)
            self._clip_tints[key] = glow
        target = QRectF(0, 0, min(420, area.width() * 1.24 + 36), min(280, area.height() * 1.28 + 24))
        target.moveCenter(area.center())
        painter.setOpacity(opacity)
        painter.drawPixmap(target, glow, QRectF(0, 0, 64, 64))

    def paint_overlay(self, painter: QPainter):
        """Over the image (bound camera): the part of links that starts on its markup."""
        if self._free or not self.isVisible() or not self._refs:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._alpha())
        cache = self.drawing.overlay_camera
        scale, origin = self._camera()
        if cache is not None and cache[1] == scale and cache[0] == (self._content_key(), self._accents()):
            painter.translate(origin - cache[2])
            for path, pen, head in self.drawing.overlay_paths:
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
                if head is not None:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(pen.color())
                    painter.drawPolygon(head)
            painter.resetTransform()
            self._paint_agent_frame(painter)
            return
        rects, _, points = self._geometry()
        visible = [(rect is not None or point is not None) and self._shown_node[i]
                   for i, (rect, point) in enumerate(zip(rects, points))]
        current = self._ix.get(self._cur, -1)
        if current >= 0:   # otherwise no link starts on this image
            self._paint_links(painter, rects, points, visible, overlay=True, only=current)
        self._paint_agent_frame(painter)

    def _paint_agent_frame(self, painter):
        if self.owner.presenting:
            painter.setPen(QPen(self._palette.category("agent"), 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(self._overlay.rect()).adjusted(1.5, 1.5, -1.5, -1.5))

    def _group_links(self):
        """Per scene: parallel links grouped by endpoints, with style and side resolved once."""
        palette = self._palette
        hosted = self._hosts
        ix = self._ix
        shown_inside = {link.evidence for link in self._links
                        if link.kind in ("association", "hierarchy") and link.source in hosted and link.target in hosted}
        groups = defaultdict(list)
        for link in self._links:
            if link.kind in ("on_frame", "observed_on") and link.source in hosted:
                continue  # containment is shown by drawing the markup inside the frame
            if link.kind == "cross_frame" and link.evidence in shown_inside:
                continue  # the elements themselves are connected
            if link.source not in ix or link.target not in ix:
                continue
            groups[frozenset((link.source, link.target))].append(link)
        rows = []
        for pair, links in groups.items():
            links.sort(key=lambda l: (l.kind, l.reason, l.evidence))
            for k, link in enumerate(links):
                effective = link.reason if link.kind == "cross_frame" and link.reason else link.kind
                side = {"same_track": -1, "confirmed_member": -1, "association": 1, "hierarchy": 1}.get(effective, 0)
                rows.append((pair, link, (k - (len(links) - 1) / 2) * 9.0, side,
                             palette.link(link.kind, link.reason), ix[link.source], ix[link.target]))
        self._link_rows = rows
        # Hover and hit testing only need the rows touching the pointed node or pair.
        self._links_by_pair, self._incident = {}, {}
        for r, (pair, _, _, _, _, a, b) in enumerate(rows):
            self._links_by_pair.setdefault(pair, []).append(r)
            for node in {a, b, self._node_host[a], self._node_host[b],
                         self._decks.tucked.get(a, -1), self._decks.tucked.get(b, -1)} - {-1}:
                self._incident.setdefault(node, []).append(r)
        # A frame leads to its CV, class or dataset once. The same from each of its boxes would
        # cover the card with lines, so those come up at the box or at the node they lead to.
        direct = {(link.kind, link.source, link.target) for _, link, *_ in rows if link.source.kind == "frame"}
        self._implied = frozenset(r for r, (_, link, *_) in enumerate(rows)
                                  if (link.kind, hosted.get(link.source), link.target) in direct)
        # Between boxes of one frame: its card covers such a line and only an arc sticks out below.
        self._inner = frozenset(r for r, (_, link, *_) in enumerate(rows)
                                if link.source in hosted and hosted.get(link.source) == hosted.get(link.target))
        self._overview_rows = [r for r in range(len(rows)) if r not in self._inner and r not in self._implied]
        self._overview_links = (OverviewLinks(rows, self._overview_rows, self._node_host, self._decks.tucked)
                                if self._whole else None)
        # Clouds: a node that is the only neighbour of several others is their centre.
        # CV under a frame is a part of it.
        partners = defaultdict(set)
        parts = {i for nodes in self._columns.values() for i in nodes}
        parts.update(i for i, host in enumerate(self._node_host) if host >= 0)
        for _, _, _, _, _, a, b in rows:
            if a != b and a not in parts and b not in parts:
                partners[a].add(b)
                partners[b].add(a)
        hubs = defaultdict(list)
        for node, others in partners.items():
            if len(others) == 1:
                hubs[next(iter(others))].append(node)
        self._clouds = {hub: leaves for hub, leaves in hubs.items() if len(leaves) >= 3}
        # The endpoints of an isolated pair must not chase one another forever.
        self._hub_of = {leaf: hub for hub, leaves in hubs.items() if len(partners[hub]) > 1 for leaf in leaves}
        self._spos = [None] * len(rows)
        # Piles: the frames that hang on one centre are drawn as a pile of pictures
        # that spreads into a cloud as the camera comes closer.
        kinds, orders = self._node_kind, self._node_order
        self._pile_frames = {}
        viewed = self._seen = self._viewed()
        seen = [viewed.get(ref, 0.0) for ref in self._refs]
        self._decks.take_links(rows)
        for hub, leaves in hubs.items() if not self._decks.active else ():
            frames = [leaf for leaf in leaves if kinds[leaf] == "frame"]
            if len(frames) >= 2:
                base = orders[hub] if orders[hub] is not None else 0
                # On top: the frame viewed last (zooming on the pile lands on it), then by time.
                frames.sort(key=lambda leaf: (-seen[leaf],
                                              abs((orders[leaf] if orders[leaf] is not None else base) - base), leaf))
                self._pile_frames[hub] = frames
        self._form_piles()
        if self._decks.active:   # every frame lies on the map itself, no other node shows its picture
            self._clouds, self._chip_images, self._chip_rest, self.drawing.chip_cells = {}, {}, {}, {}
            self._frame_clips, self.drawing.large = {}, set()
            return
        # Nodes that are not pictures show the frames they consist of or are used on.
        around = defaultdict(set)
        clip_members = defaultdict(list)
        self._frame_clips = defaultdict(set)
        for _, link, _, _, _, a, b in rows:
            if link.kind in _CONTENTS:
                around[a].add(b)
                around[b].add(a)
            if link.kind == "in_clip":
                clip_members[b].append((link.index, a))
                if b not in self._piles:
                    self._frame_clips[a].add(b)
        for i, host in enumerate(self._node_host):
            if host >= 0:
                around[i].add(host)
                around[host].add(i)
        self._chip_images, self._chip_rest = {}, {}
        self._folded_cells.clear()
        for i, kind in enumerate(kinds):
            # CV has no pictures of its own: the frames it belongs to stand on the map beside it.
            if kind == "frame" or self._node_host[i] >= 0 or CATEGORY[kind] == "cv":
                continue
            if i in clip_members:
                found = dict.fromkeys(self._refs[m] for _, m in sorted(clip_members[i]))
            elif self._refs[i] in self._clip_covers:
                found = [self._refs[i]]
            else:
                found = self._frames_of(i, around)
            if found:
                # The first picture is drawn on top, right above the name of the node. On the whole
                # map every picture keeps its place in the cloud, whatever was viewed.
                found = list(found) if self._whole else sorted(found, key=lambda ref: -viewed.get(ref, 0.0))
                self._chip_images[i] = found[:_CLOUD_PICTURES]
                self._chip_rest[i] = len(found) - len(self._chip_images[i])

    def _form_piles(self):
        """The open frame stands apart from its pile. The whole map keeps the pile for the rest of it."""
        if self._decks.active:
            self._piles, self._pile_of = self._decks.members, self._decks.deck_of
            return
        current = self._ix.get(self.owner.current)
        self._piles = {}
        for hub, frames in self._pile_frames.items():
            rest = [leaf for leaf in frames if leaf != current]
            if len(rest) >= (1 if self._whole else 2):
                self._piles[hub] = rest
        self._pile_of = {member: hub for hub, members in self._piles.items() for member in members}

    def _frames_of(self, node: int, around: dict) -> list:
        """Frames a node consists of, nearest first. Another frame or a shared node leads no further."""
        seen, frontier, found = {node}, [node], []
        for _ in range(3):
            following = []
            for near in frontier:
                for other in sorted(around.get(near, ())):
                    if other in seen:
                        continue
                    seen.add(other)
                    if self._node_kind[other] == "frame":
                        found.append(self._refs[other])
                    elif self._node_kind[other] not in SHARED:
                        following.append(other)
            frontier = following
        return found

    def _paint_links(self, painter, rects, points, visible, **options):
        return finish(self._stroke_links(painter, rects, points, visible, **options))

    def _stroke_links(self, painter, rects, points, visible, *, overlay, only=-1, also=(),
                     area: QRectF | None = None, chosen=None, chosen_only=False, tucked=None, hits=None) -> list:
        """``only``: draw just the links touching this node or markup inside it, and those in ``also`` (overlay).

        ``chosen``: rows of the links to look at, all by default. ``chosen_only``: draw them without
        asking what they touch. ``tucked``: what lies in a folded deck
        -> the deck, which its links lead to.
        """
        rows = self._link_rows
        tucked = self._decks.folded_ends() if tucked is None else tucked
        known = set()   # from one deck to one node a relation is drawn once
        scale = self._camera()[0]
        # At overview size a box is smaller than a pixel. Show one connection per
        # visible pair and kind, retaining the individual relations on hover.
        compact = scale < self.WHOLE_DETAILS and not overlay
        background = self._whole and self._free and not overlay
        focus = self._ix.get(self._hover or self._selected, -1)
        hosts = self._node_host
        hover_links = self._hover_links
        hits = [] if hits is None else hits
        signals = []
        over_image = []
        current_index = self._ix.get(self._cur, -1)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        spos = self._spos if not self._whole and len(self._spos) == len(rows) else ()
        world = self._positions() if spos else ()
        dense = overlay and scale < self.WHOLE_DETAILS and chosen is not None and len(chosen) >= 32
        batch = 4 if overlay else 16
        for n, r in enumerate(range(len(rows)) if chosen is None else chosen):
            if n and n % batch == 0:
                yield
            pair, link, offset, side, style, a, b = rows[r]
            pointed = link in also
            if overlay and not (pointed or chosen_only) and only not in (a, b, hosts[a], hosts[b]):
                if only not in (tucked.get(a), tucked.get(b)):
                    continue
            incident = focus >= 0 and focus in (a, b, hosts[a], hosts[b], tucked.get(a), tucked.get(b))
            if not background and focus not in (a, b) and (r in self._implied or self._free and r in self._inner):
                continue
            simplify = compact and not (incident or pointed)
            if simplify:
                a = hosts[a] if hosts[a] >= 0 else a
                b = hosts[b] if hosts[b] >= 0 else b
            if simplify or a in tucked or b in tucked:
                a, b = tucked.get(a, a), tucked.get(b, b)
                if a == b or (a, b, link.kind, link.reason) in known:
                    continue
                known.add((a, b, link.kind, link.reason))
                offset = side = 0
            if not (visible[a] and visible[b]):
                continue
            # A contracted marker has an explicit title or dot as its
            # anchor. Only links to open pictures need the point inside.
            start_rect, end_rect = rects[a], rects[b]
            start = start_rect.center() if start_rect is not None else points[a]
            end = end_rect.center() if end_rect is not None else points[b]
            if start is None or end is None:
                continue
            if area is not None and not QRectF(start, end).normalized().adjusted(-90, -90, 90, 90).intersects(area):
                continue   # both ends lie past the same edge
            bend = 0.0
            if side:
                host_rects = (rects[hosts[a]] if start_rect is None else start_rect,
                              rects[hosts[b]] if end_rect is None else end_rect)
                bend = self._bend(side, start, end, host_rects)
            lag = QPointF()
            if spos and spos[r] is not None and world[a] is not None and world[b] is not None:
                lag = QPointF(spos[r][0] - (world[a][0] + world[b][0]) / 2,
                              spos[r][1] - (world[a][1] + world[b][1]) / 2) * scale
            path, tip, direction = self._curve(start, end, start_rect, end_rect, offset, bend, lag)
            if (area is not None and not area.contains(start) and not area.contains(end)
                    and not path.intersects(area)):
                continue
            color = QColor(style.color)
            width = style.width
            if simplify:
                color.setAlphaF(max(0.58, color.alphaF()))
                width = 1.8 if style.strong else 1.0
            elif background and not style.strong:
                # A one-pixel dashed pen uses Qt's fast raster path even for a
                # curve that spans the project. Hover retains the full stroke.
                width = 1.0
            width *= self.appearance.link_width
            if focus >= 0:
                if incident:
                    width += 1.2
                    color.setAlphaF(min(1.0, color.alphaF() + 0.25))
                else:
                    color.setAlphaF(color.alphaF() * 0.28)
            if hover_links and link in hover_links:
                width += 1.5
            # Keep long fan-outs legible between small cards. At this scale
            # high contrast preserves the direction better than a wide bundle.
            fine = dense and not pointed and not style.strong
            if fine:
                color.setAlphaF(max(0.86, color.alphaF()))
                width = self.appearance.link_width
            pen = QPen(color, width, Qt.PenStyle.SolidLine if simplify else style.pattern)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap if fine else Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawPath(path)
            directed = style.arrow and not simplify and tip is not None
            if directed:
                arrow(painter, tip, direction, 5 + width * 1.5, color)
            # Without the current frame in the scene -1 would match every node that has no host.
            if not overlay and current_index >= 0 and current_index in (a, b, hosts[a], hosts[b]):
                head = arrow_polygon(tip, direction, 5 + width * 1.5) if directed else None
                over_image.append((path, pen, head))
            mark = SPLIT_MARK.get(link.kind)
            if mark:
                middle = path.pointAtPercent(0.5)
                painter.setPen(color)
                painter.drawText(QRectF(middle.x() - 12, middle.y() - 16, 24, 14), Qt.AlignmentFlag.AlignCenter, mark)
            hits.append((path, pair, link))
            if not overlay and style.arrow and not simplify:
                signals.append([path, QColor(style.color), crc32(f"{a}:{b}:{link.kind}".encode()) / 0xFFFFFFFF, None])
        if not overlay:
            self.drawing.groups, self.drawing.signals = hits, signals
            self.drawing.group_bounds = None
            self.drawing.overlay_paths = over_image
            self.drawing.overlay_camera = ((self._content_key(), self._accents()), *self._camera())
        return hits

    @staticmethod
    def _bend(side, start, end, hosts) -> float:
        """Links along the frame row arc away from it: tracks above, markup below.

        The middle of the arc clears the cards it starts in, so the relation reads
        as a bridge between frames and never hides the pictures.
        """
        dx, dy = abs(end.x() - start.x()), abs(end.y() - start.y())
        if dx < 1 or dy >= 0.6 * dx:
            return 0.0
        middle = (start.y() + end.y()) / 2
        rects = [rect for rect in hosts if rect is not None]
        if side > 0:
            need = max((rect.bottom() for rect in rects), default=middle) + 10 - middle
        else:
            need = middle - min((rect.top() for rect in rects), default=middle) + 10
        weight = min(1.0, (0.6 - dy / dx) / 0.3)
        return side * max(min(0.22 * dx, 70.0), need) * weight

    @staticmethod
    def _clip(rect, inside: QPointF, outside: QPointF) -> QPointF:
        """Where the segment from a point inside ``rect`` towards ``outside`` leaves it."""
        if rect is None or rect.contains(outside):
            return inside
        dx, dy = outside.x() - inside.x(), outside.y() - inside.y()
        t = 1.0
        if dx > 1e-9:
            t = min(t, (rect.right() - inside.x()) / dx)
        elif dx < -1e-9:
            t = min(t, (rect.left() - inside.x()) / dx)
        if dy > 1e-9:
            t = min(t, (rect.bottom() - inside.y()) / dy)
        elif dy < -1e-9:
            t = min(t, (rect.top() - inside.y()) / dy)
        t = max(0.0, t)
        return QPointF(inside.x() + dx * t, inside.y() + dy * t)

    def _curve(self, start, end, start_rect, end_rect, offset, bend=0.0, lag=QPointF()):
        delta = end - start
        length = (delta.x() ** 2 + delta.y() ** 2) ** 0.5 or 1.0
        normal = QPointF(-delta.y() / length, delta.x() / length)
        if self.appearance.link_shape == "straight":
            # Straight links: parallel links of one pair still part by their offset.
            control = (start + end) / 2 + normal * (2 * offset)
            a = self._clip(start_rect, start, control)
            b = self._clip(end_rect, end, control)
            path = QPainterPath(a)
            if offset:
                path.quadTo(control, b)
            else:
                path.lineTo(b)
            return path, b, b - (control if offset else a)
        # A gentle arc in the local normal works for vertical and diagonal links too.
        # Where a track or markup bridge already clears a row, keep that stronger arc.
        arc = max(0.0, min(0.13 * length, 52.0) * self.appearance.curvature - abs(bend))
        control = (start + end) / 2 + normal * (2 * (offset - arc)) + QPointF(0, bend * 2) + lag * 2
        a = self._clip(start_rect, start, control)
        b = self._clip(end_rect, end, control)
        path = QPainterPath(a)
        path.quadTo(control, b)
        return path, b, b - control

    def _paint_current_outline(self, painter, rect):
        """Bound camera: the real image is the current frame; mark it as such."""
        painter.setPen(QPen(self._palette.highlight, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect.adjusted(-3, -3, 3, 3))

    def _frame_border(self, ref) -> tuple[QColor, float]:
        palette = self._palette
        if ref in self._agent_only or (self.owner.presenting and ref == self._focus):
            return palette.category("agent"), 2.5
        if ref == self._focus or ref == self._cur:
            return palette.highlight, 2.5
        if ref == self._hover or ref == self._selected:
            return palette.text, 2.0
        border = QColor(palette.text)
        border.setAlphaF(0.35)
        return border, 1.0

    def _paint_frame(self, painter, ref, rect, depth, edge: QColor | None = None):
        """``edge``: the border of a card in a deck, whose picture fills it."""
        # The cards of an opening deck are drawn anew on every step: square corners cost a third of the time.
        tiny = self._whole and rect.width() < self.WHOLE_DETAILS
        square = tiny or rect.width() < 48 or self._decks.active and self._moving()
        radius = 0.0 if square else min(4.0, rect.height() / 6)
        if not tiny and self.depth_mode != "flat":
            shadow = QColor(0, 0, 0, int(70 * depth_opacity(depth, self.depth_mode)))
            lift = 2 + 4 / (1 + depth)
            fall = rect.translated(lift * 0.6, lift)
            if square:   # only what shows from under the card
                painter.fillRect(QRectF(fall.left(), rect.bottom(), rect.width(), lift), shadow)
                painter.fillRect(QRectF(rect.right(), fall.top(), lift * 0.6, rect.height() - lift), shadow)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(shadow)
                painter.drawRoundedRect(fall, radius, radius)
        if square:   # there are hundreds of small cards, their corners are under a pixel or two
            self._paint_picture(painter, ref, rect, cover=edge is not None)
        else:
            path = QPainterPath()
            path.addRoundedRect(rect, radius, radius)
            painter.save()
            painter.setClipPath(path)
            self._paint_picture(painter, ref, rect, cover=edge is not None)
            painter.restore()
        color, line = self._frame_border(ref) if edge is None else (edge, 1.0 if tiny else 1.4)
        painter.setPen(QPen(color, line))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if square:
            painter.drawRect(rect)
        else:
            painter.drawRoundedRect(rect, radius, radius)

    def _paint_picture(self, painter, ref, card: QRectF, cover: bool = False):
        """The picture in its card, never stretched. Until it arrives the card is empty.

        ``cover``: the picture fills the card and is cut by its edges.
        """
        image = self._thumbs.image(ref)
        if cover and image is not None:
            place = covering_rect(card, image.size())
            picture = self._picture(ref, image, place.size())
            part = QRectF(card.topLeft() - place.topLeft(), card.size())
            if image.hasAlphaChannel():
                painter.fillRect(card, self._palette.base)
            if picture is not None:
                painter.drawPixmap(card, picture, part)
            else:
                ratio = image.width() / place.width()
                painter.drawImage(card, image, QRectF(part.topLeft() * ratio, part.size() * ratio))
            return
        place = card if image is None else picture_rect(card, image.size())
        if image is None or place != card or image.hasAlphaChannel():
            painter.fillRect(card, self._palette.base)
        if image is not None:
            picture = self._picture(ref, image, place.size())
            if picture is None:
                painter.drawImage(place, image)
            else:
                painter.drawPixmap(place.topLeft(), picture)

    def _picture(self, ref, image, size: QSizeF) -> QPixmap | None:
        """A thumbnail at the card's size: scaled once, reused while the size holds.

        While nodes or the camera move, a fast scale is drawn and not kept; the
        smooth one is made when the picture stands still.
        """
        w, h = max(1, round(size.width())), max(1, round(size.height()))
        # Very large cards can be drawn directly by QPainter. Do not retain a
        # full-size copy for every zoom level or pin an evicted source thumbnail.
        if w * h > _PICTURE_PIXELS or self._whole and w < self.WHOLE_DETAILS:
            return None
        key = (ref, image.cacheKey(), w, h)
        cached = self._pictures.get(key)
        if cached is not None:
            self._pictures.move_to_end(key)
            return cached
        if self.drawing.camera is not None or self._moving():
            return None
        pixmap = QPixmap.fromImage(image.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))
        return self._cache_picture(key, pixmap)

    def _cache_picture(self, key, pixmap):
        self._pictures[key] = pixmap
        self._picture_pixels += pixmap.width() * pixmap.height()
        while len(self._pictures) > 1200 or self._picture_pixels > _PICTURE_PIXELS:
            _, expired = self._pictures.popitem(last=False)
            self._picture_pixels -= expired.width() * expired.height()
        return pixmap

    def _paint_chip(self, painter, card, ref, turn):
        if turn:
            centre = card.center()
            painter.translate(centre)
            painter.rotate(turn)
            painter.translate(-centre)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 55))
        painter.drawRect(card.translated(1.5, 2.0))
        self._paint_picture(painter, self._clip_covers.get(ref, ref), card)
        border = QColor(self._palette.text)
        border.setAlphaF(0.4)
        selected = ref in (self._hover, self._selected)
        painter.setPen(QPen(self._palette.highlight if selected else border, 2 if selected else 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(card)

    def _paint_folded_chip(self, painter, card, ref, turn):
        # At overview scale the same small card, turn and border recur
        # across many levels. Only its position changes during a relayout.
        image = self._thumbs.image(self._clip_covers.get(ref, ref))
        ratio = self.devicePixelRatioF()
        w, h = card.width(), card.height()
        key = (ref, image.cacheKey() if image is not None else None, w, h, turn, ratio, self._palette.text.rgba(),
               self._palette.base.rgba())
        chip = self._pictures.get(key)
        pad = 8  # rotation up to six degrees and the offset of the shadow
        if chip is None:
            chip = sheet_pixmap(QRectF(0, 0, w + 2 * pad, h + 2 * pad), ratio)
            with QPainter(chip) as brush:
                brush.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                self._paint_chip(brush, QRectF(pad, pad, w, h), ref, turn)
            self._cache_picture(key, chip)
        else:
            self._pictures.move_to_end(key)
        painter.drawPixmap(QPointF(card.x() - pad, card.y() - pad), chip)

    def _paint_chip_cloud(self, painter, hub: int):
        """The pictures of a node that found room, the first one on top."""
        spread, cells = self.drawing.chip_cells[hub]
        for card, ref, turn, alpha in reversed(cells):
            fade = self.drawing.details.blend((self._refs[hub], ref, "picture"), float(alpha > 0.0)) * (alpha or 1.0)
            if fade <= 0.02:
                continue
            if (self._whole and not spread and fade == 1 and card.width() < self.WHOLE_DETAILS
                    and card.height() <= 96 and ref not in (self._hover, self._selected)):
                self._paint_folded_chip(painter, card, ref, turn)
                continue
            painter.save()
            painter.setOpacity(painter.opacity() * fade)
            self._paint_chip(painter, card, ref, turn)
            painter.restore()
        shown = [card for card, _, _, alpha in cells if alpha > 0.5]
        rest = len(self._chip_images[hub]) + self._chip_rest[hub] - len(shown)
        if spread >= 0.5 and shown and rest:
            self._paint_rest(painter, shown[0], rest)

    def _paint_rest(self, painter, card: QRectF, count: int):
        """How many frames of the node are not in its cloud, on the picture that lies on top."""
        text, metrics = f"+{count}", painter.fontMetrics()
        badge = QRectF(0, 0, metrics.horizontalAdvance(text) + 12, metrics.height())
        badge.moveTopRight(card.topRight() + QPointF(-3, 3))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._palette.highlight)
        painter.drawRoundedRect(badge, badge.height() / 2, badge.height() / 2)
        painter.setPen(self.palette().highlightedText().color())
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def _prominent(self) -> set:
        """Nodes whose names choose their place first. On the whole map no name gives way to them:
        the name of the open frame is there or comes over the picture (``_paint_accents``)."""
        return {self._selected, self._focus} if self._whole else {self._selected, self._focus, self._cur}

    DOT = 3.5   # px: the radius of a node that has neither a name nor a picture on the map
    MARKUP_FROM = 160.0   # px: in a narrower picture a click means the frame, not a box a few pixels wide

    def _layout_titles(self, rects, depths, opacity, occupied, pictures):
        """One measured line per node, those nearest to the centre choose their place first.

        A folded pile keeps just its shared title. A node whose name finds no room is its picture
        or a dot: links lead there and it can be pointed at.
        """
        titles, anchors = [], list(rects)
        self.drawing.dots.clear()
        self.drawing.plates.clear()
        prominent = self._prominent()
        compact = self._whole and self._camera()[0] < self.WHOLE_DETAILS
        mode = self.appearance.titles

        def wanted(ref, card):
            if ref in prominent:
                return True
            if compact and CATEGORY[ref.kind] == "cv":
                return False
            return mode == "auto" or mode == "near" and card.width() >= 90

        # The CV of these frames is named right after them.
        listed = {i for ref in prominent for i in self._columns.get(self._ix.get(ref), ())}
        # A hidden name comes up right under the pointer and last: nothing else moves for it.
        pointed = self._ix.get(self._hover)
        if pointed not in opacity or wanted(self._hover, rects[pointed]):
            pointed = None

        def urgency(i):
            # A frame has a picture to be known by, CV is named after the frame it stands under.
            kind = self._node_kind[i]
            return (i == pointed, self._refs[i] not in prominent and i not in listed, depths[i],
                    2 if CATEGORY[kind] == "cv" else int(kind == "frame"), rects[i].top() if i in listed else 0.0)

        # On the whole map a name does not cover the dot of another node. A named node has no dot.
        space, dots = OccupiedRows(), {}
        dot = self.DOT
        fixed = self._whole and not self._decks.active
        for i in pictures:
            if self._node_kind[i] == "frame":
                space.add(rects[i], self._pile_of.get(i, -1))
        for n, box in enumerate(occupied):
            if n % 96 == 0:
                yield
            space.add(box)
        if self._whole:
            for n, i in enumerate(opacity):
                if n % 96 == 0:
                    yield
                if i not in pictures and i not in self._decks.deck_of:
                    centre = rects[i].center()
                    x, y = centre.x(), centre.y()
                    dots[i] = space.add_box(x - dot, y - dot, x + dot, y + dot)

        for n, i in enumerate(sorted(opacity, key=urgency)):
            if n % 12 == 0:
                yield
            ref, card = self._refs[i], rects[i]
            if i in self._decks.deck_of or i in self._decks.members and self.drawing.pile_spread.get(i):
                continue   # an open deck names its cards itself
            text = self._titles[i][0]
            centre = card.center()
            w, h = self._title_sizes[i]
            x, y = centre.x() - w / 2, centre.y() - h / 2
            hub = self._pile_of.get(i)
            # A pile whose centre is not on screen (its branch is folded, its place unknown) is not folded.
            folded = hub is not None and self.drawing.pile_spread.get(hub, 1.0) < self.PILE_NAMED
            # The name of a folded pile lies under it and may touch the lowest picture.
            own = i if self.drawing.pile_spread.get(i, 1.0) < self.PILE_NAMED else None
            # The name of a frame lies under its picture, or in its place when there is none.
            carded = ref.kind == "frame" or i in self._decks.members
            under = (card.height() + h) / 2 + 5 if carded else 0.0
            row = None
            top = y + under if i in pictures else y
            if not folded and (i == pointed or wanted(ref, card)):
                # The place is chosen for the picture at rest, so a fade does not change it halfway.
                # Two lines from its picture a name would seem to belong to another one. A list goes
                # round the pictures under its frame.
                rows = ((0,) if i == pointed else LIST_ROWS if i in listed
                        else TITLE_ROWS[:2] if i in pictures else TITLE_ROWS)
                row = space.place(x, top, x + w, top + h, rows, own, dots.get(i))
                if row is None and (i == pointed or ref in prominent):
                    row = 0
                    self.drawing.plates.add(ref)
                if row is not None:
                    top += row * h
                    space.add_box(x, top, x + w, top + h)
            # Whole-map names do not fade or slide. Most have no room at
            # overview scale: allocate a label rectangle only if it is used.
            if fixed and i not in self.drawing.pile_turn:
                if row is None:
                    if i not in pictures and not folded:
                        self.drawing.dots[ref] = centre
                        anchors[i] = QRectF(centre.x() - dot, centre.y() - dot, 2 * dot, 2 * dot)
                    elif not carded and i in pictures:
                        anchors[i] = next(cell[0] for cell in self.drawing.chip_cells[i][1] if cell[3] > 0.5)
                    continue
                title = QRectF(x, top, w, h)
                if not carded or i not in pictures:
                    anchors[i] = title
                if opacity[i] > 0:
                    self.drawing.title_hits[ref] = title
                    titles.append((ref, title, text, opacity[i]))
                continue
            alpha = self.drawing.details.blend((ref, "title"), float(row is not None))
            shift = self.drawing.details.blend((ref, "row"), float(row or 0))
            # Slide into the picture's place as the last traces of the thumbnail fade.
            title = QRectF(x, y + under * self.drawing.picture_alpha.get(ref, 0.0) + shift * h, w, h)
            # Links lead to what is visible of the node. The dot stays until its name can be pointed at.
            if (row is None or alpha <= 0.5) and i not in pictures and not folded:
                self.drawing.dots[ref] = title.center()
                seen = QRectF(title.center(), QSizeF()).adjusted(-self.DOT, -self.DOT, self.DOT, self.DOT)
                share = 1 - alpha
            elif carded:
                seen, share = card, self.drawing.picture_alpha[ref] if alpha > 0.0 else 1.0
            elif i in pictures:
                seen, share = next(cell[0] for cell in self.drawing.chip_cells[i][1] if cell[3] > 0.5), 1 - alpha
            else:
                seen, share = title, 1.0
            if share == 1.0:
                anchors[i] = seen
            elif share == 0.0:
                anchors[i] = title
            else:
                anchors[i] = QRectF(title.topLeft() + (seen.topLeft() - title.topLeft()) * share,
                                    title.size() + (seen.size() - title.size()) * share)
            if alpha <= 0.0 or opacity[i] <= 0.0:
                continue
            if alpha > 0.5:
                self.drawing.title_hits[ref] = title
            titles.append((ref, title, text, alpha * opacity[i]))
        return titles, anchors

    def _title_color(self, ref) -> QColor:
        palette = self._palette
        if ref in self._agent_only or (self.owner.presenting and ref == self._focus):
            return palette.category("agent")
        if ref.kind == "frame" or ref in self._clip_colors:
            return palette.text
        return palette.kind(ref.kind).lighter(145) if palette.dark else palette.kind(ref.kind).darker(175)

    def _paint_titles(self, painter, titles, area):
        palette = self._palette
        accents = (self._selected, self._focus, self._cur, self._hover)
        normal, accent_pen = QPen(palette.window, 1), QPen(palette.highlight, 1.5)
        painter.setPen(normal)
        for n, (ref, point) in enumerate(self.drawing.dots.items()):
            if n % 32 == 0:
                yield
            if not area.contains(point):
                continue
            accent = ref in accents
            if accent:
                painter.setPen(accent_pen)
            painter.setBrush(self._title_color(ref))
            painter.drawEllipse(point, self.DOT + accent, self.DOT + accent)
            if accent:
                painter.setPen(normal)
        compact = self._whole and self._free and self._camera()[0] < self.WHOLE_DETAILS
        if compact:
            font = painter.font()
            ratio = self.devicePixelRatioF()
            style = font.key(), ratio, palette.window.rgba()
        for n, (ref, title, text, alpha) in enumerate(titles):
            if n % 16 == 0:
                yield
            accent = ref in accents
            color = self._title_color(ref)
            painter.save()
            painter.setOpacity(alpha * (1.0 if accent else 0.85))
            if ref in self.drawing.plates:   # it lies over a picture
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(palette.window)
                painter.drawRoundedRect(title, 4, 4)
            if compact:
                # Titles keep their size across levels. Cache both passes
                # of the glyphs, leaving the plate and accent interactive.
                key = ("title", text, title.width(), title.height(), style, color.rgba())
                label = self._pictures.get(key)
                if label is None:
                    box = QRectF(QPointF(), title.size())
                    label = sheet_pixmap(box, ratio)
                    with QPainter(label) as ink:
                        ink.setFont(font)
                        self._draw_title(ink, box, text, color)
                    self._cache_picture(key, label)
                else:
                    self._pictures.move_to_end(key)
                painter.drawPixmap(title.topLeft(), label)
            else:
                self._draw_title(painter, title, text, color)
            if accent:
                self._underline(painter, title)
            painter.restore()

    def _underline(self, painter, title: QRectF):
        painter.setPen(QPen(self._palette.highlight, 1.5))
        painter.drawLine(title.bottomLeft() + QPointF(3, -1), title.bottomRight() - QPointF(3, 1))

    def _draw_title(self, painter, rect, text, color):
        # A light or dark edge keeps a thin link from obscuring the letters.
        edge = QColor(self._palette.window)
        edge.setAlphaF(0.65)
        painter.setPen(edge)
        painter.drawText(rect.translated(0, 1), Qt.AlignmentFlag.AlignCenter, text)
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_markup(self, painter, frame: int, card: QRectF, points, pictured: bool, picture: float):
        """The markup of a frame right after its card, so a card lying above covers it too."""
        if self._whole and (not pictured or card.width() < 48):
            return
        hub = self._pile_of.get(frame)
        folded = hub is not None and self.drawing.pile_spread.get(hub, 1.0) < self.PILE_NAMED
        shown, named = float(pictured and not folded and card.width() >= 48), float(card.width() >= 220)
        opacity = painter.opacity()
        if named:
            reach = card.adjusted(0, -self.fontMetrics().height() - 4, 40, 0)
            self.drawing.marker_titles = [title for title in self.drawing.title_hits.values() if reach.intersects(title)]
        else:
            self.drawing.marker_titles = []
        for i in self._inside.get(frame, ()):
            ref, point = self._refs[i], points[i]
            if point is None:
                continue
            alpha = self.drawing.details.blend((ref, "markup"), shown)
            title = self.drawing.details.blend((ref, "markup_title"), named)
            if alpha > 0.0:
                painter.setOpacity(opacity * alpha)
                self._paint_marker(painter, ref, point, card, title)
            if alpha > 0.5 and picture > 0.5:
                self.drawing.markers[ref] = point
        painter.setOpacity(opacity)

    def _marker_box(self, ref, point: QPointF, card: QRectF, least: float = 5.0) -> QRectF:
        """Where markup is drawn, or hit with a larger ``least``: inside the card of its frame."""
        fw, fh = self._extent[ref]
        w = min(card.width(), max(least, fw * card.width()))
        h = min(card.height(), max(least, fh * card.height()))
        return QRectF(min(max(point.x() - w / 2, card.left()), card.right() - w),
                      min(max(point.y() - h / 2, card.top()), card.bottom() - h), w, h)

    def _paint_marker(self, painter, ref, point, host_rect, title_alpha):
        palette = self._palette
        color = palette.kind(ref.kind)
        if ref in self._agent_only:
            color = palette.category("agent")
        # On a small card enlarged boxes and thick lines would merge into one spot over the picture.
        detail = min(1.0, host_rect.width() / 220)
        box = self._marker_box(ref, point, host_rect, 5 * detail)
        emphasised = ref in (self._hover, self._selected, self._focus, self.owner.pending_source)
        painter.setPen(QPen(color, 2.2 if emphasised else max(0.7, 1.4 * detail)))
        fill = QColor(color)
        fill.setAlphaF(0.28 if emphasised else 0.12)
        painter.setBrush(fill)
        if ref.kind == "observation":
            painter.drawEllipse(box)
        else:
            painter.drawRect(box)
        if title_alpha > 0 and ref.kind != "observation" and (
                self.appearance.titles != "none" or emphasised or ref == self._hover):
            text, size = self._titles[self._ix[ref]]
            width = min(size.width(), max(40.0, host_rect.right() - box.left()))
            title = QRectF(QPointF(box.left(), box.top() - size.height()), QSizeF(width, size.height()))
            # Neighbouring elements on one frame: the first name keeps its place, the next one
            # that would overlap stays a box (its name is in the tooltip).
            if any(title.intersects(other) for other in self.drawing.marker_titles):
                return
            self.drawing.marker_titles.append(title)
            if width < size.width():
                text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(width))
            painter.setOpacity(painter.opacity() * title_alpha * 0.9)
            self._draw_title(painter, title, text, color)

    def _proposal_label(self, painter, centre: QPointF, text: str, color: QColor, occupied):
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 14
        height = max(20, metrics.height() + 4)
        preferred = QRectF(centre.x() - width / 2, centre.y() - height / 2, width, height)
        rect = proposal_label_rect(QRectF(self.rect()), preferred, occupied)
        occupied.append(rect)
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(1, int(rect.width()) - 14))
        background = QColor(self._palette.window)
        background.setAlphaF(0.94)
        painter.setPen(QPen(color, 1.5))
        painter.setBrush(background)
        painter.drawRoundedRect(rect, 10, 10)
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _point_of(self, ref):
        if ref in self.drawing.markers:
            return self.drawing.markers[ref]
        rect = self.drawing.cards.get(ref)
        return rect.center() if rect is not None else None

    def _paint_agent(self, painter):
        """What the agent looks at and what it proposes, in one colour."""
        color = self._palette.category("agent")
        if self.owner.presenting and self._focus is not None:
            rect = self.drawing.cards.get(self._focus)
            painter.setPen(QPen(color, 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if rect is not None:
                painter.drawRoundedRect(rect.adjusted(-5, -5, 5, 5), 7, 7)
            elif self._focus in self.drawing.markers:
                painter.drawEllipse(self.drawing.markers[self._focus], 14, 14)
        proposals = self.owner.proposals
        if not proposals:
            return
        occupied = [*self.drawing.cards.values(), *self.drawing.title_hits.values()]
        occupied.extend(QRectF(widget.geometry()) for widget in (self.hud, self.banner, self.minimap)
                        if widget.isVisible())
        for proposal in proposals:
            a = self._point_of(proposal.source)
            if a is None:
                continue
            b = self._point_of(proposal.target) if proposal.target is not None else None
            painter.setPen(QPen(color, 2.5, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(a, 11, 11)
            if b is not None:
                painter.drawLine(a, b)
                painter.drawEllipse(b, 11, 11)
            if proposal.target is not None:
                label = self.tr("Агент предлагает подтвердить участие в треке")
            else:
                label = self.tr("Агент предлагает снять подтверждение")
            # Start above the related frames, then avoid neighbouring cards.
            tops = [self.drawing.cards[self._hosts.get(ref, ref)].top() for ref in (proposal.source, proposal.target)
                    if ref is not None and self._hosts.get(ref, ref) in self.drawing.cards]
            centre = (a + b) / 2 if b is not None else a
            self._proposal_label(painter, QPointF(centre.x(), min([centre.y(), *tops]) - 16), label, color, occupied)

    def _paint_drag(self, painter, shift=QPointF()):
        source = None
        if self._drag and self._drag[0] in ("link", "member"):
            source = self._drag[1]
        elif self.owner.pending_source is not None:
            source = self.owner.pending_source
        if source is None:
            return
        start = self.drawing.markers.get(source) or (self.drawing.cards[source].center() if source in self.drawing.cards else None)
        if start is None:
            return
        color = self._palette.kind("element")
        painter.setPen(QPen(color, 2, Qt.PenStyle.DashLine))
        painter.drawLine(start + shift, self._pointer)
        painter.setBrush(color)
        painter.drawEllipse(self._pointer, 4, 4)

    # --- hit testing and input --------------------------------------------

    def _hit_point(self, point: QPointF) -> QPointF:
        """Undo the temporary pan and scale of the last rendered picture."""
        if self._cache is None:
            return point
        scale, origin = self._camera()
        return self._cache[2] + (point - origin) * (self._cache[1] / scale)

    def _on_screen(self, rect: QRectF) -> QRectF:
        """Where a card of the last picture is now, the reverse of ``_hit_point``."""
        if self._cache is None:
            return rect
        scale, origin = self._camera()
        ratio = scale / self._cache[1]
        return QRectF(origin + (rect.topLeft() - self._cache[2]) * ratio, rect.size() * ratio)

    def _node_at(self, point: QPointF):
        return self._hit(point)[0]

    def _hit(self, point: QPointF) -> tuple:
        """(node, None), or (frame, hub) for a picture of that frame in the hub's open cloud."""
        over, ref = self._decks.node_at(point)
        if over:
            return ref, None
        point = self._hit_point(point)
        ref, distance = min(((ref, (dot - point).manhattanLength()) for ref, dot in self.drawing.dots.items()),
                            key=lambda row: row[1], default=(None, 1e9))
        if distance <= self.DOT + 1:   # the dot itself, also where another name lies over it
            return ref, None
        hovered = self.drawing.title_hits.get(self._hover)
        if hovered is not None and hovered.contains(point):   # it came up over the others
            return self._hover, None
        for named, title in self.drawing.title_hits.items():
            if title.contains(point):
                return named, None
        if distance <= 8:
            return ref, None
        current = self.owner.current
        # The card drawn last is on top: the top picture of a pile wins, then the markup in it.
        for ref in reversed(self.drawing.draw_refs):
            rect = self.drawing.cards.get(ref)
            if rect is None or (ref == current and not self._free):
                continue
            found = self._picture_at(point, self._ix[ref], rect, self.drawing)
            if ref.kind == "frame" and found is not None:
                markup = self._inside.get(self._ix[ref], ()) if self._on_screen(rect).width() >= self.MARKUP_FROM else ()
                for i in reversed(markup):   # the smallest box first
                    marker = self.drawing.markers.get(self._refs[i])
                    if marker is not None and self._marker_box(self._refs[i], marker, rect, 12.0).contains(point):
                        return self._refs[i], None
                return ref, None
            if self._ix[ref] in self._decks.members and rect.contains(point):
                return ref, None
            if found is not None:
                spread, _ = self.drawing.chip_cells[self._ix[ref]]
                return (found[2][1], ref) if spread >= 0.5 else (ref, None)
        return None, None

    def _links_at(self, point: QPointF):
        """Every link between the endpoints of a drawn line under ``point``: all reasons at once."""
        point = self._hit_point(point)
        stroker = QPainterPathStroker()
        stroker.setWidth(12)
        if self.drawing.group_bounds is None:
            self.drawing.group_bounds = _edges([path.controlPointRect() for path, _, _ in self.drawing.groups])
        reach = QRectF(point.x() - 8, point.y() - 8, 16, 16)
        candidates = [self.drawing.groups[i] for i in np.flatnonzero(_overlap(self.drawing.group_bounds, reach))]
        candidates.extend(row for row in self.drawing.accent_groups
                          if row[0].controlPointRect().adjusted(-8, -8, 8, 8).contains(point))
        pairs = []
        for path, pair, _ in candidates:
            if pair in pairs:
                continue
            if stroker.createStroke(path).contains(point):
                pairs.append(pair)
        found = [self._link_rows[r][1] for pair in pairs for r in self._links_by_pair[pair]]
        return tuple(dict.fromkeys(found))

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            point = QPointF(event.pos())
            ref = self._node_at(point)
            if ref is not None:
                QToolTip.showText(event.globalPos(), self._describe(ref), self)
                return True
            titles = []
            for link in self._links_at(point):
                title = self._link_titles[link.kind]
                if link.source.kind == "frame" and link.target.kind in SHARED and link.evidence:
                    title = self._counted(title, elements=link.evidence)
                elif link.reason:
                    title += " · " + self._link_titles[link.reason]
                if title not in titles:
                    titles.append(title)
            if titles:
                QToolTip.showText(event.globalPos(), "\n".join(titles), self)
                return True
            QToolTip.hideText()
            event.ignore()
            return True
        return super().event(event)

    def _describe(self, ref) -> str:
        row = self._rows.get(ref)
        lines = [self._label(ref), self._kind_titles.get(ref.kind, ref.kind)]
        if row is not None:
            node = row.node
            if node.description:
                lines.append(node.description)
            if ref.kind == "frame" and node.steps:
                lines.append(self.tr("Компьютерное зрение: {methods}").format(
                    methods=", ".join(map(self._method_title, node.steps))))
            elif len(node.steps) > 1:
                lines.append(self.tr("Шаги: {steps}").format(steps=" → ".join(map(self._method_title, node.steps))))
            if ref.kind in SHARED and node.members:
                lines.append(self._counted(self.tr("Используется"), frames=node.frames, elements=node.members))
            lines += (f"{cv_state_label(state) or state}: {count}"
                      for state, count in self.owner.cv_states(ref).items())
            if state_label(node):
                lines.append(self.tr("Состояние: {state}").format(state=state_label(node)))
            if not self._whole:
                lines.append(self.tr("Переходов от центра: {hops}").format(hops=row.hops))
        if ref in self._agent_only:
            lines.append(self.tr("Показан агентом"))
        hint = {
            "frame": self.tr("Нажатие открывает кадр, двойное — открывает для разметки"),
            "element": self.tr("Нажатие выбирает элемент; перетащите на другой элемент, чтобы связать"),
            "feature": self.tr("Нажатие выбирает признак на его изображении"),
            "observation": self.tr("Перетащите на элемент этого кадра, чтобы подтвердить участие в треке"),
        }.get(ref.kind, self.tr("Нажатие делает объект центром карты"))
        if self._decks.active and ref in self._decks.totals:
            hint = self.tr("Поверните колесо над стопкой: кадры разъедутся, и ближайший к указателю "
                           "откроется в рабочей области")
        elif self._decks.active and ref.kind == "frame":
            hint = self.tr("Нажатие открывает кадр в рабочей области")
        lines.append(hint)
        if self._references((ref,)):
            lines.append(self.tr("С Ctrl или Shift — выбрать несколько для агента"))
        return "\n".join(lines)

    def mousePressEvent(self, event):
        point = event.position()
        self._clicked = None
        self._release_picture()
        if self._free:
            self._free_wheel.stop()
        button = event.button()
        if button == Qt.MouseButton.RightButton:
            event.accept()
            return
        if button == Qt.MouseButton.MiddleButton and self._free:
            self._press = (point, None, QPointF(self._centre), None)
            event.accept()
            return
        ref, hub = self._hit(point)
        if button != Qt.MouseButton.LeftButton or (ref is None and not self._free):
            # Bound camera: the empty field belongs to the Canvas pasteboard (pan, zoom).
            event.ignore()
            return
        self._press = (point, ref, QPointF(self._centre), hub)
        event.accept()

    def mouseMoveEvent(self, event):
        point = event.position()
        self._pointer = point
        if self._press is None:
            aim = self._picture_anchor
            if aim is not None and (point - aim.point).manhattanLength() > _DRAG:
                found = self._displayed_picture(point)
                if found is None or (found[0], found[2]) != (aim.frame, aim.chip):
                    self._release_picture()
                    self._entering = None
            hover = self._node_at(point)
            if self._free and self._decks.active:
                self._decks.point_at(point, hover)
            links = self._links_at(point) if hover is None else ()
            if hover != self._hover or links != self._hover_links:
                self._hover, self._hover_links = hover, links
                self.setCursor(Qt.CursorShape.PointingHandCursor if hover else
                               (Qt.CursorShape.OpenHandCursor if self._free else Qt.CursorShape.ArrowCursor))
                self._repaint()
            elif self.owner.pending_source is not None:
                self._repaint()
            if hover is None and not self._free:
                event.ignore()
            return
        start, ref, centre, hub = self._press
        if self._drag is None and (point - start).manhattanLength() < _DRAG:
            return
        if self._drag is None:
            self._entering = None
            if self._decks.active and ref is not None:
                ref = self._decks.handle(ref)   # a folded deck moves as one, from an open one the map is dragged
                if ref is None and not self._free:
                    self._press = None
                    return
            if ref is None:
                self._flight.stop()
                self._free_wheel.stop()
                self._decks.release_aim()
                self._drag = ("pan",)
                self._pan_sample = None
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            elif hub is not None:
                # A picture in a cloud moves with its cloud; the frame's own card is elsewhere.
                self._drag = ("move", self._moved_with(hub))
            elif ref.kind == "element":
                self._drag = ("link", ref)
            elif ref.kind == "observation":
                self._drag = ("member", ref)
            elif ref not in self._hosts:
                self._drag = ("move", self._moved_with(ref))
            else:
                # Hosted features only support selection. A drag must not move their host.
                self._press = None
                return
        if self._drag[0] == "pan":
            self._centre = self._bounded_centre(centre - (point - start) / self._scale)
            self._track_pan()
        elif self._drag[0] == "move":
            delta = (point - start) / self._camera()[0]
            for ref, (x, y) in self._drag[1].items():
                i = self._ix[ref]
                self._target[ref] = self._target_list[i] = self._p[i] = (x + delta.x(), y + delta.y())
                self._v[i] = (0.0, 0.0)
            self._geometry_epoch += 1
        self._repaint()

    def _track_pan(self):
        """Predict at most 85 ms of travel. Ignore a stalled sample or a reversal."""
        now = perf_counter()
        previous, self._pan_sample = self._pan_sample, (now, self._centre)
        self._zoom_pivot = None
        if previous is None or now - previous[0] > 0.12:
            self._pan_lead = QPointF()
            return
        delta = (self._centre - previous[1]) * self._scale
        lead = delta * (0.085 / max(0.008, now - previous[0]))
        if QPointF.dotProduct(delta, self._pan_lead) < 0:
            self._pan_lead = QPointF()
            return
        limit = max(abs(lead.x()) / max(1, self.width()), abs(lead.y()) / max(1, self.height()))
        self._pan_lead = self._pan_lead * 0.4 + lead * (0.6 * min(1.0, 0.3 / max(limit, 1e-6)))

    def _moved_with(self, ref) -> dict:
        """Places of a dragged node with what lies in it and, in clouds, of the CV under its frame."""
        i = self._ix[ref]
        nodes = [ref]
        if self.strategy == "clouds" or self._decks.active:
            nodes += (self._refs[part] for part in self._columns.get(i, ()))
        for frame in (i, *self._decks.members.get(i, ())):
            nodes += (self._refs[part] for part in ((frame,) if frame != i else ()) + tuple(self._inside.get(frame, ())))
        return {node: self._pos(node) for node in nodes if self._pos(node) is not None}

    def mouseReleaseEvent(self, event):
        if self._press is None:
            event.ignore()
            return
        start, ref, *_ = self._press
        drag, self._drag, self._press = self._drag, None, None
        self.setCursor(Qt.CursorShape.OpenHandCursor if self._free else Qt.CursorShape.ArrowCursor)
        point = event.position()
        revision = self._revision
        if drag is None:
            picks = event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self._clicked = None if picks else (ref,)
            if picks:
                if ref is not None:
                    self._choose(ref, picks)
            elif ref is not None:
                self._click(ref, point)
            else:
                self._chosen = ()
        elif drag[0] == "move":
            if self._whole and self._free and not self._decks.active:
                self._dropped = tuple(drag[1])
            for n, node in enumerate(drag[1]):
                if n == 0 or node in self._memory:   # CV the user placed apart keeps its own place
                    for known in {node, self._shown_clip.get(node, node)}:
                        self._memory[known] = self._target[node]
                        self._placed.add(known)
            if self._free:
                self._centre = self._bounded_centre(self._centre)
        elif drag[0] in ("link", "member"):
            target = self._node_at(point)
            if target is not None and target != drag[1]:
                if drag[0] == "link" and target.kind == "element":
                    self._connect(drag[1], target, revision)
                elif drag[0] == "member" and target.kind == "element":
                    self._membership(drag[1], target, revision)
                elif drag[0] == "link" and target.kind == "observation":
                    self._membership(target, drag[1], revision)
        self._repaint()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.mousePressEvent(event)   # two quick clicks which choose, not one which opens
            return
        # The first click may have moved the map: another node can be under the pointer now.
        clicked, self._clicked = self._clicked, None
        ref = clicked[0] if clicked else self._node_at(event.position())
        if ref is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        if ref.kind == "frame":
            self._open(ref, edit=True)
        event.accept()

    def contextMenuEvent(self, event):
        ref = self._node_at(QPointF(event.pos()))
        if ref is None:
            event.ignore()
            return
        if ref not in self._chosen:   # the menu is about this object, not about the set beside it
            self._chosen = ()
        self._selected = ref
        self._repaint()
        self._menu_for(ref, event.globalPos())
        event.accept()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            event.ignore()
            return
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if self._free:
            self._wheel_free(event, event.position())
            event.accept()
            return
        if delta < 0 and self._can_take_wheel():
            self._enter_free()
            self._wheel_free(event, event.position())
            event.accept()
            return
        event.ignore()

    def leaveEvent(self, event):
        self._release_picture()
        if self._hover is not None or self._hover_links:
            self._hover, self._hover_links = None, ()
            self._repaint()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        key = command_key(event)
        modifiers = event.modifiers()
        selected = self._selected or self._focus or self.owner.current
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down) \
                and not modifiers & Qt.KeyboardModifier.AltModifier:
            self._move_selection(key, selected)
        elif key == Qt.Key.Key_Left and modifiers & Qt.KeyboardModifier.AltModifier or key == Qt.Key.Key_Backspace:
            self.go_back()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and selected is not None:
            if modifiers & Qt.KeyboardModifier.ShiftModifier and selected.kind == "frame":
                self._open(selected, edit=True)
            else:
                self._click(selected)
        elif key == Qt.Key.Key_Space and selected is not None:
            self._centre_on(selected)
        elif key == Qt.Key.Key_Home:
            self.go_home()
        elif key == Qt.Key.Key_F:
            self.fit_all()
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_free(1.25, QPointF(self.width() / 2, self.height() / 2))
        elif key == Qt.Key.Key_Minus:
            self.zoom_free(0.8, QPointF(self.width() / 2, self.height() / 2))
        elif key == Qt.Key.Key_Escape:
            if self.owner.pending_source is not None:
                self._start(None, self._revision)
            elif self._chosen:
                self._chosen = ()
                self._repaint()
            elif self._free:
                self._return_to_image()
        elif key == Qt.Key.Key_Menu and selected is not None and selected in self.drawing.cards:
            self._menu_for(selected, self.mapToGlobal(self._on_screen(self.drawing.cards[selected]).center().toPoint()))
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _return_to_image(self):
        """Esc in the free map: fly to the current frame and give the camera back."""
        rect = self._world_rect(self.owner.current)
        if rect is None:
            self._leave_free()
            return
        target = self.view.base_image.width() * self._handoff_scale(0.30)
        self._scale = target / rect.width()
        self._centre = rect.center()
        screen = self._screen_rect(self.owner.current)
        if self.owner.view.display == "show":
            self._apply(self._revision, display="auto")
        self._hand_back(screen)

    def _move_selection(self, key, selected):
        if selected not in self.drawing.cards and selected not in self.drawing.markers:
            self._selected = next(iter(self.drawing.cards), None)
            self._repaint()
            return
        origin = self.drawing.markers.get(selected) or self.drawing.cards[selected].center()
        direction = {Qt.Key.Key_Left: QPointF(-1, 0), Qt.Key.Key_Right: QPointF(1, 0),
                     Qt.Key.Key_Up: QPointF(0, -1), Qt.Key.Key_Down: QPointF(0, 1)}[key]
        best, score = None, None
        for ref, point in [*((r, rect.center()) for r, rect in self.drawing.cards.items()), *self.drawing.markers.items()]:
            if ref == selected:
                continue
            delta = point - origin
            along = delta.x() * direction.x() + delta.y() * direction.y()
            if along <= 2:
                continue
            across = abs(delta.x() * direction.y() - delta.y() * direction.x())
            value = along + 2.5 * across
            if score is None or value < score:
                best, score = ref, value
        if best is not None:
            self._selected = best
            if self._free and best in self.drawing.cards and not QRectF(self.rect()).adjusted(40, 40, -40, -40).contains(
                    self._on_screen(self.drawing.cards[best]).center()):
                rect = self._world_rect(best)
                if rect is not None:
                    self._fly(rect.center())
            self._repaint()

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.view and kind == QEvent.Type.Wheel and not self._free:
            if (not event.modifiers() & Qt.KeyboardModifier.ControlModifier
                    and (event.angleDelta().y() or event.pixelDelta().y()) < 0 and self._can_take_wheel()):
                self._enter_free()
                self._wheel_free(event, QPointF(self.view.mapTo(self.parentWidget(), event.position().toPoint())))
                return True
            return False
        if kind == QEvent.Type.MouseButtonPress:
            self._clicked = None   # a click of its own on Canvas, not the second one on the map
        if watched is self.view:
            if kind == QEvent.Type.MouseButtonDblClick and self._clicked is not None:
                # The first click opened a frame and the image has already taken the map's place.
                (ref,), self._clicked = self._clicked, None
                if ref is not None and event.button() == Qt.MouseButton.LeftButton:
                    if ref.kind == "frame":
                        self._open(ref, edit=True)
                    return True
            # A zoom or pan of the Canvas moves the bound camera; the scene is unchanged.
            if kind in (QEvent.Type.Move, QEvent.Type.Resize):
                if self._canvas_seen is not None and not self.view.viewport_update_in_progress:
                    # A new image or pane size moves it too, outside any camera command.
                    self._canvas_seen = (self._canvas_seen[0], self.view.pos())
                self._follow_camera()
            elif kind in (QEvent.Type.Show, QEvent.Type.Hide):
                self.schedule()
        elif kind in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            self.schedule()
        return False

    # --- commands ---------------------------------------------------------

    def _choose(self, ref, modifiers):
        """Ctrl adds an object to the set or takes it out. Shift only adds, as on Canvas; between frames
        and clips it adds all that stand there on the timeline, for the map itself has no order."""
        if not self._references((ref,)):
            self._status(self.tr("Этот объект нельзя отправить агенту, поэтому в набор он не входит."))
            return
        chosen = dict.fromkeys(self._chosen)
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            anchor = self._selected if self._selected in chosen else self.owner.current
            clips = self.owner.clip_spans()
            ends = [self._span(node, clips) for node in (anchor, ref) if node is not None]
            if len(ends) == 2 and all(ends):
                low, high = min(first for first, _ in ends), max(last for _, last in ends)
                inside = {node: indices[0] for node, indices in self._indices.items()
                          if indices and low <= indices[0] <= high}
                chosen.update(dict.fromkeys(inside))
                places = sorted(inside.values())
                for node in self._rows:   # a clip stands for its frames which are not on the map
                    first, last = clips.get(node.id, (-1, -1)) if node.kind == "clip" else (-1, -1)
                    if low <= first and last <= high and (
                            bisect_right(places, last) - bisect_left(places, first) <= last - first):
                        chosen[node] = None
            chosen[ref] = None
        elif ref in chosen:
            del chosen[ref]
        else:
            chosen[ref] = None
        self._chosen = tuple(chosen)
        self._selected = ref if ref in chosen else None

    def _span(self, ref, clips) -> tuple[int, int] | None:
        """The first and the last frame of a clip or a frame on the timeline."""
        if ref.kind == "clip":
            return clips.get(ref.id)
        indices = self._indices.get(ref)
        return (indices[0], indices[0]) if indices else None

    def _references(self, refs) -> list[dict]:
        """The objects as the chat takes them: frames and clips in the order of the timeline, then the rest."""
        found, frames = [], set()
        clips = self.owner.clip_spans() if any(ref.kind == "clip" for ref in refs) else {}
        for ref in refs:
            if ref.kind in ("element", "feature"):
                found.append({"object_kind": ref.kind, "id": ref.id})
            elif span := self._span(ref, clips):
                frames.update(range(span[0], span[1] + 1))
        runs = TimelineFrameProjection(max(frames) + 1, tuple(sorted(frames))).intersect_ranges(
            0, max(frames)) if frames else ()
        return [{"start_frame": first, "end_frame": last} for first, last in runs] + found

    def _click(self, ref, at: QPointF | None = None):
        self._selected, self._chosen = ref, ()
        i = self._ix.get(ref, -1)
        if self._decks.active:
            if i in self._decks.members:
                self._decks.approach(i)
            else:
                self._activate(ref, at)
            return
        # A folded pile opens by coming closer, not by a click on one picture. Where the
        # neighbours leave it no room, coming closer changes nothing: the click acts at once.
        cloud = self.drawing.chip_cells.get(i)
        if cloud is not None and cloud[0] < 0.5 and not self._cloud_crowded(i):
            self._approach_cloud(i)
            return
        hub = self._pile_of.get(i, i if i in self._piles else -1)
        if hub >= 0 and self.drawing.pile_spread.get(hub, 1.0) < 0.6 and hub not in self.drawing.crowded:
            self._approach(hub)
            return
        self._activate(ref, at)

    def _open_preview(self, ref):
        """A preview in a side stack is already readable: no pile on the map is in between."""
        self._selected = ref
        self._activate(ref)

    def _activate(self, ref, at: QPointF | None = None):
        revision = self._revision
        node = self._rows.get(ref)
        if ref.kind == "frame" and len(self._indices.get(ref, ())) > 1:
            menu = QMenu(self)
            menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._placements(menu, ref, revision, 0)
            rect = self.drawing.cards.get(ref) if self.isVisible() else None
            menu.popup(self.mapToGlobal(self._on_screen(rect).center().toPoint()) if rect else self.cursor().pos())
            return
        if (ref.kind in {"element", "feature", "observation"} or ref.scope == "material"
                or self._indices.get(ref) or (node is not None and node.node.entry is not None)):
            self._navigate(ref, revision, at=at)
        else:
            self._centre_on(ref)

    def _approach(self, hub: int):
        """Bring the camera close enough for the pile at ``hub`` to spread into its pictures."""
        rects, _, _ = self._geometry()
        members = [m for m in self._piles.get(hub, ()) if self._target_list[m] is not None]
        if not members or rects[hub] is None:
            return
        scale, _ = self._camera()
        world_width = sum(self._node_size[m][0] * depth_factor(self._node_depth[m], self.depth_mode)
                          for m in members) / len(members)
        target = (self.PILE_OPEN * 1.2) / max(world_width, 1e-6)
        point = rects[hub].center()
        if not self._free and QRectF(self.rect()).contains(point):
            ratio = target / scale
            view = self.view
            area = view.parentWidget().parentWidget()

            def apply(value, anchor):
                origin = QPointF(view.mapTo(area.viewport(), QPoint(0, 0)))
                self._zoom.apply_zoom_with_anchor(view, area, value, anchor - origin)

            self._view_transform.smooth_wheel.go(view.scale_factor, CANVAS_ZOOM.clamp(view.scale_factor * ratio),
                                                 point, apply)
            return
        goal = self._target_list[hub]
        self._remember()
        self._fly(QPointF(*goal), target)

    def _approach_cloud(self, i: int):
        """Come close enough for a node's pictures to open into a readable cloud."""
        rects, _, _ = self._geometry()
        if rects[i] is None:
            return
        scale, _ = self._camera()
        factor = depth_factor(self._node_depth[i], self.depth_mode)
        target = self.CLOUD_OPEN * 1.1 / (0.42 * factor)
        self._zoom_towards(rects[i].center(), self._target_list[i], scale, target)

    def _zoom_towards(self, point, goal, scale, target):
        if not self._free and QRectF(self.rect()).contains(point):
            view = self.view
            area = view.parentWidget().parentWidget()

            def apply(value, anchor):
                origin = QPointF(view.mapTo(area.viewport(), QPoint(0, 0)))
                self._zoom.apply_zoom_with_anchor(view, area, value, anchor - origin)

            self._view_transform.smooth_wheel.go(
                view.scale_factor, CANVAS_ZOOM.clamp(view.scale_factor * target / scale), point, apply)
            return
        if goal is not None:
            self._remember()
            self._fly(QPointF(*goal), target)

    # Pixels of a frame width at which a node the camera is sent to can be told from its neighbours.
    NODE_SCALE = 160.0

    def _centre_on(self, ref, *_):
        self._remember()
        if self._whole:   # the map stays as it is, the camera goes to the node
            self._selected = ref
            i = self._ix.get(ref, -1)
            deck = self._decks.deck_of.get(i, i)
            if deck in self._decks.members:
                self._decks.approach(deck)
                return
            rect = self._world_rect(ref)
            if rect is not None:
                self._fly(rect.center(), max(self._scale, self.NODE_SCALE / 2) if self._free else self.NODE_SCALE)
            return
        self._apply(self._revision, focus=ref)
        if self._free:
            rect = self._world_rect(ref)
            if rect is not None:
                self._fly(rect.center())

    def _open(self, ref, *_, edit: bool, nearest: bool = False, drawn: QRectF | None = None,
              chip: tuple | None = None, index: int | None = None):
        # In decks the camera comes to the card, and the frame opens where it has got to.
        flies = edit and self._free and self._decks.active and ref in self._ix
        frame = self._clip_covers.get(ref, ref)
        if frame == self.owner.current and (index is None or self.owner.at_placement(index)):
            if flies:
                self._decks.fly_into(ref)
            if edit and self._decks.landing is None:
                self._show_for_markup()
            return
        if edit and self._opening() and self._entering.frame == frame and (flies or not self._entering.edit):
            self._entering = replace(self._entering, edit=True)   # already loading after the first click
            return
        self._remember()
        self._decks.landing = ref if flies else None
        # Mark the arrival before asking for the frame: Canvas may load and place it
        # (and move its camera) before navigate returns.
        self._entering = self._begin_entering(frame, drawn, chip, edit, index=index) if self._free or edit else None
        try:
            self.owner.navigate(ref, self._revision, index=index, nearest=nearest)
        except ValueError as error:
            self._entering = self._decks.landing = None
            if str(error) == "choose_placement":
                menu = QMenu(self)
                menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                self._placements(menu, ref, self._revision, 0)
                menu.popup(self.cursor().pos())
            else:
                self._status(self.tr("Переход недоступен. Проверьте источник и состояние таймлайна."))
            return
        except RuntimeError:
            self._entering = self._decks.landing = None
            self._status(self.tr("Переход недоступен. Проверьте источник и состояние таймлайна."))
            return
        if flies:
            self._decks.fly_into(ref)
        if self._arrived(self.owner.current) and self._entering.frame == frame:
            self._arrive(frame)

    def _menu_for(self, ref, global_pos):
        revision = self._revision
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if ref in self._chosen and len(self._chosen) > 1:
            menu.addSection(self.tr("Выбрано объектов: {count}").format(count=len(self._chosen)))
            add_message_action(menu, self.view, self._references(self._chosen))
            menu.popup(global_pos)
            return
        menu.addSection(self._label(ref))
        menu.addAction(self.tr("В центр карты"), partial(self._centre_on, ref))
        if ref.kind == "frame":
            menu.addAction(self.tr("Открыть для разметки"), partial(self._open, ref, edit=True))
            side = self._side_of.get(ref)
            if side in self._open_sides() and not self._full():
                menu.addAction(self.tr("Свернуть ветку в стопку"), partial(self.collapse, side))
            elif side is not None and not self._full():
                menu.addAction(self.tr("Развернуть ветку"), partial(self.expand, side))
        if self._indices.get(ref):
            self._placements(menu, ref, revision, 0)
        if ref.kind == "clip":
            menu.addAction(self.tr("Название и описание клипа…"), partial(self._edit_clip_text, ref))
        if ref.kind == "observation":
            self._membership_actions(menu, ref, revision)
        if ref.kind == "element":
            first = self.owner.pending_source
            if first and first != ref:
                menu.addAction(self.tr("Связать с выбранным элементом"), partial(self._connect, first, ref, revision))
            menu.addAction(self.tr("Начать связь"), partial(self._start, ref, revision))
        if ref != self._focus and ref.kind != "frame":
            hide = menu.addAction(self.tr("Скрыть: {kind}").format(kind=self._kind_titles.get(ref.kind, ref.kind)))
            hide.triggered.connect(partial(self._apply, revision,
                                           hidden_nodes=self._base_view().hidden_nodes | {ref.kind}))
        if references := self._references((ref,)):
            add_message_action(menu, self.view, references)
        menu.popup(global_pos)

    def _edit_clip_text(self, ref, _checked=False):
        # The timeline owner finds the clip itself and answers for a stale one.
        self.owner.capture.controller.edit_timeline_clip_text({"clip_id": ref.id})

    def _base_view(self):
        """What a command changes: the view the user set, not the wider one of a zoomed out map."""
        return self.owner.view if self.owner.presenting else self.owner.user_view

    def _apply(self, revision, _checked=False, *, widening: int | None = None, **changes):
        try:
            if changes.keys() & {"focus", "limit", "hops", "hidden_nodes", "hidden_links"}:
                changes.setdefault("offset", 0)
            if widening is None:
                # A chosen centre or reach is what the user wants to see, a filter goes with the wider map.
                chosen = changes.keys() & {"focus", "limit", "hops"}
                widening = 0 if chosen or self.owner.presenting else self.owner.widening
            base = self._base_view()
            focus = changes.get("focus", base.focus)
            if focus is not None and focus.kind in changes.get("hidden_nodes", base.hidden_nodes):
                changes["focus"] = None   # the kind of the centre is hidden, the map goes back to the open frame
            self.owner.present(replace(base, **changes), revision, widening=widening)
        except ValueError:
            self._status(self.tr("Карта изменилась. Выберите объект ещё раз."))

    def _apply_preset(self, name, revision, _checked=False):
        try:
            self.owner.present(preset_view(self._base_view(), name), revision)
        except ValueError:
            self._status(self.tr("Карта изменилась. Выберите представление ещё раз."))

    def _fill_views(self, menu):
        menu.clear()
        revision, view = self.owner.revision, self._base_view()
        current = active_preset(view)
        for name in PRESETS:
            action = menu.addAction(self._preset_titles[name])
            action.setCheckable(True)
            action.setChecked(name == current)
            action.triggered.connect(partial(self._apply_preset, name, revision))
        menu.addSeparator()
        menu.addAction(self.tr("Вид карты…"), self.show_settings)

    # --- appearance (the gear) ---------------------------------------------

    def _viewed(self) -> dict:
        """When each frame was last on screen: the Canvas image history (arrows above Canvas)."""
        history = getattr(self._main_window, "canvas_image_history", None)
        if history is None:
            return {}
        try:
            shown = history.last_shown(include_agent=self.appearance.agent_views)
        except Exception:  # an order hint must never break the map
            return {}
        return {Ref("frame", frame): when for frame, when in shown.items()}

    def _short_depth_titles(self) -> dict:
        return {"perspective": self.tr("Перспектива"), "scale": self.tr("Размер"), "flat": self.tr("Плоско")}

    def _short_strategy_titles(self) -> dict:
        return {"clouds": self.tr("Облака"), "strata": self.tr("Слои"),
                "radial": self.tr("Кольца"), "force": self.tr("Силовая")}

    def show_settings(self, *_):
        if self.settings is None:
            self.settings = MapSettingsPanel(self.settings_button)
            self.settings.changed.connect(self.set_appearance)
            self.settings.reach_changed.connect(self._set_reach)
            self.settings.relayout.connect(self.relayout)
            self.settings.retranslate(self._short_strategy_titles(), self._short_depth_titles())
        self._sync_settings()
        anchor = self.settings_button if self.settings_button.isVisible() else self.hud.view_button
        self.settings.popup_under(anchor)

    def _sync_settings(self):
        """The gear shows the reach the user set. A map widened by zooming out does not change it."""
        view = self.owner.user_view
        self.settings.sync(self.appearance, view.hops, view.limit)

    def set_appearance(self, appearance: MapAppearance):
        """Apply a look chosen in the gear and remember it on this machine."""
        old, self.appearance = self.appearance, appearance
        if old != appearance:
            self._release_picture()
        if ((old.strategy, old.spread, old.extent, old.clips)
                != (appearance.strategy, appearance.spread, appearance.extent, appearance.clips)):
            self.strategy = appearance.strategy
            self._jobs.cancel()
            self._forget_places()
            if self._free:
                # Another shape of the graph has another extent: the overview shows all of it
                # again, instead of the place where the previous layout happened to be.
                self._fit_pending = True
            self._rebuild()
        if old.signals != appearance.signals:
            self._set_signals(appearance.signals)
        if old.agent_views != appearance.agent_views:
            self._rebuild()   # stacks are ordered when the scene is applied
        self.depth_mode = appearance.depth_mode
        if self.settings is not None and self.settings.isVisible():
            self._sync_settings()
        self._reset_sheets()
        self._cache = None
        self._geometry_epoch += 1
        self._save_timer.start()
        self._repaint()

    def set_minimap_enabled(self, enabled: bool):
        self.minimap_enabled = bool(enabled)
        if self.isVisible():
            self._place_hud()

    def _save_appearance(self):
        try:
            self._local_state.save_project_map_appearance(self.appearance.to_payload())
        except Exception:
            self._status(self.tr("Не удалось запомнить вид карты."))

    def _set_reach(self, name, value):
        try:
            self.owner.present(replace(self.owner.user_view, **{name: value}, offset=0), self.owner.revision)
        except ValueError:
            self._status(self.tr("Карта изменилась. Выберите объект ещё раз."))
        if self.settings is not None and self.settings.isVisible():
            self._sync_settings()

    def _set_signals(self, enabled):
        self.signals_enabled = bool(enabled)
        if self.appearance.signals != self.signals_enabled:
            self.appearance = replace(self.appearance, signals=self.signals_enabled)
            self._save_timer.start()
        if self.signals_enabled and self.isVisible() and self.drawing.signals:
            self._signal_timer.start()
        else:
            self._signal_timer.stop()
        self.update()

    def _set_depth_mode(self, mode, _checked=False):
        self.set_appearance(replace(self.appearance, depth_mode=mode))

    def _set_strategy(self, name, _checked=False):
        self.set_appearance(replace(self.appearance, strategy=name))

    def relayout(self, *_):
        """Forget remembered positions of this scene and arrange it again."""
        self._jobs.cancel()
        self._forget_places(self._rows)
        self._rebuild()

    def _forget_places(self, refs=None):
        self._anew = True
        for ref in [*self._memory, *self._centres] if refs is None else [*refs, *self._shown_clip.values()]:
            self._memory.pop(ref, None)
            self._centres.pop(ref, None)
            self._placed.discard(ref)

    def _options(self):
        menu = self.button.menu()
        menu.clear()
        revision, view = self.owner.revision, self._base_view()
        if self.owner.index_state in {"failed", "ready"}:
            menu.addAction(self.tr("Перестроить карту"), self.owner.invalidate)
        if self.owner.index_state == "ready" and not self._whole:
            scene = self.owner.scene()
            if scene.next_offset is not None:
                menu.addAction(self.tr("Следующие связи"), partial(self._apply, revision, offset=scene.next_offset))
            if view.offset:
                menu.addAction(self.tr("Первые связи"), partial(self._apply, revision, offset=0))
        if self.owner.presenting:
            menu.addAction(self.tr("Завершить показ агента"), partial(self._restore, revision))
            menu.addSeparator()
        for value, label in (("auto", self.tr("При отдалении")), ("show", self.tr("Показать карту")),
                             ("hide", self.tr("Скрыть карту"))):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(view.display == value)
            action.triggered.connect(partial(self._apply, revision, display=value))
        menu.addSection(self.tr("Представление"))
        current = active_preset(view)
        for name in PRESETS:
            action = menu.addAction(self._preset_titles[name])
            action.setCheckable(True)
            action.setChecked(name == current)
            action.triggered.connect(partial(self._apply_preset, name, revision))
        kinds = menu.addMenu(self.tr("Объекты"))
        for label, group in (
            (self.tr("Клипы и разделы"), {"clip", "clip_group"}),
            (self.tr("Разметка"), {"element", "feature", "group"}),
            (self.tr("Треки"), {"track", "observation"}),
            (self.tr("Обучение и модели"), {"dataset_version", "training_run", "trained_model"}),
            (self.tr("Датасеты"), {"dataset", "dataset_model", "class", "sample", "annotation"}),
            (self.tr("Компьютерное зрение"), {"method", "cv_binding", "cv_result"}),
        ):
            action = kinds.addAction(label)
            action.setCheckable(True)
            shown = not group <= view.hidden_nodes
            action.setChecked(shown)
            hidden = view.hidden_nodes | group if shown else view.hidden_nodes - group
            action.triggered.connect(partial(self._apply, revision, hidden_nodes=hidden))
        links = menu.addMenu(self.tr("Связи"))
        for kind, label in self._link_titles.items():
            action = links.addAction(label)
            action.setCheckable(True)
            action.setChecked(kind not in view.hidden_links)
            action.triggered.connect(partial(self._apply, revision, hidden_links=view.hidden_links ^ {kind}))
        menu.addSeparator()
        menu.addAction(self.tr("Вид карты…"), self.show_settings)
        if self._whole:
            menu.addAction(self.tr("Вернуться к текущему кадру"), self.go_home)
        else:
            menu.addAction(self.tr("Вернуться к текущему кадру"), partial(self._apply, revision, focus=None))
            menu.addAction(self.tr("Развернуть все ветки"), self.expand_all)
            menu.addAction(self.tr("Свернуть ветки в стопки"), self.collapse)
        if self.owner.pending_source:
            menu.addAction(self.tr("Отменить создание связи"), partial(self._start, None, revision))

    def _restore(self, revision, _checked=False):
        if revision == self.owner.revision:
            self.owner.restore_user_view(revision)

    def _placements(self, menu, key, revision, start):
        if revision != self.owner.revision:
            return
        page = self.owner.placements(key, revision, start=start)
        for index in page.indices:
            menu.addAction(self.tr("К кадру {number}").format(number=index + 1),
                           partial(self._navigate, key, revision, index))
        if page.next_start is not None:
            more = menu.addMenu(self.tr("Следующие вхождения"))
            more.aboutToShow.connect(partial(self._more_placements, more, key, revision, page.next_start))

    def _more_placements(self, menu, key, revision, start):
        menu.clear()
        self._placements(menu, key, revision, start)

    def _membership_actions(self, menu, key, revision):
        if revision != self.owner.revision:
            return
        node = self._rows[key].node
        if node.observation.element_id:
            menu.addAction(self.tr("Снять подтверждение элемента"), partial(self._membership, key, None, revision))
            return
        for element, row in self._rows.items():
            if element.kind != "element":
                continue
            try:
                self.owner.plan_membership(key, element, revision)
            except ValueError:
                continue
            menu.addAction(self.tr("Подтвердить элемент {name} ({id})").format(name=row.node.label, id=element.id),
                           partial(self._membership, key, element, revision))

    def _membership(self, observation, element, revision, _checked=False):
        try:
            self.owner.set_membership(observation, element, revision)
        except (ValueError, RuntimeError, LookupError, OSError):
            self._status(self.tr("Проверьте наблюдение, исходный кадр и доступность элемента."))

    def _start(self, key, revision, _checked=False):
        if revision == self.owner.revision:
            self.owner.start_connection(key, revision)
            if key:
                self._status(self.tr("Откройте меню второго элемента для создания связи."))
            else:
                self._status(self.tr("Создание связи отменено."))
            self._update_hud()
            self._repaint()

    def _connect(self, first, second, revision, _checked=False):
        try:
            self.owner.connect_elements(first, second, revision)
        except ValueError:
            self._status(self.tr("Проверьте доступность обоих элементов на карте."))

    def _navigate(self, key, revision, index=None, _checked=False, *, at: QPointF | None = None):
        self._remember()
        target = self._clip_covers.get(key, key)
        if key in self._clip_covers:
            index = self._rows[key].node.entry
        if key.kind in {"element", "feature"}:
            target = self._hosts.get(key, key)
        if self._decks.active and key == target and key.kind == "frame" and index is None:
            self._open(key, edit=True)   # a card is opened to be worked with
            return
        flies = self._free and self._decks.active and target in self._ix
        self._decks.landing = target if flies else None
        # As in _open: the arrival is known before Canvas starts loading the frame. A click on
        # a picture in another node's cloud opens the frame where that picture is.
        drawn = chip = None
        if at is not None and self._free:
            found, rect, where = self._frame_under(at)
            if found == target:
                drawn, chip = rect, where
        # Beside the image nothing arrives, but the second click of a double one comes while the
        # frame is loading: see _open.
        self._entering = (self._begin_entering(target, drawn, chip, edit=self._decks.active, index=index)
                          if target.kind == "frame" and (self._free or target != self.owner.current) else None)
        try:
            self.owner.navigate(key, revision, index=index)
        except (ValueError, RuntimeError):
            self._entering = self._decks.landing = None
            self._status(self.tr("Переход недоступен. Проверьте источник и состояние таймлайна."))
            return
        if flies:
            self._decks.fly_into(target)
        if self._free and self._arrived(self.owner.current) and self._entering.frame == target:
            self._arrive(target)
        # A frame opened in a widened overview is one more look around: the map stays as wide.
        wide = self.owner.widening if self._free and not self.owner.presenting else 0
        self._apply(self.owner.revision, focus=None, widening=wide,
                    display="auto" if not self._free else self.owner.view.display)
