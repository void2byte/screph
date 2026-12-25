"""Measure one selected OCR worker on a SHA-pinned saved crop; no Capture/input."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import time


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--roi", nargs=4, type=int, metavar=("X", "Y", "W", "H"))
    parser.add_argument("--backend", default="rapidocr_ppocrv6_small",
                        choices=("rapidocr_ppocrv6_tiny", "rapidocr_ppocrv6_small", "rapidocr_ppocrv5_cyrillic"))
    parser.add_argument("--scale", type=int, choices=(1, 2, 3, 4), default=2)
    parser.add_argument("--calls", type=int, choices=(3, 4, 5), default=4)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Choose a new output file")
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    os.environ["SCREPH_CONFIG_DIR"] = str(args.config_dir.resolve(strict=True))
    import cv2
    import numpy as np
    from screen_selector.cv.methods.text_ocr.settings_access import neural_ocr_command_for_panel
    from vision import ocr_neural
    from vision.ocr_neural_worker import WORKER_SOURCE

    with args.image.open("rb") as stream:
        source = stream.read(32 * 1024**2 + 1)
    if len(source) > 32 * 1024**2 or hashlib.sha256(source).hexdigest() != args.source_sha256:
        parser.error("Saved source size or SHA differs")
    image = cv2.imdecode(np.frombuffer(source, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        parser.error("Saved source is not a decoded image")
    if args.roi:
        x, y, width, height = args.roi
        if min(x, y) < 0 or min(width, height) < 1 or x + width > image.shape[1] or y + height > image.shape[0]:
            parser.error("ROI is outside saved source")
        image = image[y:y + height, x:x + width]
    if args.scale != 1:
        image = cv2.resize(image, None, fx=args.scale, fy=args.scale, interpolation=cv2.INTER_CUBIC)
    image = np.ascontiguousarray(image)
    command = neural_ocr_command_for_panel(None)
    ocr_neural.close_neural_ocr_worker()
    audit = {"active": False, "writes": []}

    def observe_io(event, values):
        if not audit["active"] or len(audit["writes"]) >= 64:
            return
        if event == "open":
            path, mode, flags = values
            writing = (isinstance(mode, str) and any(token in mode for token in "wax+")) or (
                isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if writing:
                audit["writes"].append({"event": event, "path": str(path)})
        elif event in {"os.remove", "os.rename", "os.mkdir", "os.rmdir"}:
            audit["writes"].append({"event": event, "path": str(values[0])})

    sys.addaudithook(observe_io)
    samples = []
    worker = None
    try:
        for index in range(args.calls):
            audit["writes"] = []
            audit["active"] = True
            started = time.perf_counter_ns()
            try:
                result = ocr_neural.recognize_neural(image, backend=args.backend, command=command, timeout_sec=30)
            finally:
                elapsed_ms = (time.perf_counter_ns() - started) / 1e6
                audit["active"] = False
            worker = ocr_neural._WORKER
            samples.append(dict(index=index, elapsed_ms=elapsed_ms,
                inference_ms=result.get("inference_ms"), worker_pid=result["worker_pid"],
                launcher_pid=worker.pid, model_reused=result["model_reused"],
                transport=result["transport"], request_id=result["request_id"],
                image_sha256=result["image_sha256"], input_bytes=result["input_bytes"],
                text=" ".join(row["text"] for row in result["lines"]),
                host_python_write_events=list(audit["writes"])))
    finally:
        ocr_neural.close_neural_ocr_worker()
    report = dict(schema_version=1, source_file_sha256=args.source_sha256, roi=args.roi,
        scale=args.scale, image_shape=list(image.shape), backend=args.backend,
        worker_source_sha256=hashlib.sha256(WORKER_SOURCE.encode()).hexdigest(),
        samples=samples, warm_median_ms=statistics.median(row["elapsed_ms"] for row in samples[1:]),
        same_worker=len({row["worker_pid"] for row in samples}) == 1,
        fresh_requests=len({row["request_id"] for row in samples}) == args.calls,
        cleanup=worker.transport.snapshot()["cleanup"],
        worker_thread_alive=worker.transport.snapshot()["thread_alive"],
        audit_scope="Python audit in the host during each request; not an OS trace of native worker I/O",
        worker_mailbox_calls_present=any(token in WORKER_SOURCE for token in
            ("np.save(", "np.load(", "request.json", "report.json", "tempfile")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["cleanup"]["complete"] and not report["worker_thread_alive"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
