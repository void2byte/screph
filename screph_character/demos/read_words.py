"""Read the text of one picture with the recognition engine of Screph and print it as JSON.

    python -m screph_character.demos.read_words picture.png [model]

A process of its own: the engine loads for seconds and must not hold the window of the stand.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ENGINE = ("deps", "venvs", "ocr-neural-py312", "Scripts", "python.exe")


def data_folder():
    """The program's data with an installed engine: of this copy or of the installed program."""
    choices = (os.environ.get("SCREPH_CONFIG_DIR"), Path(__file__).resolve().parents[2] / "ScrephData",
               Path(os.environ.get("LOCALAPPDATA", "")) / "Screph" / "ScrephData")
    for folder in filter(None, choices):
        if Path(folder).joinpath(*ENGINE).is_file():
            return Path(folder)
    raise FileNotFoundError("ocr.neural.runtime is not installed")


def main(picture, backend="rapidocr_ppocrv6_small"):
    folder = data_folder()
    os.environ["SCREPH_CONFIG_DIR"] = str(folder)  # models are looked up beside the engine, nothing is written
    import cv2
    import numpy as np

    from vision.ocr_neural import close_neural_ocr_worker, recognize_neural

    image = cv2.imdecode(np.fromfile(picture, np.uint8), cv2.IMREAD_COLOR)
    try:
        report = recognize_neural(image, backend=backend, command=[str(folder.joinpath(*ENGINE))], timeout_sec=60)
    finally:
        close_neural_ocr_worker()
    return report


if __name__ == "__main__":
    print(json.dumps(main(*sys.argv[1:3]), ensure_ascii=False, default=str))
