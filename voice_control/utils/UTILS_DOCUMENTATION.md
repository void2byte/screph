# Утилиты Voice Control System

Пакет утилит для системы голосового управления, включающий логирование, валидацию, аудио помощники и другие инструменты.

## 📁 Структура модуля utils

```
voice_control/utils/
├── __init__.py                          # Инициализация пакета утилит
├── commit_policy.py                     # Политика финализации текста аннотации
├── config_helper.py                     # Управление конфигурацией системы
├── focus_handler.py                     # Обработка потери фокуса виджетом
├── logger.py                           # Логгер производительности и мониторинг
├── monetization_adapter.py              # Адаптер списания минут
├── recognizer_loader.py                 # Загрузка и перезагрузка распознавателей
├── streaming_transcript.py              # Накопитель стриминговых транскриптов
├── ui_state_controller.py               # Управление состоянием UI
├── validator.py                          # Валидация входных данных
├── visibility_manager.py                # Управление видимостью виджетов
├── vosk_model_downloader.py             # Скачивание моделей Vosk
├── widget_positioning.py                # Позиционирование виджетов
└── vosk_model_loader.py                 # Диалог загрузки моделей Vosk                 # Диалог загрузки моделей Vosk
```

## 🔧 Основные компоненты

### 13. WidgetPositioningHelper (`widget_positioning.py`)
**Назначение**: Помощник для позиционирования и удержания виджета в пределах окна-родителя

**Возможности**:
- Размещение виджета рядом с курсором с учётом границ
- Автокоррекция позиции при изменениях размеров
- Умный выбор стороны появления

**Методы**:
- `install(widget, parent=None, offset: QPoint = QPoint(12, 12))` - Установка помощника
- `clamp_to_parent()` - Кламп позиции внутри родителя
- `compute_safe_local_pos(global_pos, widget, parent=None, offset: QPoint = QPoint(12, 12))` - Вычисление безопасной позиции
- `compute_smart_local_pos(global_pos, widget, parent=None, offset: QPoint = QPoint(12, 12))` - Умное вычисление позиции
- `place_near_rect(rect, widget, parent=None, offset: QPoint = QPoint(12, 12))` - Позиционирование рядом с прямоугольником

---

### 1. CommitPolicy (`commit_policy.py`)
**Назначение**: Политика финализации текста аннотации

**Основные режимы**:
- **Mode 0**: Отправить текст через сигнал, затем скрыть виджет (стандартный)
- **Mode 1**: Скопировать в буфер обмена и скрыть виджет (без отправки сигнала)
- **Mode 2**: Скопировать, очистить поле и скрыть виджет (без отправки сигнала)

**Методы**:
- `apply(widget, text: str, mode: int) -> Tuple[bool, Optional[str]]` - Применяет политику к виджету

---

### 2. ConfigHelper (`config_helper.py`)
**Назначение**: Управление конфигурацией системы с поддержкой различных форматов

**Поддерживаемые форматы**:
- JSON (.json)
- YAML (.yaml, .yml)
- TOML (.toml)
- INI (.ini, .cfg, .conf)
- ENV (.env)

**Ключевые возможности**:
- Автоматическое определение формата по расширению
- Валидация по схеме
- Мониторинг изменений файла
- Резервное копирование
- Динамическое обновление
- Подписка на изменения

**Основные классы**:
- `ConfigFormat` - Перечисление форматов
- `ConfigSchema` - Схема конфигурации
- `ConfigChangeEvent` - Событие изменения
- `ConfigHelper` - Основной класс помощника

**Методы**:
- `load_config()` - Загрузка конфигурации
- `save_config()` - Сохранение конфигурации
- `get(key, default)` - Получение значения
- `set(key, value)` - Установка значения
- `_get_nested_value(data: Dict[str, Any], key: str, default: Any = None) -> Any` - Получает вложенное значение по ключу
- `_set_nested_value(data: Dict[str, Any], key: str, value: Any)` - Устанавливает вложенное значение по ключу
- `_deep_merge(target: Dict[str, Any], source: Dict[str, Any])` - Глубокое слияние словарей
- `add_change_listener(callback)` - Добавление слушателя изменений

---

### 3. FocusHandler (`focus_handler.py`)
**Назначение**: Обработка потери фокуса для VoiceAnnotationWidget

**Основные функции**:
- Загрузка настроек поведения при потере фокуса
- Проверка контекста (настройки/скрин-селектор)
- Управление стриминговой сессией
- Финализация аннотации при потере фокуса

