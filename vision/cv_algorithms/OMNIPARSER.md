# OmniParser — Документация

> **Версия:** 1.0  
> **Обновлено:** 2026-02-03

## Обзор

Модуль OmniParser предоставляет детекцию UI элементов на скриншотах
с использованием моделей OmniParser V2 от Microsoft.

**Возможности:**
- Детекция кнопок, иконок, полей ввода, чекбоксов и других UI элементов
- Генерация текстовых описаний элементов (captioning)
- Определение интерактивных элементов

---

## Архитектура

```
┌─────────────────────────────────────────────────────────────┐
│                    ГЛАВНОЕ ОКНО                             │
│  ┌──────────────────────────────────────────────────────┐  │
│  │  OmniParser Models Tab (gui/cv_settings_tab/omniparser_models_tab.py)│  │
│  │  - Статус моделей (icon_detect, icon_caption)       │  │
│  │  - Кнопки загрузки и управления                     │  │
│  └──────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
                      ┌───────────────┐
                      │  HuggingFace  │
                      │  Models Hub   │
                      └───────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  OmniParserModelManager (vision/omniparser/model_manager.py)│
│  - Проверка наличия моделей                                │
│  - Управление загрузкой и удалением                        │
│  - Пути к файлам моделей                                   │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  run_omniparser (vision/cv_algorithms/omniparser.py)       │
│  - Ядро детекции UI элементов                              │
│  - Кэширование моделей                                     │
│  - Генерация captions (опционально)                        │
│  - Фильтрация по интерактивности                           │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  algorithms_runner.py                                       │
│  - Интеграция режима "OmniParser"                          │
│  - Диалог при отсутствии моделей                           │
│  - Формирование метрик и preview                           │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  CV Panel (screen_selector/selector/ui/cv_panel.py)                │
│  - UI режим "OmniParser"                                   │
│  - Группа OmniParser (CollapsibleGroup)                    │
│  - Интеграция с overlay и экспортом                        │
└─────────────────────────────────────────────────────────────┘
```

---

## Файлы реализации

| Файл | Описание |
|------|----------|
| `vision/omniparser/__init__.py` | Главный модуль экспорта |
| `vision/omniparser/models_registry.py` | Реестр моделей V2 и legacy |
| `vision/omniparser/model_manager.py` | Менеджер моделей (пути, статус, удаление) |
| `vision/omniparser/download_worker.py` | QThread для загрузки с HuggingFace |
| `vision/cv_algorithms/omniparser.py` | Функция `run_omniparser()` |
| `screen_selector/cv/methods/omniparser/__init__.py` | Класс OmniParserMethod |
| `screen_selector/cv/methods/omniparser/runner.py` | Запуск и конвертация результатов |
| `screen_selector/cv/panel/constants.py` | Видимость группы omniparser_group |
| `screen_selector/cv/panel/panel_layout.py` | Макет группы OmniParser |
| `screen_selector/cv/panel/help.py` | Справка по режиму |

---

## Обработка ошибок

### Диалог при отсутствии моделей

Если модели не загружены, появляется диалог:

```
┌────────────────────────────────────────────────────┐
│        Модели OmniParser не найдены                │
├────────────────────────────────────────────────────┤
│                                                    │
│  Для работы OmniParser необходимо скачать модели. │
│                                                    │
│  Нажмите кнопку «Скачать модели» в панели         │
│  настроек OmniParser.                              │
│                                                    │
│                           [  Понятно  ]            │
└────────────────────────────────────────────────────┘
```

### Типы ошибок

| Ошибка | Сообщение | Решение |
|--------|-----------|---------| 
| Модели не загружены | Диалог с инструкцией | Скачать через UI |
| ultralytics не установлен | `pip install ultralytics` | Установить библиотеку |
| transformers не установлен | `pip install transformers` | Установить библиотеку |
---

## Использование

### 1. Загрузка моделей (первый запуск)

```
1. Откройте CV Panel
2. Выберите режим "OmniParser" из списка
3. Разверните группу "OmniParser"
4. Проверьте статус моделей (❌ = не загружено)
5. Нажмите "📥 Скачать модели"
6. Дождитесь загрузки (~550 MB)
7. Статус изменится на ✅
```

### 2. Использование в CV Panel

```
1. Выберите область (ROI) на холсте
2. В CV Panel выберите режим "OmniParser"
3. Нажмите "Применить"
4. Результат: контуры UI элементов + метки
```

### 3. Программное использование

```python
from vision.cv_algorithms.omniparser import run_omniparser
import cv2

# Загрузка изображения
img = cv2.imread("screenshot.png")

# Запуск детекции
elements = run_omniparser(
    roi_img=img,
    confidence=0.3,          # Порог уверенности
    enable_captioning=True,  # Генерация описаний
    interactable_only=False, # Все элементы
)

# Обработка результатов
for elem in elements:
    print(f"Label: {elem.label}")
    print(f"Class: {elem.class_name}")
    print(f"Confidence: {elem.confidence:.1%}")
    print(f"BBox: {elem.bbox}")
    print(f"Interactable: {elem.interactable}")
    print("---")
```

