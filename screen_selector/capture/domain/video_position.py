"""OpenCV ordinal checks shared by Capture's indexed video readers.

CAP_PROP_POS_FRAMES denotes the next frame. These checks verify the backend's
reported ordinal; exact media timestamps still belong to the PyAV PTS reader.
"""

from __future__ import annotations

import math


class VideoFramePositionError(RuntimeError):
    """The backend cannot substantiate the requested frame ordinal."""


def verify_next_video_frame(capture, cv2, frame_index: int) -> None:
    if type(frame_index) is not int or frame_index < 0:
        raise ValueError("Video frame index must be a non-negative integer")
    try:
        position = float(capture.get(cv2.CAP_PROP_POS_FRAMES))
    except (TypeError, ValueError, OverflowError) as exc:
        raise VideoFramePositionError("OpenCV returned an invalid frame position") from exc
    if not math.isfinite(position) or abs(position - frame_index) > 1e-6:
        raise VideoFramePositionError(
            f"OpenCV frame position mismatch: expected {frame_index}, reported {position}"
        )


def seek_video_frame(capture, cv2, frame_index: int) -> None:
    if type(frame_index) is not int or frame_index < 0:
        raise ValueError("Video frame index must be a non-negative integer")
    if not capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index):
        raise VideoFramePositionError(f"OpenCV could not seek to video frame {frame_index}")
    # A successful set() only establishes backend support, not actual position.
    verify_next_video_frame(capture, cv2, frame_index)
