# Архитектура единого интерфейса CV-методов

## Update 2026-03

- Typed runtime контрактом теперь считается `CVFrame`, а не `MethodResult`.
- Новая основная точка входа UI/runtime: `run_mode_frame(...)`.
- Новая основная точка входа Pipeline/runtime: `run_pipeline_frame(...)`.
- `run_mode(...)`, `run_pipeline(...)`, `run(...)` и `MethodResult` остаются как transition/compatibility layer.
- Для новых методов первичным API считается descriptor + family node + `run_node(...)`.

## Обзор

Модуль `methods/` реализует **единый интерфейс** для всех CV-алгоритмов приложения.
Каждый алгоритм — класс-наследник `BaseCVMethod`. Все методы регистрируются
в центральном реестре и доступны через **два пути выполнения**:

1. **UI-режим** — пользователь выбирает метод в `mode_box`, вызывается `method.run()`
2. **Pipeline-режим** — метод выступает шагом pipeline, вызывается `method.run_as_step()`

```
┌──────────────────────────────────────────────────────────────────┐
│  UI: apply_handler.py                                            │
│    ├── mode_box → algorithms_runner.run_mode_frame()             │
│    │                  ├── mode == "Pipeline" → pipeline/facade    │
│    │                  └── mode != "Pipeline" → registry.get_method│
│    │                                              └── method.run()│
│    └── finalize_apply() → cv_saver.update_element_with_cv_data() │
└──────────────────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────┐
│  pipeline/engine.py                                              │
│    for step in pipeline.steps:                                   │
│        method = get_method_by_step_type(step.type)               │
│        result = method.run_as_step(img, params, state, panel=…)  │
│        state["mask"] = result.mask                               │
│        state["contours"] = result.contours                       │
└──────────────────────────────────────────────────────────────────┘
```

---

## Структура каталогов

```
methods/
├── __init__.py              # Экспорт: BaseCVMethod, CVResult, MethodResult,
│                            #   get_method, get_method_by_step_type, get_all_methods
├── ARCHITECTURE.md          # ← этот файл
├── core/                    # Ядро единого интерфейса
│   ├── base.py              # BaseCVMethod — базовый класс
│   ├── types.py             # MethodResult, CVResult — типы результатов
│   ├── registry.py          # Двойной реестр: по name и по step_type
│   ├── schema.py            # ParamDef, Choice — описание параметров
│   ├── schema_helpers.py    # Хелперы: output_mode_param, morphology_params…
│   ├── cv_utils.py          # Общие утилиты: ensure_mask_uint8, apply_morph…
│   ├── mixins.py            # Миксины: OutputModePreviewMixin, MorphologyMixin…
│   ├── params_editor.py     # UI-виджет редактирования параметров
│   └── params_store.py      # Хранение параметров в JSON
│
├── edges/method.py          # EdgesCVMethod        step_type="canny"
├── color/method.py          # ColorCVMethod         step_type="hsv_mask"
├── color_kmeans/method.py   # ColorKMeansCVMethod   step_type="kmeans_mask"
├── contours/method.py       # ContoursCVMethod      step_type="contours_detect"
├── connected_components/    # ConnectedCompCVMethod  step_type="connected_components"
├── hough/method.py          # HoughLines + Circles  step_type="hough_lines"/"hough_circles"
├── mser/method.py           # MSERCVMethod           step_type="mser"
├── seg_grabcut/method.py    # GrabCutCVMethod        step_type="grabcut"
├── seg_watershed/method.py  # WatershedCVMethod      step_type="watershed"
├── seg_superpixels/method.py# SuperpixelsCVMethod    step_type="superpixels"
├── seg_yolo/method.py       # YoloSegCVMethod        step_type="yolo_seg"
├── text_ocr/method.py       # TextOCRCVMethod        step_type="text_ocr"
├── omniparser/method.py     # OmniParserCVMethod     step_type="omniparser"
└── utils_steps/method.py    # InvertMask, Morph, ExtractContours (pipeline-only)
```

---

## BaseCVMethod — базовый класс

Каждый CV-метод наследует `BaseCVMethod` и определяет:

