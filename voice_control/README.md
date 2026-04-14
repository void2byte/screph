# Модуль управления голосом (Voice Control)

Универсальный модуль для работы с микрофоном, записи аудио и распознавания речи с поддержкой множественных провайдеров: Яндекс SpeechKit, Vosk (локальное распознавание) и Google Cloud Speech-to-Text. Включает современный графический интерфейс с гибкими настройками и расширенными возможностями управления моделями.

## Структура модуля

```
voice_control/
├── __init__.py                      # Инициализация модуля
├── README.md                        # Документация модуля
├── run_speech_recognition.py        # Скрипт запуска графического интерфейса распознавания речи
├── recognition_worker.py            # Воркер для обработки распознавания речи в отдельном потоке
├── voice_annotation_widget.py       # Виджет голосовой аннотации (контроллер)
├── voice_annotation_view.py         # Представление голосовой аннотации
├── voice_annotation_model.py        # Модель данных голосовой аннотации
├── voice_annotation_runnable.py     # Реализация задачи голосовой аннотации через QRunnable
├── voice_control_config.json        # Конфигурационный файл модуля
├── core/                            # Ядро модуля управления голосом
│   ├── __init__.py                  # Инициализация подмодуля
│   ├── audio_capture_pool.py        # Пул захвата аудио
│   ├── audio_manager.py             # Менеджер аудио
│   ├── command_processor.py         # Процессор голосовых команд
│   ├── config.py                    # Конфигурация ядра
│   ├── di_container.py              # DI контейнер
│   ├── error_handler.py             # Обработчик ошибок
│   ├── progress_manager.py          # Менеджер прогресса
│   ├── recognition_controller.py    # Контроллер распознавания
│   ├── recognition_factory.py       # Фабрика распознавателей
│   ├── response_generator.py        # Генератор ответов
│   ├── sound_level_controller.py    # Контроллер уровня звука
│   ├── voice_controller.py          # Контроллер голоса
│   ├── voice_recognizer.py          # Распознаватель голоса
│   └── vosk_recognizer.py           # Vosk распознаватель
├── microphone/                      # Подмодуль для работы с микрофоном
│   ├── __init__.py                  # Инициализация подмодуля
│   ├── qt_audio_capture.py          # Класс для захвата аудио с микрофона
│   ├── qt_audio_runnable.py         # Реализация захвата аудио через QRunnable
│   ├── audio_buffer.py              # Кольцевой буфер для хранения аудиоданных
│   └── qt_mic_gui.py                # Графический интерфейс для управления микрофоном
├── recognizers/                     # Подмодуль распознавателей речи
│   ├── __init__.py                  # Инициализация подмодуля
│   ├── base_recognizer.py           # Базовый абстрактный класс для распознавателей
│   ├── yandex_recognizer.py         # Реализация распознавателя Яндекс SpeechKit
│   ├── yandex_async_recognizer.py   # Асинхронный распознаватель Яндекс
│   ├── yandex_backend_recognizer.py # Backend распознаватель Яндекс
│   ├── yandex_streaming_recognizer.py # Стриминговый распознаватель Яндекс
│   ├── vosk_recognizer.py           # Реализация распознавателя Vosk (локальный)
│   ├── google_recognizer.py         # Реализация распознавателя Google Cloud Speech-to-Text
│   ├── stt_v3/                      # Поддержка STT v3 API
│   │   ├── __init__.py
│   │   ├── google/                  # Google STT v3 API
│   │   │   ├── __init__.py
│   │   │   ├── api/                   # API протобуферы
│   │   │   └── rpc/                   # RPC протобуферы
│   │   └── yandex/                  # Яндекс STT v3 API
│   │       ├── __init__.py
│   │       └── cloud/                 # Облачные сервисы Яндекс
│   └── tests/                       # Тесты распознавателей
├── recognizer_loader/               # Загрузчики распознавателей
│   ├── __init__.py                  # Инициализация подмодуля
│   ├── yandex_loader.py             # Загрузчик Яндекс распознавателей
│   └── vosk_loader.py               # Загрузчик Vosk распознавателей
├── security/                        # Модуль безопасности
│   ├── __init__.py                  # Инициализация подмодуля
│   ├── audit_logger.py              # Логгер аудита
│   ├── credentials_manager.py       # Менеджер учетных данных
│   └── encryption.py                # Шифрование
├── streaming/                       # Модуль стриминга
│   ├── __init__.py                  # Инициализация подмодуля
│   └── voice_streaming_controller.py # Контроллер стриминга голоса
├── ui/                              # Пользовательский интерфейс
│   ├── __init__.py                  # Инициализация подмодуля
│   ├── speech_recognition_gui.py    # Главный графический интерфейс
│   ├── main_window.py               # Главное окно приложения
│   ├── gui_components.py            # Общие компоненты интерфейса
│   ├── settings_tab.py              # Основная вкладка настроек
│   ├── recognition_tab.py           # Вкладка распознавания
│   ├── info_tab.py                  # Информационная вкладка
│   ├── recognizer_setup_helper.py   # Помощник настройки распознавателей
│   ├── settings_dialog.py           # Диалог настроек
│   ├── yandex_credentials_notifier.py # Уведомления о Яндекс учетных данных
│   └── settings_tabs/               # Специализированные вкладки настроек
│       ├── yandex_settings_tab.py   # Настройки Яндекс SpeechKit
│       ├── vosk_settings_tab.py     # Настройки Vosk
│       ├── google_settings_tab.py   # Настройки Google Cloud Speech-to-Text
│       ├── vosk_model_downloader.py # Загрузчик моделей Vosk
│       └── vosk_model_loader.py     # Загрузчик и валидатор моделей Vosk
├── utils/                           # Утилиты и вспомогательные модули
│   ├── __init__.py                  # Инициализация подмодуля
│   ├── commit_policy.py             # Политика коммитов
│   ├── config_helper.py             # Помощник конфигурации
│   ├── focus_handler.py             # Обработчик фокуса
│   ├── logger.py                    # Логгер
│   ├── monetization_adapter.py      # Адаптер монетизации
│   ├── recognizer_loader.py         # Загрузчик распознавателей
│   ├── streaming_transcript.py      # Транскрипт стриминга
│   ├── ui_state_controller.py       # Контроллер состояния UI
│   ├── validator.py                 # Валидатор
│   ├── visibility_manager.py        # Менеджер видимости
│   ├── vosk_model_downloader.py     # Загрузчик моделей Vosk
│   └── vosk_model_loader.py         # Загрузчик и валидатор моделей Vosk
└── voice_control/                   # Дополнительная папка (legacy)
    └── speech_recognition/          # Устаревшая структура
```

