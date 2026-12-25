"""What an action recording photographs and when."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

BEFORE_STRATEGIES = ("ring_buffer", "previous_after", "none")


@dataclass
class RecordingOptions:
    """Frame rules of a recording. The names match Screph's action recording settings.

    ``capture_before_strategy``:

    * ``ring_buffer``: a frame is read every ``ring_buffer_interval_ms`` and the last one taken
      before the press becomes the "before" frame. It works for the first action and for a screen
      that changes on its own.
    * ``previous_after``: the "after" frame of the previous action is reused. It costs nothing and
      is right only while the screen does not change between actions.
    * ``none``: no "before" frame.
    """

    capture_on_mouse_down: bool = True
    capture_on_mouse_up: bool = True
    capture_on_mouse_click: bool = True
    capture_on_key_down: bool = True
    capture_on_key_up: bool = False
    capture_on_key_click: bool = True
    capture_session_start_frame: bool = True
    capture_session_stop_frame: bool = True
    capture_before_strategy: str = "ring_buffer"
    capture_after_delay_ms: int = 120
    capture_state_change_delay_ms: int = 500
    min_ms_between_action_frames: int = 50
    ring_buffer_interval_ms: int = 250
    ring_buffer_max_age_ms: int = 1000
    classify_mouse_clicks: bool = True
    mouse_click_max_duration_ms: int = 250
    classify_key_clicks: bool = True
    key_click_max_duration_ms: int = 250
    group_key_repeats: bool = True
    group_text_input: bool = True

    def __post_init__(self):
        if self.capture_before_strategy not in BEFORE_STRATEGIES:
            raise ValueError(f"Unknown before-frame strategy: {self.capture_before_strategy}")
        for field in fields(self):
            value = getattr(self, field.name)
            if field.type == "bool" and type(value) is not bool:
                raise ValueError(f"{field.name} must be true or false")
            if field.type == "int" and (type(value) is not int or not 0 <= value <= 60_000):
                raise ValueError(f"{field.name} must be 0-60000 milliseconds")

    @classmethod
    def from_dict(cls, values: dict) -> "RecordingOptions":
        unknown = set(values) - {field.name for field in fields(cls)}
        if unknown:
            raise ValueError(f"Unknown recording options: {', '.join(sorted(unknown))}")
        return cls(**values)

    def to_dict(self) -> dict:
        return asdict(self)
