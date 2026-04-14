from PySide6.QtWidgets import QWidget, QVBoxLayout
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QLinearGradient, QBrush, QPen, QColor
import numpy as np
import pyqtgraph as pg


class WaveformSpectrumWidget(QWidget):
    def __init__(
        self,
        parent=None,  # Родительский виджет
        sample_rate=16000,  # Частота дискретизации аудио (Гц)
        chunk_size=1024,  # Размер аудиочанка (сэмплов)
        height=25,  # Высота полосы визуализации (px)
        width=None,  # Ширина полосы (px), None — управляется layout
        max_plot_points=400,  # Максимум точек на графике (горизонтальная децимация)
        update_interval_ms=60,  # Интервал обновления визуализации (мс)
        tail_chunks=6,  # Кол-во чанков хвоста, считываемых за один апдейт
        smooth_alpha=None,  # Коэффициент EMA‑сглаживания (0.0–1.0), None — без сглаживания
        y_range=(-1.0, 1.0),  # Диапазон Y для волны (мин, макс)
        pen_color=(0, 160, 230, 180),  # Цвет линии волны (RGBA)
        pen_width=1,  # Толщина линии
        background_transparent=True,  # Прозрачный фон графика
        gain=1.5,  # Усиление амплитуды для повышения чувствительности
    ):
        """
        Полосная визуализация аудио (waveform).

        Параметры:
        - parent: Родительский виджет
        - sample_rate: Частота дискретизации аудио (Гц)
        - chunk_size: Размер аудиочанка (сэмплов)
        - height: Высота полосы визуализации (px)
        - width: Ширина полосы (px), если None — управляется layout
        - max_plot_points: Максимальное число точек на графике (горизонтальная децимация)
        - update_interval_ms: Интервал обновления визуализации (мс)
        - tail_chunks: Количество чанков хвоста, считываемых за один апдейт
        - smooth_alpha: Коэффициент EMA‑сглаживания (0.0–1.0), None — без сглаживания
        - y_range: Диапазон Y для отображения волны
        - pen_color: Цвет линии волны (RGBA)
        - pen_width: Толщина линии
        - background_transparent: Прозрачный фон
        - gain: Усиление амплитуды для повышения чувствительности
        """
        super().__init__(parent)
        self.sample_rate = sample_rate
        self.chunk_size = chunk_size
        self.max_plot_points = int(max_plot_points) if max_plot_points else 256
        self.update_interval_ms = int(update_interval_ms) if update_interval_ms else 100
        self.tail_chunks = int(tail_chunks) if tail_chunks else 4
        self.smooth_alpha = float(smooth_alpha) if smooth_alpha is not None else None
        self._ema = None
        self._pen_width = int(pen_width) if pen_width else 1
        self._gain = float(gain) if gain is not None else 1.0

        self._ring_buffer = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        pg.setConfigOptions(antialias=True, background=None)
        self.wave = pg.PlotWidget()
        if background_transparent:
            self.wave.setAttribute(Qt.WA_TranslucentBackground, True)
            self.wave.setAutoFillBackground(False)
            self.wave.setStyleSheet("background: transparent;")
        if isinstance(y_range, (tuple, list)) and len(y_range) == 2:
            self.wave.setYRange(float(y_range[0]), float(y_range[1]))
        if height:
            self.wave.setFixedHeight(int(height))
        if width:
            self.wave.setFixedWidth(int(width))
        pi = self.wave.getPlotItem()
        pi.hideAxis("left")
        pi.hideAxis("bottom")
        pi.setMenuEnabled(False)
        pi.setMouseEnabled(x=False, y=False)
        try:
            pi.setDownsampling(mode="peak")
            pi.setClipToView(True)
        except Exception:
            pass
        try:
            pi.getViewBox().setBackgroundColor(None)
        except Exception:
            pass
        self.wave_curve = self.wave.plot(
            pen=pg.mkPen(color=pen_color, width=self._pen_width)
        )
        layout.addWidget(self.wave)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._update)
        self.timer.start(self.update_interval_ms)

    def set_ring_buffer(self, buffer):
        self._ring_buffer = buffer

    def _update(self):
        if self._ring_buffer is not None:
            try:
                sample_width = getattr(self._ring_buffer, "sample_width", 2)
                channels = getattr(self._ring_buffer, "channels", 1)
                max_bytes = int(
                    self.chunk_size * self.tail_chunks * sample_width * channels
                )
                tail = self._ring_buffer.get_tail_bytes(max_bytes)
            except Exception:
                tail = b""
            if not tail:
                return
            if sample_width == 1:
                dtype = np.int8
                norm = 128.0
            elif sample_width == 4:
                dtype = np.int32
                norm = 2147483648.0
            else:
                dtype = np.int16
                norm = 32768.0
            data = np.frombuffer(tail, dtype=dtype).astype(np.float32) / norm
            if data.ndim != 1:
                data = data.reshape(-1)
            if self._gain != 1.0:
                try:
                    data = np.clip(data * self._gain, -1.0, 1.0)
                except Exception:
                    pass
            if self.max_plot_points and len(data) > self.max_plot_points:
                step = max(1, len(data) // self.max_plot_points)
                data = data[::step]
            if self.smooth_alpha is not None:
                try:
                    if self._ema is None or len(self._ema) != len(data):
                        self._ema = data.copy()
                    else:
                        a = self.smooth_alpha
                        self._ema = (a * data) + ((1.0 - a) * self._ema)
                    plot_data = self._ema
                except Exception:
                    plot_data = data
            else:
                plot_data = data
            self.wave_curve.setData(plot_data)
