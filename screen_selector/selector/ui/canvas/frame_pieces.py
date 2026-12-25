"""Attached pieces of the shown frame on Canvas: hover highlight, their menu, moving one.

Canvas shows a composite frame as one image. The pieces attached to it are
known rectangles of that image (``frame_layout``), so the piece under the
pointer is highlighted lightly and has its own commands in the Canvas menu:
move it, remove it, repack all pieces, trim the empty margins. Every command
is the snip owner's layout edit (``ScreenSnipController.edit_frame_layout``),
the one an agent uses, so the image revision, the markup and Undo are the same.

Moving is a short mode: the piece's outline follows the pointer, a click puts
the piece there, Esc or the right button leaves it where it was.
"""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from screen_selector.selector.application.frame_layout import FrameLayout, LayoutEditError, move_piece
from screen_selector.selector.domain.canvas_render_snapshot import freeze_canvas_render_value
from screen_selector.selector.ui.canvas.rendering.view_aid_registry import CanvasViewAidDefinition

VIEW_AID = "frame_pieces"
HOVER, ALLOWED, REFUSED = QColor("#38bdf8"), QColor("#4ade80"), QColor("#f87171")


def _normalize(payload: object) -> object:
    return freeze_canvas_render_value(dict(payload)) if isinstance(payload, Mapping) else {}


def _draw(painter: QPainter, payload: object, context) -> None:
    if not isinstance(payload, Mapping) or not payload:
        return
    for key, color, style, alpha in (("hover", HOVER, Qt.PenStyle.SolidLine, 26),
                                     ("ghost", None, Qt.PenStyle.DashLine, 44)):
        rect = payload.get(key)
        if rect is None:
            continue
        if color is None:
            color = ALLOWED if payload.get("ghost_allowed") else REFUSED
        fill = QColor(color)
        fill.setAlpha(alpha)
        pen = QPen(color, 1.5, style)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawRect(QRectF(*rect))


def _hit(payload: object, point: QPointF) -> dict | None:
    if not isinstance(payload, Mapping):
        return None
    for row in payload.get("pieces") or ():
        x, y, w, h = row["rect"]
        if QRectF(x, y, w, h).contains(point):
            return {"id": row["id"], "rect": [x, y, w, h]}
    return None


