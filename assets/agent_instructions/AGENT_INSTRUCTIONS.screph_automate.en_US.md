# Coding instructions: Screph Automate

## Task and files

Create the application program from the user's task, markup and visual evidence.
Start with the supplied instructions and data JSON (or selected
`agent_document_projection`). Other files stay on disk: read them as needed.
The root result JSON is a descriptor. Its `source_project_ref` is the path of the
canonical project file, relative to the descriptor's folder. `automation_runtime`
functions accept either file and always read the canonical one. Use delivered
paths, not guessed filenames or a Screph source checkout.

## Interpret the project

- `description_human` expresses user intent. For visual recognition, inspect
  the actual source image and relevant region/mask. A drawn box supplies an ROI
  or example, not a successful detector. Respect source/frame identity and
  coordinate mappings; do not mix screenshot, ROI and screen coordinates.
- Dataset samples are training examples. A dataset relation refers to a source
  of future models; it does not turn a sample or an untrained dataset into a model.
- A configured processing operation may not have run yet. Preview, applied workflow
  and saved output are different states. Resolve `cv_run_id` through its result
  manifest when reproducing a saved calculation.

| Contract, when relevant | Integration rule |
| --- | --- |
| `cv_delivery.mode`, `cv_code_delivery_index` | In `code` mode import the supplied entrypoint and dependencies; do not rewrite it from parameters. Read the public API of the subjects used by the task. Complete helpers are delivered for execution; read their internals only for diagnosis or changes. In `parameters` mode implement the declared recipe. |
| Image/mask artifact refs | A `.image.json` (`screph.image-view.v1`) may describe source + ROI + alpha. Use the delivered reader or a loader from `automation_runtime`; never pass the descriptor to `cv2.imread`. Preserve channel order, mask and coordinate mapping. |
| `ml_model_deployment_index` | Use the active promoted deployment, preprocessing, output mapping, uncertainty policy and hashes. Missing weights/runtime block that integration; do not substitute a sample, another model or a fabricated result. |
| `python_environment_contract` / `ENVIRONMENT.md` | Use its interpreter and dependency workflow. Do not import the Screph GUI or add self-install commands to the program. |

## Changes and evidence

Follow the task's `write_policy`; preserve user edits and immutable handoff,
canonical inputs and CV archives. A selection staged with the task supplements
saved data. Run applicable `verification` checks and report changed files, actual
results and remaining blockers. Recognition checks should cover shifted and absent
targets, not just the annotated image. Saving/generating code does not execute it.

## Selected runtime: Screph Automate

Use the installed `automation_runtime` facade. The application program performs
recognition, decisions and input; the coding agent prepares that program.
The user chooses the backend/device in Input Emulation settings. Do not build
an InputConfig, switch backend or use a hidden DLL/WinAPI fallback.
Unavailable hardware blocks live input, not code preparation.

Each `load_project` returns `(bot, elements)` with its own controller.
Close it using `with bot:`. `load_project_elements` returns only
the elements. Both take the absolute path of the project file. In the generated
root `main.py`, `PROJECT_PATH` points to the descriptor next to it, which is
enough. Open `open_project_window_binding` once at program start and keep it open for the whole run. For a window project the user
picks the window; other projects get `None`.

`GuiElement.area` is `(x, y, width, height)` in global physical screen
coordinates: do not pass the raw JSON `bounding_box` to input or add the window
offset again. Image/OCR tasks act on a fresh match, not the saved example
coordinates.

```python
from automation_runtime import (
    get_am_parameters, load_project, open_project_window_binding,
    wait_for_image_on_screen,
)

def run(project_path, element_id):
    with open_project_window_binding(project_path) as window_binding:
        bot, _ = load_project(project_path, window_binding=window_binding)
        with bot:
            threshold, timeout, interval = get_am_parameters()
            match = wait_for_image_on_screen(
                bot, element_id, threshold=threshold, timeout=timeout, interval=interval)
            if match is None:
                raise TimeoutError(element_id)
            bot.click_bbox(match)
```

The template name is `GuiElement.id`. Image and text searches return
`(left, top, right, bottom)`: click such a match with `bot.click_bbox`, not
`click_in_area`. A template of one colour matches nothing. Without `region` the
search covers all monitors.

`click_in_area(area)`, `type_text(text)`, `press_key(key)`,
`press_hotkey("ctrl", "s")`, `drag_from_to(from_area, to_area)` and
`scroll(amount, direction="down")` from `automation_runtime` use the selected
input library; `amount` is not negative. Use bounded image/OCR waits. A threshold
set by the task takes priority over Automation Manager values. Input settings own
layout and exact/humanlike typing; `type_text` does not switch the application's
layout and raises an error on a mismatch or while Caps Lock is on.

Keep an abort path. `run_verified_action(bot, action, postcondition)` performs
input once and repeats observation; only `result.confirmed` proves the visual
postcondition. Do not retry uncertain delivery. `AM_ACTUATION_MODE=record` sends
no real input and does not prove live input. Closing/stopping input ends the
session.
