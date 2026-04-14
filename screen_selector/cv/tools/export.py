"""
Экспорт найденных элементов для автоматизации UI.

Содержит генераторы кода для различных фреймворков
автоматизации: PyAutoGUI, Selenium, Playwright.
"""

from dataclasses import dataclass
from typing import List, Optional, Dict, Any
from pathlib import Path
import json

from ..utils import get_logger

logger = get_logger(__name__)


@dataclass
class ElementInfo:
    """Информация об элементе для экспорта."""

    name: str
    x: int
    y: int
    width: int
    height: int
    image_path: Optional[str] = None
    confidence: float = 1.0

    @property
    def center_x(self) -> int:
        return self.x + self.width // 2

    @property
    def center_y(self) -> int:
        return self.y + self.height // 2

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "center_x": self.center_x,
            "center_y": self.center_y,
            "image_path": self.image_path,
            "confidence": self.confidence,
        }


class ExportGenerator:
    """Базовый класс генератора экспорта."""

    def generate(self, elements: List[ElementInfo]) -> str:
        raise NotImplementedError

    def file_extension(self) -> str:
        return ".txt"


class PyAutoGUIExporter(ExportGenerator):
    """Генератор кода для PyAutoGUI."""

    def generate(self, elements: List[ElementInfo]) -> str:
        lines = [
            '"""',
            "Автоматически сгенерированный скрипт PyAutoGUI.",
            "Для запуска: pip install pyautogui",
            '"""',
            "",
            "import pyautogui",
            "import time",
            "",
            "# Настройки безопасности",
            "pyautogui.PAUSE = 0.5",
            "pyautogui.FAILSAFE = True",
            "",
        ]

        for i, elem in enumerate(elements):
            lines.append(f"# Элемент {i+1}: {elem.name}")
            lines.append(
                f"# Позиция: ({elem.x}, {elem.y}), размер: {elem.width}x{elem.height}"
            )
            lines.append(f"pyautogui.click({elem.center_x}, {elem.center_y})")
            lines.append("")

        return "\n".join(lines)

    def file_extension(self) -> str:
        return ".py"


class SeleniumExporter(ExportGenerator):
    """Генератор кода для Selenium."""

    def generate(self, elements: List[ElementInfo]) -> str:
        lines = [
            '"""',
            "Автоматически сгенерированный скрипт Selenium.",
            "Для запуска: pip install selenium",
            '"""',
            "",
            "from selenium import webdriver",
            "from selenium.webdriver.common.action_chains import ActionChains",
            "",
            "driver = webdriver.Chrome()",
            "",
            "# Получить body для относительных координат",
            'body = driver.find_element("tag name", "body")',
            "",
        ]

        for i, elem in enumerate(elements):
            lines.append(f"# Элемент {i+1}: {elem.name}")
            lines.append(f"# Позиция: ({elem.x}, {elem.y})")
            lines.append(
                f"ActionChains(driver).move_to_element_with_offset("
                f"body, {elem.center_x}, {elem.center_y}).click().perform()"
            )
            lines.append("")

        lines.append("# driver.quit()")
        return "\n".join(lines)

    def file_extension(self) -> str:
        return ".py"


class PlaywrightExporter(ExportGenerator):
    """Генератор кода для Playwright."""

    def generate(self, elements: List[ElementInfo]) -> str:
        lines = [
            '"""',
            "Автоматически сгенерированный скрипт Playwright.",
            "Для запуска: pip install playwright && playwright install",
            '"""',
            "",
            "from playwright.sync_api import sync_playwright",
            "",
            "with sync_playwright() as p:",
            "    browser = p.chromium.launch(headless=False)",
            "    page = browser.new_page()",
            '    # page.goto("https://example.com")',
            "",
        ]

        for i, elem in enumerate(elements):
            lines.append(f"    # Элемент {i+1}: {elem.name}")
            lines.append(f"    page.mouse.click({elem.center_x}, {elem.center_y})")
            lines.append("")

        lines.append("    browser.close()")
        return "\n".join(lines)

    def file_extension(self) -> str:
        return ".py"


class JSONExporter(ExportGenerator):
    """Экспорт в JSON формат."""

    def generate(self, elements: List[ElementInfo]) -> str:
        data = {"version": "1.0", "elements": [elem.to_dict() for elem in elements]}
        return json.dumps(data, indent=2, ensure_ascii=False)

    def file_extension(self) -> str:
        return ".json"


class CSVExporter(ExportGenerator):
    """Экспорт в CSV формат."""

    def generate(self, elements: List[ElementInfo]) -> str:
        lines = ["name,x,y,width,height,center_x,center_y,image_path,confidence"]

        for elem in elements:
            lines.append(
                f"{elem.name},{elem.x},{elem.y},{elem.width},{elem.height},"
                f'{elem.center_x},{elem.center_y},{elem.image_path or ""},{elem.confidence}'
            )

        return "\n".join(lines)

    def file_extension(self) -> str:
        return ".csv"


class AutomationExportManager:
    """
    Менеджер экспорта для автоматизации.

    Поддерживаемые форматы:
    - pyautogui: Python скрипт для PyAutoGUI
    - selenium: Python скрипт для Selenium
    - playwright: Python скрипт для Playwright
    - json: JSON с данными элементов
    - csv: CSV таблица
    """

    EXPORTERS = {
        "pyautogui": PyAutoGUIExporter,
        "selenium": SeleniumExporter,
        "playwright": PlaywrightExporter,
        "json": JSONExporter,
        "csv": CSVExporter,
    }

    @classmethod
    def get_available_formats(cls) -> List[str]:
        """Получить список доступных форматов."""
        return list(cls.EXPORTERS.keys())

    @classmethod
    def export(cls, elements: List[ElementInfo], format_name: str) -> str:
        """
        Экспортировать элементы в указанный формат.

        Args:
            elements: Список элементов
            format_name: Имя формата (pyautogui, selenium, json и т.д.)

        Returns:
            Сгенерированный код/данные
        """
        exporter_class = cls.EXPORTERS.get(format_name)
        if exporter_class is None:
            raise ValueError(f"Unknown format: {format_name}")

        exporter = exporter_class()
        result = exporter.generate(elements)

        logger.info(f"Exported {len(elements)} elements to {format_name}")
        return result

    @classmethod
    def export_to_file(
        cls, elements: List[ElementInfo], format_name: str, output_path: Path
    ) -> Path:
        """
        Экспортировать элементы в файл.

        Args:
            elements: Список элементов
            format_name: Имя формата
            output_path: Путь к файлу (без расширения)

        Returns:
            Полный путь к созданному файлу
        """
        exporter_class = cls.EXPORTERS.get(format_name)
        if exporter_class is None:
            raise ValueError(f"Unknown format: {format_name}")

        exporter = exporter_class()
        content = exporter.generate(elements)

        # Добавить расширение
        full_path = output_path.with_suffix(exporter.file_extension())
        full_path.write_text(content, encoding="utf-8")

        logger.info(f"Exported to file: {full_path}")
        return full_path

    @classmethod
    def from_contours(
        cls, contours, names: Optional[List[str]] = None
    ) -> List[ElementInfo]:
        """
        Создать ElementInfo из контуров OpenCV.

        Args:
            contours: Список контуров из cv2.findContours
            names: Список имён (опционально)

        Returns:
            Список ElementInfo
        """
        import cv2

        elements = []
        for i, contour in enumerate(contours):
            x, y, w, h = cv2.boundingRect(contour)
            name = names[i] if names and i < len(names) else f"element_{i+1}"
            elements.append(ElementInfo(name=name, x=x, y=y, width=w, height=h))

        return elements
