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

Each line starts with `EVT ` followed by a single version 1 JSON object.
For example, if the manager assigned session `s1` and run `r1`:

```text
EVT {"version":1,"session_id":"s1","run_id":"r1","seq":1,"type":"gui.step","payload":{"message":"Searching"}}
```

Read `session_id` and `run_id` from `AM_GUI_SESSION_ID` and `AM_GUI_RUN_ID`.
Start `seq` at 1 and increment it across all events in the run. The manager rejects
duplicate or lower numbers and mismatched IDs. A gap produces a warning.
The limit is 5,000 events per run and 32,768 UTF-8 bytes per JSON object.

| `type` | Fields in `payload` and result |
|---|---|
| `gui.screen` | `path` to a screenshot inside the run folder, optional `description` and `origin` (screen coordinates of the first pixel, default `[0, 0]`). Save screenshots in `AM_GUI_OUTPUT_DIR`. |
| `gui.template` | Template `path` and optional `description`. The script folder is also allowed. The manager resolves relative paths from the script folder. |
| `gui.match` | Screen coordinates `x` and `y`, positive `w` and `h`, optional `confidence` from 0 to 1. The manager subtracts `origin` when drawing. A rejected screenshot prevents matches from appearing on the previous image. |
| `gui.progress` | Integers `0 <= current <= total` and optional `label`. |
| `gui.step` | `message` for the action list. |
| `gui.text_search` | Search `text` and optional `description` for the template panel. |
| `gui.source_status` | The library reports the end of a recording or a read error. |

> Inside `with bot:`, pass the project controller as the first argument, as in
> `wait_for_image_on_screen(bot, "3", timeout=5.0)`.
> Automation Manager receives the events automatically.
>
> - `find_image_on_screen`, `wait_for_image_on_screen`, `click_image_on_screen`
>   and `move_to_image_on_screen` send `gui.template` when the template has a file path.
> - `find_text_on_screen`, `wait_for_text_on_screen`, `click_text_on_screen`
>   and `move_to_text_on_screen` send `gui.text_search`.
> - `wait_and_click_image` and `wait_and_click_text` also send `gui.step`, `gui.progress`, `gui.screen` and `gui.match`;
> - when a recording ends or cannot be read, the library sends `gui.source_status`, and the manager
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

A script launched by the manager without `automation_runtime` can use one sender.
This example assumes the script saved a screenshot of the left monitor as
`screen.png`. If the file is absent, only the step and progress are sent.

```python
import json
import os
from itertools import count
from pathlib import Path

sequence = count(1)

def emit(kind, **payload):
    event = {
        "version": 1,
        "session_id": os.environ["AM_GUI_SESSION_ID"],
        "run_id": os.environ["AM_GUI_RUN_ID"],
        "seq": next(sequence),
        "type": kind,
        "payload": payload,
    }
    print("EVT " + json.dumps(event, allow_nan=False), flush=True)

emit("gui.step", message="Checking the screen")
screen = Path(os.environ["AM_GUI_OUTPUT_DIR"]) / "screen.png"
if screen.is_file():
    emit("gui.screen", path=str(screen), origin=[-1920, 0])
    emit("gui.match", x=-1820, y=200, w=80, h=40, confidence=0.87)
emit("gui.progress", current=1, total=1)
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
