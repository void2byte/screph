# Модуль сегментации изображений

## Update 2026-03

- Сегментационный runtime теперь получает результаты в первую очередь через `CVFrame`.
- Для обычного apply flow маска и контуры приходят из `run_mode_frame(...)`.
- Старый tuple-поток остаётся только как совместимая оболочка поверх typed runtime.
- Подробности см. в `docs/screen_selector/cv/runtime_contract.md`.

Модуль для интерактивного выбора и вырезки сегментов из результатов алгоритмов компьютерного зрения.

## Архитектура

```
segmentation/
├── __init__.py              # Публичный API модуля
├── constants.py             # Константы режимов сегментации
├── models.py                # Модели данных (dataclasses)
├── services.py              # Сервисы (извлечение, сохранение, UI)
├── segment_click_handler.py # Обработка кликов на canvas
└── segment_extractor.py     # Координатор извлечения сегментов
```

## Основные компоненты

### Модели данных (`models.py`)

#### `SegmentationResult`
Результат применения алгоритма сегментации.

```python
from screen_selector.cv.segmentation import SegmentationResult

result = SegmentationResult(
    mask=binary_mask,          # np.ndarray, uint8
    contours=contours_list,    # List[np.ndarray]
    mode="Seg-YOLO",           # Название алгоритма
    is_full_image=True
)

print(f"Найдено контуров: {result.contours_count}")
print(f"Пикселей маски: {result.mask_pixels}")
```

#### `ExtractedSegment`
Извлечённый сегмент из изображения.

```python
from screen_selector.cv.segmentation import ExtractedSegment

segment = ExtractedSegment(
    contour_idx=0,
    rgba_image=rgba_array,     # np.ndarray (H, W, 4)
    bbox=(x, y, w, h),
    area=1200.0,
    center=(cx, cy),
    contour=contour_array
)

print(f"Размер: {segment.width}x{segment.height}")
print(f"Путь: {segment.saved_path}")
```

#### `SegmentationContext`
Контекст параметров для алгоритмов (отвязка от UI).

```python
from screen_selector.cv.segmentation import SegmentationContext

# Создание из панели
ctx = SegmentationContext.from_panel(cv_panel)

# Ручное создание
ctx = SegmentationContext(
    threshold1=100,
    threshold2=200,
    yolo_model="yolov8s-seg.pt",
    yolo_confidence=0.7
)
```

---

### Сервисы (`services.py`)

#### `SegmentExtractionService`
Извлечение сегментов из изображения.

```python
from screen_selector.cv.segmentation import SegmentExtractionService

# Извлечение одного сегмента
segment = SegmentExtractionService.extract_segment(
    image_bgr,    # np.ndarray (H, W, 3)
    contour,      # np.ndarray
    contour_idx=0
)

# Извлечение нескольких
segments = SegmentExtractionService.extract_multiple_segments(
    image_bgr,
    contours,
    indices=[0, 2, 5]  # Опционально
)
```

#### `SegmentPersistenceService`
Сохранение сегментов на диск.

```python
from screen_selector.cv.segmentation import SegmentPersistenceService

service = SegmentPersistenceService(base_dir="vision/results")

# Сохранение PNG
filepath = service.save_segment_png(
    segment,
    session_id="my_session",
    output_mode="cutout"  # "cutout", "binary", "grayscale"
)

# Получение списка сохранённых
segments_list = service.get_segments_list("my_session")
```

#### `SegmentUIService`
Генерация превью и overlay.

```python
from screen_selector.cv.segmentation import SegmentUIService

# Превью для QLabel
qimg = SegmentUIService.create_preview_qimage(
    rgba_image,
    output_mode="cutout"
)

# Overlay с контурами
overlay = SegmentUIService.create_overlay_image(
    width=800, height=600,
    contours=contours_list,
    selected_idx=2,
    hover_idx=5,
    alpha=100
)
```

#### `SegmentNotificationService`
Toast-уведомления.

```python
from screen_selector.cv.segmentation import SegmentNotificationService

# Успешное сохранение
SegmentNotificationService.show_segment_saved_toast(
    parent_widget,
    filepath="/path/to/segment.png"
)

# Ошибка
SegmentNotificationService.show_extraction_error_toast(
    parent_widget,
    "Ошибка извлечения сегмента"
)
```

---

### Обработчик кликов (`segment_click_handler.py`)

```python
from screen_selector.cv.segmentation import SegmentClickHandler

handler = SegmentClickHandler(panel)

# Включение режима
handler.enable()

# Обработка клика
if handler.handle_click(pos_x, pos_y, ctrl_pressed=False):
    idx = handler.selected_segment_idx
    print(f"Выбран сегмент #{idx}")

# Множественный выбор (Ctrl+Click)
handler.handle_click(pos_x, pos_y, ctrl_pressed=True)
selected = handler.selected_segment_indices  # List[int]

# Hover-эффект
hover_idx = handler.handle_hover(pos_x, pos_y)

# Выключение
handler.disable()
```

---

### Координатор (`segment_extractor.py`)

```python
from screen_selector.cv.segmentation import SegmentExtractor

extractor = SegmentExtractor(panel)

# Извлечение сегмента с обновлением UI
success = extractor.extract_and_update_panel(contour_idx=3)

# Подсветка контура
extractor.highlight_contour(contour_idx=3)

# Подсветка всех контуров
extractor.highlight_all_contours()
```

---

## Режимы сегментации

```python
from screen_selector.cv.segmentation import (
    SEGMENTATION_CLICK_MODES,
    ALL_SEGMENTATION_MODES,
    is_click_mode,
    is_segmentation_mode
)

# Режимы с поддержкой клика
print(SEGMENTATION_CLICK_MODES)
# {'Seg-GrabCut', 'Seg-Watershed', 'Seg-Superpixels', 'Seg-YOLO', 'Contours'}

# Проверка режима
if is_click_mode(current_mode):
    handler.enable()
```

---

## Поток данных

```
[Пользователь выбирает алгоритм]
    ↓
[CVPanel.apply() → algorithms_runner.run_mode_frame()]
    ↓
[Получение маски и контуров]
    ↓
[ImageProcessor.store_full_mask() → панель]
    ↓
[segment_extractor.highlight_all_contours() → canvas overlay]

[Пользователь кликает на сегмент]
    ↓
[CanvasController.handle_mouse_press()]
    ↓
[CVPanel.handle_canvas_click(pos_x, pos_y, ctrl_pressed)]
    ↓
[SegmentClickHandler.handle_click()]
    ↓
[SegmentExtractor.extract_and_update_panel()]
    ↓
[Сохранение PNG, создание ScreenElement, toast-уведомление]
```

---

## Тестирование

```bash
# Запуск тестов модуля
python -m pytest screen_selector/tests/test_segmentation.py -v

# С покрытием
python -m pytest screen_selector/tests/test_segmentation.py --cov=screen_selector.cv.segmentation
```

---

## Changelog

### 2026-01-02

#### Добавлено
- `models.py`: `SegmentationResult`, `ExtractedSegment`, `SegmentationContext`
- `services.py`: 4 сервиса для разделения ответственности
- Поддержка Ctrl+Click для множественного выбора
- Toast-уведомления при сохранении/ошибке
- Сообщение "Найдено объектов: N. Кликните для выбора."
- Unit-тесты (28 тестов)

#### Исправлено
- Унификация логики hover и click (используют `pointPolygonTest`)
- Проверка границ при извлечении сегментов
- Удалено дублирование кода в Seg-YOLO

---

## Зависимости

- `opencv-python` (cv2)
- `numpy`
- `PySide6`
