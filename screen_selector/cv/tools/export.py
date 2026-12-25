"""
Export of found elements for UI automation.

Contains code generators for various automation
frameworks: PyAutoGUI, Selenium, Playwright.
"""

from dataclasses import dataclass
from typing import List, Optional, Dict, Any
from pathlib import Path
import json

from ..utils import get_logger

logger = get_logger(__name__)


@dataclass
class ElementInfo:
    """Element information for export."""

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
    """Base class of an export generator."""

    def generate(self, elements: List[ElementInfo]) -> str:
        raise NotImplementedError

    def file_extension(self) -> str:
        return ".txt"


class PyAutoGUIExporter(ExportGenerator):
    """Code generator for PyAutoGUI."""

    def generate(self, elements: List[ElementInfo]) -> str:
        lines = [
            '"""',
            "Автоматически сгенерированный скрипт PyAutoGUI.",
            "Для запуска через Screph установите script.runtime во вкладке Зависимости.",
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
    """Code generator for Selenium."""

    def generate(self, elements: List[ElementInfo]) -> str:
        lines = [
            '"""',
            "Автоматически сгенерированный скрипт Selenium.",
            "Требуется Selenium в выбранном Python runtime.",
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
    """Code generator for Playwright."""

    def generate(self, elements: List[ElementInfo]) -> str:
        lines = [
            '"""',
            "Автоматически сгенерированный скрипт Playwright.",
            "Требуется Playwright и установленный browser bundle в выбранном runtime.",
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
    """Export to JSON format."""

    def generate(self, elements: List[ElementInfo]) -> str:
        data = {"version": "1.0", "elements": [elem.to_dict() for elem in elements]}
        return json.dumps(data, indent=2, ensure_ascii=False)

    def file_extension(self) -> str:
        return ".json"


class CSVExporter(ExportGenerator):
    """Export to CSV format."""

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
    Export manager for automation.

    Supported formats:
    - pyautogui: Python script for PyAutoGUI
    - selenium: Python script for Selenium
    - playwright: Python script for Playwright
    - json: JSON with element data
    - csv: CSV table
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
        """Get the list of available formats."""
        return list(cls.EXPORTERS.keys())

    @classmethod
    def export(cls, elements: List[ElementInfo], format_name: str) -> str:
        """
        Export elements to the specified format.

        Args:
            elements: List of elements
            format_name: Format name (pyautogui, selenium, json, etc.)

        Returns:
            Generated code/data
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
        Export elements to a file.

        Args:
            elements: List of elements
            format_name: Format name
            output_path: File path (without extension)

        Returns:
            Full path to the created file
        """
        exporter_class = cls.EXPORTERS.get(format_name)
        if exporter_class is None:
            raise ValueError(f"Unknown format: {format_name}")

        exporter = exporter_class()
        content = exporter.generate(elements)

        # Add the extension
        full_path = output_path.with_suffix(exporter.file_extension())
        full_path.write_text(content, encoding="utf-8")

        logger.info(f"Exported to file: {full_path}")
        return full_path

    @classmethod
    def from_contours(
        cls, contours, names: Optional[List[str]] = None
    ) -> List[ElementInfo]:
        """
        Create ElementInfo objects from OpenCV contours.

        Args:
            contours: List of contours from cv2.findContours
            names: List of names (optional)

        Returns:
            List of ElementInfo
        """
        import cv2

        elements = []
        for i, contour in enumerate(contours):
            x, y, w, h = cv2.boundingRect(contour)
            name = names[i] if names and i < len(names) else f"element_{i+1}"
            elements.append(ElementInfo(name=name, x=x, y=y, width=w, height=h))

        return elements
