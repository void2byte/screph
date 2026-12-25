"""Shared presentation durations; operational deadlines remain wall-clock based."""

from dataclasses import dataclass, fields, replace
import math
import re
from typing import Mapping
from screph_process.messages import translate


@dataclass(frozen=True)
class DemoTiming:
    pointer_move: float = 1.1
    pointer_min_move: float = 0.12
    pointer_reference_distance: float = 770.0  # pixels, never a duration
    highlight_transition: float = 0.22
    before_click: float = 0.45
    click_hold: float = 0.22
    feedback: float = 0.45
    key_hold: float = 0.16
    key_feedback: float = 0.25
    click_pulse: float = 0.48
    typing_character: float = 0.025
    typing_space: float = 0.06
    drag: float = 1.8
    scroll: float = 0.85
    panel_resize: float = 0.6
    region_reveal: float = 1.5
    region_dwell: float = 0.35
    chapter_lead: float = 1.8
    result_hold: float = 2.5
    reading_multiplier: float = 1.0
    override_reason: str = ""

    _ATTENTION = frozenset({"before_click", "click_hold", "feedback", "key_hold",
                            "key_feedback", "click_pulse", "region_dwell"})
    _UNSCALED = frozenset({"pointer_reference_distance", "override_reason"})

    def for_description_mode(self, *, show_hints: bool, narration_enabled: bool):
        """Reading holds apply only when text is shown without speech."""
        if show_hints and not narration_enabled:
            return self
        return replace(self, chapter_lead=0, result_hold=0)

    def for_field_entry(self):
        """Routine form entry is brisk; explanatory pointing keeps its own pace."""
        names=('pointer_move','before_click','click_hold','feedback','key_hold','key_feedback')
        return self.with_overrides(reason='Fast whole-value form entry by default',
            **{name:getattr(self,name)/5 for name in names})

    def reading_seconds(self, *texts: str) -> float:
        """Conservative reading budget for the actual cursor-card text."""
        text = " ".join(texts).strip()
        if not text:
            return 0.0
        words = len(re.findall(r"\w+", text, flags=re.UNICODE))
        characters = sum(not char.isspace() for char in text)
        return (0.8 + max(words / 3, characters / 15)) * self.reading_multiplier

    def with_overrides(self, *, reason: str, **durations: float):
        """Record why one demo needs a different duration from shared policy."""
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A demonstration timing override needs a reason")
        allowed = {field.name for field in fields(self)} - self._UNSCALED
        if not durations or set(durations) - allowed:
            raise ValueError("Unknown or missing demonstration duration override")
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) or value < 0 for value in durations.values()):
            raise ValueError("Demonstration durations must be finite and nonnegative")
        return replace(self, override_reason=reason.strip(), **durations)

    @classmethod
    def for_pace(cls, pace: str = "natural", *, speed_percent: int = 100,
                 action_pause_percent: int = 100):
        if pace not in {"natural", "slow"}:
            raise ValueError(translate("ApplicationMessages", "Неизвестный темп тура"))
        if type(speed_percent) is not int or not 25 <= speed_percent <= 200:
            raise ValueError("Invalid demonstration speed")
        if type(action_pause_percent) is not int or not 50 <= action_pause_percent <= 200:
            raise ValueError("Invalid demonstration action pause")
        normal = cls()
        speed_scale = (1.0 if pace == "natural" else 1.5) * 100 / speed_percent
        attention_scale = action_pause_percent / 100
        return cls(**{
            field.name: (getattr(normal, field.name) if field.name in cls._UNSCALED else
                         getattr(normal, field.name) * speed_scale *
                         (attention_scale if field.name in cls._ATTENTION else 1))
            for field in fields(normal)
        })

    @classmethod
    def from_parameters(cls, parameters: Mapping[str, object]):
        return cls.for_pace(
            str(parameters.get("pace", "natural")),
            speed_percent=parameters.get("speed_percent", 100),
            action_pause_percent=parameters.get("action_pause_percent", 100),
        )