**Конфигурация**:
- `auto_hide_on_focus_loss` - Автоматическое скрытие при потере фокуса
- `focus_loss_scope` - Область действия (screen_selector_only/any)

**Методы**:
- `load_settings()` - Загрузка настроек
- `handle_focus_out(event)` - Обработка потери фокуса

---

### 4. PerformanceLogger (`logger.py`)
**Назначение**: Логгер производительности для мониторинга системы (использует singleton паттерн для каждого компонента)

**Возможности**:
- Сбор метрик производительности
- Профилирование операций
- Мониторинг ресурсов (CPU, память)
- Ротация логов
- Поддержка многопоточности

**Ключевые классы**:
- `PerformanceMetric` - Метрика производительности
- `OperationProfile` - Профиль операции
- `PerformanceLogger` - Основной логгер

**Методы**:
- `log_metric(name, value, unit)` - Логирование метрики
- `profile_operation(operation_name)` - Профилирование операции
- `get_metrics()` - Получение всех метрик
- `export_metrics(format)` - Экспорт метрик

---

### 5. MonetizationAdapter (`monetization_adapter.py`)
**Назначение**: Адаптер списания минут при успешном распознавании

**Функциональность**:
- Проверка включенности монетизации
- Расчет потраченных минут по длительности аудио
- Безопасная обработка ошибок

**Методы**:
- `consume_on_success(monetization_service, audio_capture)` - Списание минут

---

### 6. RecognizerLoader (`recognizer_loader.py`)
**Назначение**: Загрузка и перезагрузка распознавателей с регистрацией колбэков

**Поддерживаемые типы**:
- Яндекс SpeechKit (обычный и backend)
- Vosk

**Функции**:
- Регистрация колбэков стриминга
- Проверка учетных данных
- Обработка ошибок

**Методы**:
- `load(settings_manager, model, streaming_controller, ...)` - Загрузка распознавателя

---

### 7. StreamingTranscriptAccumulator (`streaming_transcript.py`)
**Назначение**: Накопитель финальных фрагментов стрима для формирования полного текста

**Особенности**:
- Исключает дубли подряд
- Предоставляет полный текст для показа в виджете
- Потокобезопасная работа

**Методы**:
- `clear()` - Очистка накопленного текста
- `update_and_get(texts)` - Обновление и получение полного текста

---

### 8. UiStateController (`ui_state_controller.py`)
**Назначение**: Унификация действий управления состоянием UI для VA

**Функции**:
- Управление видимостью текстового поля
- Изменение размеров виджета
- Установка стилей кнопок
- Управление placeholder текстом

**Методы**:
- `ensure_text_visible(view, min_height, placeholder)` - Показ текстового поля
- `show_input_mode(view)` - Режим ввода
- `set_recording_style(view, is_recording)` - Установка стиля записи

---

### 9. InputValidator (`validator.py`)
**Назначение**: Валидатор входных данных с поддержкой различных типов валидации

**Типы валидации**:
- Строки (длина, регулярные выражения)
- Числа (диапазон, тип)
- Файлы (существование, расширение, размер)
- URL и IP адреса
- Email адреса
- Пути к файлам

**Уровни валидации**:
- STRICT - Строгая валидация
- NORMAL - Стандартная валидация
- LENIENT - Мягкая валидация

**Классы**:
- `ValidationLevel` - Уровни валидации
- `ValidationResult` - Результат валидации
- `ValidationRule` - Правило валидации
- `InputValidator` - Основной валидатор

---

### 10. VisibilityManager (`visibility_manager.py`)
**Назначение**: Утилиты управления видимостью и возвратом фокуса

**Функции**:
- Скрытие виджета с освобождением клавиатуры
- Возврат фокуса родительскому окну
- Комплексная обработка скрытия

**Методы**:
- `hide_and_release(widget)` - Скрытие и освобождение ресурсов
- `return_focus(widget)` - Возврат фокуса
- `hide_and_return_focus(widget)` - Комплексное скрытие

---

### 11. VoskModelDownloader (`vosk_model_downloader.py`)
**Назначение**: Скачивание моделей Vosk с отображением прогресса

**Поддерживаемые модели**:
- Russian (ru): small (45MB), large (1.5GB)
- English (en): small (40MB), large (1.8GB)

**Функции**:
- Скачивание с прогрессом
- Проверка целостности
- Распаковка архивов
- Командный интерфейс

