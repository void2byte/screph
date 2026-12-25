"""Host cancellation, framing and cleanup evidence at the transport boundary."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from runtime.ml.sequence_inference import SequenceInferenceSession
from vision.sequence_models.contracts import PROTOCOL_VERSION, SequenceModelConfig, SequenceModelError, SequenceInferenceCancelledError


class Transport:
    def __init__(self,command,**kwargs):
        self.command = command
        self.kwargs = kwargs
        self.output = bytearray()
        self.commands = []
        self.alive = True
        self.killed = False
        self.cleanup = True
        self.exit = None
        self.hang = False
        self.prediction_override = None
        self.mask_escape = False
    def start(self): pass
    def emit(self,event,**fields):
        self.output.extend(json.dumps({"event":event,"protocol_version":PROTOCOL_VERSION,**fields}).encode()+b"\n")
    def send(self,payload):
        if not payload.startswith(b"{"):
            self.emit("hello"); return
        command = json.loads(payload)
        self.commands.append(command)
        event = command["event"]
        if event == "load":
            self.config = command["configuration"]
            self.root = Path(command["private_root"])
            conf = self.config
            self.emit("ready",**{key:conf[key] for key in ("adapter_id","model_id","device","checkpoint_sha256","parameters")})
        elif event == "process" and not self.hang:
            self.emit("prediction",prediction=self.prediction_override or {"kind":"flow","width":command["width"],
                "height":command["height"],"empty":True,"vectors":[],"padded_width":128,"padded_height":128})
        elif event == "reset": self.emit("reset",reason=command["reason"])
        elif event == "segment_video":
            masks = self.root/"masks"
            masks.mkdir()
            for index in range(command["frame_count"]):
                path = masks/f"mask-{index:06d}.png"
                path.write_bytes(b"private-mask")
                self.emit("mask",observation={"frame_index":index,"mask_path":str(path if not self.mask_escape else path.parent.parent/"escape.png"),
                    "sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"size_bytes":path.stat().st_size,
                    "width":3,"height":2,"coverage":1.0,"confidence":0.7,
                    "confidence_method":"mean_foreground_sigmoid_mask_logit_uncalibrated"})
            self.emit("video_complete",frame_count=command["frame_count"])
        elif event == "stop":
            self.emit("stopped",reason=command["reason"])
            self.alive = False
            self.exit = 0
    def drain(self):
        data = bytes(self.output); self.output.clear(); return data,0
    def kill(self): self.killed = True; self.alive = False; self.exit = -1
    def snapshot(self):
        return {"thread_alive":self.alive,"target_exit_code":self.exit,"error":"", "cleanup":None if self.alive else {"complete":self.cleanup}}
    def retry_cleanup(self,**kwargs): return self.cleanup


def owner(tmp_path, *, adapter="torchvision.raft_small",model="raft-small", **kwargs):
    conf = SequenceModelConfig(adapter,model,str(tmp_path/"weights.pt"),"a"*64,"cpu",{})
    transports = []
    def factory(*args,**values):
        transport = Transport(*args,**values)
        transports.append(transport)
        return transport
    session = SequenceInferenceSession(conf,python_command=(str(Path(sys.executable).absolute()),),frame_capacity=1024,
        startup_timeout=.2,inference_timeout=.05,close_timeout=.05,transport_factory=factory,**kwargs)
    return session,transports


def test_inert_owner_isolated_command_bgr_lease_and_cleanup(tmp_path,monkeypatch):
    monkeypatch.setenv("PYTHONPATH","untrusted")
    session,transports = owner(tmp_path)
    assert transports == [] and session._temporary is None
    session.open()
    transport = transports[0]
    assert transport.command[1:5] == ("-I","-B","-m","vision.sequence_models.worker")
    assert "PYTHONPATH" not in transport.kwargs["env"]
    assert transport.kwargs["containment"] == "process_tree"
    assert transport.kwargs["cwd"] != str(Path.cwd())
    image = np.arange(18,dtype=np.uint8).reshape(2,3,3)
    assert session.process(image)["empty"]
    assert (Path(transport.kwargs["cwd"])/"frame.bgr").read_bytes()[:18] == image.tobytes()
    session.reset("discontinuity")
    root = Path(transport.kwargs["cwd"])
    session.close()
    assert session.cleanup_complete and session.terminal_receipt and not root.exists()


def test_cancel_interrupts_wait_without_command_lock(tmp_path):
    session,transports = owner(tmp_path)
    session.open()
    session.request_stop()
    assert transports[0].killed and session.cancelled
    session.close("cancelled")
    assert session.cleanup_complete and not session.terminal_receipt


def test_concurrent_stop_interrupts_inflight_command_and_releases_lock(tmp_path):
    import threading
    import time
    session,transports = owner(tmp_path)
    session.open()
    transport = transports[0]
    transport.hang = True
    submitted = threading.Event()
    original = transport.send
    def send(payload):
        original(payload)
        submitted.set()
    transport.send = send
    failures = []
    def process():
        try: session.process(np.zeros((2,3,3),dtype=np.uint8))
        except Exception as exc: failures.append(exc)
    thread = threading.Thread(target=process)
    thread.start()
    assert submitted.wait(1)
    start = time.monotonic()
    session.request_stop()
    assert time.monotonic()-start < .1
    thread.join(1)
    assert not thread.is_alive() and isinstance(failures[0],SequenceInferenceCancelledError)
    session.close("cancelled")
    assert session.cleanup_complete


def test_cancellation_callback_stops_during_open(tmp_path):
    session,transports = owner(tmp_path,cancellation_check=lambda:True)
    with pytest.raises(SequenceInferenceCancelledError): session.open()
    assert transports[0].killed
    session.close("cancelled")
    assert session.cleanup_complete


def test_timeout_kills_and_cleanup_remains_retryable(tmp_path):
    session,transports = owner(tmp_path)
    session.open()
    transport = transports[0]
    transport.hang = True
    with pytest.raises(SequenceModelError,match="timeout"):
        session.process(np.zeros((2,3,3),dtype=np.uint8))
    transport.cleanup = False
    root = Path(transport.kwargs["cwd"])
    with pytest.raises(SequenceModelError,match="cleanup_unconfirmed"): session.close()
    assert root.exists() and not session.cleanup_complete
    transport.cleanup = True
    session.close()
    assert session.cleanup_complete and not root.exists()


@pytest.mark.parametrize("prediction",[
    {"kind":"flow","width":30,"height":2},
    {"kind":"flow","width":3,"height":2,"empty":False,"vectors":[],"padded_width":128,"padded_height":128},
])
def test_malformed_prediction_is_terminal(tmp_path,prediction):
    session,transports = owner(tmp_path)
    session.open()
    transports[0].prediction_override = prediction
    with pytest.raises(SequenceModelError,match="invalid_prediction"):
        session.process(np.zeros((2,3,3),dtype=np.uint8))
    assert transports[0].killed
    session.close()


def test_sam_mask_stream_is_incremental_and_close_cleans_after_import(tmp_path):
    session,transports = owner(tmp_path,adapter="meta.sam2",model="sam2.1-tiny")
    session.open()
    rows = session.segment_video(tmp_path,[0,0,1,1],2)
    first = next(rows)
    assert Path(first["mask_path"]).exists()
    assert session._video_active
    second = next(rows)
    assert second["frame_index"] == 1
    with pytest.raises(StopIteration): next(rows)
    assert not session._video_active
    session.close()
    assert not Path(first["mask_path"]).exists()


def test_abandoned_video_iterator_can_be_closed_without_deadlock(tmp_path):
    session,transports = owner(tmp_path,adapter="meta.sam2",model="sam2.1-tiny")
    session.open()
    rows = session.segment_video(tmp_path,[0,0,1,1],2)
    next(rows)
    session.close("cancelled")
    rows.close()
    assert session.cleanup_complete and transports[0].killed


def test_mask_spool_escape_rejected(tmp_path):
    session,transports = owner(tmp_path,adapter="meta.sam2",model="sam2.1-tiny")
    session.open()
    transports[0].mask_escape = True
    with pytest.raises(SequenceModelError,match="path_escape"):
        list(session.segment_video(tmp_path,[0,0,1,1],2))
    session.close()


def test_stopped_ack_without_zero_exit_is_not_terminal_receipt(tmp_path):
    session,transports = owner(tmp_path)
    session.open()
    original = transports[0].send
    def send(payload):
        original(payload)
        if payload.startswith(b"{") and json.loads(payload)["event"] == "stop": transports[0].exit = 1
    transports[0].send = send
    with pytest.raises(SequenceModelError,match="cleanup_exit"):
        session.close()
    assert session.cleanup_complete and not session.terminal_receipt
    assert session.error_code == "sequence_worker_cleanup_exit"


def test_invalid_stop_ack_reports_failure_after_verified_cleanup(tmp_path):
    session,transports = owner(tmp_path)
    session.open()
    transport = transports[0]
    original = transport.send
    def send(payload):
        original(payload)
        if payload.startswith(b"{") and json.loads(payload)["event"] == "stop":
            transport.output.clear()
            transport.emit("stopped",reason="wrong_reason")
    transport.send = send
    with pytest.raises(SequenceModelError): session.close()
    assert session.cleanup_complete and not session.terminal_receipt
