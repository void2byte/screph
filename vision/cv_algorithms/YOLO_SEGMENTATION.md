# YOLO Segmentation — Documentation

> **Version:** 1.1  
> **Updated:** 2025-12-22

## Overview

YOLO segmentation finds objects in an image and builds a mask, contours and an object
record for each of them. It runs local Ultralytics models: YOLOv8-seg, YOLO11-seg, FastSAM
or your own `.pt` file.

In the processing panel this is the **Segmentation (YOLO)** operation; its internal name is
`Seg-YOLO`. In Python code, call `run_yolo_segmentation`.

The YOLOv8-seg and YOLO11-seg models from the catalog recognize the 80 COCO classes (person,
car, dog, cat, chair and others). FastSAM segments arbitrary objects. The classes of your
own model depend on its training.

### Input contract

- `run_yolo_segmentation` passes the NumPy image array to Ultralytics in **BGR** channel
  order, as in OpenCV. This applies to YOLO and FastSAM. Do not convert the image to RGB
  first: the model would receive wrong colors.
- The model must be an existing local file. If the file is missing, the function returns an
  error and does not start a download.
- Custom classes (`custom_classes`) require a model with the `set_classes` method. If the
  model has no such method or the call fails, the function returns an error. A request without
  custom classes uses the original classes of the model.
- FastSAM works without a text prompt. With `custom_classes` it returns an error, because the
  required CLIP model is not configured. An unfiltered mask is not returned in this case.

### Result contract (2026-10-13)

The function returns a mask and a dictionary. The dictionary contains metrics,
`instance_contours` and `detections`, a list of records for the selected objects.

- Each record contains `id=yolo:<ordinal>`, `class_id`, `label`, `score` (0–1), `bbox` and
  `bbox_format=xyxy`. Coordinates are in input image pixels. The `id` is valid only within
  this result.
- The mask and the records always describe the same objects chosen by the selection strategy.
- If the model finds nothing, the mask is empty and `detections=[]`.
- A mismatch in the number of masks, boxes and scores, boxes without masks, and non-finite
  numbers are errors.

The operation passes the records to `CVResult.detections` both in a single run and in a
chain. It does not duplicate them in the metrics.

---

## Architecture

```
"YOLO models" page (gui/yolo_models_tab.py)
    │  downloads models, saves the yolo.* settings
    ▼
Models directory and settings.json
    │
    ▼
YoloSegCVMethod (screen_selector/cv/methods/seg_yolo/method.py)
    │  adds the operation parameters, resolves the model path and device
    ▼
run_yolo_segmentation (vision/cv_algorithms/segmentation.py)
    │  loads the model or takes it from the cache, runs prediction
    ▼
segmentation_instances (vision/cv_algorithms/yolo_instances.py)
    │  applies the selection strategy, builds the mask, contours and records
    ▼
CVResult → processing panel
```

The processing panel runs the operation in a background thread. The result and error
messages are shown on the GUI thread.

---

## Implementation Files

| File | Description |
|------|----------|
| `gui/yolo_models_tab.py` | "YOLO models" page in the main window |
| `gui/yolo_settings_view_model.py` | Loading and saving the settings of this page |
| `vision/yolo/` | Model catalog, storage and downloading |
| `vision/model_settings_access.py` | Reading the `yolo.*` settings, resolving the model path |
| `vision/cv_algorithms/yolo_config.py` | Choosing the device when the caller does not pass it |
| `vision/cv_algorithms/segmentation.py` | `run_yolo_segmentation()`, `clear_yolo_cache()` |
| `vision/cv_algorithms/yolo_instances.py` | Converting the model output to a mask, contours and records |
| `screen_selector/cv/methods/seg_yolo/method.py` | The operation: parameters, run, error actions |
| `screen_selector/cv/async_ops/processing.py` | Background run of an operation |
| `screen_selector/cv/panel/apply_handler.py` | Showing the result and errors in the panel |
| `screen_selector/cv/panel/help.py` | Operation help |

`vision/vision_modules/recognition/` contains a separate object detector
(`yolo_detector.py`) and a YOLOv5 download script (`download_yolo.py`). Segmentation does
not use them.

---

## Usage

### 1. Prepare a Model (Main window → YOLO models)

