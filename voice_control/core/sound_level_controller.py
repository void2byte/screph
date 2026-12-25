#!/usr/bin/env python3
"""
Controller that smooths the sound level indicator.
Manages the target and current level, updates the View, gets the volume from audio_capture.
"""

import logging
from PySide6.QtCore import QTimer


class SoundLevelController:
    def __init__(self, view, model, audio_capture):
        self.logger = logging.getLogger(__name__)
        self.view = view
        self.model = model
        self.audio_capture = audio_capture

        self.current_level = 0
        self.target_level = 0
        self._enabled = True

        # Timer for smooth updating of the sound level indicator
        self.level_timer = QTimer(parent=view)
        self.level_timer.timeout.connect(self._update_sound_level_smooth)
        self.level_timer.start(50)  # 20 times per second

        # Connect the volume from audio
        try:
            self.audio_capture.volume_changed.disconnect()  # in case of reconnection
        except Exception:
            pass
        self.audio_capture.volume_changed.connect(self._on_volume_changed)

    def on_recording_state_changed(self, is_recording: bool):
        """Notifies the controller of a recording state change."""
        self._enabled = is_recording
        if not is_recording:
            self.target_level = 0

    def _on_volume_changed(self, volume: float):
        """Handler for the volume change signal."""
        if self._enabled:
            self.target_level = int(volume * 100)

    def _update_sound_level_smooth(self):
        """Smoothly updates the sound level indicator in the View."""
        if not self._enabled and self.current_level < 1:
            if self.view.sound_level.value() != 0:
                self.view.set_sound_level(0)
            return

        if self.current_level < self.target_level:
            self.current_level = min(self.target_level, self.current_level + 5)
        elif self.current_level > self.target_level:
            self.current_level = max(self.target_level, self.current_level - 3)
        else:
            if not self._enabled and self.target_level == 0:
                self.current_level = 0

        self.view.set_sound_level(self.current_level)

        if not self._enabled and self.target_level > 0:
            self.target_level = max(0, self.target_level - 2)
