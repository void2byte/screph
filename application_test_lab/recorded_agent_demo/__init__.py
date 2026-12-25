"""Offline presentation of verified, previously recorded Agent replies.

The authoring module is deliberately excluded from these imports.
"""

from .contracts import load_recording
from .presentation import show_recorded_agent

__all__ = ["load_recording", "show_recorded_agent"]