## Требования

### Базовые требования

- Python 3.7+
- PySide6 >= 6.6.0 (основной фреймворк GUI)
- sounddevice >= 0.4.6
- scipy >= 1.12.0
- ffmpeg-python >= 0.2.0
- requests >= 2.25.0
- numpy >= 1.21.0
- wave >= 0.2.0
- threading >= 3.10.0

### Для Яндекс SpeechKit

- yandex-speechkit >= 2.4.0

### Для Vosk (локальное распознавание)

- vosk >= 0.3.45
- vosk-model (модели загружаются автоматически)

### Для Google Cloud Speech-to-Text

- google-cloud-speech >= 2.0.0
- google-auth >= 2.0.0

### Дополнительные инструменты

- FFmpeg (для конвертации аудио)

## Установка

### Базовая установка

```bash
pip install PySide6>=6.6.0 sounddevice>=0.4.6 scipy>=1.12.0 ffmpeg-python>=0.2.0 requests>=2.25.0 numpy>=1.21.0
```

### Установка провайдеров (по выбору)

```bash
# Для Яндекс SpeechKit
pip install yandex-speechkit>=2.4.0

# Для Vosk
pip install vosk>=0.3.45

# Для Google Cloud Speech-to-Text
pip install google-cloud-speech>=2.0.0 google-auth>=2.0.0
```

### Установка FFmpeg

**Windows:**
1. Скачайте FFmpeg с официального сайта
2. Добавьте путь к FFmpeg в переменную PATH

**Linux:**
```bash
sudo apt-get install ffmpeg
```

**macOS:**
```bash
brew install ffmpeg
```

## Использование

### Запуск графического интерфейса распознавания речи

```bash
python voice_control/run_speech_recognition.py
```

### Запуск отдельного интерфейса микрофона (устарело)

```bash
python voice_control/microphone/qt_mic_gui.py
```

### Программное использование микрофона

