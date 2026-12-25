# OmniParser — Documentation

> **Version:** 1.0  
> **Updated:** 2026-02-03

## Overview

The OmniParser operation finds user interface elements on a screenshot with the
OmniParser V2 models from Microsoft. For each element it returns:

- a bounding rectangle, a class name and a confidence value;
- a text description, if captioning is on;
- a flag that shows whether the element is interactive.

The models run locally. Download them once before the first run.

---

## Usage

### 1. Download the models

1. In the main Screph window, open **"Computer vision settings"** and select the
   **"OmniParser"** tab.
2. In the **"OmniParser models"** table, select `Icon Detect` and
   `Icon Caption (Florence)`. The second model is needed only for captioning.
3. Click **"Download selected"**. Both models take about 550 MB.
4. Wait until the **"Status"** column shows **"Loaded"** for each model.

The same tab has these controls:

- **"Models directory"** changes the storage folder;
- **"Use GPU"** turns on CUDA. It is off by default. If CUDA is unavailable, the models
  run on the CPU;
- **"Check SHA"** compares the files of the selected models with the pinned SHA-256 values;
- **"Delete"** removes the selected models from disk.

### 2. Run the operation

OmniParser is available in the General and GUI automation program modes.

1. Select an area (ROI) on the Canvas, or turn on **"Full image"**.
2. In the **"Image workspace"** panel, open the **"Computer vision"** tab and choose the
   **"OmniParser"** operation.
3. Set the parameters:

   | Parameter | Default | Effect |
   |-----------|---------|--------|
   | **Confidence** | 0.3 | Minimum detection confidence, from 0.1 to 0.9 |
   | **Captioning** | on | Generates a text description of each element |
   | **Interactable only** | off | Drops elements that are not interactive |

4. Click **"Run and save"**. The result contains the rectangle and the label of each
   element.

### 3. Call it from Python

```python
from vision.cv_algorithms.omniparser import run_omniparser
import cv2

# Load the image (BGR)
img = cv2.imread("screenshot.png")

# Run detection
elements = run_omniparser(
    roi_img=img,
    confidence=0.3,          # Confidence threshold
    enable_captioning=True,  # Generate descriptions
    interactable_only=False, # All elements
)

# Process the results
for elem in elements:
    print(f"Label: {elem.label}")
    print(f"Class: {elem.class_name}")
    print(f"Confidence: {elem.confidence:.1%}")
    print(f"BBox: {elem.bbox}")
    print(f"Interactable: {elem.interactable}")
    print("---")
```

Without `settings_manager`, the function takes the models from the default folder and
runs on the CPU. Pass `device="cuda"` to use the GPU. Pass `icon_detect_path` and
`icon_caption_path` to use models from other folders.

---

## Errors and Solutions

If a run started with **"Run and save"** fails, Screph shows the warning
**"No CV result was produced"** with the error text. For a missing model or library, the
warning also has a button that opens the settings page you need. A chain or a graph shows
the warning without this button.

| Error | Solution |
|-------|----------|
| The `icon_detect` model is not found (the message is in Russian in every interface language) | Click **"Open settings"** and download `Icon Detect` |
| `OmniParser captioning is enabled but its model is missing` | Click **"Open settings"** and download `Icon Caption (Florence)`, or turn off **Captioning** |
| `No module named 'ultralytics'`, `No module named 'transformers'` or another library error | Click **"Open ML dependencies"**. On the **"Components and environments"** page, check `ml.runtime` and install or repair it from the pinned offline pack |
| The model status is **"Error"** | A file is empty or its SHA-256 does not match. The tooltip names the file. Download the model again |
| `CUDA out of memory` | Turn off **Captioning**, select a smaller area, or turn off **"Use GPU"**. OmniParser does not switch to the CPU after this error |

OmniParser runs inside the Screph process. When you run Screph from source, the libraries
must be installed in the Python environment that starts it. `requirements.txt` does not
include `transformers`, which captioning needs.

### Slow operation

