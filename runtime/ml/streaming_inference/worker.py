"""Contained persistent worker for promoted-model frame inference."""

from __future__ import annotations

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()

import argparse
import json
import mmap
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import BinaryIO

from runtime.sources import SourceFrame
from runtime.ml.inference_service import ImageModelInferenceService
from training_experiments.worker_protocol import write_worker_event

from .contracts import (
    STREAMING_INFERENCE_PROTOCOL_VERSION,
    ImageModelRuntimeConfig,
    StreamingInferenceContractError,
    frame_ref_from_document,
)

MAX_COMMAND_BYTES = 512 * 1024


def _read_document(stream: BinaryIO) -> dict[str, object] | None:
    line = stream.readline(MAX_COMMAND_BYTES + 1)
    if not line:
        return None
    if len(line) > MAX_COMMAND_BYTES or not line.endswith(b"\n"):
        raise StreamingInferenceContractError(
            "streaming inference command exceeds its transport limit"
        )
    try:
        document = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StreamingInferenceContractError(
            "streaming inference command is not canonical UTF-8 JSON"
        ) from exc
    if not isinstance(document, dict):
        raise StreamingInferenceContractError(
            "streaming inference command must be a JSON object"
        )
    return document


def _require_protocol(document: Mapping[str, object]) -> None:
    if document.get("protocol_version") != STREAMING_INFERENCE_PROTOCOL_VERSION:
        raise StreamingInferenceContractError(
            "streaming inference protocol version is unsupported"
        )


def serve_stream(
    input_stream: BinaryIO,
    output_stream: BinaryIO,
    *,
    service_factory: Callable[[ImageModelRuntimeConfig], object] = (
        ImageModelInferenceService.load
    ),
) -> int:
    """Serve one activated owner session until a typed stop or terminal error."""

    write_worker_event(
        {
            "event": "hello",
            "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
        },
        stream=output_stream,
    )
    service = None
    frame_file = None
    frame_map = None
    exit_code = 1
    cleanup_failed = False
    try:
        load = _read_document(input_stream)
        if load is None:
            raise StreamingInferenceContractError("owner closed before model load")
        _require_protocol(load)
        if set(load) != {
            "event",
            "protocol_version",
            "configuration",
            "frame_buffer_path",
            "frame_capacity",
        } or load.get("event") != "load":
            raise StreamingInferenceContractError("expected exact load command")
        configuration = load["configuration"]
        if not isinstance(configuration, Mapping):
            raise StreamingInferenceContractError(
                "load configuration must be an object"
            )
        config = ImageModelRuntimeConfig.from_document(configuration)
        frame_capacity = load["frame_capacity"]
        if (
            isinstance(frame_capacity, bool)
            or not isinstance(frame_capacity, int)
            or frame_capacity < 4
        ):
            raise StreamingInferenceContractError(
                "frame_capacity must be a positive integer"
            )
        frame_path = Path(str(load["frame_buffer_path"])).resolve(strict=True)
        if not frame_path.is_file() or frame_path.stat().st_size != frame_capacity:
            raise StreamingInferenceContractError(
                "shared frame buffer identity or capacity changed"
            )
        frame_file = frame_path.open("r+b", buffering=0)
        frame_map = mmap.mmap(frame_file.fileno(), frame_capacity, access=mmap.ACCESS_READ)
        service = service_factory(config)
        for field_name in ("model_id", "task_ref", "device"):
            if not str(getattr(service, field_name, "") or "").strip():
                raise StreamingInferenceContractError(
                    f"loaded service does not publish {field_name}"
                )
        write_worker_event(
            {
                "event": "ready",
                "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
                "model_id": service.model_id,
                "task_ref": service.task_ref,
                "device": service.device,
            },
            stream=output_stream,
        )

        while True:
            command = _read_document(input_stream)
            if command is None:
                raise StreamingInferenceContractError(
                    "owner transport closed without a stop command"
                )
            _require_protocol(command)
            event = command.get("event")
            if event == "stop":
                if set(command) != {"event", "protocol_version", "reason"}:
                    raise StreamingInferenceContractError(
                        "stop command fields are unsupported"
                    )
                write_worker_event(
                    {
                        "event": "stopped",
                        "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
                        "reason": str(command["reason"]),
                    },
                    stream=output_stream,
                )
                exit_code = 0
                break
            if event != "infer" or set(command) != {
                "event",
                "protocol_version",
                "frame_ref",
                "frame_bytes",
                "width",
                "height",
                "stride",
                "pixel_format",
            }:
                raise StreamingInferenceContractError(
                    "expected exact infer or stop command"
                )
            frame_bytes = command["frame_bytes"]
            width = command["width"]
            height = command["height"]
            stride = command["stride"]
            if any(
                isinstance(value, bool) or not isinstance(value, int) or value <= 0
                for value in (frame_bytes, width, height, stride)
            ):
                raise StreamingInferenceContractError(
                    "infer dimensions must be positive integers"
                )
            if frame_bytes > frame_capacity or frame_bytes != stride * height:
                raise StreamingInferenceContractError(
                    "infer frame length exceeds or contradicts its buffer"
                )
            raw_frame_ref = command["frame_ref"]
            if not isinstance(raw_frame_ref, Mapping):
                raise StreamingInferenceContractError(
                    "infer frame_ref must be an object"
                )
            frame_ref = frame_ref_from_document(raw_frame_ref)
            frame_map.seek(0)
            pixels = frame_map.read(frame_bytes)
            frame = SourceFrame(
                frame_ref=frame_ref,
                width=width,
                height=height,
                stride=stride,
                pixel_format=str(command["pixel_format"]),
                pixels=pixels,
                metadata={},
            )
            prediction = service.infer(frame)
            if prediction.frame_ref != frame_ref:
                raise StreamingInferenceContractError(
                    "model service returned a result for another frame"
                )
            write_worker_event(
                {
                    "event": "prediction",
                    "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
                    "prediction": prediction.to_document(),
                },
                stream=output_stream,
            )
    except Exception as exc:
        write_worker_event(
            {
                "event": "error",
                "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
                "error_type": type(exc).__name__,
                "message": str(exc),
                "terminal": True,
            },
            stream=output_stream,
        )
    finally:
        # The stopped event acknowledges the command. Only process exit zero
        # confirms that every worker resource also closed successfully.
        for resource in (service, frame_map, frame_file):
            if resource is None:
                continue
            try:
                resource.close()
            except Exception as exc:
                cleanup_failed = True
                print(
                    "Streaming inference cleanup failed: " + type(exc).__name__,
                    file=sys.stderr,
                    flush=True,
                )
    return 1 if cleanup_failed else exit_code


def _await_owner_activation(token: str, stream: BinaryIO) -> None:
    expected = (str(token) + "\n").encode("utf-8")
    received = stream.readline(len(expected) + 1)
    if received != expected:
        raise StreamingInferenceContractError(
            "streaming inference worker was not activated by its exact owner"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--activation-token", required=True)
    args = parser.parse_args(argv)
    try:
        _await_owner_activation(args.activation_token, sys.stdin.buffer)
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    return serve_stream(sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["MAX_COMMAND_BYTES", "main", "serve_stream"]