```python
from voice_control.microphone.qt_audio_capture import QtAudioCapture

# Создаем объект для захвата аудио
audio_capture = QtAudioCapture()

# Получаем список доступных устройств
devices = audio_capture.get_available_devices()
for device in devices:
    print(f"Индекс: {device['index']}, Имя: {device['name']}")

# Выбираем первое устройство
if devices:
    audio_capture.set_device(devices[0]['index'])

# Начинаем запись
audio_capture.start_recording()

# Ждем 5 секунд
import time
time.sleep(5)

# Останавливаем запись
audio_capture.stop_recording()

# Сохраняем в WAV-файл
audio_capture.save_to_wav("test_recording.wav")
```

### Программное использование голосовой аннотации (VA)

#### Базовое использование VoiceAnnotationWidget

```python
from voice_control.voice_annotation_widget import VoiceAnnotationWidget
from PySide6.QtWidgets import QApplication
import sys

# Создаем приложение
app = QApplication(sys.argv)

# Создаем виджет голосовой аннотации
annotation_widget = VoiceAnnotationWidget()

# Показываем виджет
annotation_widget.show()

# Запускаем приложение
sys.exit(app.exec())
```

#### Использование с потоковой обработкой

```python
from voice_control.voice_annotation_runnable import VoiceAnnotationRunnable
from PySide6.QtCore import QThreadPool, QPoint

# Создаем задачу для голосовой аннотации
runnable = VoiceAnnotationRunnable(pos=QPoint(100, 100))

# Подключаем сигналы
runnable.signals.finished.connect(lambda: print("Аннотация завершена"))
runnable.signals.error.connect(lambda msg: print(f"Ошибка: {msg}"))

# Запускаем в пуле потоков
QThreadPool.globalInstance().start(runnable)
```

#### Настройка параметров аннотации

```python
from voice_control.voice_annotation_model import VoiceAnnotationModel

# Создаем модель
model = VoiceAnnotationModel()

# Настраиваем параметры
model.max_duration_sec = 120  # Максимальная длительность записи
model.auto_recognition_enabled = True  # Автоматическое распознавание
model.audio_quality = "high"  # Качество аудио
model.voice_command_timeout_sec = 10  # Таймаут голосовых команд
model.vosk_model_size = "large"  # Размер модели Vosk

# Подключаемся к сигналам
model.text_changed.connect(lambda text: print(f"Текст изменен: {text}"))
model.is_recording_changed.connect(lambda recording: print(f"Запись: {recording}"))
```

### Программное использование распознавания речи

#### Яндекс SpeechKit

```python
from voice_control.recognizers.yandex_recognizer import YandexSpeechRecognizer

# Создаем распознаватель Яндекс SpeechKit
recognizer = YandexSpeechRecognizer(
    api_key="ваш_api_ключ",
    language="ru",
    model="general",
    audio_format="lpcm",
    sample_rate=16000
)

# Распознаем речь из файла
result = recognizer.recognize_file("путь_к_аудиофайлу.wav")
print(f"Результат: {result}")
```

#### Vosk (локальное распознавание)

```python
from voice_control.recognizers.vosk_recognizer import VoskSpeechRecognizer

# Создаем локальный распознаватель Vosk
recognizer = VoskSpeechRecognizer(
    model_path="путь_к_модели_vosk",
    sample_rate=16000
)

# Распознаем речь из файла
result = recognizer.recognize_file("путь_к_аудиофайлу.wav")
print(f"Результат: {result}")
```

#### Google Cloud Speech-to-Text

```python
from voice_control.recognizers.google_recognizer import GoogleSpeechRecognizer

# Создаем распознаватель Google Cloud
recognizer = GoogleSpeechRecognizer(
    credentials_path="путь_к_credentials.json",
    language="ru-RU",
    model="latest_long",
    sample_rate=16000
)

# Распознаем речь из файла
result = recognizer.recognize_file("путь_к_аудиофайлу.wav")
print(f"Результат: {result}")
```

## Описание компонентов

### Модуль microphone

#### QtAudioCapture

Класс для захвата аудио с микрофона с использованием PyQt6.QtMultimedia.

##### Основные методы:

- `get_available_devices()` - Получить список доступных устройств ввода аудио
- `set_device(device_index)` - Установить устройство ввода по индексу
- `start_recording()` - Начать запись аудио
- `start_recording_with_callback(callback)` - Начать запись с функцией обратного вызова для обработки аудиоданных
- `stop_recording()` - Остановить запись аудио
- `get_recording_duration()` - Получить длительность текущей записи в секундах
- `get_recorded_data()` - Получить записанные аудиоданные с метаданными формата (raw_bytes, sample_rate, channels, sample_width)