1. Open the main window and go to the **"YOLO models"** page.
2. To compute on the graphics card, turn on **"Use GPU"**. It is off by default. If CUDA is
   unavailable, the CPU is used.
3. In the model list, select a row of type `segment`, for example `yolov8n-seg`.
4. Click the download button with the **"Load selected"** tooltip. The program downloads the
   file, checks its SHA-256 and changes the status to **"Loaded"**.
5. Under **"Active models"**, choose this model in the **"Segmentation"** field.

Settings are saved as soon as you change them. To add your own `.pt` file, click
**"Import custom model"** on the same page and choose the `segment` type.

### 2. Run in the Processing Panel

1. Select an area on the Canvas or turn on **"Full image"**.
2. In the **"Operation"** list, choose **Segmentation (YOLO)**.
3. Set the values in the **"Step parameters"** block.
4. Click **"Run and save"**.

The panel shows the mask, the number of objects, class names and the number of contours.
After processing the full image, you can click an object to cut it out.

| Parameter | Default | Purpose |
|-----------|---------|---------|
| **Model** | `yolov8n-seg.pt` | File name in the models directory, with the `.pt` extension, or a full path |
| **Confidence** | 0.5 | Minimum object score, from 0 to 1 |
| **Pick strategy** | `all` | Which objects to keep: `all`, `center` or `largest` |
| **Classes (comma-separated)** | empty | Custom classes; only for models with `set_classes` |

The operation also has morphology, contour filters and output views. Morphology changes the
mask. Contour filters change only the list of contours: the object records stay the same.

If **Model** is empty or contains `yolov8n-seg.pt`, the operation uses the active
segmentation model from the "YOLO models" page. If no active model is chosen, it uses
`yolov8n-seg.pt`.

### 3. Programmatic Use

```python
import cv2

from vision.cv_algorithms.segmentation import run_yolo_segmentation
from vision.yolo import YoloModelManager

# Load the image in BGR order
img = cv2.imread("image.jpg")

# Path in the default models directory; the model must already be downloaded
model_path = YoloModelManager().resolve_model_path("yolov8n-seg")

mask, metrics = run_yolo_segmentation(
    roi_img=img,
    model_path=str(model_path),
    confidence=0.5,
    pick_strategy="all",  # 'all', 'center', 'largest'
    device="cpu",  # or 'cuda'
)

if "error" in metrics:
    print(f"Error: {metrics['error']}")
else:
    print(f"Objects found: {metrics['objects']}")
    print(f"Classes: {metrics['class_names']}")
    cv2.imwrite("mask.png", mask)
```

- `model_path` with a bare file name is resolved from the current working directory. Only the
  operation in the panel looks for it in the models directory.
- `device=None` selects the device from the settings of the passed `settings_manager`. Without
  a settings manager, the CPU is used.
- `class_filter` takes a list of class IDs. It does not apply to FastSAM or together with
  `custom_classes`.

---

## Available Models

The table lists the segmentation models from the catalog on the "YOLO models" page. The
values are those shown in the program.

| Model | File size | Parameters | Speed category | mAP@0.5 |
|--------|--------|----------|---------|--------------|
| `yolov8n-seg` | 6.9 MB | 3.4M | Fastest | 36.7 |
| `yolov8s-seg` | 23.8 MB | 11.8M | Fast | 44.6 |
| `yolov8m-seg` | 54.8 MB | 27.3M | Balanced | 49.9 |
| `yolov8l-seg` | 91.9 MB | 46.0M | Accurate | 52.3 |
| `yolov8x-seg` | 143.3 MB | 71.8M | Most Accurate | 53.4 |
| `yolo11n-seg` | 5.9 MB | 2.9M | Fastest | 38.9 |
| `yolo11s-seg` | 19.8 MB | 10.1M | Fast | 46.6 |
| `yolo11m-seg` | 41.6 MB | 22.0M | Balanced | 51.5 |
| `FastSAM-s` | 23.8 MB | 11.8M | Fast | 45.0 |
| `FastSAM-x` | 138.0 MB | 68.0M | Most Accurate | 55.0 |

**Recommendation:** start with `yolov8n-seg` for quick testing.

---

## Object Selection Strategies

### `all` — All Objects
Combines the masks of all found objects into one.
Suitable for scenes with several objects of the same type.

