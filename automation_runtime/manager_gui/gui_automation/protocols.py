"""
Протоколы (интерфейсы) для automation_runtime.

Определяет типы Protocol для типизации и взаимозаменяемости компонентов.
"""

from typing import Protocol, Optional, Tuple, runtime_checkable

import numpy as np
from PIL import Image


BBox = Tuple[int, int, int, int]


@runtime_checkable
class ScreenCaptureProtocol(Protocol):
    """
    Протокол для объектов захвата экрана.
    
    Поддерживается как реальным ScreenCapture, так и RecordedScreenCapture,
    что позволяет использовать их взаимозаменяемо.
    """
    
    def capture_screen_numpy(
        self, region: Optional[BBox] = None
    ) -> Optional[np.ndarray]:
        """Захватывает экран/кадр как numpy массив (RGB)."""
        ...
    
    def capture_screen(
        self, region: Optional[BBox] = None
    ) -> Optional[Image.Image]:
        """Захватывает экран/кадр как PIL Image."""
        ...
    
    def close(self) -> None:
        """Освобождает ресурсы."""
        ...


@runtime_checkable
class TemplateRecognizerProtocol(Protocol):
    """Протокол для распознавателя шаблонов."""
    
    def find_template(
        self,
        template_name: str,
        screenshot: np.ndarray,
        threshold: float = 0.6,
    ) -> Optional[BBox]:
        """Ищет шаблон на скриншоте."""
        ...
    
    def add_template(self, name: str, image_path: str) -> None:
        """Добавляет шаблон по имени и пути."""
        ...


@runtime_checkable
class TextRecognizerProtocol(Protocol):
    """Протокол для распознавателя текста (OCR)."""
    
    def is_available(self) -> bool:
        """Проверяет доступность OCR."""
        ...
    
    def get_data(
        self, 
        image: np.ndarray, 
        lang: Optional[str] = None,
    ) -> dict:
        """Распознаёт текст на изображении."""
        ...