##### Сигналы:

- `recording_started` - Сигнал о начале записи
- `recording_stopped` - Сигнал о завершении записи
- `volume_changed(float)` - Сигнал об изменении громкости (0.0 - 1.0)
- `audio_data_ready(bytearray)` - Сигнал о готовности нового блока аудиоданных

#### QtAudioRunnable

Реализация задачи захвата аудио в отдельном потоке. Основные возможности:

- Запись аудио в фиксированном формате (16 кГц, моно, 16 бит)
- Обработка записанных данных через callback-функции
- Расчет и отправка информации о громкости аудио

#### AudioBuffer

Кольцевой буфер для эффективного хранения и обработки аудиоданных:

- Хранение аудиоданных как целых блоков байтов вместо отдельных сэмплов
- Эффективное добавление и извлечение данных без копирования байтов
- Методы для получения всех данных или только последних нескольких секунд
- Поддержка четкого контроля длительности записи с учетом формата аудио

#### MicrophoneControlWidget

Виджет для управления микрофоном. Включает в себя:

- Выбор устройства записи из списка доступных микрофонов
- Кнопки управления записью (старт, стоп, сохранение в WAV)
- Индикатор громкости с динамическим обновлением
- Статус и таймер записи

##### Основные методы:

- `refresh_devices()` - Обновить список доступных устройств ввода
- `toggle_recording()` - Переключение состояния записи (начать/остановить)
- `save_recording()` - Сохранить запись в выбранный пользователем файл

##### Сигналы:

- `recording_started` - Сигнал о начале записи
- `recording_stopped(str)` - Сигнал о завершении записи (с путем к файлу)

### Модуль speech_recognition

#### BaseRecognizer

Базовый абстрактный класс для всех распознавателей речи. Определяет единый интерфейс для работы с различными провайдерами.

##### Основные методы

- `recognize_file(file_path)` - Распознать речь из аудиофайла
- `recognize_audio_data(audio_data)` - Распознать речь из аудиоданных в памяти
- `is_available()` - Проверить доступность распознавателя
- `get_supported_formats()` - Получить список поддерживаемых форматов

#### YandexSpeechRecognizer

Реализация распознавателя для Яндекс SpeechKit API.

##### Особенности

- Облачное распознавание с высокой точностью
- Поддержка множественных языков и моделей
- Настраиваемые параметры обработки
- Автоматическая конвертация аудио

##### Параметры

- `api_key` - API-ключ Яндекс SpeechKit
- `language` - Язык распознавания (ru, en, tr)
- `model` - Модель распознавания (general, maps, dates, names, numbers)
- `audio_format` - Формат аудио (lpcm, oggopus)
- `sample_rate` - Частота дискретизации (8000, 16000, 48000)

#### VoskSpeechRecognizer

Реализация локального распознавателя на основе Vosk.

##### Особенности

- Полностью локальное распознавание без интернета
- Поддержка множественных языковых моделей
- Автоматическая загрузка и управление моделями
- Высокая скорость обработки

##### Параметры

- `model_path` - Путь к модели Vosk
- `sample_rate` - Частота дискретизации (обычно 16000)

#### GoogleSpeechRecognizer

Реализация распознавателя для Google Cloud Speech-to-Text.

##### Особенности

- Высокая точность распознавания
- Поддержка множественных языков и диалектов
- Расширенные возможности настройки
- Интеграция с Google Cloud Platform

##### Параметры

- `credentials_path` - Путь к файлу учетных данных JSON
- `language` - Код языка (например, "ru-RU", "en-US")
- `model` - Модель распознавания (latest_long, latest_short)
- `sample_rate` - Частота дискретизации

#### RecognitionWorker

Воркер для обработки распознавания речи в отдельном потоке.

##### Основные возможности

- Асинхронное распознавание без блокировки UI
- Поддержка всех типов распознавателей
- Обработка ошибок и уведомления о статусе
- Эмиссия сигналов о завершении или ошибке

##### Сигналы

- `recognition_finished(str)` - Сигнал о завершении распознавания с результатом
- `recognition_error(str)` - Сигнал об ошибке распознавания

#### VoiceAnnotationWidget (VA)

Контроллер для голосовой аннотации, объединяющий модель и представление. Предоставляет универсальный интерфейс для голосового ввода текста с поддержкой множественных провайдеров распознавания речи.

