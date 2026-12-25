from collections import deque

from PySide6.QtWidgets import QWidget, QVBoxLayout
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QLinearGradient, QBrush, QPen, QColor
import numpy as np
import pyqtgraph as pg


class WaveformSpectrumWidget(QWidget):
    def __init__(
        self,
        parent=None,  # Parent widget
        sample_rate=16000,  # Audio sample rate (Hz)
        chunk_size=1024,  # Audio chunk size (samples)
        height=25,  # Visualization strip height (px)
        width=None,  # Strip width (px), None means it is controlled by the layout
        max_plot_points=400,  # Maximum number of points on the plot (horizontal decimation)
        update_interval_ms=60,  # Visualization update interval (ms)
        tail_chunks=6,  # Number of tail chunks read per update
        smooth_alpha=None,  # EMA smoothing coefficient (0.0–1.0), None means no smoothing
        y_range=(-1.0, 1.0),  # Y range for the wave (min, max)
        pen_color=(0, 160, 230, 180),  # Wave line color (RGBA)
        pen_width=1,  # Line thickness
        background_transparent=True,  # Transparent plot background
        gain=4.0,  # Amplitude gain so that quiet speech is clearly visible
    ):
        """
        Strip audio visualization (waveform).

        Parameters:
        - parent: Parent widget
        - sample_rate: Audio sample rate (Hz)
        - chunk_size: Audio chunk size (samples)
        - height: Visualization strip height (px)
        - width: Strip width (px), if None it is controlled by the layout
        - max_plot_points: Maximum number of points on the plot (horizontal decimation)
        - update_interval_ms: Visualization update interval (ms)
        - tail_chunks: Number of tail chunks read per update
        - smooth_alpha: EMA smoothing coefficient (0.0–1.0), None means no smoothing
        - y_range: Y range for displaying the wave
        - pen_color: Wave line color (RGBA)
        - pen_width: Line thickness
        - background_transparent: Transparent background
        - gain: Amplitude gain to increase sensitivity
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
        self._sample_chunks = deque(maxlen=self.tail_chunks)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        pg.setConfigOptions(antialias=True, background=None)
        self.wave = pg.PlotWidget(parent=self)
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
        if buffer is self._ring_buffer:
            return
        self._ring_buffer = buffer
        self._sample_chunks.clear()
        self._ema = None
        self.wave_curve.setData([])

    def set_samples(self, samples):
        """Set the latest normalized microphone samples."""
        if self._ring_buffer is not None:
            return
        try:
            values = np.asarray(tuple(samples), dtype=np.float32).reshape(-1)
        except (TypeError, ValueError):
            values = np.empty(0, dtype=np.float32)
        if not len(values):
            self._sample_chunks.clear()
            self._ema = None
            self.wave_curve.setData([])
            return
        self._sample_chunks.append(
            np.clip(values, -1.0, 1.0)
        )

    def _update(self):
        data = None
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
            if tail:
                if sample_width == 1:
                    dtype = np.int8
                    norm = 128.0
                elif sample_width == 4:
                    dtype = np.int32
                    norm = 2147483648.0
                else:
                    dtype = np.int16
                    norm = 32768.0
                data = (
                    np.frombuffer(tail, dtype=dtype).astype(np.float32)
                    / norm
                )
        if data is None:
            if self._sample_chunks:
                data = np.concatenate(tuple(self._sample_chunks))
            else:
                data = np.empty(0, dtype=np.float32)
        if not len(data):
            return
        if data.ndim != 1:
            data = data.reshape(-1)
        if self._gain != 1.0:
            data = np.clip(data * self._gain, -1.0, 1.0)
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