---

## Доступные модели

### OmniParser V2 (рекомендуется)

| Модель | Размер | RAM | Описание |
|--------|--------|-----|----------|
| `icon_detect` | ~50 MB | ~500 MB | YOLO-based UI detection |
| `icon_caption_florence` | ~500 MB | ~3.5 GB | Florence model для captions |

### Legacy (совместимость)

| Модель | Размер | Описание |
|--------|--------|----------|
| `icon_detect_v1_5` | ~50 MB | Предыдущая версия детекции |
| `icon_caption_blip2` | ~1 GB | BLIP2 для captions |

**Рекомендация:** Используйте V2 модели для лучшей точности и скорости.

---

## Классы UI элементов

OmniParser распознаёт следующие типы элементов:

| Класс | Описание | Интерактивный |
|-------|----------|---------------|
| `button` | Кнопки | ✅ |
| `icon` | Иконки | ✅ |
| `text_field` | Поля ввода | ✅ |
| `checkbox` | Чекбоксы | ✅ |
| `radio` | Радио-кнопки | ✅ |
| `link` | Ссылки | ✅ |
| `dropdown` | Выпадающие списки | ✅ |
| `slider` | Слайдеры | ✅ |
| `label` | Текстовые метки | ❌ |
| `image` | Изображения | ❌ |
| `container` | Контейнеры | ❌ |

---

## Результат детекции

### UIElement dataclass

```python
@dataclass
class UIElement:
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2)
    label: str                        # Текстовое описание
    confidence: float                 # 0.0-1.0
    class_id: int                     # ID класса
    class_name: str                   # Название класса
    interactable: bool                # Кликабельный?
```

### Метрики результата

```python
extra_data = {
    'count': 5,                       # Количество найденных элементов
    'labels': ['Submit', 'Cancel', 'Username', ...],
    'confidences': [0.95, 0.87, 0.92, ...],
    'bboxes': [(10, 20, 100, 50), ...],
    'elements': [...]                 # Полные данные элементов
}
```

---

## Кэширование моделей

Модели кэшируются в памяти после первой загрузки:

```python
# Первый вызов — загрузка моделей (~5-10 сек)
elements1 = run_omniparser(img, confidence=0.3)

# Второй вызов — из кэша (~0.5 сек)
elements2 = run_omniparser(img, confidence=0.5)

# Очистка кэша (освобождение памяти)
from vision.cv_algorithms.omniparser import clear_omniparser_cache
clear_omniparser_cache()
```

---

## Хранение моделей

Модели сохраняются в:

```
resources/models/omniparser/
├── icon_detect_v2/
│   └── model.pt
└── icon_caption_florence/
    ├── config.json
    ├── model.safetensors
    └── tokenizer/
```

---

## Зависимости

```
ultralytics>=8.1.0      # YOLO для icon_detect
transformers>=4.30.0    # Florence для captioning
huggingface-hub>=0.20.0 # Загрузка моделей
torch>=2.0.0            # PyTorch backend
opencv-python>=4.8.0
numpy>=1.24.0
PySide6>=6.5.0
```

---

## Возможные ошибки и решения

### `ultralytics not installed`
```bash
pip install ultralytics
```

### `transformers not installed`
```bash
pip install transformers
```

### `Model not found` / Модели не загружены
Нажмите кнопку "📥 Скачать модели" в группе OmniParser.

### `CUDA out of memory`
- Отключите Captioning (уменьшит потребление RAM)
- Уменьшите размер изображения
- Используйте CPU: модели автоматически переключатся

### Медленная работа
- Первый запуск всегда медленнее (загрузка в память)
- Отключите Captioning для ускорения
- Используйте GPU если доступен

---

## Лицензии

| Компонент | Лицензия |
|-----------|----------|
| icon_detect (YOLO) | **AGPL-3.0** |
| icon_caption (Florence) | MIT |
| OmniParser (общий) | MIT |

> [!WARNING]
> **AGPL лицензия** компонента `icon_detect` требует открытия исходного кода
> при распространении модифицированных версий.

---

## Ссылки

- [OmniParser GitHub](https://github.com/microsoft/OmniParser)
- [OmniParser V2 Blog](https://microsoft.github.io/OmniParser/)
- [HuggingFace Models](https://huggingface.co/microsoft/OmniParser)
- [Florence Model](https://huggingface.co/microsoft/Florence-2-base)

---

## Changelog

### v1.0 (2026-02-03)
- Начальная реализация OmniParser интеграции
- Модуль управления моделями (`vision/omniparser/`)
- Алгоритм детекции (`vision/cv_algorithms/omniparser.py`)
- UI метод для CV Panel
- Асинхронная загрузка моделей с HuggingFace
- Поддержка captioning через Florence
- Фильтрация по интерактивности

