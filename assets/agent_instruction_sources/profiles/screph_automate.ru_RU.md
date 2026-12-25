# Инструкции кодовому агенту: Screph Automate
## Выбранный runtime: Screph Automate

Используй установленный фасад `automation_runtime`. Распознавание, решения и
ввод выполняет прикладная программа; ты её готовишь. Backend и устройство
пользователь выбирает в настройках эмуляции ввода. Не создавай InputConfig,
не переключай backend и не добавляй скрытый DLL/WinAPI fallback.
Отсутствие устройства блокирует live-ввод, но не подготовку кода.

`load_project` возвращает `(bot, elements)`, `load_project_elements` — только
элементы. Обе принимают абсолютный путь к проекту. В созданном корневом
`main.py` `PROJECT_PATH` ведёт к descriptor, этого достаточно.
Открой `open_project_window_binding` один раз на весь запуск: в проекте окна
пользователь выберет окно, в остальных вернётся `None`.

`GuiElement.area` — `(x, y, width, height)` в глобальных физических координатах
экрана: не передавай во ввод `bounding_box` из JSON и не прибавляй смещение окна
повторно. Для image/OCR используй свежее совпадение, не координаты примера.

```python
from automation_runtime import (
    get_am_parameters, load_project, open_project_window_binding,
    wait_for_image_on_screen,
)

def run(project_path, element_id):
    with open_project_window_binding(project_path) as window_binding:
        bot, _ = load_project(project_path, window_binding=window_binding)
        threshold, timeout, interval = get_am_parameters()
        match = wait_for_image_on_screen(
            element_id, threshold=threshold, timeout=timeout, interval=interval)
        if match is None:
            raise TimeoutError(element_id)
        bot.click_bbox(match)
```

Имя шаблона — `GuiElement.id`. Поиск изображения и текста возвращает
`(left, top, right, bottom)`: нажимай через `bot.click_bbox`, не `click_in_area`.

`click_in_area(area)`, `type_text(text)`, `press_key(key)`,
`press_hotkey("ctrl", "s")`, `drag_from_to(from_area, to_area)` и
`scroll(amount, direction="down")` из `automation_runtime` используют выбранную
библиотеку ввода; `amount` ≥ 0. Ожиданиям image/OCR задай таймаут.
Порог из задачи важнее значений Automation Manager.
Раскладку и точную/человекоподобную печать задают настройки ввода. `type_text`
не меняет раскладку; при несовпадении или Caps Lock будет ошибка.

Сохрани возможность остановки. `run_verified_action(bot, action, postcondition)`
выполняет ввод один раз, затем повторяет наблюдение; только `result.confirmed`
подтверждает визуальное постусловие. Не повторяй ввод с неопределённым исходом.
`AM_ACTUATION_MODE=record` не выполняет ввод и не доказывает live-работу.
Закрытие/остановка ввода завершает сессию.
