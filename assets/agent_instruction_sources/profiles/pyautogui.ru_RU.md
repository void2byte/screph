# Инструкции кодовому агенту: PyAutoGUI
## Выбранный runtime: PyAutoGUI

Этот явный профиль использует PyAutoGUI из среды проекта, которую описывает
`python_environment_contract`. Проект без этого контракта использует выбранный
`script.runtime`. PyAutoGUI отделён от библиотеки ввода Screph: недоступное
оборудование не разрешает переключаться на него. При отсутствующем импорте нужна
подготовка среды, а не установка пакетов внутри программы.

Загружай элементы через `load_project_elements` по абсолютному пути к проекту.
В созданном корневом `main.py` `PROJECT_PATH` указывает на соседний descriptor,
менять его не нужно. Открой `open_project_window_binding` один раз при запуске
и держи до конца работы. Для проекта окна пользователь выберет окно, для остальных
вернётся `None`.

Используй `GuiElement.area`, а не `bounding_box` из JSON; не прибавляй смещение
окна дважды. Пример относится только к явно заданному координатному действию.
Для image/OCR сначала найди объект выбранным CV-рецептом и действуй по свежему
результату.

```python
import pyautogui
from automation_runtime import load_project_elements, open_project_window_binding

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.3

def run(project_path, element_id):
    with open_project_window_binding(project_path) as window_binding:
        elements = {element.id: element for element in load_project_elements(
            project_path, window_binding=window_binding)}
        x, y, width, height = elements[element_id].area
        pyautogui.click(x + width // 2, y + height // 2)
```

Сохрани `pyautogui.FAILSAFE` и ограниченные ожидания. `pyautogui.hotkey("ctrl", "s")`
отправляет сочетания; `pyautogui.write` не является универсальным вводом Unicode.
Реализуй требования задачи к текстовому вводу явно. Отсутствие совпадения должно
завершаться таймаутом, без скрытого клика по сохранённым координатам. Сначала
проверь распознавание без ввода; live-действия выполняй в пределах задачи.