**Методы**:
- `download_model(language, size, output_dir)` - Скачивание модели
- `get_available_models()` - Получение списка доступных моделей

---

### 12. VoskModelLoader (`vosk_model_loader.py`)
**Назначение**: Диалог загрузки модели Vosk с прогрессом и возможностью отмены

**Компоненты**:
- `ModelLoadingDialog` - Диалог загрузки
- `VoskModelTester` - Тестирование моделей Vosk
- `VoskModelManager` - Управление моделями Vosk
- Потоковая загрузка
- Индикатор прогресса
- Обработка отмены

**Функции**:
- Отображение прогресса загрузки
- Возможность отмены
- Обработка ошибок
- Интеграция с Vosk

## 🚀 Использование

### Базовое подключение
```python
from voice_control.utils import (
    PerformanceLogger,
    InputValidator,
    ConfigHelper,
    ValidationLevel,
    ValidationResult
)
```

### Пример использования ConfigHelper
```python
# Создание помощника конфигурации
config = ConfigHelper(
    config_path="config.json",
    format=ConfigFormat.JSON,
    auto_reload=True
)

# Получение значения
api_key = config.get("voice_recognition.yandex.api_key", "")

# Установка значения
config.set("voice_recognition.yandex.api_key", "new_key")

# Сохранение
config.save_config()
```

### Пример использования PerformanceLogger
```python
# Получение логгера для компонента
logger = PerformanceLogger("voice_annotation")

# Логирование метрики
logger.log_metric("recognition_time", 1.5, "seconds")

# Профилирование операции
with logger.profile_operation("audio_processing"):
    # Ваша операция здесь
    process_audio()
```

### Пример использования InputValidator
```python
# Создание валидатора
validator = InputValidator()

# Валидация API ключа
result = validator.validate_api_key("your_api_key_here")
if result.is_valid:
    print("API ключ валиден")
else:
    print(f"Ошибки: {result.errors}")

# Валидация файла
result = validator.validate_audio_file("audio.wav")
```

## 📋 API Reference

### ConfigHelper
- `load_config() -> bool` - Загружает конфигурацию из файла
- `save_config() -> bool` - Сохраняет конфигурацию в файл
- `get(key: str, default: Any = None) -> Any` - Получает значение по ключу
- `set(key: str, value: Any) -> bool` - Устанавливает значение по ключу
- `validate() -> ValidationResult` - Валидирует текущую конфигурацию

### PerformanceLogger
- `log_metric(name: str, value: float, unit: str = "")` - Логирует метрику
- `profile_operation(name: str) -> contextmanager` - Контекстный менеджер для профилирования
- `get_metrics() -> List[PerformanceMetric]` - Возвращает все метрики
- `export_metrics(format: str = "json") -> str` - Экспортирует метрики

### InputValidator
- `validate_string(value: str, rules: Dict) -> ValidationResult` - Валидация строки
- `validate_file(path: str, rules: Dict) -> ValidationResult` - Валидация файла
- `validate_url(url: str) -> ValidationResult` - Валидация URL
- `validate_api_key(key: str, provider: str) -> ValidationResult` - Валидация API ключа

## 🔧 Конфигурация

### Настройки ConfigHelper
```json
{
  "config": {
    "auto_reload": true,
    "backup_count": 5,
    "format": "json",
    "encoding": "utf-8"
  }
}
```

### Настройки PerformanceLogger
```json
{
  "logging": {
    "level": "INFO",
    "max_log_size": 10485760,
    "backup_count": 5,
    "enable_console": true,
    "enable_file": true
  }
}
```

### Настройки FocusHandler
```json
{
  "ui_behavior": {
    "auto_hide_on_focus_loss": true,
    "focus_loss_scope": "screen_selector_only"
  }
}
```

## 📝 Заметки

- Все утилиты разработаны с учетом многопоточности
- Поддерживается горячая перезагрузка конфигурации
- Все операции имеют обработку ошибок
- Поддерживается интернационализация (i18n)
- Утилиты независимы и могут использоваться отдельно

## 🔗 Интеграция

Утилиты интегрированы в основные компоненты системы:
- VoiceAnnotationWidget использует FocusHandler, VisibilityManager
- Распознаватели используют PerformanceLogger
- Конфигурация управляется через ConfigHelper
- Валидация выполняется через InputValidator

## 📄 Лицензия

MIT License - см. основной файл LICENSE проекта.