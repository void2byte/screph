"""One inert host owner using the shared contained process transport."""
from __future__ import annotations

import hashlib
import json
import math
import mmap
import os
from pathlib import Path
import tempfile
import threading
import time
import uuid

from screph_process.pipe_transport import BoundedProcessTransport
from vision.sequence_models.contracts import (MAX_FRAME_BYTES, MAX_RESPONSE_BYTES, MAX_VIDEO_FRAMES,
    PROTOCOL_VERSION, SequenceInferenceCancelledError, SequenceModelConfig, SequenceModelError,
    bounded_int, finite_number, reason_token, validate_prediction)


def _timeout(value):
    if type(value) not in (int,float) or not math.isfinite(value) or not 0 < value <= 3600:
        raise ValueError("timeout must be finite, positive and bounded")
    return float(value)


class SequenceInferenceSession:
    """Serialize model commands; stop never takes the command lock.

    Failed cleanup retains the same transport and private files for a later
    close retry. A stopped response alone is never treated as cleanup evidence.
    """

    def __init__(self, config, *, python_command, frame_capacity=MAX_FRAME_BYTES,
                 startup_timeout=180.0, inference_timeout=180.0, close_timeout=12.0,
                 transport_factory=None, cancellation_check=None):
        if not isinstance(config, SequenceModelConfig):
            raise TypeError("config must be SequenceModelConfig")
        if type(python_command) is not tuple or len(python_command) != 1:
            raise ValueError("python_command must select exactly one managed Python executable")
        executable = Path(python_command[0]).expanduser().absolute()
        if not Path(python_command[0]).is_absolute() or not executable.is_file():
            raise ValueError("managed Python executable must be an absolute existing file")
        self.config = config
        self.python_command = (str(executable),)
        self.frame_capacity = bounded_int(frame_capacity,"frame_capacity",3,MAX_FRAME_BYTES)
        self.startup_timeout = _timeout(startup_timeout)
        self.inference_timeout = _timeout(inference_timeout)
        self.close_timeout = _timeout(close_timeout)
        if self.close_timeout > 30:
            raise ValueError("close_timeout must be at most 30 seconds")
        self._factory = transport_factory or BoundedProcessTransport
        if cancellation_check is not None and not callable(cancellation_check):
            raise TypeError("cancellation_check must be callable")
        self._cancellation_check = cancellation_check
        self._command_lock = threading.Lock()
        self._stop = threading.Event()
        self._transport = self._temporary = self._file = self._buffer = None
        self._stdout = bytearray()
        self._opened = self._closed = self._terminal_receipt = False
        self._pending = False
        self._failed = False
        self._cleanup_error_code = ""
        self._error_code = ""
        self._ready = None
        self._video_active = False

    @property
    def cleanup_complete(self):
        return self._closed

    @property
    def terminal_receipt(self):
        return self._terminal_receipt

    @property
    def cleanup_error_code(self):
        return self._cleanup_error_code

    @property
    def error_code(self):
        return self._error_code

    @property
    def cancelled(self):
        return self._stop.is_set()

    @property
    def execution_provenance(self):
        return dict(self._ready or {})

    def _send(self, event, **fields):
        document = {"event":event,"protocol_version":PROTOCOL_VERSION,**fields}
        self._transport.send(json.dumps(document,allow_nan=False,separators=(",",":")).encode()+b"\n")
        self._pending = True

    def _read(self, *, timeout, cancellable=True):
        deadline = time.monotonic()+timeout
        while True:
            if cancellable and self._cancellation_check is not None:
                try:
                    if self._cancellation_check():
                        self.request_stop("cancelled")
                except BaseException:
                    self.request_stop("cancelled")
                    raise
            if cancellable and self._stop.is_set():
                self._failed = True
                self._error_code = "sequence_cancelled"
                self._transport.kill()
                raise SequenceInferenceCancelledError("sequence inference was cancelled")
            data, _ = self._transport.drain()
            self._stdout.extend(data)
            if len(self._stdout) > MAX_RESPONSE_BYTES:
                self._fail("sequence_response_budget")
            if b"\n" in self._stdout:
                raw, _, rest = self._stdout.partition(b"\n")
                self._stdout = bytearray(rest)
                try:
                    def reject(_):
                        raise ValueError("nonfinite JSON numbers")
                    response = json.loads(raw.decode("utf-8"),parse_constant=reject)
                except (ValueError,UnicodeError,RecursionError):
                    self._fail("sequence_invalid_response")
                if type(response) is not dict or response.get("protocol_version") != PROTOCOL_VERSION:
                    self._fail("sequence_invalid_response")
                if response.get("event") == "error":
                    self._fail("sequence_worker_"+str(response.get("error_type","error")))
                self._pending = False
                return response
            snapshot = self._transport.snapshot()
            if snapshot.get("error") or not snapshot["thread_alive"]:
                self._fail("sequence_worker_exit")
            if time.monotonic() >= deadline:
                self._fail("sequence_response_timeout")
            self._stop.wait(.02) if cancellable else time.sleep(.02)

    def _fail(self, code):
        self._failed = True
        self._error_code = code
        if self._transport is not None:
            self._transport.kill()
        raise SequenceModelError(code)

    def _require_open(self, *, video_read=False):
        if not self._opened or self._closed or self._failed or self._stop.is_set():
            raise SequenceModelError("sequence session is not usable")
        if self._video_active and not video_read:
            raise SequenceModelError("offline video command is already active")
        if self._stdout and not video_read:
            self._fail("sequence_unsolicited_response")

    def open(self):
        with self._command_lock:
            if self._transport is not None or self._closed or self._stop.is_set():
                raise SequenceModelError("sequence session cannot be opened again")
            self._temporary = tempfile.TemporaryDirectory(prefix="screph-sequence-")
            root = Path(self._temporary.name)
            self._file = (root/"frame.bgr").open("w+b")
            self._file.truncate(self.frame_capacity)
            self._buffer = mmap.mmap(self._file.fileno(),self.frame_capacity)
            token = uuid.uuid4().hex
            # Explicit environment and -I prevent desktop PYTHONPATH/user-site leakage.
            env = {key:os.environ[key] for key in ("SystemRoot","WINDIR","TEMP","TMP","HOME","USERPROFILE") if key in os.environ}
            env.update(YOLO_AUTOINSTALL="false",YOLO_OFFLINE="true",HF_HUB_OFFLINE="1",
                       TRANSFORMERS_OFFLINE="1",WANDB_DISABLED="true",TORCH_HOME=str(root/"torch"),
                       YOLO_CONFIG_DIR=str(root/"ultralytics"),ULTRALYTICS_CONFIG_DIR=str(root/"ultralytics"))
            command = (*self.python_command,"-I","-B","-m","vision.sequence_models.worker","--activation-token",token)
            self._transport = self._factory(command,cwd=str(root),env=env,containment="process_tree",
                max_command_bytes=128*1024,max_stdout_bytes=MAX_RESPONSE_BYTES,max_stderr_bytes=64*1024)
            self._transport.start()
            self._transport.send((token+"\n").encode())
            hello = self._read(timeout=self.startup_timeout)
            if hello != {"event":"hello","protocol_version":PROTOCOL_VERSION}:
                self._fail("sequence_invalid_hello")
            self._send("load",configuration=self.config.to_document(),private_root=str(root),frame_capacity=self.frame_capacity)
            ready = self._read(timeout=self.startup_timeout)
            expected = self.config.to_document()
            if (ready.get("event") != "ready" or any(ready.get(key) != expected[key] for key in
                ("adapter_id","model_id","device","checkpoint_sha256","parameters"))):
                self._fail("sequence_invalid_ready")
            self._ready = {key:value for key,value in ready.items() if key not in {"event","protocol_version"}}
            self._opened = True
            return dict(self._ready)

    def process(self,image):
        import numpy as np
        with self._command_lock:
            self._require_open()
            if not isinstance(image,np.ndarray) or image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3:
                raise ValueError("image must be a uint8 BGR ndarray")
            h,w = image.shape[:2]
            if min(h,w) <= 0 or image.nbytes > self.frame_capacity:
                raise ValueError("image exceeds the frame budget")
            self._buffer.seek(0)
            self._buffer.write(np.ascontiguousarray(image).tobytes())
            self._buffer.flush()
            self._send("process",width=w,height=h,frame_bytes=image.nbytes)
            response = self._read(timeout=self.inference_timeout)
            prediction = response.get("prediction")
            if (set(response) != {"event","protocol_version","prediction"} or response["event"] != "prediction"
                or type(prediction) is not dict or prediction.get("width") != w or prediction.get("height") != h
                or prediction.get("kind") != ("tracks" if self.config.adapter_id.startswith("ultralytics.") else "flow")):
                self._fail("sequence_invalid_prediction")
            try:
                validate_prediction(prediction,self.config.adapter_id,w,h)
            except ValueError:
                self._fail("sequence_invalid_prediction")
            return prediction

    def reset(self,reason="discontinuity"):
        reason_token(reason)
        with self._command_lock:
            self._require_open()
            self._send("reset",reason=reason)
            if self._read(timeout=self.inference_timeout) != {"event":"reset","protocol_version":PROTOCOL_VERSION,"reason":reason}:
                self._fail("sequence_invalid_reset")

    def segment_video(self,video_dir,seed_bbox_xywh,frame_count):
        """Yield verified private PNG rows; files live until successful close."""
        bounded_int(frame_count,"frame_count",1,MAX_VIDEO_FRAMES)
        with self._command_lock:
            self._require_open()
            if self.config.adapter_id != "meta.sam2":
                raise ValueError("offline segmentation requires SAM2")
            directory = Path(video_dir).resolve(strict=True)
            self._send("segment_video",video_dir=str(directory),seed_bbox_xywh=list(seed_bbox_xywh),frame_count=frame_count)
            self._video_active = True
        completed = False
        try:
            for index in range(frame_count):
                with self._command_lock:
                    self._require_open(video_read=True)
                    response = self._read(timeout=self.inference_timeout)
                    row = response.get("observation")
                    if response.get("event") != "mask" or type(row) is not dict or row.get("frame_index") != index:
                        self._fail("sequence_invalid_mask")
                    try:
                        bounded_int(row.get("width"),"width",1,16384)
                        bounded_int(row.get("height"),"height",1,16384)
                        if row["width"]*row["height"]*3 > MAX_FRAME_BYTES:
                            raise ValueError("mask exceeds pixel budget")
                        finite_number(row.get("coverage"),"coverage",0,1)
                        finite_number(row.get("confidence"),"confidence",0,1)
                        if row.get("confidence_method") != "mean_foreground_sigmoid_mask_logit_uncalibrated":
                            raise ValueError("unknown SAM2 confidence semantics")
                    except ValueError:
                        self._fail("sequence_invalid_mask")
                    path = Path(str(row.get("mask_path","")))
                    expected = Path(self._temporary.name)/"masks"/f"mask-{index:06d}.png"
                    if path != expected or path.is_symlink() or not path.is_file():
                        self._fail("sequence_mask_path_escape")
                    if type(row.get("size_bytes")) is not int or not 0 < row["size_bytes"] <= MAX_FRAME_BYTES or path.stat().st_size != row["size_bytes"]:
                        self._fail("sequence_mask_size")
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                    if digest != row.get("sha256"):
                        self._fail("sequence_mask_digest")
                yield row
            with self._command_lock:
                if self._read(timeout=self.inference_timeout) != {"event":"video_complete","protocol_version":PROTOCOL_VERSION,"frame_count":frame_count}:
                    self._fail("sequence_invalid_video_complete")
                completed = True
        finally:
            self._video_active = False
            if not completed:
                self._failed = True
                if self._transport is not None:
                    self._transport.kill()

    def request_stop(self,reason="cancelled"):
        reason_token(reason)
        self._stop.set()
        transport = self._transport
        if transport is not None:
            transport.kill()

    def close(self,reason="completed"):
        reason_token(reason)
        with self._command_lock:
            if self._closed:
                return
            transport = self._transport
            graceful = False
            close_failure = None
            deadline = time.monotonic()+self.close_timeout
            if transport is not None:
                if self._opened and not self._failed and not self._stop.is_set() and not self._pending and not self._stdout and not self._video_active:
                    try:
                        self._send("stop",reason=reason)
                        graceful = self._read(timeout=min(self.close_timeout/2,2.0),cancellable=False) == {
                            "event":"stopped","protocol_version":PROTOCOL_VERSION,"reason":reason}
                        if not graceful:
                            self._error_code = "sequence_worker_stop_ack"
                            close_failure = SequenceModelError(self._error_code)
                    except SequenceModelError as exc:
                        close_failure = exc
                if not graceful:
                    transport.kill()
                while transport.snapshot()["thread_alive"] and time.monotonic() < deadline:
                    time.sleep(.02)
                snapshot = transport.snapshot()
                receipt = snapshot.get("cleanup")
                if not snapshot["thread_alive"] and receipt and not receipt.get("complete") and time.monotonic() < deadline:
                    transport.retry_cleanup(timeout=min(deadline-time.monotonic(),2.0))
                    snapshot = transport.snapshot()
                    receipt = snapshot.get("cleanup")
                if snapshot["thread_alive"] or not receipt or receipt.get("complete") is not True:
                    self._cleanup_error_code = "sequence_cleanup_unconfirmed"
                    raise SequenceModelError(self._cleanup_error_code)
                final_data,_ = transport.drain()
                status = snapshot.get("target_status")
                status_failed = bool(status is not None and getattr(status,"error_code",None))
                self._terminal_receipt = bool(graceful and type(snapshot.get("target_exit_code")) is int
                    and snapshot["target_exit_code"] == 0 and not snapshot.get("error")
                    and not status_failed and not self._stdout and not final_data)
                if graceful and not self._terminal_receipt:
                    self._error_code = "sequence_worker_cleanup_exit"
            try:
                if self._buffer is not None:
                    self._buffer.close()
                if self._file is not None:
                    self._file.close()
                if self._temporary is not None:
                    self._temporary.cleanup()
            except Exception as exc:
                self._cleanup_error_code = "sequence_private_cleanup_failed"
                raise SequenceModelError(self._cleanup_error_code) from exc
            self._buffer = self._file = self._temporary = None
            self._cleanup_error_code = ""
            self._closed = True
            if self._error_code == "sequence_worker_cleanup_exit":
                raise SequenceModelError(self._error_code)
            if close_failure is not None:
                raise close_failure
