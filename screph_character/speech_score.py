"""Parse finite character cues embedded in authored speech, without executing code.

Cue offsets refer to the original text; times refer to the start of the step.
Only ``[[skrep MM:SS.mmm action seconds s]]`` (without the space before s)
is accepted. The formatter rounds start times to milliseconds.
"""
from dataclasses import dataclass
from decimal import Decimal
import math
import re

from .action_catalog import ACTION_BY_NAME, TARGET_ACTIONS


@dataclass(frozen=True)
class SpeechCue:
    at_seconds: float
    action: str
    seconds: float
    start: int
    end: int


@dataclass(frozen=True)
class ParsedSpeech:
    speech_text: str
    cues: tuple[SpeechCue, ...]


_START = re.compile(r"\[\[skrep", re.IGNORECASE)
_CUE = re.compile(
    r"\[\[skrep ([0-9]{2}):([0-9]{2})\.([0-9]{3}) "
    r"([a-z][a-z0-9_]*) ([0-9]+(?:\.[0-9]+)?)s\]\]"
)
_CLOSING_PUNCTUATION = frozenset(",.;:!?)]}»…")
_OPENING_PUNCTUATION = frozenset("([{«")


class ScoreSyntaxError(ValueError):
    """Invalid cue with a half-open source span in Python Unicode characters."""

    def __init__(self, message: str, start: int, end: int, *, text_index: int = 0):
        super().__init__(message)
        self.start = start
        self.end = end
        self.text_index = text_index


def _error(text: str, position: int, message: str) -> ScoreSyntaxError:
    line = text.count("\n", 0, position) + 1
    column = position - text.rfind("\n", 0, position)
    close = text.find("]]", position)
    end = close + 2 if close >= 0 else len(text)
    return ScoreSyntaxError(
        f"Speech cue at line {line}, column {column}: {message}", position, end
    )


def _validate(at_seconds: float, action: str, seconds: float) -> None:
    if not math.isfinite(at_seconds) or not 0 <= at_seconds <= 300:
        raise ValueError("start time must be finite and within 0..300 seconds")
    if not math.isfinite(seconds) or not 0.25 <= seconds <= 15:
        raise ValueError("duration must be finite and within 0.25..15 seconds")
    if action not in ACTION_BY_NAME:
        raise ValueError(f"unknown action {action!r}")
    if action in TARGET_ACTIONS:
        raise ValueError(f"action {action!r} requires a widget target")


def _join(left: str, right: str) -> str:
    """Clean only the horizontal whitespace at a removed cue's boundary."""
    lhs = left.rstrip(" \t")
    rhs = right.lstrip(" \t")
    if not lhs or not rhs:
        return lhs + rhs
    if lhs[-1] in "\r\n" or rhs[0] in "\r\n":
        return lhs + rhs
    separated = len(lhs) != len(left) or len(rhs) != len(right)
    words_touch = (lhs[-1].isalnum() or lhs[-1] == "_") and (
        rhs[0].isalnum() or rhs[0] == "_"
    )
    space = words_touch or (
        separated and rhs[0] not in _CLOSING_PUNCTUATION
        and lhs[-1] not in _OPENING_PUNCTUATION
    )
    return lhs + (" " if space else "") + rhs


def parse_score(text: str) -> ParsedSpeech:
    """Remove valid cues and return them in time order; reject malformed scores.

    At most eight cues are allowed. Intervals are half-open: an action may
    start exactly when the previous action finishes. Other bracketed text is
    ordinary speech, but every ``[[skrep`` prefix must be a valid cue.
    """
    cues: list[SpeechCue] = []
    for prefix in _START.finditer(text):
        position = prefix.start()
        match = _CUE.match(text, position)
        if match is None:
            raise _error(text, position, "expected [[skrep MM:SS.mmm action 1.5s]]")
        if len(cues) >= 8:
            raise _error(text, position, "at most 8 cues are allowed")
        minutes, seconds_part, millis, action, duration = match.groups()
        if int(seconds_part) >= 60:
            raise _error(text, position, "timecode seconds must be less than 60")
        at_seconds = int(minutes) * 60 + int(seconds_part) + int(millis) / 1000
        seconds = float(duration)
        try:
            _validate(at_seconds, action, seconds)
        except ValueError as exc:
            raise _error(text, position, str(exc)) from exc
        cues.append(SpeechCue(at_seconds, action, seconds, position, match.end()))

    ordered = sorted(cues, key=lambda cue: cue.at_seconds)
    _check_timeline([(cue, 0) for cue in ordered], (text,))

    speech_text = text
    # Work backwards so the original offsets stay valid throughout removal.
    for cue in reversed(cues):
        speech_text = _join(speech_text[:cue.start], speech_text[cue.end:])
    return ParsedSpeech(speech_text, tuple(ordered))


def _check_timeline(indexed_cues, texts):
    for (previous, _previous_index), (current, text_index) in zip(indexed_cues, indexed_cues[1:]):
        if Decimal(str(current.at_seconds)) < (
            Decimal(str(previous.at_seconds)) + Decimal(str(previous.seconds))
        ):
            error = _error(texts[text_index], current.start, "action intervals overlap")
            error.text_index = text_index
            raise error


def combine_scores(*texts: str) -> tuple[SpeechCue, ...]:
    """Validate one step's scores together; offsets remain local to each text.

    All times share the step origin. Errors identify the source by text_index.
    """
    indexed = []
    for index, text in enumerate(texts):
        try:
            parsed = parse_score(text)
        except ScoreSyntaxError as error:
            error.text_index = index
            raise
        for cue in parsed.cues:
            if len(indexed) >= 8:
                error = _error(text, cue.start, "at most 8 cues are allowed per step")
                error.text_index = index
                raise error
            indexed.append((cue, index))
    indexed.sort(key=lambda pair: pair[0].at_seconds)
    _check_timeline(indexed, texts)
    return tuple(cue for cue, _index in indexed)


def format_cue(at_seconds: float, action: str, seconds: float) -> str:
    """Format a validated action cue, rounding its offset to milliseconds."""
    _validate(at_seconds, action, seconds)
    milliseconds = round(at_seconds * 1000)
    minutes, rest = divmod(milliseconds, 60_000)
    whole_seconds, fraction = divmod(rest, 1000)
    duration = format(seconds, ".15f").rstrip("0").rstrip(".")
    return f"[[skrep {minutes:02}:{whole_seconds:02}.{fraction:03} {action} {duration}s]]"
