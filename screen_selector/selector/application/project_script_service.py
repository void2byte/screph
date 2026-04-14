from __future__ import annotations

import datetime
import logging
import os
import shutil
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from screen_selector.selector.actions import MainWindowActionHandler

logger = logging.getLogger(__name__)


def copy_guide(project_dir: str, guide_path: str) -> None:
    """Копирует guide-файл в папку проекта."""
    if not os.path.exists(guide_path):
        logger.warning("Гайд не найден: %s", guide_path)
        return

    shutil.copy2(guide_path, project_dir)
    logger.info("Гайд скопирован: %s", os.path.basename(guide_path))


def generate_pyautogui_main_py(
    handler: "MainWindowActionHandler",
    project_dir: str,
    project_name: str,
) -> str | None:
    main_py_path = os.path.join(project_dir, "main.py")
    code_lines = [
        "#!/usr/bin/env python3",
        "# -*- coding: utf-8 -*-",
        '"""',
        "Скрипт автоматизации с использованием PyAutoGUI",
        f"Проект: {project_name}",
        f"Сгенерирован: {_timestamp()}",
        '"""',
        "",
        "import time",
        "import pyautogui",
        "",
        "# Настройки PyAutoGUI",
        "pyautogui.PAUSE = 0.5",
        "pyautogui.FAILSAFE = True  # Переместите мышь в угол экрана для прерывания",
        "",
        "",
        "def click_in_area(x, y, width, height, button='left'):",
        '    """Клик в центре области."""',
        "    click_x = x + max(0, width // 2)",
        "    click_y = y + max(0, height // 2)",
        "    pyautogui.click(click_x, click_y, button=button)",
        "    return (click_x, click_y)",
        "",
        "",
        "def run_automation():",
        "    print('Запуск автоматизации...')",
        "",
    ]

    for element, rect in _iter_rect_elements(handler):
        name = _element_display_name(element, prefix="элемент")
        comment = getattr(element, "annotation", "") or ""
        if comment:
            code_lines.append(f"    # {comment}")
        code_lines.append(f"    # Клик по: {name}")
        code_lines.append(
            f"    click_in_area({int(rect.x())}, {int(rect.y())}, {int(rect.width())}, {int(rect.height())})"
        )
        code_lines.append("    time.sleep(0.5)")
        code_lines.append("")

    code_lines.extend(
        [
            "    print('Автоматизация завершена.')",
            "",
            "",
            "if __name__ == '__main__':",
            "    run_automation()",
        ]
    )
    return _write_text_file(
        main_py_path,
        code_lines,
        success_log="Сгенерирован main.py (PyAutoGUI): %s",
        error_log="Ошибка при генерации main.py (PyAutoGUI): %s",
    )


def generate_clickermann_script(
    handler: "MainWindowActionHandler",
    project_dir: str,
    project_name: str,
) -> str | None:
    script_path = os.path.join(project_dir, "main.cms")
    project_title = _escape_clickermann_string(project_name)
    lines = [
        f'#name "{project_title}"',
        '#logfile "log.txt"',
        "#autorun",
        f"; Проект: {project_name}",
        f"; Сгенерирован: {_timestamp()}",
        "",
        'print("STATE: running")',
        f'print("METRIC: project={project_title}")',
        f'print("STEP: start project={project_title}")',
        "start:",
    ]

    for element, rect in _iter_rect_elements(handler):
        x = int(rect.x())
        y = int(rect.y())
        w = int(rect.width())
        h = int(rect.height())
        cx = x + max(0, w // 2)
        cy = y + max(0, h // 2)
        name = _element_display_name(element, prefix="element")
        safe_name = _escape_clickermann_string(name)
        lines.append(f"; click {name}")
        lines.append(f'print("STEP: click {safe_name} at {cx},{cy}")')
        lines.append(f"lclick({cx}, {cy})")
        lines.append("waitms(200)")
        lines.append("")

    lines.extend(
        [
            "; завершение сценария без циклического повтора",
            'print("STATE: finished")',
            'print("STEP: script complete")',
            "waitms(200)",
        ]
    )
    return _write_text_file(
        script_path,
        lines,
        success_log="Сгенерирован main.cms (Clickermann): %s",
        error_log="Ошибка при генерации main.cms (Clickermann): %s",
    )


def _iter_rect_elements(
    handler: "MainWindowActionHandler",
) -> Iterable[tuple[object, object]]:
    for element in handler.main_window_ref.selection_manager.get_all_elements_flat():
        rect = getattr(element, "rect", None)
        if rect is None:
            continue
        yield element, rect


def _element_display_name(element: object, *, prefix: str) -> str:
    return (
        getattr(element, "name", "")
        or getattr(element, "label", "")
        or f"{prefix}_{getattr(element, 'id', 'unknown')}"
    )


def _timestamp() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _escape_clickermann_string(value: object) -> str:
    return str(value or "").replace("\\", "\\\\").replace('"', '\\"')


def _write_text_file(
    output_path: str,
    lines: list[str],
    *,
    success_log: str,
    error_log: str,
) -> str | None:
    try:
        with open(output_path, "w", encoding="utf-8") as file_obj:
            file_obj.write("\n".join(lines))
        logger.info(success_log, output_path)
        return output_path
    except Exception as e:
        logger.error(error_log, e, exc_info=True)
        return None
