# Short rules for writing scripts compatible with Automation Manager

## 1. General requirements

- The script must be a Python file (`.py`). The manager runs it from the script's own folder
  with the Python selected for scripts (the `script.runtime` component):
  - `python -u your_script.py`
- This Python needs the packages `numpy`, `pillow`, `opencv-python` and `pyautogui`.
  The manager adds the Screph folder to `PYTHONPATH`, so the script can import `automation_runtime`.
- Output must reach the manager without delay. The `-u` option turns buffering off; use
  `flush=True` for important messages so that this also works when another program starts the script.
- The script exchanges data with the manager through:
  - `AM_*` environment variables;
  - the control file with the stop request (section 2);
  - lines in stdout that start with `EVT ` (section 3).

## 2. Parameters from the GUI and stopping

The manager passes parameters as environment variables:

- `AM_THRESHOLD` – confidence threshold (float)
- `AM_TIMEOUT` – wait timeout (seconds, float)
- `AM_INTERVAL` – check interval (seconds, float)
- `AM_SPEED_FACTOR` – playback speed of a video recording (float); it does not change during a run
- `AM_ACTUATION_MODE` – the "Impact on input:" setting: `disabled`, `record` or `live`.
  With `disabled`, which is the default in the window, the first input action
  of `automation_runtime` stops with an error
- `AM_GUI_OUTPUT_DIR` – folder for the images of this run

Recommended way to read the search parameters in a script:

```python
import os

threshold = float(os.getenv("AM_THRESHOLD", "0.98"))
timeout = float(os.getenv("AM_TIMEOUT", "30"))
interval = float(os.getenv("AM_INTERVAL", "0.5"))
```

`get_am_parameters()` from `automation_runtime` returns the same three values.

When the user clicks "Stop", the manager writes `"stop_requested": true` to a JSON file.
The path to the file is in `AM_CONTROL_FILE`. The script has about 1.5 seconds to finish.
After that the manager forcibly terminates it together with its child processes.
Do not start detached processes: the manager cannot stop them.

`GuiBotController` from `automation_runtime` checks the stop request itself. In a script without it,
call this function between steps and finish the script when it returns `True`:

```python
import json
import os
from pathlib import Path

def stop_requested():
    control_path = os.getenv("AM_CONTROL_FILE")
    if not control_path:
        return False
    try:
        data = json.loads(Path(control_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return data.get("stop_requested") is True
```

The manager does not support pausing a script: `AM_PAUSED` is always `0`, and `paused` in the
control file is always `false`.

## 3. `EVT` events for exchange with the GUI

- Any line without the `EVT ` prefix is treated as an ordinary log.
- Special events must have the format:
  - `EVT {json}`
- The JSON document must be a valid object on one line.
- The manager rejects an event with invalid JSON, an unknown type or a size over 32,768 bytes
  and writes the reason to the log. It accepts at most 5,000 events per run.

Supported event types:

### 3.1. Updating the screenshot

- Format:

  ```text
  EVT {"type": "screen", "path": "screen.png", "description": "Screen after the click"}
  ```

- Fields:
  - `type`: `"screen"`
  - `path`: path to the image file (relative to the script directory or absolute)
  - `description`: short description (optional)
  - `origin`: `[left, top]`, the screen point of the first pixel of the image (optional,
    `[0, 0]` by default). Boxes come in screen coordinates and are drawn from this point
- The manager:
  - loads the image
  - shows it in the "Screen" panel
  - remembers it as the "last screen" for drawing boxes.

### 3.2. Updating the template

- Format:

  ```text
  EVT {"type": "template", "path": "template.png", "description": "Button template"}
  ```

- Fields:
  - `type`: `"template"`
  - `path`: path to the image file (same as for `screen`)
  - `description`: description (optional)
- The manager displays the image in the "Template" panel.

### 3.3. Match detection (match)

- Format:

  ```text
  EVT {"type": "match", "confidence": 0.87, "x": 100, "y": 200, "w": 80, "h": 40}
  ```

- Fields:
  - `type`: `"match"`
  - `confidence`: match confidence (0.0–1.0); omit it if it was not measured, as in a text search
  - `x`, `y`: coordinates of the top left corner of the rectangle, in pixels of the last screenshot
  - `w`, `h`: width and height of the rectangle, greater than zero