##### Архитектура MVC

- **Model** (`VoiceAnnotationModel`) - Управление данными и бизнес-логикой
  - Управление текстом и состоянием записи
  - Настройки качества аудио и таймаутов
  - Интеграция с системой настроек
- **View** (`VoiceAnnotationView`) - Пользовательский интерфейс
  - Графический интерфейс с кнопками управления
  - Индикатор уровня звука и прогресса
  - Текстовое поле для редактирования результатов
- **Controller** (`VoiceAnnotationWidget`) - Координация между моделью и представлением
  - Управление процессом записи и распознавания
  - Интеграция с потоковой обработкой (QRunnable)
  - Поддержка позиционирования и управления видимостью

##### Основные возможности

- **Запись аудио** с индикатором громкости и визуализацией уровня звука
- **Многопровайдерная поддержка**: Яндекс SpeechKit, Vosk (локальный), Google Cloud Speech-to-Text
- **Редактирование и сохранение** результатов распознавания
- **Загрузка аудиофайлов** для распознавания (поддержка WAV, MP3, FLAC, OGG, M4A)
- **Стриминговое распознавание** для реального времени
- **Горячие клавиши**: Ctrl+R (запись), Ctrl+S (сохранение), Ctrl+O (открыть файл)
- **Автоматическое распознавание** по завершении записи
- **Плавающее окно** с интеллектуальным позиционированием
- **Фокус-менеджмент** и управление видимостью

##### VoiceAnnotationRunnable

Реализация задачи голосовой аннотации через QRunnable для использования в QThreadPool:
- Повышенная производительность через пул потоков
- Меньше накладных расходов на создание/удаление потоков
- Автоматическое распределение задач по доступным потокам
- Сигналы для позиционирования виджета и управления состоянием

#### Графический интерфейс

##### SpeechRecognitionGUI

Главное окно приложения с вкладочным интерфейсом:

- **Вкладка "Настройки"** - Выбор и настройка провайдеров
- **Вкладка "Распознавание"** - Основной интерфейс для работы
- **Вкладка "Информация"** - Справочная информация

##### Специализированные настройки

- **YandexSettingsTab** - Настройки API-ключа, языка и модели
- **VoskSettingsTab** - Управление моделями, загрузка и валидация
- **GoogleSettingsTab** - Настройки учетных данных и параметров

#### Управление моделями Vosk

##### VoskModelDownloader

- Автоматическая загрузка моделей из репозитория
- Проверка целостности загруженных файлов
- Управление кэшем моделей

##### VoskModelLoader

- Валидация и загрузка моделей в память
- Проверка совместимости моделей
- Диалоги загрузки с индикатором прогресса

## Настройка провайдеров

### Яндекс SpeechKit

1. Получите API-ключ в Яндекс.Облаке
2. Откройте вкладку "Настройки" → "Яндекс SpeechKit"
3. Введите API-ключ и выберите параметры
4. Нажмите "Тест соединения" для проверки

### Vosk

1. Откройте вкладку "Настройки" → "Vosk"
2. Выберите модель из списка или загрузите новую
3. Дождитесь завершения загрузки и валидации
4. Модель готова к использованию

### Google Cloud Speech-to-Text

1. Создайте проект в Google Cloud Console
2. Включите Speech-to-Text API
3. Создайте сервисный аккаунт и скачайте JSON-ключ
4. Укажите путь к файлу ключа в настройках

## Дополнительные возможности

### Горячие клавиши

- `Ctrl+R` - Начать/остановить запись
- `Ctrl+S` - Сохранить результаты
- `Ctrl+O` - Открыть аудиофайл
- `Ctrl+Del` - Очистить результаты

### Поддерживаемые форматы

- **Входные**: WAV, MP3, FLAC, OGG, M4A
- **Выходные**: Текстовые файлы (TXT), JSON

### Системные требования

- **ОС**: Windows 10+, macOS 10.14+, Linux Ubuntu 18.04+
- **ОЗУ**: Минимум 4 ГБ (рекомендуется 8 ГБ для Vosk)
- **Место на диске**: 500 МБ + место для моделей Vosk (1-8 ГБ)
- **Интернет**: Требуется для Яндекс и Google (не требуется для Vosk)

## Лицензия

Этот проект распространяется под лицензией MIT. Подробности в файле LICENSE.
