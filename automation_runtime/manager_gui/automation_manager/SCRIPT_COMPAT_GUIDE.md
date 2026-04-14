Краткий регламент написания скриптов, совместимых с Automation Manager
====================================================================

1. Общие требования
- Скрипт должен быть Python-файлом (.py), запускаемым командой:
  - `python ваш_скрипт.py`
- Скрипт не должен блокировать stdout (используйте `flush=True` при печати важных событий).
- Все взаимодействие с менеджером строится через:
  - переменные окружения `AM_*`
  - строки в stdout, начинающиеся с `EVT `.

2. Параметры из GUI
- Менеджер передаёт параметры как переменные окружения:
  - `AM_THRESHOLD` – порог уверенности (float)
  - `AM_TIMEOUT` – таймаут ожиданий (секунды, float)
  - `AM_INTERVAL` – интервал проверок (секунды, float)
- Рекомендуемый способ чтения в скрипте:

  ```python
  import os

  threshold = float(os.getenv("AM_THRESHOLD", "0.6"))
  timeout = float(os.getenv("AM_TIMEOUT", "30"))
  interval = float(os.getenv("AM_INTERVAL", "0.5"))
  ```

- Пример чтения состояния управления (пауза/скорость) через AM_CONTROL_FILE:

  ```python
  import json
  import os
  from pathlib import Path

  def read_control_state():
      control_path = os.getenv("AM_CONTROL_FILE")
      paused = os.getenv("AM_PAUSED", "0") == "1"
      speed = float(os.getenv("AM_SPEED_FACTOR", "1.0"))
      if not control_path:
          return paused, speed
      path = Path(control_path)
      if not path.exists():
          return paused, speed
      try:
          data = json.loads(path.read_text(encoding="utf-8"))
          paused = bool(data.get("paused", paused))
          speed = float(data.get("speed_factor", speed))
      except Exception:
          pass
      return paused, speed

  paused, speed = read_control_state()
  ```

-3. События `EVT` для обмена с GUI
- Любая строка без префикса `EVT ` считается обычным логом.
- Специальные события должны иметь формат:
  - `EVT {json}`
- JSON-документ должен быть валидным и в одной строке.

Поддерживаемые типы событий:

3.1. Обновление скриншота экрана
- Формат:

  ```text
  EVT {"type": "screen", "path": "screen.png", "description": "Экран после клика"}
  ```

- Поля:
  - `type`: `"screen"`
  - `path`: путь к файлу изображения (относительный от директории скрипта или абсолютный)
  - `description`: краткое описание (опционально)
- Менеджер:
  - загружает изображение
  - показывает его в панели «Экран»
  - запоминает как «последний экран» для отрисовки рамок.

3.2. Обновление шаблона
- Формат:

  ```text
  EVT {"type": "template", "path": "template.png", "description": "Шаблон кнопки"}
  ```

- Поля:
  - `type`: `"template"`
  - `path`: путь к файлу изображения (аналогично screen)
  - `description`: описание (опционально)
- Менеджер отображает изображение в панели «Шаблон».

3.3. Обнаружение совпадения (match)
- Формат:

  ```text
  EVT {
    "type": "match",
    "confidence": 0.87,
    "x": 100,
    "y": 200,
    "w": 80,
    "h": 40
  }
  ```

- Поля:
  - `type`: `"match"`
  - `confidence`: уверенность совпадения (0.0–1.0)
  - `x`, `y`: координаты верхнего левого угла прямоугольника
  - `w`, `h`: ширина и высота прямоугольника
- Требование:
  - до события `match` должен быть отправлен хотя бы один `screen`, чтобы менеджер знал, на каком изображении рисовать рамку.
- Менеджер:
  - рисует зелёный прямоугольник на последнем скриншоте
  - подписывает процент уверенности
  - показывает результат в панели «Экран»
  - добавляет запись в лог.

3.4. Прогресс выполнения
- Формат:

  ```text
  EVT {"type": "progress", "current": 5, "total": 10, "label": "Шаг 5/10"}
  ```

- Поля:
  - `type`: `"progress"`
  - `current`: текущее значение прогресса (int)
  - `total`: максимальное значение (int)
  - `label`: текстовое описание текущего шага (опционально)
- Менеджер:
  - устанавливает прогресс-бар в `current / total * 100`
  - при наличии `label` отображает текст в статусной строке.

3.5. Логическое действие (step)
- Формат:

  ```text
  EVT {"type": "step", "message": "Поиск кнопки запуска"}
  ```

- Поля:
  - `type`: `"step"`
  - `message`: краткое описание действия
- Менеджер:
  - добавляет строку с `message` в список «Действия сценария»
  - не влияет на скриншоты и прогресс, но помогает отслеживать логику шага за шагом.

3.6. Поиск текста (text_search)
- Формат:

  ```text
  EVT {"type": "text_search", "text": "Искомый текст", "description": "Поиск текста"}
  ```

- Поля:
  - `type`: `"text_search"`
  - `text`: искомый текст
  - `description`: описание операции (опционально)
- Менеджер:
  - переключает панель «Шаблон» в режим отображения текста
  - показывает искомый текст в текстовом поле
  - меняет заголовок панели на «Поиск текста».

> **Примечание:** Функции поиска изображений (`wait_for_image_on_screen`, `find_image_on_screen` и др.) 
> и функции поиска текста (`wait_for_text_on_screen`, `find_text_on_screen` и др.) из `automation_runtime`
> автоматически отправляют события `template` и `text_search` соответственно. Ручная отправка не требуется.

4. Рекомендуемые вспомогательные функции в скрипте
- Для удобства рекомендуется завести в каждом скрипте функции:

  ```python
  import json

  def emit_screen(path, desc="Экран"):
      print("EVT " + json.dumps({
          "type": "screen",
          "path": path,
          "description": desc,
      }), flush=True)

  def emit_template(path, desc="Шаблон"):
      print("EVT " + json.dumps({
          "type": "template",
          "path": path,
          "description": desc,
      }), flush=True)

  def emit_match(confidence, x, y, w, h):
      print("EVT " + json.dumps({
          "type": "match",
          "confidence": float(confidence),
          "x": int(x),
          "y": int(y),
          "w": int(w),
          "h": int(h),
      }), flush=True)
  ```

5. Поведение при ошибках
- Если скрипт завершается с кодом `0`, менеджер считает выполнение успешным.
- При любом ненулевом коде:
  - сценарий помечается как завершённый с ошибкой
  - текст stdout всё равно попадает в лог.
- Рекомендуется:
  - использовать `try/except` в ключевых местах
  - печатать понятные сообщения об ошибках.

