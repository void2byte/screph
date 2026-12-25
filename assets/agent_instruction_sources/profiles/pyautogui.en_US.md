# Coding instructions: PyAutoGUI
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
