"""Project native detected lines and CTC-aligned characters into ROI records."""

from __future__ import annotations

import math
import re

from .records import MAX_OCR_LINES, MAX_OCR_TEXT_CHARS, MAX_OCR_WORDS


def _box(quad, width, height, scale):
    if not isinstance(quad, list) or len(quad) != 4:
        return None
    if any(not isinstance(p, list) or len(p) != 2 for p in quad):
        return None
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
           for p in quad for v in p):
        return None
    xs, ys = [p[0] / scale for p in quad], [p[1] / scale for p in quad]
    # Native quadrilaterals can meet the image boundary, but cannot escape it.
    if min(xs) < 0 or min(ys) < 0 or max(xs) > width or max(ys) > height:
        return None
    left, top = math.floor(min(xs)), math.floor(min(ys))
    right, bottom = math.ceil(max(xs)), math.ceil(max(ys))
    return [left, top, right - left, bottom - top] if right > left and bottom > top else None


def _confidence(value):
    if (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and 0 <= value <= 1):
        return float(value) * 100
    return None


def neural_records(report, *, width, height, scale, conf_min):
    words, lines, text_lines = [], [], []
    source = report.get("lines", [])
    if not isinstance(source, list):
        raise ValueError("Invalid OCR lines")
    for native in source[:MAX_OCR_LINES]:
        if not isinstance(native, dict):
            continue
        text, line_id = native.get("text"), native.get("line_id")
        conf = _confidence(native.get("score"))
        box = _box(native.get("quad"), width, height, scale)
        if (not isinstance(text, str) or not text.strip() or len(text) > MAX_OCR_TEXT_CHARS
                or type(line_id) is not int or line_id < 0 or conf is None or conf < conf_min or not box):
            continue
        identity = {"engine": "rapidocr", "native_line_id": line_id}
        lines.append({"text": text, "conf": conf, "box": box, **identity})
        text_lines.append(text)
        chars = native.get("characters", [])
        if not isinstance(chars, list) or len(chars) > MAX_OCR_TEXT_CHARS:
            continue
        chars = [c for c in chars if isinstance(c, dict) and isinstance(c.get("text"), str)
                 and c["text"].strip()]
        # Never estimate word geometry by equal division of the detector box.
        # A word exists only when native character alignment covers the full line.
        if any(len(c["text"]) != 1 for c in chars) or "".join(c["text"] for c in chars) != "".join(text.split()):
            continue
        offset = 0
        for word_index, match in enumerate(re.finditer(r"\S+", text)):
            token = match.group()
            members = chars[offset:offset + len(token)]
            offset += len(token)
            boxes = [_box(c.get("quad"), width, height, scale) for c in members]
            scores = [_confidence(c.get("score")) for c in members]
            if (not boxes or not all(boxes) or any(s is None for s in scores)
                    or len(words) >= MAX_OCR_WORDS):
                continue
            score = sum(scores) / len(scores)
            if score < conf_min:
                continue
            x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
            right, bottom = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
            words.append({"text": token, "conf": score, "box": [x, y, right-x, bottom-y],
                          "word_index": word_index, **identity})
    return words, lines, text_lines
