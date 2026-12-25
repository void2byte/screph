"""
Zoomable Preview: a preview with mouse wheel scaling.
"""

from ui_common.compact_icons import set_compact_icon

import cv2
import numpy as np
from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtGui import QImage, QPixmap, QWheelEvent, QPainter
from PySide6.QtWidgets import (
    QGraphicsView,
    QGraphicsScene,
    QGraphicsPixmapItem,
    QVBoxLayout,
    QWidget,
    QLabel,
    QHBoxLayout,
    QPushButton,
)


class ZoomablePreviewWidget(QWidget):
    """Image preview with scaling."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._zoom_factor = 1.0
        self._min_zoom = 0.1
        self._max_zoom = 5.0
        self._setup_ui()
    
    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        # Toolbar
        toolbar = QHBoxLayout()
        
        self.zoom_label = QLabel("100%")
        self.zoom_label.setFixedWidth(50)
        toolbar.addWidget(self.zoom_label)
        
        self.zoom_in_btn = QPushButton("+")
        self.zoom_in_btn.setFixedWidth(30)
        self.zoom_in_btn.clicked.connect(self._zoom_in)
        toolbar.addWidget(self.zoom_in_btn)
        
        self.zoom_out_btn = QPushButton("−")
        self.zoom_out_btn.setFixedWidth(30)
        self.zoom_out_btn.clicked.connect(self._zoom_out)
        toolbar.addWidget(self.zoom_out_btn)
        
        self.fit_btn = QPushButton()
        self.fit_btn.clicked.connect(self._fit_to_view)
        toolbar.addWidget(self.fit_btn)
        
        toolbar.addStretch()
        layout.addLayout(toolbar)
        
        # Graphics View
        self._scene = QGraphicsScene(self)
        self._view = _ZoomableGraphicsView(self._scene)
        self._view.zoom_changed.connect(self._on_zoom_changed)
        layout.addWidget(self._view)
        
        self._pixmap_item = None
        self._description_label = QLabel("")
        self._description_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._description_label)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        set_compact_icon(self.fit_btn, self.tr("Подогнать изображение к области просмотра"), glyph="fit")

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
    
    def _zoom_in(self):
        self._view.scale(1.2, 1.2)
        self._zoom_factor *= 1.2
        self._update_zoom_label()
    
    def _zoom_out(self):
        self._view.scale(1 / 1.2, 1 / 1.2)
        self._zoom_factor /= 1.2
        self._update_zoom_label()
    
    def _fit_to_view(self):
        if self._pixmap_item:
            self._view.fitInView(self._pixmap_item, Qt.KeepAspectRatio)
            # Calculate the new zoom factor
            rect = self._pixmap_item.boundingRect()
            view_rect = self._view.viewport().rect()
            if rect.width() > 0 and rect.height() > 0:
                scale_x = view_rect.width() / rect.width()
                scale_y = view_rect.height() / rect.height()
                self._zoom_factor = min(scale_x, scale_y)
            self._update_zoom_label()
    
    def _on_zoom_changed(self, factor: float):
        self._zoom_factor *= factor
        self._update_zoom_label()
    
    def _update_zoom_label(self):
        self.zoom_label.setText(f"{int(self._zoom_factor * 100)}%")
    
    # Public methods
    def set_image(self, image: np.ndarray, description: str = ""):
        """Sets the image to display."""
        if image is None:
            return
        
        # Convert numpy to QPixmap
        if image.ndim == 3:
            h, w, ch = image.shape
            if ch == 3:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
                qimg = QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888)
            elif ch == 4:
                qimg = QImage(image.data, w, h, w * 4, QImage.Format_RGBA8888)
            else:
                return
        else:
            h, w = image.shape
            qimg = QImage(image.data, w, h, w, QImage.Format_Grayscale8)
        
        pixmap = QPixmap.fromImage(qimg)
        
        # Update the scene
        self._scene.clear()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        
        # Fit to the view
        self._fit_to_view()
        
        self._description_label.setText(description)
    
    def clear(self):
        """Clears the preview."""
        self._scene.clear()
        self._pixmap_item = None
        self._description_label.setText("")
        self._zoom_factor = 1.0
        self._update_zoom_label()


class _ZoomableGraphicsView(QGraphicsView):
    """QGraphicsView with mouse wheel zoom support."""
    
    zoom_changed = Signal(float)
    
    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
    
    def wheelEvent(self, event: QWheelEvent):
        """Scaling with the mouse wheel."""
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)
        self.zoom_changed.emit(factor)
