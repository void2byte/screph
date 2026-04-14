"""
Контролы воспроизведения: Speed Factor, Frame Indicator, Pause.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QDoubleSpinBox,
    QGroupBox,
)


class PlaybackControlsWidget(QWidget):
    """Виджет контролов воспроизведения записи."""
    
    # Сигналы
    speed_changed = Signal(float)  # Изменение скорости
    pause_toggled = Signal(bool)   # Пауза/возобновление
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_paused = False
        self._current_frame = 0
        self._total_frames = 0
        self._setup_ui()
    
    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        group = QGroupBox("Воспроизведение")
        group_layout = QVBoxLayout(group)
        
        # Верхняя строка: Speed + Frame indicator
        top_row = QHBoxLayout()
        
        # Speed Factor
        speed_label = QLabel("Скорость:")
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(0.1, 5.0)
        self.speed_spin.setSingleStep(0.1)
        self.speed_spin.setValue(1.0)
        self.speed_spin.setSuffix("x")
        self.speed_spin.setFixedWidth(80)
        self.speed_spin.valueChanged.connect(self._on_speed_changed)
        
        top_row.addWidget(speed_label)
        top_row.addWidget(self.speed_spin)
        top_row.addStretch()
        
        # Frame indicator
        self.frame_label = QLabel("Кадр: — / —")
        self.frame_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top_row.addWidget(self.frame_label)
        
        group_layout.addLayout(top_row)
        
        # Нижняя строка: Pause button
        bottom_row = QHBoxLayout()
        
        self.pause_btn = QPushButton("⏸ Пауза")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setFixedWidth(100)
        self.pause_btn.clicked.connect(self._on_pause_clicked)
        self.pause_btn.setEnabled(False)  # Включается при запуске
        
        bottom_row.addWidget(self.pause_btn)
        bottom_row.addStretch()
        
        group_layout.addLayout(bottom_row)
        layout.addWidget(group)
    
    def _on_speed_changed(self, value: float):
        self.speed_changed.emit(value)
    
    def _on_pause_clicked(self, checked: bool):
        self._is_paused = checked
        self.pause_btn.setText("▶ Продолжить" if checked else "⏸ Пауза")
        self.pause_toggled.emit(checked)
    
    # Публичные методы
    def set_frame_info(self, current: int, total: int):
        """Обновляет индикатор кадра."""
        self._current_frame = current
        self._total_frames = total
        if total > 0:
            self.frame_label.setText(f"Кадр: {current} / {total}")
        else:
            self.frame_label.setText("Кадр: — / —")
    
    def set_enabled_controls(self, running: bool):
        """Включает/выключает контролы в зависимости от состояния."""
        self.pause_btn.setEnabled(running)
        if not running:
            self._is_paused = False
            self.pause_btn.setChecked(False)
            self.pause_btn.setText("⏸ Пауза")
    
    def get_speed(self) -> float:
        """Возвращает текущую скорость."""
        return self.speed_spin.value()
    
    def is_paused(self) -> bool:
        """Проверяет, на паузе ли воспроизведение."""
        return self._is_paused
    
    def reset(self):
        """Сбрасывает состояние."""
        self._is_paused = False
        self._current_frame = 0
        self._total_frames = 0
        self.pause_btn.setChecked(False)
        self.pause_btn.setText("⏸ Пауза")
        self.pause_btn.setEnabled(False)
        self.frame_label.setText("Кадр: — / —")
