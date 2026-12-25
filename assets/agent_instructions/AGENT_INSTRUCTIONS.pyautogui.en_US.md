# Coding instructions: PyAutoGUI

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

## Selected runtime: PyAutoGUI

This explicit target uses PyAutoGUI from the project environment described by
`python_environment_contract`. A project without that contract uses the selected
`script.runtime`. PyAutoGUI is separate from Screph's input library; never
switch to it because a hardware backend is unavailable. Missing imports require
environment preparation, not package installation inside the program.

Load elements with `load_project_elements` from the absolute path of the project
file. In the generated root `main.py`, `PROJECT_PATH` points to the descriptor
next to it, which is enough. Open `open_project_window_binding` once at program
start and keep it open for the whole run. For a window project the user picks the window; other projects get
`None`.

Use `GuiElement.area`, never the raw JSON `bounding_box`; do not add a window
offset twice. This example is only for a coordinate action explicitly requested
by the task. For image/OCR recognition, first locate the object using the
selected CV recipe and act on that fresh result.

```python
import pyautogui
from automation_runtime import load_project_elements, open_project_window_binding

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.3

def run(project_path, element_id):
    with open_project_window_binding(project_path) as window_binding:
        elements = {element.id: element for element in load_project_elements(
            project_path, window_binding=window_binding)}
        x, y, width, height = elements[element_id].area
        pyautogui.click(x + width // 2, y + height // 2)
```

Keep `pyautogui.FAILSAFE` enabled and waits bounded. `pyautogui.hotkey("ctrl", "s")`
handles shortcuts; `pyautogui.write` is not a universal Unicode text method.
Implement the task's text-input requirements explicitly. A missing visual
match must time out; do not silently click stored coordinates. Validate
recognition without input first; run live actions only within the task's scope.