```python
class MyCVMethod(BaseCVMethod):
    name = "MyMethod"              # Имя в UI (mode_box)
    display_name = "My Method"     # Человекочитаемое название
    step_type = "my_method"        # ID для pipeline (уникальный)
    category = "segmentation"      # Категория: edges, color, segmentation,
                                   #   shapes, text, ai, utility

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        """Какие параметры принимает метод."""

    def get_default_params(self, panel) -> Dict[str, Any]:
        """Значения по умолчанию."""

    def run(self, panel, roi_img, params, *, force_save=False) -> MethodResult:
        """Запуск в UI-режиме (с доступом к panel для диалогов)."""

    def run_as_step(self, img, params, state, *, panel=None) -> CVResult:
        """Запуск как шаг pipeline. По умолчанию делегирует к run()."""
```

### Жизненный цикл запуска

```
UI/runtime:                         Pipeline/runtime:
  panel.Apply →                      engine.py → for step:
    algorithms_runner.run_mode_frame() → get_method_by_step_type() →
      get_method(name) →                 method.run_node(..., context=PIPELINE)
        method.run_node(..., context=UI)   → CVFrame / CVResult
          → CVFrame                        frame.apply_result(...)
```

---

## Реестр методов (registry.py)

**Двойной реестр** — поиск по `name` (для UI) и по `step_type` (для pipeline):

```python
_REGISTRY: Dict[str, BaseCVMethod]       # {"Edges": EdgesCVMethod, ...}
_STEP_TYPE_REGISTRY: Dict[str, BaseCVMethod]  # {"canny": EdgesCVMethod, ...}

get_method("Edges")               → EdgesCVMethod     # UI
get_method_by_step_type("canny")  → EdgesCVMethod     # Pipeline
get_all_methods()                 → [EdgesCVMethod, ColorCVMethod, ...]
```

Регистрация происходит при импорте модуля, в `_register_builtin_methods()`.

---

## Типы результатов

### MethodResult (legacy, UI-режим)

```python
@dataclass
class MethodResult:
    mask: Optional[np.ndarray]    # Бинарная маска uint8
    contours: Any                 # Список контуров OpenCV
    metrics: Dict[str, Any]       # Метрики алгоритма
    preview_qimg: Optional[QImage]# Превью для отображения
```

### CVResult (расширенный, pipeline-режим)

```python
@dataclass
class CVResult:
    mask, contours, metrics, preview_qimg  # Всё из MethodResult
    data: Dict[str, Any]       # Структурированные данные (OCR, детекции)
    artifacts: Dict[str, Any]  # Отладочная информация

    # Конвертеры
    CVResult.from_method_result(method_result) → CVResult
    cv_result.to_method_result()               → MethodResult
```

---

## Схема параметров (ParamDef)

Каждый метод описывает свои параметры через `ParamDef`:

```python
ParamDef(name, label, kind, default, min_value, max_value, step, choices)
#  kind: "int" | "float" | "bool" | "choice" | "str"
```

Хелперы для типовых параметров:
- `output_mode_param()` — auto/cutout/binary/grayscale
- `morphology_params()` — open_k, close_k, erode_k, dilate_k
- `contour_filter_params()` — area_min, area_max, circularity_min
- `simple_cut_param()` — аз/выкл simple cut

UI-виджет `MethodParamsEditor` автоматически строит UI из `get_params_schema()`.

---

## Интеграция с Pipeline

### engine.py — делегация к методам

Pipeline engine перебирает шаги `StepSpec` и делегирует каждый
к зарегистрированному методу:

```python
for step in spec.steps:
    method = get_method_by_step_type(step.type)
    result = method.run_as_step(img, params, state, panel=panel)
    state["mask"] = result.mask
    state["contours"] = result.contours
```

### Утилитарные шаги (utils_steps/)

Pipeline-only шаги, не доступные из UI `mode_box`:

| step_type         | Описание                        |
|-------------------|---------------------------------|
| `invert_mask`     | Инверсия маски (255 - mask)     |
| `morph`           | Морфология (open/close/erode/dilate) |
| `extract_contours`| Извлечение контуров из маски    |

