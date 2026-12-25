"""
Playback controls: Speed Factor, Frame Indicator, Pause.
"""

from ui_common.compact_icons import set_compact_icon


from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QDoubleSpinBox,
    QGroupBox,
    QSizePolicy,
)


class PlaybackControlsWidget(QWidget):
    """Recording playback controls widget."""
    
    # Signals
    speed_changed = Signal(float)  # Speed change
    pause_toggled = Signal(bool)   # Pause/resume
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._is_paused = False
        self._current_frame = 0
        self._total_frames = 0
        self._setup_ui()
    
    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        self.group = QGroupBox()
        group_layout = QHBoxLayout(self.group)
        
        # Speed Factor
        self.speed_label = QLabel()
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(0.1, 5.0)
        self.speed_spin.setSingleStep(0.1)
        self.speed_spin.setValue(1.0)
        self.speed_spin.setSuffix("x")
        self.speed_spin.setFixedWidth(80)
        self.speed_spin.valueChanged.connect(self._on_speed_changed)
        
        group_layout.addWidget(self.speed_label)
        group_layout.addWidget(self.speed_spin)
        group_layout.addStretch(1)
        
        # Frame indicator
        self.frame_label = QLabel()
        self.frame_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        group_layout.addWidget(self.frame_label)
        
        self.pause_btn = QPushButton()
        self.pause_btn.setCheckable(True)
        self.pause_btn.clicked.connect(self._on_pause_clicked)
        self.pause_btn.setEnabled(False)  # Enabled on launch
        
        group_layout.addWidget(self.pause_btn)
        layout.addWidget(self.group)
        self.retranslate_ui()
    
    def _on_speed_changed(self, value: float):
        self.speed_changed.emit(value)
    
    def _on_pause_clicked(self, checked: bool):
        self._is_paused = checked
        self._update_pause_button_text()
        self.pause_toggled.emit(checked)

    def _update_pause_button_text(self) -> None:
        set_compact_icon(
            self.pause_btn,
            self.tr("Продолжить воспроизведение записи") if self._is_paused else self.tr("Приостановить воспроизведение записи"),
            glyph="play" if self._is_paused else "pause",
        )

    def _update_frame_label(self) -> None:
        if self._total_frames > 0:
            self.frame_label.setText(
                self.tr("Кадр: {current} / {total}").format(
                    current=self._current_frame,
                    total=self._total_frames,
                )
            )
        else:
            self.frame_label.setText(self.tr("Кадр: — / —"))

    def retranslate_ui(self) -> None:
        self.group.setTitle(self.tr("Воспроизведение"))
        self.speed_label.setText(self.tr("Скорость:"))
        self._update_pause_button_text()
        self._update_frame_label()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
    
    # Public methods
    def set_frame_info(self, current: int, total: int):
        """Updates the frame indicator."""
        self._current_frame = current
        self._total_frames = total
        self._update_frame_label()
    
    def set_enabled_controls(self, running: bool):
        """Enables/disables the controls depending on the state."""
        self.pause_btn.setEnabled(running)
        if not running:
            self._is_paused = False
            self.pause_btn.setChecked(False)
            self._update_pause_button_text()
    
    def get_speed(self) -> float:
        """Returns the current speed."""
        return self.speed_spin.value()
    
    def is_paused(self) -> bool:
        """Checks whether playback is paused."""
        return self._is_paused
    
    def reset(self):
        """Resets the state."""
        self._is_paused = False
        self._current_frame = 0
        self._total_frames = 0
        self.pause_btn.setChecked(False)
        self._update_pause_button_text()
        self.pause_btn.setEnabled(False)
        self._update_frame_label()
