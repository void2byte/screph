# Coding instructions: Screph Automate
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
