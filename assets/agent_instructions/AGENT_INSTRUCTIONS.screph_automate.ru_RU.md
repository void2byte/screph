# Инструкции кодовому агенту: Screph Automate

## Задача и файлы

Создай прикладную программу по задаче пользователя, разметке и изображениям.
Начни с переданных инструкций и JSON данных (либо выбранной
`agent_document_projection`). Остальные файлы читай по необходимости.
JSON в корне результата — descriptor. Его `source_project_ref` — путь
к canonical-файлу проекта от папки descriptor. Функции `automation_runtime`
принимают оба файла и всегда читают canonical. Используй
переданные пути: не угадывай имена и не ищи исходники Screph.

## Интерпретация проекта

- `description_human` задаёт намерение пользователя. Для визуального поиска
  просмотри исходное изображение и нужную область/маску. Рамка задаёт ROI или
  пример, а не готовый детектор. Учитывай источник, кадр и преобразование
  координат; пространства скриншота, ROI и экрана различаются.
- Области датасета — обучающие примеры. Связь с датасетом указывает на источник
  будущих моделей; пример и необученный датасет — не модель.
- Настроенная операция обработки может быть ещё не выполнена. Предпросмотр, применённая схема
  и сохранённый результат — разные состояния. Чтобы повторить расчёт,
  найди `cv_run_id` в manifest результатов.

| Контракт, когда нужен | Правило интеграции |
| --- | --- |
| `cv_delivery.mode`, `cv_code_delivery_index` | В режиме `code` подключай поставленный entrypoint и зависимости; не переписывай его по параметрам. Изучи публичный API используемых subjects. Полные helpers нужны для исполнения; читай их только для диагностики или изменений. В `parameters` реализуй заданный рецепт. |
| Ссылки на изображения/маски | `.image.json` (`screph.image-view.v1`) может описывать источник + ROI + alpha. Используй поставленный reader или загрузчик из `automation_runtime`; не передавай descriptor в `cv2.imread`. Сохраняй порядок каналов, маску и отображение координат. |
| `ml_model_deployment_index` | Используй активную promoted-модель, её preprocessing, output mapping, uncertainty policy и хеши. Без весов/runtime интеграция невозможна; пример, другая модель или выдуманный результат её не заменяют. |
| `python_environment_contract` / `ENVIRONMENT.md` | Используй указанный интерпретатор и способ управления зависимостями. Не импортируй GUI Screph и не добавляй в программу самоустановку пакетов. |

## Изменения и проверка

Соблюдай `write_policy` задачи; сохраняй пользовательские правки, неизменяемый
handoff, входной canonical и архивы CV. Выделение, переданное с задачей,
дополняет сохранённые данные. Выполни применимые проверки `verification`
и перечисли изменённые файлы, реальные результаты и препятствия.
Распознавание проверь на смещённом и отсутствующем объекте, а не только
на размеченном примере. Сохранение и генерация кода не запускают его.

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