### pipeline/registry.py — определения шагов

`StepDefinition` описывает каждый шаг (тип, параметры, дефолты).
Публичный API теперь один, и он целиком опирается на `methods/*`:

1. `get_step_definitions()` — канонический registry-backed API для pipeline/graph UI
2. `get_step_definitions_from_registry()` — тот же источник правды без legacy fallback; определения строятся напрямую из `BaseCVMethod.get_step_definition()`

### auto_tune.py

Подбор параметров (`_step_type_to_mode()`) использует реестр:
```python
method = get_method_by_step_type(step_type)
mode = method.name  # "Edges", "Color", ...
```

---

## Интеграция с обработкой изображений

### processing/algorithms_runner.py

```python
def run_mode_frame(panel, roi_img):
    mode = panel.mode_box.currentText()
    if mode == "Pipeline":
        return run_pipeline_frame(...)
    method = get_method(mode)           # ← единый реестр
    return method.run_node(...)
```

### processing/image_processor.py

Управляет полной маской и ROI. Хранит `full_mask` и `roi_rect`.

### apply_handler.py

Координирует весь процесс:
1. Получить ROI/полное изображение
2. Вызвать `run_mode_frame()` → `CVFrame`
3. Вызвать `finalize_apply()` → обновить UI, сохранить

### infra/results/cv_saver.py

`update_element_with_cv_data(element, mode, metrics)` — сохраняет
результаты CV в `ScreenElement` проекта:
- OCR → `element.ocr_text`, `element.ocr_confidence`
- OmniParser → `element.properties["omniparser_data"]`

---

## Миксины (mixins.py)

Повторно используемые куски логики:

| Миксин | Что даёт |
|--------|----------|
| `OutputModePreviewMixin` | `_finalize_preview()` — превью по output_mode |
| `MorphologyMixin` | `_apply_morph_ops()` — морфология к маске |
| `ContoursFiltersMixin` | `_get_contour_filters()` — фильтрация контуров |
| `ResultModeMixin` | `_select_result_mode()` — выбор режима результата |

---

## Общие утилиты (cv_utils.py)

Функции без зависимости от Qt/panel:

| Функция | Описание |
|---------|----------|
| `ensure_mask_uint8(mask)` | Приведение маски к uint8 2D |
| `odd_kernel_size(v)` | Нечётный размер ядра ≥1 |
| `apply_morph(mask, params)` | Морфологические операции |
| `mask_coverage(mask)` | Доля ненулевых пикселей |
| `apply_mask_to_image(img, mask)` | bitwise_and маски к изображению |

---

## Как добавить новый метод

### 1. Создать файл метода

```
methods/my_new/__init__.py   # пустой
methods/my_new/method.py
```

```python
from ..core.base import BaseCVMethod
from ..core.mixins import OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.types import MethodResult
from ...utils.roi import numpy_mask_to_qimage

class MyNewCVMethod(BaseCVMethod, OutputModePreviewMixin):
    name = "MyNew"
    display_name = "My New Method"
    step_type = "my_new"
    category = "segmentation"

    def get_params_schema(self, panel):
        return (
            ParamDef("threshold", "Threshold", "int", 128, 0, 255, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel):
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save=False):
        # ... ваш алгоритм ...
        mask = ...
        contours = ...
        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        return MethodResult(mask=mask, contours=contours,
                            metrics={"pixels": int(mask.sum())},
                            preview_qimg=preview)
```

### 2. Зарегистрировать в registry.py

```python
# В methods/core/registry.py, в _register_builtin_methods():
from ..my_new.method import MyNewCVMethod
register_method(MyNewCVMethod())
```

### Что произойдёт автоматически

- ✅ Метод появится в `mode_box` UI
- ✅ `MethodParamsEditor` построит UI параметров из `get_params_schema()`
- ✅ Метод доступен как шаг pipeline через `step_type`
- ✅ `StepDefinition` сгенерируется через `get_step_definition()`
- ✅ `auto_tune` найдёт метод через `get_method_by_step_type()`
- ✅ Параметры сохранятся/загрузятся через `params_store`
