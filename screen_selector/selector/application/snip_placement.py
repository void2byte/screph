"""Put a screen snip on the timeline: a new frame, or a piece of a selected frame's panel.

The destination follows the timeline's insertion cursor. With the accent on a
boundary between frames the snip becomes a new frame there. With the accent
on a frame the snip is attached to that frame: it is packed into the free
space of the frame's panel (``frame_layout``), the panel grows only when
nothing fits, the frame's own pixels stay where they were, and the markup of
the frame is re-bound to the new image with the shared markup transfer.

The same path takes a ready image instead of a snip: an image file or a cut
from another image-file frame (``load_image_file``, ``frame_cut``). The frame
keeps its place on the timeline, so the image needs no new frame.

The panel's attached pieces can be rearranged afterwards (``edit_layout``):
one piece moved, all repacked, or the empty margins trimmed. The markup inside
a moved piece moves with it; everything else keeps its pixels.

Capture owns both timeline edits; this service only prepares the image file
and coordinates the two owners. An image-file timeline supports both
destinations. A recorded series can only take a new frame at its end.
"""

from __future__ import annotations

from dataclasses import dataclass, replace as dataclass_replace
from datetime import datetime
import json
import logging
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage, QImageReader, QPixmap

from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.selector.application.frame_layout import (
    BOTTOM, PACK, RIGHT, SIDES, FrameLayout, Layer, LayoutEditError, LayoutMoveMap, add_piece,
    center_of, compose, infer_layout, move_piece, moves_between, rearranged_layers, remove_piece, repack, trim,
)
from screen_selector.selector.application.image_edit_markup_transfer import (
    FRAME_TRANSFER_PROPERTY,
    apply_markup_transfer,
    plan_markup_transfer,
)
from screen_selector.selector.domain.image_edit_markup import MarkupTransferDecision, Placement
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubject

logger = logging.getLogger(__name__)

NEW_FRAME, EXTEND_FRAME = "new_frame", "extend_frame"
LAYOUT_OPERATIONS = ("move", "remove", "repack", "trim")
SNIP_FOLDER = Path("timeline-sources") / "snips"
MAX_FRAME_SIDE = 32768  # the image editor's limits for one frame
MAX_FRAME_PIXELS = 64 * 1024 * 1024


def project_folder(canvas) -> Path | None:
    """The folder of the open project, or of its autosave while it has no file of its own."""
    project = str(getattr(canvas, "current_project_file_path", "") or "")
    if not project:
        getter = getattr(getattr(canvas, "data_manager", None), "get_auto_save_filepath", None)
        project = str(getter() or "") if callable(getter) else ""
    return Path(project).resolve().parent if project else None


class SnipPlacementError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SnipDestination:
    kind: str  # NEW_FRAME or EXTEND_FRAME
    frame_gap: int = 0  # index the new frame gets
    frame_index: int = -1  # the frame that grows
    side: str = PACK  # where the frame's panel takes the new image: PACK (free space), RIGHT or BOTTOM

    def to_dict(self) -> dict:
        if self.kind == NEW_FRAME:
            return {"kind": NEW_FRAME, "frame_gap": self.frame_gap}
        return {"kind": EXTEND_FRAME, "frame_index": self.frame_index, "side": self.side}


@dataclass(frozen=True)
class _PendingRebind:
    from_frame_ref: str
    to_frame_ref: str
    size: tuple[int, int]
    project_generation: int
    moves: tuple = ()  # (old rect, dx, dy) of pieces whose markup moves with them
    operation: str = "extend_frame"


