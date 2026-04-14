# Руководство для LLM: использование PyAutoGUI и результатов Screph

## 1. Назначение этого файла

Этот файл описывает, как LLM‑агент должен использовать **библиотеку PyAutoGUI**
и файлы аннотаций из `ScrephData/automation_runtime/project/<project_name>/` для генерации скриптов автоматизации.

PyAutoGUI — это кроссплатформенная библиотека для автоматизации GUI,
которая работает на Windows, macOS и Linux.

---

## 2. Установка PyAutoGUI

```bash
pip install pyautogui
```

---

## 3. Основные функции PyAutoGUI

### 3.1. Импорт

```python
import pyautogui
import time
```

### 3.2. Настройка безопасности

```python
# Отключить защиту от выхода за пределы экрана (по умолчанию вызывает ошибку)
pyautogui.FAILSAFE = True  # Move mouse to corner to abort

# Задержка между действиями (секунды)
pyautogui.PAUSE = 0.5
```

### 3.3. Функции мыши

```python
# Перемещение курсора
pyautogui.moveTo(x, y, duration=0.25)

# Клик
pyautogui.click(x, y)
pyautogui.click(x, y, clicks=2)  # Двойной клик
pyautogui.click(x, y, button='right')  # Правый клик

# Клик в центре области
def click_in_area(x, y, width, height):
    click_x = x + max(0, width // 2)
    click_y = y + max(0, height // 2)
    pyautogui.click(click_x, click_y)
    return (click_x, click_y)

# Перетаскивание
pyautogui.drag(xOffset, yOffset, duration=0.5)
pyautogui.dragTo(x, y, duration=0.5)

# Прокрутка
pyautogui.scroll(3)  # Прокрутка вверх
pyautogui.scroll(-3)  # Прокрутка вниз
```

### 3.4. Функции клавиатуры

```python
# Ввод текста
pyautogui.write('Hello, World!')  # Только ASCII
pyautogui.typewrite('Hello', interval=0.1)  # С задержкой между клавишами

# Нажатие клавиши
pyautogui.press('enter')
pyautogui.press('tab')
pyautogui.press('escape')

# Горячие клавиши
pyautogui.hotkey('ctrl', 'c')  # Копировать
pyautogui.hotkey('ctrl', 'v')  # Вставить
pyautogui.hotkey('alt', 'f4')  # Закрыть окно

# Удержание клавиши
with pyautogui.hold('shift'):
    pyautogui.press(['left', 'left', 'left'])
```

### 3.5. Информация об экране

```python
# Размер экрана
width, height = pyautogui.size()

# Позиция курсора
x, y = pyautogui.position()

# Скриншот
screenshot = pyautogui.screenshot()
screenshot.save('screenshot.png')
```

---

## 4. Данные из Screph в каталоге `ScrephData/automation_runtime/project/<project_name>/`

Структура JSON-файла Screph:

```json
{
  "project_info": { ... },
  "context": {
    "screen_resolution": { "width": 1920, "height": 1080 }
  },
  "gui_elements": [
    {
      "id": "1",
      "bounding_box": {
        "x1": 100,
        "y1": 200,
        "width": 150,
        "height": 50
      },
      "description_human": "Кнопка Сохранить"
    }
  ]
}
```

Рядом с JSON проекта теперь может лежать каталог:

- `<project_name>_artifacts/` — единый artifact-store с `manifests/result_manifest.json`, `context/base/base_screenshot.png`, обычными element views и CV run bundle-ами в `selections/.../runs/...`.

Что важно для PyAutoGUI-сценариев:

- если в `regions[*]` есть `cv_run_id`, `output_kind` или в runtime `image_series[*]` есть `cv_run_id`, `artifact_ref`, `output_kind`, `cv_metadata_path`, это ссылка на artifact-manifest layout;
- для обычных кликов по координатам детальная CV metadata чаще всего не нужна;
- если нужно понять, какой именно `Pipeline` или advanced method-flow породил mask/result изображение, читай `cv_result_manifest_path`, находи run по `cv_run_id` и смотри `runtime`, `config_snapshot_ref`, `outputs.standard`, `outputs.extra`;
- краткая `annotation` может содержать только summary вида `params=external`, поэтому не считай её полным источником истины для pipeline-настроек.

---

## 5. Пример использования с данными Screph

### 5.1. Загрузка и клик по элементу

```python
import json
import pyautogui
from pathlib import Path

def load_gui_elements(json_path: str) -> list[dict]:
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    return data["gui_elements"]

def bbox_to_area(bbox: dict) -> tuple[int, int, int, int]:
    """Преобразует bounding_box в (x, y, width, height)."""
    return bbox["x1"], bbox["y1"], bbox["width"], bbox["height"]

def click_in_area(area: tuple[int, int, int, int], button='left'):
    """Клик в центре области."""
    x, y, w, h = area
    click_x = x + max(0, w // 2)
    click_y = y + max(0, h // 2)
    pyautogui.click(click_x, click_y, button=button)
    return (click_x, click_y)

def click_element(element: dict):
    """Клик по элементу из Screph."""
    area = bbox_to_area(element["bounding_box"])
    return click_in_area(area)

def find_element_by_description(elements: list[dict], text: str) -> dict | None:
    """Поиск элемента по описанию."""
    text_lower = text.lower()
    for el in elements:
        desc = (el.get("description_human") or "").lower()
        if text_lower in desc:
            return el
    return None

# Использование
elements = load_gui_elements("ScrephData/automation_runtime/project/<project_name>/<project_name>.json")
target = find_element_by_description(elements, "сохранить")
if target:
    click_element(target)
```

### 5.2. Полный сценарий автоматизации

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Скрипт автоматизации с использованием PyAutoGUI.
Основан на данных из: ScrephData/automation_runtime/project/<project_name>/<project_name>.json
"""

import json
import time
import pyautogui
from pathlib import Path

# Настройки PyAutoGUI
pyautogui.PAUSE = 0.5
pyautogui.FAILSAFE = True


def load_elements(json_path: str) -> list[dict]:
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    return data["gui_elements"]


def click_in_area(x, y, width, height, button='left'):
    click_x = x + max(0, width // 2)
    click_y = y + max(0, height // 2)
    pyautogui.click(click_x, click_y, button=button)
    return (click_x, click_y)


def run_automation():
    print('Запуск автоматизации...')
    
    elements = load_elements("ScrephData/automation_runtime/project/<project_name>/<project_name>.json")
    
    for el in elements:
        bbox = el.get("bounding_box")
        if bbox:
            name = el.get("description_human") or f"элемент_{el['id']}"
            print(f"Клик по: {name}")
            click_in_area(bbox["x1"], bbox["y1"], bbox["width"], bbox["height"])
            time.sleep(0.5)
    
    print('Автоматизация завершена.')


if __name__ == '__main__':
    run_automation()
```

---

## 6. Рекомендации для LLM

1. Используйте PyAutoGUI для кроссплатформенных скриптов
2. Добавляйте `time.sleep()` между действиями для стабильности
3. Используйте `pyautogui.FAILSAFE = True` для безопасного прерывания
4. Для воспроизводимых кликов внутри области используйте её центр
5. Проверяйте координаты перед кликом с помощью `pyautogui.size()`
