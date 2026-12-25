"""Compare selected, installed OCR backends on identical local UI samples.

No network, input emulation, live application or project mutation. Fonts and
optional screenshot are local inputs; results are observations, not a quality gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import threading
import time


def distance(left, right):
    previous = list(range(len(right) + 1))
    for index, char in enumerate(left, 1):
        current = [index]
        for other_index, other in enumerate(right, 1):
            current.append(min(current[-1] + 1, previous[other_index] + 1,
                               previous[other_index - 1] + (char != other)))
        previous = current
    return previous[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--reference-cases", type=Path, help=(
        "JSON list of {name, language, image, size, box, text}; image paths are relative to the file"))
    parser.add_argument("--isolate-external-plugins", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    os.environ["SCREPH_CONFIG_DIR"] = args.config_dir
    if args.isolate_external_plugins:
        from application_plugins import catalog
        catalog.load_mode_plugins = lambda: ([], {})

    from PIL import Image, ImageDraw, ImageFont
    import numpy as np
    import psutil
    from types import SimpleNamespace
    from settings_modules.settings_manager import SettingsManager
    from screen_selector.cv.methods.text_ocr.gui import TextOCRParams
    from screen_selector.cv.methods.text_ocr.runner import run_text_ocr

    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    fixtures = []
    for lang, lines in (("en", ["Overview Distance", "Shield 87.5% 1,234 m"]),
                        ("ru", ["Обзор Расстояние", "Щит 87.5% 1 234 м"])):
        for size, dark in ((12, False), (12, True), (16, True)):
            image = Image.new("RGB", (300, 80), (28, 31, 35) if dark else (248, 248, 248))
            draw = ImageDraw.Draw(image)
            for y, line in zip((8, 35), lines):
                draw.text((10, y), line, font=ImageFont.truetype(str(args.font), size),
                          fill=(230, 232, 235) if dark else (20, 20, 20))
            fixtures.append((f"{lang}_{size}_{'dark' if dark else 'light'}", lang, image, " ".join(lines)))
    image = Image.new("RGB", (300, 80), (28, 31, 35))
    draw = ImageDraw.Draw(image)
    numbers = ["100% 99.8% 0.00", "632/30,000 4.219"]
    for y, line in zip((8, 35), numbers):
        draw.text((10, y), line, font=ImageFont.truetype(str(args.font), 12), fill="white")
    fixtures.append(("numbers_12_dark", "numbers", image, " ".join(numbers)))
    if args.reference_cases:
        for case in json.loads(args.reference_cases.read_text(encoding="utf-8")):
            with Image.open(args.reference_cases.parent / case["image"]) as source:
                if list(source.size) != case["size"]:
                    raise ValueError(f"Reference {case['name']} must be a {case['size']} image")
                fixtures.append((case["name"], case["language"],
                                 source.crop(tuple(case["box"])), case["text"]))
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=SettingsManager.instance()))
    backends = ("tesseract", "rapidocr_ppocrv6_tiny", "rapidocr_ppocrv6_small", "rapidocr_ppocrv5_cyrillic")
    report = {"platform": platform.platform(), "python": sys.version,
              "external_plugins_isolated": args.isolate_external_plugins,
              "params": {"scale": 2, "preprocess": "none", "conf_min": 0, "psm": 6, "language": "eng+rus"},
              "memory": "Peak summed RSS of child OCR processes, sampled every 20ms; excludes parent application",
              "timing": "One complete cold process run per fixture; median across fixtures; no GPU",
              "samples": [], "summary": {}}
    process = psutil.Process()
    for name, language, image, expected in fixtures:
        file = output / (name + ".png")
        image.save(file)
        frame = np.array(image)[:, :, ::-1].copy()
        for backend in backends:
            peak = [0]
            done = threading.Event()
            def sample_memory():
                while not done.is_set():
                    try:
                        children = process.children(recursive=True)
                        peak[0] = max(peak[0], sum(child.memory_info().rss for child in children if child.is_running()))
                    except psutil.Error:
                        pass
                    done.wait(0.02)
            sampler = threading.Thread(target=sample_memory, daemon=True)
            sampler.start()
            started = time.perf_counter()
            try:
                _, _, metrics, _ = run_text_ocr(frame, TextOCRParams(backend=backend, **report["params"]), panel=panel)
            finally:
                elapsed = (time.perf_counter() - started) * 1000
                done.set()
                sampler.join()
            actual = " ".join(metrics.get("ocr_text", "").split())
            truth = " ".join(expected.split())
            row = {"fixture": name, "language": language, "backend": backend,
                   "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
                   "expected": truth, "actual": actual, "exact": actual == truth,
                   "edit_distance": distance(truth, actual), "reference_characters": len(truth),
                   "elapsed_ms": elapsed, "peak_child_rss_mb": peak[0] / 1024**2,
                   "metrics": metrics}
            report["samples"].append(row)
            (output / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{name} {backend}: {elapsed:.0f} ms, {row['peak_child_rss_mb']:.1f} MB, {actual!r}", flush=True)
    for backend in backends:
        rows = [row for row in report["samples"] if row["backend"] == backend]
        summary = {"median_ms": statistics.median(r["elapsed_ms"] for r in rows),
                   "peak_child_rss_mb": max(r["peak_child_rss_mb"] for r in rows),
                   "exact": sum(r["exact"] for r in rows), "count": len(rows)}
        for language in ("en", "ru", "numbers"):
            group = [r for r in rows if r["language"] == language]
            summary[language + "_cer"] = sum(r["edit_distance"] for r in group) / sum(r["reference_characters"] for r in group)
        report["summary"][backend] = summary
    (output / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2), flush=True)


if __name__ == "__main__":
    main()