- The first run is slower because the models are loaded into memory.
- Captioning processes elements one at a time. Turn it off if you need only rectangles.
- Turn on **"Use GPU"** if the computer has an NVIDIA GPU with CUDA.

---

## Detection Result

`run_omniparser()` returns a list of `UIElement` objects sorted by descending confidence:

```python
@dataclass
class UIElement:
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2) in pixels of the input image
    label: str                        # Description, or the class name without captioning
    confidence: float                 # 0.0-1.0
    class_id: int                     # Class ID
    class_name: str                   # Class name
    interactable: bool                # Interactive element?
```

`class_name` comes from the `icon_detect` model file; Screph adds no classes of its own.
`interactable` is derived from this name. It is `True` for `button`, `icon`, `input`,
`checkbox`, `radio`, `link`, `dropdown`, `slider` and `toggle`, and `False` for any other
class.

The operation in the "Computer vision" tab returns the same data as metrics:

```python
extra_data = {
    'count': 3,                       # Number of elements found
    'labels': ['Submit', 'Username', 'Cancel'],
    'confidences': [0.95, 0.92, 0.87],
    'bboxes': [(10, 20, 100, 50), ...],
    'elements': [...]                 # Full element data as dictionaries
}
```

After a failed run, the metrics contain `error` with the error text and `count` equal to 0.

---

## Available Models

| Model | Size | RAM | Description |
|--------|--------|-----|----------|
| `icon_detect` | ~50 MB | ~500 MB | YOLO-based UI detection |
| `icon_caption` | ~500 MB | ~2 GB | Florence model for captions |

Sizes are approximate; RAM usage depends on the image and the device.

