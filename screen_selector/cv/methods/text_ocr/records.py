"""Validated OCR words and lines from Tesseract's native TSV identities."""

from __future__ import annotations

import math
from typing import Any, NotRequired, TypedDict


MAX_OCR_WORDS = 4096
MAX_OCR_LINES = 256
MAX_OCR_TEXT_CHARS = 4096
_LINE_KEYS = ("page_num", "block_num", "par_num", "line_num")


class OCRWordRecord(TypedDict):
    text: str
    box: list[int]
    conf: float
    page_num: NotRequired[int]
    block_num: NotRequired[int]
    par_num: NotRequired[int]
    line_num: NotRequired[int]
    word_num: NotRequired[int]


class OCRLineRecord(TypedDict):
    text: str
    box: list[int]
    conf: float
    page_num: int
    block_num: int
    par_num: int
    line_num: int


def _integer(value: Any, *, minimum: int = 0) -> int | None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not minimum <= value <= 2**31 - 1
            or not math.isfinite(value) or int(value) != value):
        return None
    return int(value)


def ocr_records(data: dict[str, Any], *, width: int, height: int, scale: int,
                conf_min: int) -> tuple[list[OCRWordRecord], list[OCRLineRecord], list[str]]:
    """Keep complete native lines; never fabricate grouping IDs or partial labels."""
    columns = {key: value if isinstance(value, (list, tuple)) else () for key, value in data.items()}
    texts = columns.get("text", ())
    words: list[OCRWordRecord] = []
    groups: dict[tuple[int, ...], list[OCRWordRecord]] = {}
    rejected_groups: set[tuple[int, ...]] = set()
    grouping_complete = len(texts) <= MAX_OCR_WORDS

    def at(key: str, index: int):
        column = columns.get(key, ())
        return column[index] if index < len(column) else None

    for index, raw_text in enumerate(texts[:MAX_OCR_WORDS]):
        if not isinstance(raw_text, str):
            grouping_complete = False
            continue
        if not raw_text.strip():
            continue
        text = raw_text.strip()
        ids = tuple(_integer(at(key, index), minimum=1) for key in _LINE_KEYS)
        group = ids if all(value is not None for value in ids) else None
        if group is None:
            grouping_complete = False
        confidence = at("conf", index)
        coordinates = tuple(_integer(at(key, index)) for key in ("left", "top", "width", "height"))
        valid = (len(text) <= MAX_OCR_TEXT_CHARS
                 and isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
                 and conf_min <= confidence <= 100 and math.isfinite(confidence)
                 and all(value is not None for value in coordinates))
        if valid:
            x, y, box_width, box_height = coordinates
            valid = (box_width > 0 and box_height > 0
                     and x + box_width <= width * scale and y + box_height <= height * scale)
        if not valid:
            if group is not None:
                rejected_groups.add(group)
            continue
        box = [x // scale, y // scale, max(1, box_width // scale), max(1, box_height // scale)]
        word: OCRWordRecord = {"text": text, "box": box, "conf": float(confidence)}
        word.update({key: value for key, value in zip(_LINE_KEYS, ids) if value is not None})
        word_num = _integer(at("word_num", index), minimum=1)
        if word_num is not None:
            word["word_num"] = word_num
        words.append(word)
        if group is not None:
            groups.setdefault(group, []).append(word)

    lines: list[OCRLineRecord] = []
    text_lines: list[str] = []
    last_block = None
    for group, members in sorted(groups.items()):
        ordered = sorted(members, key=lambda word: (word["box"][0], word.get("word_num", 0)))
        text = " ".join(word["text"] for word in ordered)
        if last_block is not None and group[:2] != last_block:
            text_lines.append("")
        text_lines.append(text)
        last_block = group[:2]
        if (not grouping_complete or group in rejected_groups
                or len(text) > MAX_OCR_TEXT_CHARS or len(lines) >= MAX_OCR_LINES):
            continue
        left = min(word["box"][0] for word in members)
        top = min(word["box"][1] for word in members)
        right = max(word["box"][0] + word["box"][2] for word in members)
        bottom = max(word["box"][1] + word["box"][3] for word in members)
        line: OCRLineRecord = {"text": text, "box": [left, top, right - left, bottom - top],
            "conf": sum(word["conf"] for word in members) / len(members),
            **dict(zip(_LINE_KEYS, group))}
        lines.append(line)
    if not groups:
        text_lines = [" ".join(word["text"] for word in words)] if words else []
    return words, lines, text_lines