- Requirement:
  - send at least one `screen` before a `match` in the same run, so that the manager knows which
    image to draw the box on. Without it the manager only adds an entry to the log.
- The manager:
  - draws a green rectangle on the last screenshot
  - labels it with the confidence percentage if `confidence` is set
  - shows the result in the "Screen" panel
  - adds an entry to the log.

### 3.4. Execution progress

- Format:

  ```text
  EVT {"type": "progress", "current": 5, "total": 10, "label": "Step 5/10"}
  ```

- Fields:
  - `type`: `"progress"`
  - `current`: current progress value (int), from 0 to `total`
  - `total`: maximum value (int)
  - `label`: text description of the current step (optional)
- The manager:
  - sets the progress bar to `current / total * 100`; if `total` is 0, the bar does not change
  - if `label` is present, displays the text in the status line.

### 3.5. Logical action (step)

- Format:

  ```text
  EVT {"type": "step", "message": "Looking for the start button"}
  ```

- Fields:
  - `type`: `"step"`
  - `message`: short description of the action
- The manager adds a line with `message` to the "Script actions" list. The list keeps the last
  500 lines. Screenshots and progress do not change.

### 3.6. Text search (text_search)

- Format:

  ```text
  EVT {"type": "text_search", "text": "Text to find", "description": "Text search"}
  ```

- Fields:
  - `type`: `"text_search"`
  - `text`: the text to find
  - `description`: description of the operation (optional), shown as a tooltip
- The manager:
  - switches the "Template" panel to text display mode
  - shows the text being searched for in a text field
  - changes the panel title to "Text search".
- The next `template` event switches the panel back to the image.

> **Note:** Functions from `automation_runtime` send events automatically:
>
> - the image functions (`find_image_on_screen`, `wait_for_image_on_screen`, `click_image_on_screen`,
>   `move_to_image_on_screen`) send `template`;
> - the text functions with the same names (`find_text_on_screen` and others) send `text_search`;
> - `wait_and_click_image` and `wait_and_click_text` also send `step`, `progress`, `screen` and `match`;
> - when a recording ends or cannot be read, the library sends `source_status`, and the manager
>   writes it to the log. A script does not need to send this event.
>
> For the other steps, see section 8.4 of the
> [user guide](../docs/automation_runtime_user_guide.md).

## 4. Helper functions for sending events

If the script uses `automation_runtime`, import the ready-made functions:

```python
from automation_runtime import (
    emit_match,
    emit_progress,
    emit_screen,
    emit_step,
    emit_template,
)
```

- Do not print your own `EVT` lines in such a script. The library numbers its events. A line printed
  by hand shifts the numbering, and the manager rejects the next library event.
- Save images for `emit_screen` in the `AM_GUI_OUTPUT_DIR` folder: the manager rejects files outside
  the folder of the run. For `emit_template`, the script folder is also allowed.
- The default captions are in Russian. Pass your own text in `desc`.

If the script does not use `automation_runtime`, add these functions to it:

```python
import json

def emit_screen(path, desc="Screen"):
    print("EVT " + json.dumps({
        "type": "screen",
        "path": str(path),
        "description": desc,
    }), flush=True)

def emit_template(path, desc="Template"):
    print("EVT " + json.dumps({
        "type": "template",
        "path": str(path),
        "description": desc,
    }), flush=True)

def emit_match(confidence, x, y, w, h):
    event = {
        "type": "match",
        "x": int(x),
        "y": int(y),
        "w": int(w),
        "h": int(h),
    }
    if confidence is not None:
        event["confidence"] = float(confidence)
    print("EVT " + json.dumps(event), flush=True)
```

## 5. Finishing and errors

- If a script exits with code `0`, the manager considers the run successful and shows "Finished".
- With any non-zero code the manager shows "Error".
- After the "Stop" button the manager shows "Stopped", whatever the exit code is.
- The log contains everything the script printed to stdout and stderr, including the error traceback.
- Recommended:
  - use `try/except` in key places
  - print clear error messages
  - if the script cannot continue, exit with a non-zero code, for example `sys.exit(1)`. If the error
    is caught and the script exits with code `0`, the manager considers the run successful.