class SnipPlacementService(QObject):
    """Selector-side coordination of a snip's way into the timeline."""

    placed = Signal(object)  # the receipt, once the markup of a grown frame followed it
    failed = Signal(str)

    def __init__(self, main_window, parent: QObject | None = None) -> None:
        super().__init__(parent or main_window)
        self.main_window = main_window
        self.last_receipt: dict | None = None
        self._pending: _PendingRebind | None = None
        self._layouts: dict[tuple, FrameLayout] = {}  # by image file and its record, as read
        canvas = self._canvas
        if canvas is not None:
            canvas.source_image_changed.connect(lambda *_args: self._apply_pending_rebind())

    # -- owners --------------------------------------------------------------------------

    @property
    def _canvas(self):
        return getattr(self.main_window, "canvas_controller", None)

    @property
    def _capture(self):
        return getattr(self.main_window, "screen_capture_widget", None)

    def _controller(self):
        controller = getattr(self._capture, "controller", None)
        if controller is None:
            raise SnipPlacementError("snip.capture_unavailable", self.tr("Таймлайн Capture недоступен."))
        return controller

    def _manager(self):
        return self._controller().model.frame_manager

    def timeline(self):
        """The shared timeline widget that owns the insertion cursor, if it is built."""
        host = None
        getter = getattr(self._capture, "get_timeline_presentation_host", None)
        if callable(getter):
            host = getter()
        widget = getattr(host, "timeline_widget", None)
        return widget() if callable(widget) else None

    def timeline_kind(self) -> str:
        """``empty``, ``recorded``, ``image_files`` or ``media`` (video or folder clips too)."""
        manager = self._manager()
        if not manager.get_frame_count():
            return "empty"
        if not manager.has_external_source():
            return "recorded"
        single = all(int(clip["frame_count"]) == 1 for clip in manager.get_timeline_media_clips())
        return "image_files" if single else "media"

    def timeline_state(self) -> dict:
        """The timeline as a snip sees it: kind, size, the shown frame and the cursor."""
        manager = self._manager()
        count = int(manager.get_frame_count())
        timeline = self.timeline()
        cursor = timeline.insertion_cursor() if timeline is not None and count else None
        if cursor is not None and int(cursor.get("frame_count", -1)) != count:
            cursor = None
        return {
            "kind": self.timeline_kind(), "frame_count": count,
            "current_frame": int(manager.get_current_frame_number()) if count else None,
            "cursor": None if cursor is None else {
                "gap": int(cursor["gap"]), "accent": str(cursor["accent"]), "frame": int(cursor["frame"])},
            "source": self._source(manager),
        }

    # -- destination ---------------------------------------------------------------------

    def destination_from_cursor(self) -> SnipDestination:
        """Where the user pointed on the timeline: a boundary or a frame."""
        manager = self._manager()
        count = int(manager.get_frame_count())
        if count <= 0:
            return SnipDestination(NEW_FRAME, 0)
        timeline = self.timeline()
        cursor = timeline.insertion_cursor() if timeline is not None else None
        if cursor is None or int(cursor.get("frame_count", -1)) != count:
            # Without a consistent cursor the snip goes after the current frame.
            return SnipDestination(NEW_FRAME, min(count, int(manager.get_current_frame_number()) + 1))
        if cursor["accent"] == "gap":
            return SnipDestination(NEW_FRAME, max(0, min(count, int(cursor["gap"]))))
        return SnipDestination(EXTEND_FRAME, frame_index=max(0, min(count - 1, int(cursor["frame"]))))

    def resolve(self, destination: SnipDestination) -> tuple[SnipDestination, str]:
        """The destination the timeline can honour, and why it differs if it does."""
        manager = self._manager()
        count = int(manager.get_frame_count())
        if destination.kind == NEW_FRAME and not 0 <= destination.frame_gap <= count:
            # A negative boundary means "after the last frame".
            destination = SnipDestination(NEW_FRAME, count)
        if not count or manager.has_external_source():
            return destination, ""
        limit = self._recorded_limit(destination, count)
        note = limit and self.tr("{limit} Снимок добавлен новым кадром в конец.").format(limit=limit)
        return SnipDestination(NEW_FRAME, count), note

    def _recorded_limit(self, destination: SnipDestination, count: int) -> str:
        """Why a recorded series cannot take the snip there; it only grows at its end."""
        if destination.kind == EXTEND_FRAME:
            return self.tr("Записанная серия не поддерживает расширение кадра.")
        if destination.frame_gap != count:
            return self.tr("Записанная серия не поддерживает вставку в середину.")
        return ""

    def describe(self, destination: SnipDestination | None = None) -> str:
        """One line for the snip overlay: what the snip will become."""
        try:
            destination, _note = self.resolve(destination or self.destination_from_cursor())
            count = int(self._manager().get_frame_count())
        except SnipPlacementError:
            return ""
        if destination.kind == EXTEND_FRAME:
            if destination.side == PACK:
                return self.tr("Снимок будет добавлен к кадру {number} в свободное место.").format(
                    number=destination.frame_index + 1)
            if destination.side == BOTTOM:
                return self.tr("Снимок расширит кадр {number} снизу.").format(number=destination.frame_index + 1)
            return self.tr("Снимок расширит кадр {number} справа.").format(number=destination.frame_index + 1)
        if count == 0:
            return self.tr("Снимок станет первым кадром таймлайна.")
        if destination.frame_gap >= count:
            return self.tr("Снимок станет новым кадром в конце таймлайна.")
        if destination.frame_gap == 0:
            return self.tr("Снимок станет новым кадром перед кадром 1.")
        return self.tr("Снимок станет новым кадром между кадрами {left} и {right}.").format(
            left=destination.frame_gap, right=destination.frame_gap + 1)

    def check(self, destination: SnipDestination | None = None, snip_size: tuple[int, int] | None = None,
              *, exact: bool = False) -> dict:
        """What placing a snip would do, without touching the timeline or the disk.

        ``exact`` is for a caller that named the destination itself: where the
        timeline could only honour another one, that is a refusal, not a move.
        Raises ``SnipPlacementError`` for everything ``place`` would refuse
        before it has the pixels.
        """
        if self._pending is not None:
            raise SnipPlacementError("snip.busy", self.tr(
                "Предыдущий снимок ещё переносит разметку на расширенный кадр."))
        controller, manager = self._controller(), self._manager()
        count = int(manager.get_frame_count())
        requested = destination or self.destination_from_cursor()
        if exact and requested.kind == NEW_FRAME and requested.frame_gap > count:
            raise self._refusal("capture_frame_gap_out_of_range")
        resolved, note = self.resolve(requested)
        if exact and note:
            raise self._unsupported(requested, count)
        result = {"requested": requested.to_dict(), "destination": resolved.to_dict(), "note": note,
                  "description": self.describe(resolved), "timeline": self.timeline_kind(),
                  "frame_count": count}
        try:
            if self.timeline_kind() == "recorded":
                if self._capture.is_acquiring_frames() or self._capture.is_media_import_pending():
                    raise ValueError("capture_timeline_busy")
                return result
            self._snip_directory()
            if resolved.kind == EXTEND_FRAME:
                if resolved.side not in SIDES:
                    raise ValueError(f"Unknown side: {resolved.side!r}")
                frame = controller.replace_frame_image(resolved.frame_index, None,
                                                       expected_source=self._source(manager), apply=False)
                layout = self._layout_of(frame["source_path"], resolved.frame_index)
                grown, piece = add_piece(layout, snip_size or (1, 1), {}, resolved.side)
                self._check_frame_size(grown.size)
                blocked = self._markup_blockers(frame["previous_frame_ref"], grown.size)
                if blocked:
                    raise self._markup_locked(blocked)
                result.update(frame_ref=frame["previous_frame_ref"],
                              frame_size_before=list(layout.size), layout_recorded=layout.recorded,
                              markup_objects=len(self._frame_subjects(frame["previous_frame_ref"])))
                if snip_size:
                    result.update(attached_at={"x": piece.rect.x, "y": piece.rect.y},
                                  frame_size=list(grown.size), piece_id=piece.id)
            else:
                controller.insert_image_file(None, frame_gap=resolved.frame_gap,
                                             expected_source=self._source(manager), apply=False)
        except SnipPlacementError:
            raise
        except (ValueError, RuntimeError, OSError) as error:
            raise self._refusal(str(error)) from error
        return result

    def _check_frame_size(self, size: tuple[int, int]) -> None:
        width, height = size
        if max(width, height) > MAX_FRAME_SIDE or width * height > MAX_FRAME_PIXELS:
            raise SnipPlacementError("snip.frame_too_large", self.tr(
                "Кадр {width}×{height} больше допустимого: до {side} px по стороне и 64 Мпикс.").format(
                    width=width, height=height, side=MAX_FRAME_SIDE))

    # -- ready images ----------------------------------------------------------------------

    def load_image_file(self, path: str) -> tuple[QImage, dict]:
        """An image file to attach, and the context noted beside the grown frame."""
        file = Path(str(path or "")).expanduser()
        if not file.is_absolute() or not file.is_file():
            raise SnipPlacementError("snip.image_unreadable", self.tr(
                "Файл изображения не найден: {path}").format(path=path))
        image = QImage(str(file))
        if image.isNull():
            raise SnipPlacementError("snip.image_unreadable", self.tr(
                "Не удалось прочитать изображение: {path}").format(path=path))
        return image, {"capture_provenance": "attached_image", "source_file": str(file.resolve())}

    def frame_cut(self, frame_index: int, rect: tuple[int, int, int, int] | None = None) -> tuple[QImage, dict]:
        """A cut from an image-file frame of the timeline in its own pixels; the whole frame without ``rect``."""
        clip = next((row for row in self._manager().get_timeline_media_clips()
                     if int(row["start_frame"]) <= int(frame_index) <= int(row["end_frame"])), None)
        if clip is None:
            raise self._refusal("capture_frame_out_of_range")
        if int(clip["frame_count"]) != 1:
            raise SnipPlacementError("snip.cut_frame_not_image", self.tr(
                "Вырезать можно только из кадра — отдельного файла изображения."))
        image = QImage(str(clip["source_path"]))
        if image.isNull():
            raise SnipPlacementError("snip.frame_unreadable", self.tr(
                "Не удалось прочитать изображение кадра {number}.").format(number=int(frame_index) + 1))
        x, y, w, h = rect or (0, 0, image.width(), image.height())
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > image.width() or y + h > image.height():
            raise SnipPlacementError("snip.cut_outside_frame", self.tr(
                "Область {w}×{h} в ({x}, {y}) выходит за кадр {number} ({width}×{height}).").format(
                    w=w, h=h, x=x, y=y, number=int(frame_index) + 1, width=image.width(), height=image.height()))
        frame_ref = "{}@{}:{}".format(clip["asset_id"], clip["asset_revision_id"], int(clip["source_start_frame"]))
        return image.copy(int(x), int(y), int(w), int(h)), {
            "capture_provenance": "attached_frame_cut", "source_frame_ref": frame_ref,
            "source_rect": {"x": int(x), "y": int(y), "w": int(w), "h": int(h)}}

    def _unsupported(self, requested: SnipDestination, count: int) -> SnipPlacementError:
        return SnipPlacementError("snip.placement_unsupported", "{} {}".format(
            self._recorded_limit(requested, count),
            self.tr("Снимок можно добавить только новым кадром в конец.")))

    def _markup_locked(self, names) -> SnipPlacementError:
        return SnipPlacementError("snip.frame_markup_locked", self.tr(
            "Кадр нельзя расширить: его разметку нельзя перенести ({names}). "
            "Снимите блокировку или добавьте снимок отдельным кадром.").format(names=", ".join(names[:5])))

    # -- files ---------------------------------------------------------------------------

    def _snip_directory(self) -> Path:
        folder = project_folder(self._canvas)
        if folder is None:
            raise SnipPlacementError(
                "snip.project_folder_unavailable",
                self.tr("У проекта нет папки для файла снимка. Сохраните проект и повторите."))
        return folder / SNIP_FOLDER

    @staticmethod
    def _stamp() -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]

    def _write_piece(self, image: QImage, piece_id: str) -> Path:
        """A piece's own image beside the panel: the panel is composed from it, not the other way."""
        directory = self._snip_directory()
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise SnipPlacementError("snip.file_not_written", self.tr(
                "Не удалось создать папку для снимка: {error}").format(error=error)) from error
        path = directory / f"piece-{self._stamp()}-{piece_id}.png"
        if path.exists() or not image.save(str(path), "PNG"):
            raise SnipPlacementError("snip.file_not_written", self.tr("Не удалось записать файл вырезки."))
        return path

    def _piece_sources(self, layout: FrameLayout, panel_path: str) -> dict[str, QImage]:
        """The pieces' own images that are still beside the panel and still fit their place."""
        result = {}
        for piece in layout.pieces:
            if not piece.source:
                continue
            image = QImage(str(Path(str(panel_path)).parent / Path(piece.source).name))
            if not image.isNull() and (image.width(), image.height()) == (piece.rect.w, piece.rect.h):
                result[piece.id] = image
        return result

    def _write(self, image: QImage, context: dict, *, suffix: str = "",
               layout: FrameLayout | None = None) -> Path:
        directory = self._snip_directory()
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise SnipPlacementError("snip.file_not_written", self.tr(
                "Не удалось создать папку для снимка: {error}").format(error=error)) from error
        path = directory / f"snip-{self._stamp()}{suffix}.png"
        if path.exists() or not image.save(str(path), "PNG"):
            raise SnipPlacementError("snip.file_not_written", self.tr("Не удалось записать файл снимка."))
        note = {"schema": "screph.screen-snip.v1", "capture_context": context}
        if layout is not None:
            note["frame_layout"] = layout.to_record()
        try:
            path.with_suffix(".json").write_text(json.dumps(note, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            if layout is not None:
                # Without its layout the panel would be recovered from pixels; keep the edit whole.
                self._discard(path)
                raise SnipPlacementError("snip.file_not_written", self.tr(
                    "Не удалось записать раскладку сборного кадра.")) from None
            # The capture context is a note beside the image; the frame is the image.
            logger.warning("Snip capture context was not written", exc_info=True)
        return path

    # -- the frame's panel -----------------------------------------------------------------

    def _layout_of(self, path: str, frame_index: int, image: QImage | None = None) -> FrameLayout:
        """The recorded layout of a frame image, or the one recovered from its pixels."""
        file = Path(str(path))
        try:
            key = (str(file), file.stat().st_mtime_ns, self._mtime(file.with_suffix(".json")))
        except OSError:
            key = None
        if key is not None and key in self._layouts:
            return self._layouts[key]
        reader = QImageReader(str(file))
        size = reader.size() if image is None else image.size()
        if not size.isValid():
            raise SnipPlacementError("snip.frame_unreadable", self.tr(
                "Не удалось прочитать изображение кадра {number}.").format(number=int(frame_index) + 1))
        try:
            note = json.loads(file.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            note = {}
        record = note.get("frame_layout") if isinstance(note, dict) else None
        layout = FrameLayout.from_record(record, (size.width(), size.height()))
        if layout is None and image is None and not QImage.toPixelFormat(reader.imageFormat()).alphaSize():
            # An opaque image was never grown the old way: it is all its own, no decoding needed.
            layout = dataclass_replace(FrameLayout.plain((size.width(), size.height())), recorded=False)
        if layout is None:
            image = QImage(str(file)) if image is None else image
            if image.isNull():
                raise SnipPlacementError("snip.frame_unreadable", self.tr(
                    "Не удалось прочитать изображение кадра {number}.").format(number=int(frame_index) + 1))
            layout = infer_layout(image)
        if key is not None:
            if len(self._layouts) >= 64:
                self._layouts.pop(next(iter(self._layouts)))
            self._layouts[key] = layout
        return layout

    @staticmethod
    def _mtime(path: Path) -> int:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return 0

    def shown_frame_layout(self) -> tuple[int, FrameLayout] | None:
        """The panel of the frame Canvas shows now, when it is an image-file frame of the timeline."""
        try:
            manager = self._manager()
            if not manager.get_frame_count() or not manager.has_external_source():
                return None
            index = int(manager.get_current_frame_number())
            clip, frame_ref = self._image_frame(index)
            source = getattr(self._canvas, "image_source", None)
            if str(getattr(source, "frame_ref", "") or "") != frame_ref:
                return None
            return index, self._layout_of(clip["source_path"], index)
        except (SnipPlacementError, ValueError, RuntimeError, OSError):
            return None

    def _image_frame(self, frame_index: int) -> tuple[dict, str]:
        """The single-image clip of a frame and its frame reference."""
        clip = next((row for row in self._manager().get_timeline_media_clips()
                     if int(row["start_frame"]) <= int(frame_index) <= int(row["end_frame"])), None)
        if clip is None or int(clip["frame_count"]) != 1:
            raise self._refusal("capture_frame_out_of_range" if clip is None
                                else "capture_replace_requires_image_file_frame")
        return clip, "{}@{}:{}".format(clip["asset_id"], clip["asset_revision_id"], int(clip["source_start_frame"]))

    def _piece_markup(self, layout: FrameLayout, frame_ref: str) -> dict[str, list[str]]:
        """Names of the frame's objects by the region (``base``, piece ID, ``gap``) holding their centre."""
        canvas, result = self._canvas, {}
        for subject in self._frame_subjects(frame_ref):
            store = canvas.features_cache if subject.kind.value == "feature" else canvas.elements_cache
            item = store.get(subject.id)
            geometry = getattr(item, "geometry_v1", None)
            if geometry is None:  # a feature keeps its geometry in a holder, or has only a point
                geometry = getattr(getattr(item, "geometry", None), "geometry_v1", None)
            if geometry is None:
                point = getattr(item, "point", None)
                region = layout.region_of(point.x + 0.5, point.y + 0.5) if point is not None else ""
            else:
                region = layout.region_of(*center_of(geometry.bounds))
            result.setdefault(region or "gap", []).append(subject.id)
        return result

    def frame_layout(self, frame_index: int) -> dict:
        """The panel of an image-file frame: its own image, the attached pieces and their markup."""
        if not 0 <= int(frame_index) < int(self._manager().get_frame_count()):
            raise self._refusal("capture_frame_out_of_range")
        clip, frame_ref = self._image_frame(int(frame_index))
        layout = self._layout_of(clip["source_path"], int(frame_index))
        markup = self._piece_markup(layout, frame_ref)
        described = layout.describe()
        for row in described["pieces"]:
            row["markup"] = markup.get(row["id"], [])
        described["base"] = {**described["base"], "markup": markup.get("base", [])}
        repacked = repack(layout)
        return {"frame_index": int(frame_index), "frame_ref": frame_ref, "file": str(clip["source_path"]),
                **described, "markup_outside_pieces": markup.get("gap", []),
                "repacked_size": list(repacked.size)}

    def _layout_edit(self, frame_index: int, edit: dict) -> dict:
        """What ``edit`` makes of the frame's panel, checked; nothing is written."""
        if self._pending is not None:
            raise SnipPlacementError("snip.busy", self.tr(
                "Предыдущий снимок ещё переносит разметку на расширенный кадр."))
        controller, manager = self._controller(), self._manager()
        kind = str((edit or {}).get("kind") or "")
        if kind not in LAYOUT_OPERATIONS:
            raise SnipPlacementError("snip.layout_edit_unknown", self.tr(
                "Неизвестная правка раскладки сборного кадра: {kind}").format(kind=kind))
        try:
            controller.replace_frame_image(int(frame_index), None, expected_source=self._source(manager), apply=False)
        except (ValueError, RuntimeError) as error:
            raise self._refusal(str(error)) from error
        clip, frame_ref = self._image_frame(int(frame_index))
        image = QImage(str(clip["source_path"]))
        if image.isNull():
            raise SnipPlacementError("snip.frame_unreadable", self.tr(
                "Не удалось прочитать изображение кадра {number}.").format(number=int(frame_index) + 1))
        before = self._layout_of(clip["source_path"], int(frame_index), image)
        try:
            if kind == "move":
                after = move_piece(before, str(edit.get("piece_id") or ""), int(edit["x"]), int(edit["y"]))
            elif kind == "remove":
                piece_id = str(edit.get("piece_id") or "")
                held = self._piece_markup(before, frame_ref).get(piece_id, [])
                if held:
                    raise SnipPlacementError("snip.layout_piece_has_markup", self.tr(
                        "В вырезке {piece} есть разметка ({count}). Сначала удалите или перенесите её.").format(
                            piece=piece_id, count=len(held)))
                after = remove_piece(before, piece_id)
            elif kind == "repack":
                after = repack(before)
            else:
                after = trim(before)
        except LayoutEditError as error:
            raise self._layout_refusal(error) from error
        except SnipPlacementError:
            raise
        except (KeyError, TypeError, ValueError) as error:
            raise SnipPlacementError("snip.layout_edit_invalid", str(error)) from error
        if after.size == before.size and after.pieces == before.pieces:
            raise SnipPlacementError("snip.layout_unchanged", self.tr(
                "Раскладка сборного кадра {number} уже такая: менять нечего.").format(number=int(frame_index) + 1))
        self._check_frame_size(after.size)
        moves = moves_between(before, after)
        plan = self._plan(frame_ref, after.size, moves=moves, operation="frame_layout")
        if plan.excluded:
            raise self._markup_locked([item.name for item in plan.excluded])
        outside = [item.name for item in plan.items if item.placement is not Placement.INSIDE]
        markup = self._piece_markup(before, frame_ref)
        moved = [{"id": piece.id, "from": piece.rect.to_dict(), "to": after.piece(piece.id).rect.to_dict(),
                  "markup": markup.get(piece.id, [])}
                 for piece in before.pieces
                 if after.piece(piece.id) is not None and after.piece(piece.id).rect != piece.rect]
        removed = [piece.id for piece in before.pieces if after.piece(piece.id) is None]
        return {"operation": kind, "frame_index": int(frame_index), "frame_ref": frame_ref, "clip": clip,
                "image": image, "before": before, "after": after, "moves": moves,
                "check": {"operation": kind, "frame_index": int(frame_index), "frame_ref": frame_ref,
                          "frame_size_before": list(before.size), "frame_size": list(after.size),
                          "layout_recorded": before.recorded, "moved_pieces": moved, "removed_pieces": removed,
                          "markup_objects": len(plan.items), "markup_outside_frame": outside,
                          "layout": after.describe()}}

    def check_layout_edit(self, frame_index: int, edit: dict) -> dict:
        """The preview of a layout edit: new size, moved pieces and the markup they carry."""
        return dict(self._layout_edit(frame_index, edit)["check"])

    def edit_layout(self, frame_index: int, edit: dict) -> dict:
        """Rearrange the frame's panel as one new image revision; the moved markup follows on publication.

        ``edit``: ``{"kind": "move", "piece_id", "x", "y"}``, ``{"kind": "remove", "piece_id"}``
        (a piece without markup leaves the panel; its own image file stays),
        ``{"kind": "repack"}`` (every piece packed anew under the frame's own
        image, then trimmed) or ``{"kind": "trim"}`` (empty right and bottom
        margins removed).
        """
        planned = self._layout_edit(frame_index, edit)
        before, after, clip, image = planned["before"], planned["after"], planned["clip"], planned["image"]
        controller, manager = self._controller(), self._manager()
        sources = self._piece_sources(before, clip["source_path"])
        written: list[Path] = []
        try:
            # A piece known only as pixels of the panel gets its own image now.
            pieces = []
            for piece in after.pieces:
                if piece.id not in sources:
                    own = image.copy(before.piece(piece.id).rect.qrect())
                    written.append(self._write_piece(own, piece.id))
                    sources[piece.id] = own
                    piece = dataclass_replace(piece, source=written[-1].name)
                pieces.append(piece)
            after = dataclass_replace(after, pieces=tuple(pieces))
            composed = compose(after, rearranged_layers(image, before, after, sources))
            context = {"capture_provenance": "frame_layout", "operation": planned["operation"],
                       "rearranges_frame_ref": planned["frame_ref"]}
            path = self._write(composed, context, suffix="-layout", layout=after)
            written.append(path)
            result = controller.replace_frame_image(int(frame_index), str(path), expected_source=self._source(manager))
        except Exception as error:
            for item in written:
                self._discard(item)
            if isinstance(error, SnipPlacementError):
                raise
            if isinstance(error, (ValueError, RuntimeError)):
                raise self._refusal(str(error)) from error
            raise
        planned["check"]["layout"] = after.describe()
        subjects = self._frame_subjects(planned["frame_ref"])
        receipt = {**planned["check"], "placement": "frame_layout", "frame_ref": result["frame_ref"],
                   "previous_frame_ref": planned["frame_ref"], "clip_id": result["clip_id"], "file": str(path),
                   "markup": "pending" if subjects else "none", "markup_objects": len(subjects),
                   "size": list(after.size), "origin": "frame_layout"}
        if subjects:
            self._pending = _PendingRebind(planned["frame_ref"], str(result["frame_ref"]), after.size,
                                           int(getattr(self._canvas, "_project_generation", 0)),
                                           tuple(planned["moves"]), "frame_layout")
        self.last_receipt = receipt
        if receipt["markup"] != "pending":
            self.placed.emit(dict(receipt))
        else:
            self._apply_pending_rebind()
        return dict(self.last_receipt)

    def _layout_refusal(self, error: LayoutEditError) -> SnipPlacementError:
        texts = {
            "layout.piece_missing": self.tr("В сборном кадре нет вырезки {subject}."),
            "layout.outside": self.tr("Вырезка {subject} не может начинаться левее или выше края кадра."),
            "layout.overlap": self.tr("На новом месте вырезка наложится на {subject}."),
        }
        subject = self.tr("исходное изображение кадра") if error.subject == "base" else error.subject
        return SnipPlacementError("snip.layout_" + error.code.removeprefix("layout."),
                                  texts.get(error.code, error.code).format(subject=subject))

    # -- placing -------------------------------------------------------------------------

    def place(self, image: QImage, context: dict | None = None,
              destination: SnipDestination | None = None, *, exact: bool = False) -> dict:
        """Add the snip to the timeline and return what happened.

        For a grown frame the receipt has ``markup: "pending"`` until the new
        image is published on Canvas; then the markup is re-bound and
        ``placed`` is emitted with the settled receipt. ``exact`` refuses a
        destination the timeline could only honour as another one.
        """
        if image is None or image.isNull():
            raise SnipPlacementError("snip.image_empty", self.tr("Снимок пуст."))
        if self._pending is not None:
            raise SnipPlacementError("snip.busy", self.tr(
                "Предыдущий снимок ещё переносит разметку на расширенный кадр."))
        context = dict(context or {})
        requested = destination or self.destination_from_cursor()
        destination, note = self.resolve(requested)
        controller, manager = self._controller(), self._manager()
        if exact and note:
            raise self._unsupported(requested, int(manager.get_frame_count()))
        try:
            if manager.get_frame_count() and not manager.has_external_source():
                receipt = self._append_recorded(image, context)
            elif destination.kind == EXTEND_FRAME:
                receipt = self._extend_frame(controller, manager, image, context, destination.frame_index,
                                             destination.side)
            else:
                receipt = self._insert_frame(controller, manager, image, context, destination.frame_gap)
        except SnipPlacementError:
            raise
        except (ValueError, RuntimeError, OSError) as error:
            raise self._refusal(str(error)) from error
        receipt.update(requested=requested.to_dict(), destination=destination.to_dict(), note=note,
                       size=[image.width(), image.height()], timeline=self.timeline_kind(),
                       origin=str(context.get("capture_provenance") or "snip"))
        self.last_receipt = receipt
        if receipt["markup"] != "pending":
            self.placed.emit(dict(receipt))
        else:
            self._apply_pending_rebind()
        return dict(self.last_receipt)

    def _refusal(self, reason: str) -> SnipPlacementError:
        """A Capture refusal as a snip error with its own code and a user text."""
        known = {
            "capture_timeline_busy": ("snip.timeline_busy", self.tr(
                "Таймлайн занят записью, воспроизведением или импортом. Остановите их и повторите.")),
            "stale_capture_source": ("snip.timeline_changed", self.tr(
                "Таймлайн изменился во время снимка. Повторите снимок.")),
            "capture_frame_gap_inside_clip": ("snip.frame_gap_inside_clip", self.tr(
                "Курсор стоит внутри клипа видео или папки. Поставьте его на границу клипов.")),
            "capture_frame_gap_out_of_range": ("snip.frame_gap_out_of_range", self.tr(
                "Такой границы между кадрами на таймлайне нет.")),
            "capture_frame_out_of_range": ("snip.frame_out_of_range", self.tr(
                "Кадра с таким номером на таймлайне нет.")),
            "capture_replace_requires_image_file_frame": ("snip.frame_not_extendable", self.tr(
                "Расширить можно только кадр из отдельного файла изображения.")),
        }
        code, text = next((value for key, value in known.items() if key in reason), (
            "snip.timeline_rejected", self.tr("Capture не принял снимок: {reason}").format(reason=reason)))
        return SnipPlacementError(code, text)

    def _source(self, manager) -> dict:
        return CaptureTemporalSourceService(manager).revision_snapshot()

    def _append_recorded(self, image: QImage, context: dict) -> dict:
        capture = self._capture
        if not capture.add_captured_frame(QPixmap.fromImage(image), metadata=context):
            raise self._refusal("capture_timeline_busy")
        manager = self._manager()
        index = int(manager.get_current_frame_number())
        self._point_cursor_after(index)
        return {"placement": NEW_FRAME, "frame_index": index, "frame_ref": str(capture.current_frame_ref() or ""),
                "file": "", "markup": "none"}

    def _insert_frame(self, controller, manager, image, context, frame_gap) -> dict:
        path = self._write(image, context)
        try:
            result = controller.insert_image_file(str(path), frame_gap=int(frame_gap),
                                                  expected_source=self._source(manager))
        except Exception:
            self._discard(path)
            raise
        self._point_cursor_after(int(result["frame_index"]))
        return {"placement": NEW_FRAME, "frame_index": int(result["frame_index"]),
                "frame_ref": result["frame_ref"], "clip_id": result["clip_id"],
                "file": str(path), "markup": "none"}

    def _extend_frame(self, controller, manager, image, context, frame_index, side=PACK) -> dict:
        clip, previous_ref = self._image_frame(int(frame_index))
        base = QImage(str(clip["source_path"]))
        if base.isNull():
            raise SnipPlacementError("snip.frame_unreadable", self.tr(
                "Не удалось прочитать изображение кадра {number}.").format(number=frame_index + 1))
        layout = self._layout_of(clip["source_path"], int(frame_index), base)
        if not layout.pieces and not layout.base_source:
            layout = dataclass_replace(layout, base_source=str(clip["source_path"]))
        origin = {key: value for key, value in context.items()
                  if key in {"capture_provenance", "source_file", "source_frame_ref", "source_rect",
                             "capture_scope_mode", "captured_at_ns"}}
        origin.setdefault("capture_provenance", "snip")
        grown, piece = add_piece(layout, (image.width(), image.height()), origin, side)
        self._check_frame_size(grown.size)
        blocked = self._markup_blockers(previous_ref, grown.size)
        if blocked:
            raise self._markup_locked(blocked)
        own = image.convertToFormat(QImage.Format.Format_RGBA8888)
        piece_path = self._write_piece(own, piece.id)
        piece = dataclass_replace(piece, source=piece_path.name)
        grown = dataclass_replace(grown, pieces=(*grown.pieces[:-1], piece), recorded=True)
        # The panel so far keeps every pixel; only what was transparent takes the background.
        extended = compose(grown, [Layer(base, None, (0, 0), exact=False), Layer(base, layout.base, (layout.base.x, layout.base.y)),
                                   Layer(own, None, (piece.rect.x, piece.rect.y))])
        x, y = piece.rect.x, piece.rect.y
        context = {**context, "extends_frame_ref": previous_ref, "placed_at": {"x": x, "y": y}}
        try:
            path = self._write(extended, context, suffix="-wide", layout=grown)
        except Exception:
            self._discard(piece_path)
            raise
        try:
            result = controller.replace_frame_image(int(frame_index), str(path),
                                                    expected_source=self._source(manager))
        except Exception:
            self._discard(path)
            self._discard(piece_path)
            raise
        subjects = self._frame_subjects(previous_ref)
        receipt = {"placement": EXTEND_FRAME, "frame_index": int(frame_index),
                   "frame_ref": result["frame_ref"], "previous_frame_ref": previous_ref,
                   "clip_id": result["clip_id"], "file": str(path),
                   "attached_at": {"x": x, "y": y}, "frame_size": list(grown.size),
                   "frame_size_before": list(layout.size), "piece": piece.to_dict(),
                   "markup": "pending" if subjects else "none", "markup_objects": len(subjects)}
        if subjects:
            self._pending = _PendingRebind(previous_ref, str(result["frame_ref"]), grown.size,
                                           int(getattr(self._canvas, "_project_generation", 0)))
        return receipt

    @staticmethod
    def _discard(path: Path) -> None:
        for item in (path, path.with_suffix(".json")):
            try:
                item.unlink(missing_ok=True)
            except OSError:
                logger.warning("An unused snip file was not removed", exc_info=True)

    def _point_cursor_after(self, frame_index: int) -> None:
        """Keep adding frames one after another: the cursor follows the new frame."""
        timeline = self.timeline()
        if timeline is not None:
            timeline.set_insertion_cursor(frame_index + 1, accent="gap")

    # -- markup of a grown frame ---------------------------------------------------------

    def _frame_subjects(self, frame_ref: str) -> list[SelectionSubject]:
        canvas = self._canvas
        if canvas is None or not frame_ref:
            return []

        def bound(item) -> bool:
            return (getattr(item, "properties", None) or {}).get("geometry_source_frame_ref") == frame_ref

        return ([SelectionSubject.element(str(key)) for key, item in sorted(canvas.elements_cache.items())
                 if bound(item)]
                + [SelectionSubject.feature(str(key)) for key, item in sorted(canvas.features_cache.items())
                   if bound(item)])

    def _plan(self, frame_ref: str, size, target_ref: str = "", *, moves=(), operation: str = "extend_frame"):
        """The frame's markup on the new image: objects of moved pieces move, the rest keep their pixels."""
        return plan_markup_transfer(
            self._canvas, source_token="", from_frame_ref=frame_ref,
            subjects=self._frame_subjects(frame_ref), mapper=LayoutMoveMap(list(moves), size),
            target_frame_ref=target_ref, provenance_key=FRAME_TRANSFER_PROPERTY,
            provenance={"operation": operation, "dx": 0, "dy": 0})

    def _markup_blockers(self, frame_ref: str, size) -> list[str]:
        """Objects of the frame that could not follow it onto the grown image."""
        if self._canvas is None or not self._frame_subjects(frame_ref):
            return []
        return [item.name for item in self._plan(frame_ref, size).excluded]

    def _apply_pending_rebind(self) -> None:
        pending, canvas = self._pending, self._canvas
        if pending is None or canvas is None:
            return
        receipt = self.last_receipt if (self.last_receipt or {}).get("frame_ref") == pending.to_frame_ref else None
        if int(getattr(canvas, "_project_generation", 0)) != pending.project_generation:
            self._pending = None
            self._settle(receipt, "failed", self.tr("Проект сменился: разметка расширенного кадра не перенесена."))
            return
        source = getattr(canvas, "image_source", None)
        if (not isinstance(source, CanvasImageSource) or str(source.frame_ref or "") != pending.to_frame_ref
                or not source.context.source_image_sha256):
            return  # the grown frame is not published yet
        self._pending = None
        try:
            plan = self._plan(pending.from_frame_ref, (source.width, source.height), pending.to_frame_ref,
                              moves=pending.moves, operation=pending.operation)
            element_ids = tuple(item.subject.id for item in plan.items if item.subject.kind.value == "element")
            feature_ids = tuple(item.subject.id for item in plan.items if item.subject.kind.value == "feature")
            previous_context = (canvas.build_selection_context_token(element_ids[0]).to_dict()
                                if element_ids else {})
            result = apply_markup_transfer(
                canvas, plan, MarkupTransferDecision(),
                label=(self.tr("Перенести разметку на расширенный кадр") if pending.operation == "extend_frame"
                       else self.tr("Перенести разметку на новую раскладку сборного кадра")))
            document = canvas.frame_document
            document.invalidate_geometry(element_ids, feature_ids, reason="markup_transferred")
            document.publish_geometry(element_ids, feature_ids, previous_context, None)
        except Exception:
            logger.exception("Markup did not follow the grown frame")
            self._settle(receipt, "failed", self.tr(
                "Разметка осталась на прежнем изображении кадра. Отмените расширение кадра (Ctrl+Z)."))
            return
        if receipt is not None:
            receipt["markup_moved"] = result.transferred
            receipt["markup_left"] = len(result.kept) + len(result.skipped) + len(plan.excluded)
            receipt["cv_bindings"] = dict(result.cv_intents)
        self._settle(receipt, "transferred" if not (result.kept or result.skipped or plan.excluded) else "partial", "")

    def _settle(self, receipt: dict | None, state: str, message: str) -> None:
        if receipt is not None:
            receipt["markup"] = state
            if message:
                receipt["note"] = message
            self.placed.emit(dict(receipt))
        if message:
            self.failed.emit(message)

    def present(self, receipt: dict) -> str:
        """Short status text for a placed snip."""
        width, height = receipt.get("size", [0, 0])
        number = int(receipt.get("frame_index", 0)) + 1
        side = (receipt.get("destination") or {}).get("side")
        below = side == BOTTOM
        if receipt.get("placement") == "frame_layout":
            text = {
                "move": self.tr("Вырезка перемещена, кадр {number}: {width}×{height}."),
                "remove": self.tr("Вырезка удалена из кадра {number}: {width}×{height}."),
                "repack": self.tr("Сборный кадр {number} переупакован: {width}×{height}."),
                "trim": self.tr("Пустые поля сборного кадра {number} обрезаны: {width}×{height}."),
            }[receipt.get("operation")].format(number=number, width=width, height=height)
        elif receipt.get("placement") == EXTEND_FRAME and side == PACK:
            at = receipt.get("attached_at") or {}
            text = (self.tr("Снимок {width}×{height} добавлен к кадру {number} в ({x}, {y}).")
                    if str(receipt.get("origin") or "snip") == "snip"
                    else self.tr("Изображение {width}×{height} добавлено к кадру {number} в ({x}, {y}).")).format(
                        width=width, height=height, number=number, x=at.get("x", 0), y=at.get("y", 0))
        elif receipt.get("placement") == EXTEND_FRAME and str(receipt.get("origin") or "snip") != "snip":
            text = (self.tr("Изображение {width}×{height} добавлено к кадру {number} снизу.") if below
                    else self.tr("Изображение {width}×{height} добавлено к кадру {number} справа.")).format(
                        width=width, height=height, number=number)
        elif receipt.get("placement") == EXTEND_FRAME:
            text = (self.tr("Снимок {width}×{height} добавлен к кадру {number} снизу.") if below
                    else self.tr("Снимок {width}×{height} добавлен к кадру {number} справа.")).format(
                        width=width, height=height, number=number)
        else:
            text = self.tr("Снимок {width}×{height} добавлен кадром {number}.").format(
                width=width, height=height, number=int(receipt["frame_index"]) + 1)
        note = str(receipt.get("note") or "")
        return f"{text} {note}".strip()


__all__ = ["BOTTOM", "EXTEND_FRAME", "LAYOUT_OPERATIONS", "NEW_FRAME", "PACK", "RIGHT", "SIDES",
           "SnipDestination", "SnipPlacementError", "SnipPlacementService"]
