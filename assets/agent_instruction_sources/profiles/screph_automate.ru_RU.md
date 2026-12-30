# Инструкции кодовому агенту: Screph Automate
## Выбранный runtime: Screph Automate

Пиши программу на `automation_runtime`. Распознаёт, решает и вводит программа.
Backend и устройство выбирает пользователь. Не создавай InputConfig, не меняй
backend, не добавляй DLL/WinAPI fallback. Без устройства можно готовить код,
live-ввод недоступен.

`load_project` возвращает отдельный `(bot, elements)`. Закрывай его через
`with bot:`. Для одних элементов есть `load_project_elements`. Укажи абсолютный
путь (`PROJECT_PATH` в корневом `main.py`). Открой `open_project_window_binding`
на весь запуск. Для оконного проекта пользователь выберет окно, иначе вернётся `None`.

`GuiElement.area` — `(x, y, width, height)` в глобальных физических пикселях.
Не добавляй смещение окна, не вводи по `bounding_box` из JSON. Для image/OCR
используй свежее совпадение.

```python
from automation_runtime import (
    get_am_parameters, load_project, open_project_window_binding,
    wait_for_image_on_screen,
)

def run(project_path, element_id):
    with open_project_window_binding(project_path) as window_binding:
        bot, _ = load_project(project_path, window_binding=window_binding)
        with bot:
            threshold, timeout, interval = get_am_parameters()
            match = wait_for_image_on_screen(
                bot, element_id, threshold=threshold, timeout=timeout, interval=interval)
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