### `center` — Closest to the Center
Selects the object whose bounding box center is closest to the center of the image.
Suitable when the main object is in the middle of the frame.

### `largest` — The Largest
Selects the object with the largest bounding box area.
Suitable for scenes with one dominant object.

---

## Result Metrics

`run_yolo_segmentation` returns this dictionary as the second value:

```python
metrics = {
    'objects': 3,                      # Number of selected objects
    'classes': 2,                      # Number of unique classes among them
    'class_names': ['person', 'car'],  # Class names, ordered by class ID
    'instance_contours': [...],        # Object contours
    'detections': [...],               # Object records
    # Only on error:
    'error': 'error description'
}
```

The operation in the panel removes `instance_contours` and `detections` from the metrics and
adds `contours_count`, the number of contours after filtering.

---

## Model Caching

One model is kept in memory. A repeated call with the same parameters does not load it again:

```python
# First call — model loading (~2-5 s)
mask1, _ = run_yolo_segmentation(img, model_path=str(model_path), device="cuda")

# Second call — from cache (~0.1 s)
mask2, _ = run_yolo_segmentation(img, model_path=str(model_path), device="cuda")

# Clear the cache (free memory)
from vision.cv_algorithms.segmentation import clear_yolo_cache
clear_yolo_cache()
```

The cache key consists of the file path, modification time and size, the device and the custom
classes. If any of them changes, the previous model is removed from the cache and the new one is
loaded. Loading and prediction run one at a time, even when called from several threads.

---

## Settings

The settings are stored in the `yolo` section of `settings_modules/settings.json` in the
Screph data folder. On Windows this is the `ScrephData` folder. Change them on the
"YOLO models" page.

| Setting | Default | Purpose |
|---------|---------|---------|
| `use_gpu` | `false` | Use CUDA if it is available |
| `models_dir` | `ml_models/yolo` in the data folder | Models directory |
| `active_segment_model` | empty | Active segmentation model |

The `autoload`, `confidence_threshold`, `nms_threshold` and `max_detections` settings do not
affect segmentation. Set the confidence threshold in the operation parameters.

---

## Dependencies

The operation needs `ultralytics`, `torch`, `opencv-python`, `numpy` and `PySide6`. GPU
computation needs a PyTorch build with CUDA. Exact versions are pinned in the files of the
`requirements/` folder.

---

## Possible Errors and Solutions

If a single operation started with **"Run and save"** fails, the **"No CV result was
produced"** dialog shows the error text. For the first two errors below, the dialog has a
button that opens the required page. In a chain or graph there is no such button. Automatic
recalculation shows the error only in the panel.

### `Model file not found: ...`
The model file does not exist at the specified path. Click **"Open YOLO settings"**, download
the model and make it active. If you use your own file, check the path in the **Model** field.

### `ultralytics not installed`
Click **"Open ML dependencies"**. On the **"Components and environments"** page, check the
`ml.runtime` component and click **"Install/repair locally"**. Do not install the package into
the system Python.

### `CUDA out of memory`
- Reduce the image or select a smaller area.
- Use a smaller model, for example `yolov8n-seg`.
- Turn off **"Use GPU"** or pass `device="cpu"` in code.

### `The selected YOLO model does not support custom classes`
Clear the **Classes** field or choose a model with `set_classes` support.

### `FastSAM text prompts require a managed CLIP model...`
Clear the **Classes** field: FastSAM works only without a text prompt.

---

## Links

- [Ultralytics YOLOv8 Docs](https://docs.ultralytics.com/tasks/segment/)
- [COCO Dataset Classes](https://docs.ultralytics.com/datasets/detect/coco/)
- [PyTorch CUDA Setup](https://pytorch.org/get-started/locally/)

---

## Changelog

### v1.1 (2025-12-22)
- Added a dialog with navigation to model downloading on error
- Improved error handling in `run_yolo_segmentation()`
- Added the `_open_yolo_models_tab()` function for automatic navigation
- Added the `yolo_group` group to `_update_visible_groups_for_mode()`
- Model caching takes the device into account (device)
- Updated the help in `help.py`

### v1.0 (2025-12-22)
- Initial implementation of YOLO Segmentation
- Integration into the processing panel
- Three object selection strategies
- GPU/CPU support
