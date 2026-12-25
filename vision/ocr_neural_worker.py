"""Fixed offline OCR child, shared by source and compiled application runtimes."""

WORKER_SOURCE = r'''
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import queue
import re
import socket
import struct
import sys
import threading
import time

# Reserve the protocol descriptor before SDK imports/native logging can use stdout.
input_fd = os.dup(0)
os.set_inheritable(input_fd, False)
protocol_fd = os.dup(1)
os.set_inheritable(protocol_fd, False)
diagnostic_fd = os.dup(2)
os.set_inheritable(diagnostic_fd, False)
null = os.open(os.devnull, os.O_WRONLY)
os.dup2(null, 1)
os.dup2(null, 2)
os.close(null)

_stage_started = time.perf_counter()
def emit_stage(stage):
    # A bounded private diagnostic stream, never SDK logs or UI evidence.
    try:
        row = dict(schema="screph.neural-ocr.stage.v1", stage=stage,
                   elapsed_s=time.perf_counter()-_stage_started)
        os.write(diagnostic_fd, b"SCREPH_OCR_STAGE " + json.dumps(row).encode("ascii") + b"\n")
    except OSError:
        pass

emit_stage("bootstrap_ready")


def deny_network(*args, **kwargs):
    raise RuntimeError("Network access is disabled during OCR inference")


socket.socket.connect = deny_network
socket.socket.connect_ex = deny_network
socket.create_connection = deny_network


def strict_json(raw):
    def pairs(rows):
        value = {}
        for key, item in rows:
            if key in value:
                raise ValueError("Duplicate OCR protocol key")
            value[key] = item
        return value

    def constant(_):
        raise ValueError("Nonfinite OCR protocol number")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


# A blocking background pipe read stalls native NumPy initialization on the
# qualified Windows runtime. Peek/read available bytes avoids that observed
# loader interaction; framing and containment remain platform-independent.
if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _input_handle = wintypes.HANDLE(msvcrt.get_osfhandle(input_fd))
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _read_file = _kernel.ReadFile
    _peek = _kernel.PeekNamedPipe
    _peek.argtypes = (
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    )
    _peek.restype = wintypes.BOOL
    _read_file.argtypes = (
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    )
    _read_file.restype = wintypes.BOOL

    def read_chunk(size):
        available = wintypes.DWORD()
        while True:
            if not _peek(_input_handle, None, 0, None, ctypes.byref(available), None):
                error = ctypes.get_last_error()
                if error in (109, 232):
                    return b""
                raise ctypes.WinError(error)
            if available.value:
                break
            time.sleep(0.005)
        size = min(size, available.value)
        buffer = ctypes.create_string_buffer(size)
        count = wintypes.DWORD()
        if not _read_file(_input_handle, buffer, size, ctypes.byref(count), None):
            error = ctypes.get_last_error()
            if error in (109, 232):
                return b""
            raise ctypes.WinError(error)
        return buffer.raw[: count.value]

else:

    def read_chunk(size):
        return os.read(input_fd, size)


def read_exact(size):
    data = bytearray(size)
    view = memoryview(data)
    offset = 0
    while offset < size:
        chunk = read_chunk(min(size - offset, 1024 * 1024))
        if not chunk:
            raise EOFError("OCR parent closed its input")
        view[offset : offset + len(chunk)] = chunk
        offset += len(chunk)
    return data


def send_report(report):
    encoded = json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
        "utf-8"
    )
    if len(encoded) > 16_000_000:
        encoded = json.dumps(
            dict(
                schema="screph.neural-ocr.v2",
                request_id=report.get("request_id"),
                image_sha256=report.get("image_sha256"),
                status="runtime_error",
                error="OCR report exceeds its size limit",
            )
        ).encode()
    pending = memoryview(struct.pack("!I", len(encoded)) + encoded)
    while pending:
        count = os.write(protocol_fd, pending)
        if count <= 0:
            raise BrokenPipeError("OCR report pipe closed")
        pending = pending[count:]


def request_failure(stage, error):
    failure = {"stage": stage, "type": type(error).__name__}
    if isinstance(error, OSError):
        failure.update(errno=error.errno, winerror=getattr(error, "winerror", None))
    return dict(
        status="runtime_error",
        worker_failure=failure,
        error="OCR worker " + stage + " failed: " + type(error).__name__,
    )


requests = queue.Queue(maxsize=1)
inflight = threading.Event()


def receive_requests():
    # This is the only stdin reader. It also observes EOF while native inference blocks.
    while True:
        report = {"schema": "screph.neural-ocr.v2"}
        stage = "request_read"
        try:
            length = struct.unpack("!I", read_exact(4))[0]
            if inflight.is_set():
                raise ValueError("Concurrent OCR request rejected")
            if not 0 < length <= 32768:
                raise ValueError("OCR header size exceeded")
            stage = "request_decode"
            header = strict_json(read_exact(length))
            stage = "request_identity"
            if not isinstance(header, dict) or set(header) != {
                "schema",
                "request_id",
                "config",
                "shape",
                "pixel_bytes",
                "image_sha256",
            }:
                raise ValueError("Invalid OCR header fields")
            if (
                header["schema"] != "screph.neural-ocr.v2"
                or not isinstance(header["request_id"], str)
                or not re.fullmatch("[a-f0-9]{32}", header["request_id"])
            ):
                raise ValueError("Invalid OCR request identity")
            report.update(request_id=header["request_id"], image_sha256=header["image_sha256"])
            config = header["config"]
            if not isinstance(config, dict) or set(config) != {
                "assets",
                "version",
                "model_type",
                "language",
                "execution",
            }:
                raise ValueError("Invalid OCR model configuration")
            execution = config["execution"]
            if (
                not isinstance(execution, dict)
                or set(execution) != {"threads", "device"}
                or type(execution["threads"]) is not int
                or not 1 <= execution["threads"] <= 64
                or execution["device"] not in ("auto", "cpu", "cuda", "directml")
            ):
                raise ValueError("Invalid OCR execution configuration")
            if not isinstance(config["assets"], list) or len(config["assets"]) != 2:
                raise ValueError("Two pinned OCR model assets required")
            for asset in config["assets"]:
                if (
                    not isinstance(asset, dict)
                    or set(asset) != {"path", "sha256", "size_bytes"}
                    or not isinstance(asset["path"], str)
                    or not Path(asset["path"]).is_absolute()
                    or type(asset["size_bytes"]) is not int
                    or asset["size_bytes"] <= 0
                    or not isinstance(asset["sha256"], str)
                    or not re.fullmatch("[a-f0-9]{64}", asset["sha256"])
                ):
                    raise ValueError("Invalid OCR model asset pin")
            if any(
                not isinstance(config[key], str) or not 0 < len(config[key]) <= 32
                for key in ("version", "model_type", "language")
            ):
                raise ValueError("Invalid OCR model recipe")
            shape = header["shape"]
            size = header["pixel_bytes"]
            if (
                not isinstance(shape, list)
                or len(shape) not in (2, 3)
                or any(type(n) is not int or n <= 0 for n in shape)
                or type(size) is not int
                or not 0 < size <= 64_000_000
                or math.prod(shape) != size
                or not isinstance(header["image_sha256"], str)
                or not re.fullmatch("[a-f0-9]{64}", header["image_sha256"])
            ):
                raise ValueError("Invalid OCR image dimensions or hash")
            stage = "request_pixels"
            pixels = read_exact(size)
            if hashlib.sha256(pixels).hexdigest() != header["image_sha256"]:
                raise ValueError("OCR image digest differs")
            inflight.set()
            requests.put_nowait((header, pixels))
            emit_stage("request_received")
            del pixels, header
        except EOFError:
            os._exit(0)
        except BaseException as error:
            # Never interleave an error packet with an active inference packet.
            if not inflight.is_set():
                try:
                    send_report(dict(report, **request_failure(stage, error)))
                except BaseException:
                    pass
            os._exit(2)


threading.Thread(target=receive_requests, name="ocr-request-reader", daemon=True).start()


def load_engine(request):
    global np, ort
    emit_stage("numpy_import")
    import numpy as np
    emit_stage("onnxruntime_import")
    import onnxruntime as ort
    emit_stage("rapidocr_import")
    from rapidocr import RapidOCR, EngineType, ModelType, OCRVersion

    if importlib.metadata.version("rapidocr") != "3.10.0":
        raise ValueError("This OCR adapter requires RapidOCR 3.10.0")
    emit_stage("model_verification")
    for asset in request["assets"]:
        path = Path(asset["path"])
        if path.stat().st_size != asset["size_bytes"]:
            raise ValueError("OCR model size mismatch: " + path.name)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != asset["sha256"]:
                raise ValueError("OCR model digest mismatch: " + path.name)
    global device_policy
    # The request reader already validated the execution fields.
    threads, device_policy = request["execution"]["threads"], request["execution"]["device"]
    available = ort.get_available_providers()
    if device_policy != "auto" and PROVIDERS[device_policy] not in available:
        # The operator selected a device; never continue on another one.
        raise ValueError("Selected OCR Python has no " + PROVIDERS[device_policy]
                         + ": choose the CPU device or an OCR environment with the matching onnxruntime build")
    params = {
        "Global.use_cls": False,
        "Global.text_score": 0.0,
        "Global.return_word_box": True,
        "Global.return_single_char_box": True,
        "Global.log_level": "error",
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "Det.engine_type": EngineType.ONNXRUNTIME,
        "Rec.engine_type": EngineType.ONNXRUNTIME,
        "Det.model_path": request["assets"][0]["path"],
        "Rec.model_path": request["assets"][1]["path"],
        "Det.ocr_version": OCRVersion(request["version"]),
        "Rec.ocr_version": OCRVersion(request["version"]),
        "Det.model_type": ModelType(request["model_type"]),
        "Rec.model_type": ModelType(request["model_type"]),
        "Rec.lang_type": request["language"],
        # Do not upscale every small UI crop to 736px. Bound the detector work.
        "Det.limit_type": "max",
        "Det.limit_side_len": 960,
    }
    emit_stage("model_load")
    if device_policy != "auto":
        engine = build_engine(RapidOCR, params, device_policy)
        require_selected_provider(engine)
    else:
        # Policy "auto": a GPU the environment offers is used only when it
        # really starts; the choice is made once here and then held like an
        # explicit one. The report always names the device that ran.
        engine = None
        for candidate in ("cuda", "directml"):
            if PROVIDERS[candidate] in available:
                engine = start_gpu_engine(RapidOCR, params, candidate)
                if engine is not None:
                    break
        if engine is None:
            engine = build_engine(RapidOCR, params, "cpu")
            require_selected_provider(engine)
    emit_stage("model_ready")
    return engine


PROVIDERS = {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider",
             "directml": "DmlExecutionProvider"}
device_policy = "auto"
selected_device = "cpu"
selected_provider = PROVIDERS["cpu"]


def build_engine(factory, params, device):
    global selected_device, selected_provider
    selected_device, selected_provider = device, PROVIDERS[device]
    params = dict(params)
    if device == "cuda":
        register_nvidia_runtime()
        params["EngineConfig.onnxruntime.use_cuda"] = True
    elif device == "directml":
        params["EngineConfig.onnxruntime.use_dml"] = True
    return factory(params=params)


def start_gpu_engine(factory, params, device):
    # onnxruntime may report a GPU provider and still run on CPU, sometimes
    # only from the first inference on. Prove the device with one blank run.
    try:
        engine = build_engine(factory, params, device)
        engine(np.zeros((32, 96), dtype=np.uint8))
        require_selected_provider(engine)
        return engine
    except Exception:
        emit_stage("gpu_unavailable")
        return None


def register_nvidia_runtime():
    # pip nvidia-* wheels keep CUDA/cuDNN DLLs outside the default search path.
    preload = getattr(ort, "preload_dlls", None)
    if preload is not None:
        preload()
    import sysconfig
    for key in ("purelib", "platlib"):
        base = Path(sysconfig.get_paths()[key]) / "nvidia"
        if base.is_dir():
            for directory in sorted(base.glob("*/bin")):
                os.add_dll_directory(str(directory))
                os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")


def require_selected_provider(engine):
    # onnxruntime silently continues on CPU when a GPU provider cannot start.
    expected = [selected_provider] if selected_device == "cpu" else [selected_provider, "CPUExecutionProvider"]
    for stage in (engine.text_det, engine.text_rec):
        if stage is not None and stage.session.session.get_providers() != expected:
            raise ValueError("OCR did not run on the selected device (" + selected_device
                             + "): check its driver and runtime, or choose the CPU device")


def recognize(engine, image):
    started = time.perf_counter()
    emit_stage("inference")
    output = engine(image)
    emit_stage("inference_complete")
    elapsed = (time.perf_counter() - started) * 1000
    require_selected_provider(engine)
    lines = []
    if output.txts is not None:
        if len(output.txts) != len(output.boxes) or len(output.txts) != len(output.scores):
            raise ValueError("OCR result columns differ in length")
        char_lines = output.word_results
        for index, (text, score, quad) in enumerate(zip(output.txts, output.scores, output.boxes)):
            chars = []
            if char_lines is not None and len(char_lines) == len(output.txts):
                chars = [
                    {"text": t, "score": float(s), "quad": np.asarray(q).tolist()}
                    for t, s, q in char_lines[index]
                    if q is not None
                ]
            lines.append(
                {
                    "text": text,
                    "score": float(score),
                    "quad": quad.tolist(),
                    "characters": chars,
                    "line_id": index,
                }
            )
    return dict(
        status="ok",
        lines=lines,
        inference_ms=elapsed,
        rapidocr_version=importlib.metadata.version("rapidocr"),
        onnxruntime_version=ort.__version__,
        device=selected_device,
        device_policy=device_policy,
    )


engine = None
configuration = None
while True:
    header, pixels = requests.get()
    report = dict(
        schema="screph.neural-ocr.v2",
        request_id=header["request_id"],
        image_sha256=header["image_sha256"],
        worker_pid=os.getpid(),
        model_reused=engine is not None,
        transport="ram_pipe_v2",
        input_bytes=header["pixel_bytes"],
    )
    try:
        frozen = json.dumps(
            header["config"], sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        if engine is None:
            engine = load_engine(header["config"])
            configuration = frozen
        elif frozen != configuration:
            raise ValueError("OCR model configuration changed within the selected worker")
        image = np.frombuffer(pixels, dtype=np.uint8).reshape(header["shape"])
        report.update(recognize(engine, image))
    except (ImportError, ValueError, FileNotFoundError) as exc:
        if isinstance(exc, FileNotFoundError):
            error = "OCR model or input is unavailable"
        elif isinstance(exc, ImportError):
            error = "Selected OCR Python is missing a required package"
        else:
            error = str(exc)[:512]
        report.update(status="configuration_error", error=error)
    except Exception as exc:
        report.update(status="runtime_error", error="OCR inference failed: " + type(exc).__name__)
    del pixels, header
    if "image" in globals():
        del image
    # Release admission immediately before writing the complete response. The host
    # cannot send the next request until this packet has been completely delivered.
    inflight.clear()
    send_report(report)
    if report["status"] != "ok":
        sys.exit(1)
'''