The `icon_caption` folder combines files from two repositories. The configuration and the
weights come from OmniParser V2. The implementation, the preprocessor configuration and
the tokenizer come from
[`microsoft/Florence-2-base-ft`](https://huggingface.co/microsoft/Florence-2-base-ft/tree/f6c1a25888ffc1d945ee8a1a77ac833c7303d46e).
`vision/model_artifacts_manifest.json` pins the revision of each repository and the
SHA-256 of each file.

OmniParser V1.5 with BLIP2 is not supported because there is no loader for it. Files of
that version that are already on disk are not deleted.

### Loading the Florence model

The local loader (`vision/omniparser/local_florence.py`) creates an isolated Python
package from the three implementation files. It uses explicit Florence, CLIP and Bart
classes and does not follow the remote `auto_map` links from the upstream config. The
package lives until the model is cleared or replaced; an import error removes the partial
package. This loader also keeps the FlashAttention import optional: the Transformers
4.41.2 dependency scanner wrongly treats it as mandatory.

Captioning passes the `<CAPTION>` task, as in the
[Microsoft OmniParser utility](https://github.com/microsoft/OmniParser/blob/master/util/utils.py).

As of 9 September 2026, the artifact closure, isolated local imports and loader contracts
have been checked; installing Transformers/weights and real caption inference were not
performed in this audit.

---

## Model Storage

By default, models are saved in:

```
ScrephData/ml_models/omniparser/
├── icon_detect/
│   ├── train_args.yaml
│   ├── model.yaml
│   └── model.pt
└── icon_caption/
    ├── config.json
    ├── generation_config.json
    ├── model.safetensors
    ├── configuration_florence2.py
    ├── modeling_florence2.py
    ├── processing_florence2.py
    ├── preprocessor_config.json
    └── tokenizer.json
```

A model is ready when all its files are present and not empty.

The downloader collects the files in a separate temporary folder and checks the SHA-256 of
each one. Only then does it replace the model folder:

- after a download error, a failed check or a cancellation, the old folder stays in place;
- if the replacement fails, the manager restores the previous folder;
- a download counts as successful only by its own result, even if old files are present;
- cancellation is checked before and after each Hugging Face call and before the
  replacement. A file transfer that has already started is not interrupted;
- the interface receives the final result after the download thread exits.

The file check confirms integrity. It does not prove that captioning works with these files.

---

## Model Caching

Models stay in memory after the first load:

```python
# First call — model loading (~5-10 s)
elements1 = run_omniparser(img, confidence=0.3)

# Second call — from cache (~0.5 s)
elements2 = run_omniparser(img, confidence=0.5)

# Clear the cache (free memory)
from vision.cv_algorithms.omniparser import clear_omniparser_cache
clear_omniparser_cache()
```

The cache keeps one detection model and one caption model. A model is loaded again if its
path, its files (size or modification time) or the device changes. Runs and cache clearing
are executed one at a time.

---

## Architecture

```
Downloading models
  OmniParser tab in the settings
    → OmniParserBatchDownloader    background download from Hugging Face
    → OmniParserModelManager       checks, replaces and deletes model folders

Running the operation
  "Computer vision" tab
    → background job               the interface stays responsive
    → OmniParserCVMethod           operation parameters, preview and errors
    → run_omniparser_method()      contours, mask and metrics
    → run_omniparser()             detection, filtering and captions
```

The input is a NumPy image in BGR order. For captioning, each element is cropped and
converted to RGB, and floating-point tensors are cast to the model dtype. Both models use
the same `device`. If captioning is requested and fails, the whole run fails; class names
are not substituted for the missing descriptions.

## Implementation Files

| File | Description |
|------|----------|
| `vision/cv_algorithms/omniparser.py` | `run_omniparser()`, model loading and cache |
| `vision/omniparser/models_registry.py` | Registry of V2 models and their files |
| `vision/omniparser/model_manager.py` | Model folders: paths, status, replacement, deletion |
| `vision/omniparser/download_worker.py` | Download from Hugging Face through the shared `QtJobController` |
| `vision/omniparser/local_florence.py` | Isolated loading of the Florence implementation |
| `gui/cv_settings_tabs/omniparser_models_tab.py` | OmniParser settings tab |
| `screen_selector/cv/methods/omniparser/method.py` | `OmniParserCVMethod` class and error actions |
| `screen_selector/cv/methods/omniparser/runner.py` | Running and converting results |
| `screen_selector/cv/async_ops/processing.py` | Background execution of operations |
| `screen_selector/cv/processing/algorithms_runner.py` | Shared entry point for operations |
| `screen_selector/cv/panel/apply_handler.py` | Showing results and warnings |
| `screen_selector/cv/panel/help.py` | Operation help |

---

## Dependencies

| Package | Purpose |
|---------|---------|
| `ultralytics` | Runs `icon_detect` |
| `transformers`, `einops`, `Pillow` | Run `icon_caption` |
| `torch` | Model backend |
| `huggingface_hub` | Downloads the models |
| `numpy`, `opencv-python` | Image data |
| `PySide6` | Settings tab, downloads and the operation interface |

Versions for a run from source are set in `requirements/base.txt` and
`requirements/cv.txt`. Versions for the managed `ml.runtime` environment are set in
`requirements/runtime/dependencies/source/ml.runtime.in` and locked with hashes in
`requirements/runtime/dependencies/ml.runtime.lock.txt`. An offline pack built with a
different lock file is rejected and must be rebuilt.

---

## Licenses

| Component | License |
|-----------|----------|
| icon_detect (YOLO) | **AGPL-3.0** |
| icon_caption (Florence) | MIT |
| OmniParser (overall) | MIT |

> [!WARNING]
> The **AGPL license** of the `icon_detect` component requires disclosing the source code
> when distributing modified versions.

---

## Links

- [OmniParser GitHub](https://github.com/microsoft/OmniParser)
- [OmniParser V2 Blog](https://microsoft.github.io/OmniParser/)
- [OmniParser V2 models](https://huggingface.co/microsoft/OmniParser-v2.0)
- [Florence model](https://huggingface.co/microsoft/Florence-2-base-ft)

---

## Changelog

### v1.0 (2026-02-03)
- Initial implementation of the OmniParser integration
- Model management module (`vision/omniparser/`)
- Detection algorithm (`vision/cv_algorithms/omniparser.py`)
- UI method for the processing panel
- Asynchronous model downloading from HuggingFace
- Captioning support through Florence
- Filtering by interactivity
