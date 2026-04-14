# Модуль выделения элементов на экране (Screen Selector)

Модуль отвечает за интерактивное выделение элементов на экране, работу через трей, CV-подсистему, голосовые аннотации и запись экрана.

## Актуальная структура

```text
screen_selector/
├── __init__.py
├── README.md
├── settings.json
├── capture/
│   ├── application/
│   ├── domain/
│   ├── modes/
│   ├── settings/
│   ├── ui/
│   ├── controller.py
│   ├── model.py
│   ├── view.py
│   └── widget.py
├── cv/
│   ├── app/
│   ├── async_ops/
│   ├── auto_tune/
│   ├── cursor_pick/
│   ├── history/
│   ├── methods/
│   ├── panel/
│   ├── pipeline/
│   ├── presets/
│   ├── processing/
│   ├── results/
│   ├── segmentation/
│   ├── tools/
│   ├── ui/
│   ├── utils/
│   └── widgets/
├── selector/
│   ├── application/
│   ├── domain/
│   ├── integrations/
│   ├── persistence/
│   ├── ui/
│   ├── __init__.py
│   ├── actions.py
│   ├── app.py
│   └── main_window.py
├── shared/
│   ├── __init__.py
│   ├── enums.py
│   └── screenshots.py
├── tests/
│   ├── capture/
│   ├── fixtures/
│   ├── selector/
│   └── test_segmentation.py
└── tray/
    ├── __init__.py
    ├── app.py
    ├── hotkeys.py
    └── settings_dialog.py
```

## Вынесенные вне runtime материалы

```text
docs/screen_selector/
├── archive/
├── capture/
└── cv/

tools/screen_selector/
└── capture/
```

`docs/` хранит документацию и отчёты, `tools/` — диагностические и одноразовые утилиты, `screen_selector/tests/` — локальные тесты и fixture-файлы.

## Ключевые подсистемы

### `selector/`

Основной runtime-пакет селектора.

- `app.py` — entrypoint запуска окна селектора.
- `main_window.py` — главное окно и сборка UI.
- `actions.py` — пользовательские действия, сохранение и загрузка.
- `domain/` — модели и граф элементов.
- `persistence/` — сериализация и работа с проектами.
- `application/` — прикладные сервисы и orchestration.
- `integrations/voice/` — интеграция голосовых аннотаций.
- `ui/` — canvas, info panel, shell, zoom, tools.

Запуск:

```bash
python -m screen_selector.selector.app
```

### `tray/`

Трей-приложение и глобальные горячие клавиши.

- `app.py` — `ScreenSelectorTrayApp`.
- `hotkeys.py` — `KeyboardHotkeyManager`.
- `settings_dialog.py` — диалог настройки горячих клавиш.

Запуск:

```bash
python -m screen_selector.tray.app
```

### `capture/`

Подсистема записи экрана и захвата кадров.

- `widget.py` — основной UI-виджет.
- `controller.py`, `model.py`, `view.py` — верхний MVC-слой.
- `application/`, `domain/`, `ui/` — внутренние слои capture-подсистемы.
- `modes/simple/` — режимы frame-by-frame захвата.
- `settings/` — меню и диалоги настроек.

Документация:

- [overview](../docs/screen_selector/capture/README.md)
- [module map](../docs/screen_selector/capture/MODULE_MAP.md)
- [architecture diagram](../docs/screen_selector/capture/ARCHITECTURE_DIAGRAM.md)
- [serial capture](../docs/screen_selector/capture/serial_capture_module.md)

### `cv/`

Верхнеуровневая CV-подсистема, вынесенная из selector UI.

- `panel/` — панель CV и связанные действия.
- `processing/`, `segmentation/`, `pipeline/`, `methods/` — вычислительная логика.
- `results/` — экспорт и сохранение CV-результатов.
- `cursor_pick/`, `history/`, `async_ops/`, `auto_tune/` — прикладные сценарии.

## Тесты и служебные файлы

- `screen_selector/tests/capture/test_recording_fix.py`
- `screen_selector/tests/selector/voice/test_voice_annotation_adapter_queue.py`
- `screen_selector/tests/fixtures/voice/debug_config.json`
- `tools/screen_selector/capture/`

