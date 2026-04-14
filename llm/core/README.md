# LLM модуль

Модуль `llm/` — это переносимый UI и runtime-слой для работы с LLM в проектах, где нужно:
- отправлять в модель текст;
- отправлять изображение + текст;
- настраивать провайдера, модель и параметры генерации;
- хранить несколько вариантов системных сообщений.

## Что входит в модуль

- `llm_settings_tab.py` — окно настроек LLM и кнопка открытия тестового окна.
- `llm_test_window.py` — отдельное тестовое окно для prompt+image запросов.
- `base_provider.py`, `openai_provider.py`, `anthropic_provider.py`, `gemini_provider.py`, `local_provider.py` — провайдеры и базовые типы.
- `config.py` — dataclass-конфигурация и чтение/запись JSON-конфига.
- `cache.py` — кэш результатов.
- `bootstrap.py` — быстрый standalone запуск UI.

## Интерфейс интеграции

### 1) Встраивание UI настроек в ваше приложение

```python
from llm.llm_settings_tab import LLMSettingsTab

tab = LLMSettingsTab(parent=some_parent_widget)
tab.settings_changed.connect(on_llm_settings_changed)
```

Что даёт `LLMSettingsTab`:
- единый выбор провайдера и модели;
- API-ключи и URL локального сервера;
- max tokens, temperature, timeout, cache;
- сохранение в `secrets_config` и в `config.py` через `save_settings()`;
- открытие тестового окна через кнопку `🧪 Тест LLM`.

### 2) Открытие тестового окна программно

```python
from llm.llm_test_window import LLMTestWindow

window = LLMTestWindow(settings_tab=tab, parent=None)
window.show()
```

`LLMTestWindow` поддерживает:
- выпадающий список модели;
- поле user-сообщения с отправкой по Enter;
- выбор изображения и превью;
- несколько вариантов системных сообщений (presets);
- отправку запроса и показ ответа/предупреждений.

### 3) Прямой вызов тестового запроса без UI

```python
from llm.llm_test_window import run_test_request

result = run_test_request(
    {
        "provider": "openai",
        "model": "gpt-4o-mini",
        "api_key": "...",
        "base_url": "",
        "system_prompt": "Ты полезный AI-ассистент.",
        "user_prompt": "Опиши изображение",
        "image_path": "C:/tmp/image.png",
        "temperature": 0.2,
    }
)
print(result["text"])
```

Формат результата:
- `text: str` — ответ модели;
- `warnings: list[str]` — предупреждения;
- `image_sent: bool` — было ли изображение реально отправлено в модель.

## Ключи и хранение настроек

Модуль использует `secrets_config` для персистентности. Основные ключи:
- `OPENAI_API_KEY`
- `ANTHROPIC_API_KEY`
- `GEMINI_API_KEY`
- `LLM_LOCAL_URL`
- `LITELLM_API_BASE`
- `LITELLM_API_KEY`
- `LLM_PROVIDER`
- `LLM_MODEL`
- `LLM_CUSTOM_PROMPT`
- `LLM_SYSTEM_PROMPT_PRESETS`

При загрузке настроек поддерживается fallback чтения старых ключей (`LLM_CV_*`), но запись ведётся только в единые ключи.

## Быстрый запуск как отдельного модуля

Из корня проекта:

```bash
python llm/bootstrap.py
```

Это открывает окно настроек, из которого можно сразу открыть тестовое окно и проверить интеграцию.

## Минимальный сценарий интеграции в новый проект

1. Подключить `LLMSettingsTab` в ваш экран настроек.
2. Подписаться на `settings_changed`, чтобы обновлять runtime-провайдер после изменений.
3. Использовать сохранённые значения (`provider`, `model`, ключи, токены, temperature, timeout) при создании клиента LLM.
4. Для отладки/QA запускать `LLMTestWindow`, чтобы валидировать prompt+image поток перед использованием в боевых фичах.
