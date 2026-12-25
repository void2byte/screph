"""Activated, offline managed worker for persistent sequence inference."""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import json
import mmap
import os
from pathlib import Path
import sys

from .contracts import (MAX_FRAME_BYTES, MAX_RESPONSE_BYTES, PROTOCOL_VERSION,
                        SequenceModelConfig, SequenceModelError, bounded_int, reason_token)

MAX_COMMAND_BYTES = 128 * 1024


def _write(stream, event, **fields):
    payload = json.dumps({"event": event, "protocol_version": PROTOCOL_VERSION, **fields},
                         ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(payload) > MAX_RESPONSE_BYTES:
        raise SequenceModelError("worker response exceeds its byte bound")
    stream.write(payload)
    stream.flush()


def _read(stream):
    raw = stream.readline(MAX_COMMAND_BYTES + 1)
    if not raw or len(raw) > MAX_COMMAND_BYTES or not raw.endswith(b"\n"):
        raise SequenceModelError("owner command is missing or exceeds its byte bound")
    def reject(_):
        raise ValueError("nonfinite JSON numbers are forbidden")
    document = json.loads(raw.decode("utf-8"), parse_constant=reject)
    if type(document) is not dict or document.get("protocol_version") != PROTOCOL_VERSION:
        raise SequenceModelError("invalid worker protocol document")
    return document


def _exact(document, event, fields):
    if document.get("event") != event or set(document) != {"event", "protocol_version", *fields}:
        raise SequenceModelError("unsupported " + event + " command fields")


def serve_stream(input_stream, output_stream, *, backend_factory=None):
    """One activated private-root owner. stdout contains only bounded protocol rows."""
    if backend_factory is None:
        from .backends import create_backend
        backend_factory = create_backend
    backend = frame_file = frame_map = None
    code = 1
    try:
        _write(output_stream, "hello")
        load = _read(input_stream)
        _exact(load, "load", {"configuration", "private_root", "frame_capacity"})
        config = SequenceModelConfig.from_document(load["configuration"])
        capacity = bounded_int(load["frame_capacity"], "frame_capacity", 3, MAX_FRAME_BYTES)
        root = Path(load["private_root"]).resolve(strict=True)
        if root != Path.cwd().resolve() or not root.is_dir():
            raise SequenceModelError("worker root must be its neutral private working directory")
        frame_path = root / "frame.bgr"
        if frame_path.is_symlink() or frame_path.stat().st_size != capacity:
            raise SequenceModelError("frame buffer identity or size changed")
        frame_file = frame_path.open("rb")
        frame_map = mmap.mmap(frame_file.fileno(), capacity, access=mmap.ACCESS_READ)
        with redirect_stdout(sys.stderr):
            backend = backend_factory(config, root)
        _write(output_stream, "ready", **backend.provenance)
        while True:
            command = _read(input_stream)
            event = command.get("event")
            if event == "stop":
                _exact(command, "stop", {"reason"})
                _write(output_stream, "stopped", reason=reason_token(command["reason"]))
                code = 0
                break
            if event == "reset":
                _exact(command, "reset", {"reason"})
                with redirect_stdout(sys.stderr):
                    backend.reset(reason_token(command["reason"]))
                _write(output_stream, "reset", reason=command["reason"])
            elif event == "process":
                _exact(command, "process", {"width", "height", "frame_bytes"})
                width = bounded_int(command["width"], "width", 1, 16384)
                height = bounded_int(command["height"], "height", 1, 16384)
                size = bounded_int(command["frame_bytes"], "frame_bytes", 3, capacity)
                if size != width * height * 3:
                    raise SequenceModelError("frame byte count contradicts BGR dimensions")
                import numpy as np
                image = np.frombuffer(frame_map[:size], dtype=np.uint8).reshape(height,width,3)
                with redirect_stdout(sys.stderr):
                    prediction = backend.process(image)
                _write(output_stream, "prediction", prediction=prediction)
            elif event == "segment_video":
                _exact(command, "segment_video", {"video_dir", "seed_bbox_xywh", "frame_count"})
                if config.adapter_id != "meta.sam2":
                    raise SequenceModelError("adapter does not support offline video segmentation")
                from .contracts import MAX_VIDEO_FRAMES
                count = bounded_int(command["frame_count"], "frame_count", 1, MAX_VIDEO_FRAMES)
                video_dir = Path(command["video_dir"]).resolve(strict=True)
                output = root / "masks"
                output.mkdir(exist_ok=False)
                rows = 0
                with redirect_stdout(sys.stderr):
                    for row in backend.segment_video(video_dir, command["seed_bbox_xywh"], count, output):
                        if row["frame_index"] != rows or rows >= count:
                            raise SequenceModelError("segmentation frame ordering is invalid")
                        _write(output_stream, "mask", observation=row)
                        rows += 1
                if rows != count:
                    raise SequenceModelError("segmentation output count is invalid")
                _write(output_stream, "video_complete", frame_count=count)
            else:
                raise SequenceModelError("unsupported sequence worker command")
    except Exception as exc:
        # Native exception details may contain source paths or credentials.
        _write(output_stream, "error", error_type=type(exc).__name__, terminal=True)
    finally:
        for resource in (backend, frame_map, frame_file):
            if resource is not None:
                try:
                    with redirect_stdout(sys.stderr):
                        resource.close()
                except Exception as exc:
                    code = 1
                    print("sequence cleanup failed: " + type(exc).__name__, file=sys.stderr, flush=True)
    return code


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--activation-token", required=True)
    args = parser.parse_args(argv)
    token = args.activation_token
    if len(token) != 32 or any(c not in "0123456789abcdef" for c in token):
        return 1
    expected = (token+"\n").encode("ascii")
    if sys.stdin.buffer.readline(len(expected)+1) != expected:
        return 1
    os.environ.update(YOLO_AUTOINSTALL="false", YOLO_OFFLINE="true", HF_HUB_OFFLINE="1",
                      TRANSFORMERS_OFFLINE="1", WANDB_DISABLED="true")
    return serve_stream(sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    raise SystemExit(main())