class FramePiecesCanvasController(QObject):
    """Shows and edits the attached pieces of the frame Canvas shows."""

    def __init__(self, main_window, snip_controller, parent: QObject | None = None) -> None:
        super().__init__(parent or snip_controller)
        self.main_window = main_window
        self.snip = snip_controller
        self.frame_index = -1
        self.layout: FrameLayout | None = None
        self.hovered = ""
        self.moving = ""  # the piece that follows the pointer
        self._ghost: tuple[int, int] | None = None
        self._view = getattr(getattr(main_window, "canvas_controller", None), "view", None)
        if self._view is None:
            return
        self._view.register_view_aid(
            CanvasViewAidDefinition(VIEW_AID, "view_aids", _normalize, _draw, _hit, 135), initial_payload={})
        self._view.installEventFilter(self)
        canvas = main_window.canvas_controller
        canvas.source_image_changed.connect(lambda *_args: self.refresh())
        snip_controller.finished.connect(lambda *_args: self.refresh())

    # -- state -------------------------------------------------------------------------

    def refresh(self) -> None:
        """Read the panel of the shown frame again; a mode in progress ends."""
        shown = self.snip.placement.shown_frame_layout()
        self.frame_index, self.layout = shown if shown is not None else (-1, None)
        self.hovered = self.moving = ""
        self._ghost = None
        self._publish()

    def _publish(self) -> None:
        if self._view is None:
            return
        layout, payload = self.layout, {}
        if layout is not None and layout.pieces:
            payload["pieces"] = [{"id": piece.id, "rect": [piece.rect.x, piece.rect.y, piece.rect.w, piece.rect.h]}
                                 for piece in layout.pieces]
            piece = layout.piece(self.moving or self.hovered)
            if piece is not None:  # under the pointer, or the one being moved: where it is now
                payload["hover"] = [piece.rect.x, piece.rect.y, piece.rect.w, piece.rect.h]
            if piece is not None and self.moving and self._ghost is not None:
                payload["ghost"] = [self._ghost[0], self._ghost[1], piece.rect.w, piece.rect.h]
                payload["ghost_allowed"] = self._allowed(*self._ghost)
        self._view.apply_shared_overlay(VIEW_AID, payload)

    def piece_at(self, point: QPointF) -> str:
        """ID of the attached piece under an image point, or ``""``."""
        if self.layout is None:
            return ""
        region = self.layout.region_of(float(point.x()), float(point.y()))
        return "" if region == "base" else region

    def hover_at(self, point: QPointF | None) -> None:
        piece = "" if point is None else self.piece_at(point)
        if piece != self.hovered:
            self.hovered = piece
            self._publish()

    # -- moving ------------------------------------------------------------------------

    def start_move(self, piece_id: str) -> bool:
        """Let the piece's outline follow the pointer until a click or Esc."""
        if self.layout is None or self.layout.piece(piece_id) is None or self.snip.active:
            return False
        self.moving, self._ghost = piece_id, None
        self._view.setFocus(Qt.FocusReason.OtherFocusReason)
        self._notify(self.tr("Щёлкните новое место вырезки. Esc или правая кнопка — отмена."))
        self._publish()
        return True

    def cancel_move(self) -> None:
        if self.moving:
            self.moving, self._ghost = "", None
            self._publish()

    def _allowed(self, x: int, y: int) -> bool:
        try:
            move_piece(self.layout, self.moving, x, y)
        except LayoutEditError:
            return False
        return True

    def move_to(self, point: QPointF) -> None:
        """The outline's place for a pointer position: the piece centred on it, inside the image."""
        piece = self.layout.piece(self.moving) if self.layout is not None else None
        if piece is None:
            return
        self._ghost = (max(0, int(round(point.x() - piece.rect.w / 2.0))),
                       max(0, int(round(point.y() - piece.rect.h / 2.0))))
        self._publish()

    def drop(self) -> bool:
        """Put the moving piece where its outline is, through the owner's layout edit."""
        piece_id, ghost, frame_index = self.moving, self._ghost, self.frame_index
        if not piece_id or ghost is None:
            return False
        if not self._allowed(*ghost):
            self._notify(self.tr("Здесь вырезка наложится на другую часть кадра."))
            return False
        self.cancel_move()
        return self.snip.edit_frame_layout_from_user(
            frame_index, {"kind": "move", "piece_id": piece_id, "x": ghost[0], "y": ghost[1]})

    def _notify(self, message: str) -> None:
        notify = getattr(self.main_window, "update_status_bar", None)
        if callable(notify):
            notify(message)

    # -- events ------------------------------------------------------------------------

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if watched is not self._view or self.layout is None or not self.layout.pieces:
            return False
        kind = event.type()
        if self.moving:
            if kind == QEvent.Type.MouseMove:
                self.move_to(self._view.map_widget_to_canvas(event.position()))
                return True
            if kind == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    self.move_to(self._view.map_widget_to_canvas(event.position()))
                    self.drop()
                else:
                    self.cancel_move()
                return True
            if kind in (QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
                return True
            if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.cancel_move()
                return True
            return False
        if kind == QEvent.Type.MouseMove:
            pressed = event.buttons() != Qt.MouseButton.NoButton
            self.hover_at(None if pressed else self._view.map_widget_to_canvas(event.position()))
        elif kind == QEvent.Type.Leave:
            self.hover_at(None)
        return False

    # -- menu --------------------------------------------------------------------------

    def add_menu_actions(self, menu, point: QPointF) -> list:
        """Commands of the piece under ``point`` and of the panel, appended to a Canvas menu."""
        layout = self.layout
        if layout is None or not layout.pieces:
            return []
        frame_index, actions = self.frame_index, []
        piece = layout.piece(self.piece_at(point))
        busy = self.tr("Дождитесь окончания предыдущего изменения кадра.") if self.snip.active else ""

        def add(target, name, title, callback, reason=""):
            action = target.addAction(title)
            action.setObjectName(name)
            action.setEnabled(not (reason or busy))
            action.setToolTip(reason or busy or title)
            action.triggered.connect(lambda _checked=False: callback())
            actions.append(action)
            return action

        menu.addSeparator()
        if piece is not None:
            piece_menu = menu.addMenu(self.tr("Вырезка {id} ({width}×{height})").format(
                id=piece.id, width=piece.rect.w, height=piece.rect.h))
            piece_menu.setObjectName("framePieceMenu")
            piece_menu.setToolTipsVisible(True)
            add(piece_menu, "framePieceMove", self.tr("Переместить…"), lambda: self.start_move(piece.id))
            add(piece_menu, "framePieceRemove", self.tr("Удалить из кадра"),
                lambda: self.snip.edit_frame_layout_from_user(frame_index, {"kind": "remove", "piece_id": piece.id}))
        panel_menu = menu.addMenu(self.tr("Сборный кадр"))
        panel_menu.setObjectName("frameLayoutMenu")
        panel_menu.setToolTipsVisible(True)
        add(panel_menu, "frameLayoutRepack", self.tr("Переупаковать вырезки"),
            lambda: self.snip.edit_frame_layout_from_user(frame_index, "repack"))
        add(panel_menu, "frameLayoutTrim", self.tr("Обрезать пустые поля"),
            lambda: self.snip.edit_frame_layout_from_user(frame_index, "trim"),
            "" if layout.content_size() != layout.size else self.tr("Пустых полей нет."))
        return actions


__all__ = ["FramePiecesCanvasController", "VIEW_AID"]
