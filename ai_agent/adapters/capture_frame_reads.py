"""One timeline frame for the agent: the GUI names it, a pool thread reads its pixels."""

from __future__ import annotations

import logging
from threading import Event
import time

from PySide6.QtCore import QCoreApplication, QRunnable

from screen_selector.capture.application.temporal_reader import FrameGapReason
from screen_selector.capture.application.temporal_source_service import FrameUnavailableError
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref

from ..chat.transient_images import AgentImageError
from .cv_sequence_images import PreparedSequenceImages, SequenceFrameGapError, decode_sequence_images

# Shorter than the dispatcher's own limit, which would end the whole turn.
FRAME_READ_SECONDS = 20.0

logger = logging.getLogger(__name__)


def frame_refusal_message(reason: str) -> str:
    return {
        "frame_out_of_range": QCoreApplication.translate(
            "CaptureAgentAdapter", "Кадра с таким номером нет: номер считается с нуля и меньше числа кадров."),
        "clip_not_found": QCoreApplication.translate(
            "CaptureAgentAdapter", "Такого клипа на таймлайне нет. Прочитайте клипы заново."),
        "frame_not_on_timeline": QCoreApplication.translate(
            "CaptureAgentAdapter", "Кадра с таким адресом нет на таймлайне."),
        "frame_saving": QCoreApplication.translate(
            "CaptureAgentAdapter", "Кадр ещё сохраняется. Повторите чтение чуть позже."),
        "frame_not_saved": QCoreApplication.translate(
            "CaptureAgentAdapter", "Кадр не удалось сохранить при записи, прочитать его нельзя."),
        "frame_missing": QCoreApplication.translate(
            "CaptureAgentAdapter", "Файл кадра удалён или перемещён."),
        "frame_unreadable": QCoreApplication.translate(
            "CaptureAgentAdapter", "Файл кадра повреждён или не читается."),
        "frame_too_large": QCoreApplication.translate(
            "CaptureAgentAdapter", "В кадре больше 24 миллионов пикселей, агенту он не передаётся."),
        "frame_source_unsupported": QCoreApplication.translate(
            "CaptureAgentAdapter", "Кадры этого источника нельзя прочитать отдельно."),
        "frame_read_timeout": QCoreApplication.translate(
            "CaptureAgentAdapter", "Кадр не удалось прочитать вовремя. Повторите чтение."),
    }[reason]


def freeze_named_frame(source_service, arguments, cancelled):
    """GUI half: resolve the address; returns the frozen frame and its other timeline places."""
    if "frame_ref" in arguments:
        value = arguments["frame_ref"]
        try:
            ref = parse_source_frame_ref(value) if isinstance(value, str) else SourceFrameRef.from_dict(value)
        except ValueError:
            ref = None
        if ref is None:
            raise FrameUnavailableError("frame_not_on_timeline")
        index, *others = source_service.locate_frame(source_frame_ref=ref)
    else:
        (index,), others = source_service.locate_frame(**arguments), []
    return source_service.freeze_frame(index, cancelled=cancelled.is_set), others


def frame_facts(frozen, others) -> dict:
    placement, ref = frozen.placement, frozen.placement.source_frame_ref
    times = {"timeline_ns": frozen.timeline_ns, "duration_ns": frozen.duration_ns,
             "source_pts_ns": ref.pts_ns if frozen.captured_at is None else None,
             "captured_at": frozen.captured_at.isoformat() if frozen.captured_at is not None else None}
    return {
        "frame_index": placement.timeline_frame_index, "clip_id": placement.clip_id,
        "clip_frame": frozen.clip_frame,
        "frame_ref": f"{ref.asset_id}@{ref.asset_revision_id}:{ref.source_frame_ordinal}",
        "timeline_id": placement.timeline_id, "timeline_revision": placement.timeline_revision,
        "source_kind": frozen.source_kind,
        "time": {key: value for key, value in times.items() if value is not None},
        **({"other_frame_indices": others[:20]} if others else {}),
    }


def frame_image_manifest(image) -> dict:
    return {"format": "timeline_frame", "size": [image.width, image.height],
            "coordinate_rule": "Source pixel = image pixel * source_size / size. This is not the frame shown on "
                               "Canvas; its image ID cannot authorize markup.",
            "items": [image.reference()]}


class CaptureFrameRead(QRunnable):
    """One decode in the global pool. The GUI polls ``outcome``; no Qt object crosses threads."""

    def __init__(self, frozen, cancelled: Event) -> None:
        super().__init__()
        placement = frozen.placement
        self.placement = placement
        self._prepared = PreparedSequenceImages(
            frozen.snapshot, frozen.reader,
            {"timeline_id": placement.timeline_id, "timeline_revision": placement.timeline_revision},
            (placement.timeline_frame_index,))
        self.cancelled = cancelled
        self.image, self.reason = None, ""
        self._done = Event()
        self._deadline = time.monotonic() + FRAME_READ_SECONDS

    def run(self) -> None:
        try:
            self.image, = decode_sequence_images(self._prepared, self.cancelled)
        except SequenceFrameGapError as exc:
            self.reason = {
                FrameGapReason.SOURCE_MEMBER_MISSING: "frame_missing",
                FrameGapReason.UNSUPPORTED_TIMESTAMP_QUALITY: "frame_source_unsupported",
            }.get(exc.gap.reason, "frame_unreadable")
        except AgentImageError as exc:
            self.reason = "frame_too_large" if str(exc).endswith("frame_pixel_limit") else "frame_unreadable"
        except FileNotFoundError:
            self.reason = "frame_missing"
        except Exception as exc:
            logger.warning("agent.capture.frame_read_failed", exc_info=True)
            self.reason = ("frame_source_unsupported" if isinstance(exc.__cause__, ImportError)
                           else "frame_unreadable")
        finally:
            self._done.set()

    def outcome(self):
        """None while the worker reads, then ``(image, reason)``."""
        if self._done.is_set():
            return self.image, self.reason
        if time.monotonic() < self._deadline:
            return None
        self.cancelled.set()
        return None, "frame_read_timeout"
