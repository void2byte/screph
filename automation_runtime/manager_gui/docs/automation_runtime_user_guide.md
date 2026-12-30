# Screph automation library: user guide

`automation_runtime` provides an API for the script or program that a coding agent
creates from the visual data and the user's description in Screph. When run, the final
code performs recognition and calls the Screph input emulation library. The agent uses a
single API; the user selects the input backend on the **Input Emulation** settings page.
Automation Manager helps to run and watch scripts; Input Lab is intended
for explicit input tests.

This guide is for a user who:

- already knows how to create projects in Screph (select elements, make annotations, save the project);
- wants to run automation on their own PC with a Python script;
- may want to run and watch scripts in a window, Automation Manager.

---

## 0. What you need

### 0.1. Operating system and permissions

`automation_runtime` is designed for Windows and controls the mouse and keyboard. In practice this means:

- a script moves the cursor, clicks and types in the active window;
- while a script is running, do not cover the target window and do not move it;
- if the target application runs "as administrator", the script may also need to run with the same rights.

### 0.2. Where scripts come from

The main way is a program created by a coding agent from the resulting Screph project
and the user's task. It can use `load_project()`, the recognition methods and the actions
of the input library.

The starting point can be the `main.py` template that Screph creates when a project is
saved with the **Screph Automate** or **PyAutoGUI** target. The template only clicks the
marked areas in turn (section 3.2). A script that finds elements by image or text is
more robust.

### 0.3. Dependencies (what is used inside)

Inside `automation_runtime` the following are used:

- screen capture through Pillow (`ImageGrab`). On Windows it covers all monitors;
- image search on the screen through OpenCV (templates);
- text recognition through Tesseract (OCR), required only if you search for or check text;
- the window selection dialog through PySide6, only for projects prepared from a window.

If you do not use the OCR functions, installing Tesseract is not necessary.

---

## 1. The main idea

The Screph automation library provides an API that the script code calls. It:

- loads projects saved in Screph;
- creates a `GuiBotController` screen controller,
  which can find elements by templates and text;
- offers a set of typical actions:
  - clicking an area (`click_in_area`);
  - typing text (`type_text`);
  - moving the cursor (`move_to`, `move_to_area`);
  - pressing keys and combinations (`press_key`, `press_hotkey`);
- provides "high-level steps" for typical tasks:
  - waiting for an image to appear and clicking it (`wait_and_click_image`);
  - waiting for text to appear and clicking it (`wait_and_click_text`);
  - waiting for text to change (`wait_for_text_change`);
  - waiting until an image disappears (`wait_until_gone_image`);
  - checking that text contains a substring (`ensure_text_contains`);
  - waiting for any of several templates (`wait_for_any_image`);
  - waiting for all templates in one frame
    (`wait_for_all_current`) or as they appear
    (`wait_until_each_seen`);
- sends events to Automation Manager (EVT events) when the script runs there,
  so that you can see its progress in the interface.

All these functions are available from one place:

```python
from automation_runtime import (
    # Controller and projects
    GuiBotController,
    GuiElement,
    load_project,
    load_project_elements,
    open_project_window_binding,
    retry_project_window_cleanup,
    validate_project,
    get_am_parameters,
    # Actions
    click_in_area,
    move_to,
    move_to_area,
    type_text,
    press_key,
    press_hotkey,
    drag_from_to,
    scroll,
    # High-level steps
    wait_and_click_image,
    wait_and_click_text,
    wait_for_text_change,
    wait_until_gone_image,
    ensure_text_contains,
    wait_for_any_image,
    wait_for_all_current,
    wait_until_each_seen,
    find_all_images,
    # Utilities
    retry,
    take_screenshot,
    enable_action_logging,
)
```


### 1.1. The role of `automation_runtime` in Screph

Simplified, the whole user path looks like this:

1. In Screph you prepare a project: take screenshots, select elements, add descriptions.
2. Screph saves the project (JSON and images).
3. `automation_runtime` is the layer that can "execute" this preparation:
   - read the project;
   - find elements on the screen;
   - perform mouse and keyboard actions;
   - (optionally) show the process in Automation Manager.

### 1.2. Two ways of automation: "by coordinates" and "by screen"

In practice there are two approaches:

- **By coordinates**: click a rectangle `(x, y, width, height)` and enter text.
  This way is fast but depends on the resolution, interface scale and element layout.
  For a project prepared from a window, `element.area` follows the position of the
  selected window. Coordinates written in the code do not.
- **By screen**: find an element by a template (image) or by text on the screen and then click it.
  This way is more robust but requires correct templates and (for text) installed OCR.

---

## 2. Project data structure

A saved Screph project is a JSON file that contains:

- a list of GUI elements (their identifiers, coordinates and descriptions);
- references to the images (templates) used for searching;
- additional settings.

The `load_project(path)` function reads this file and returns a pair:

- `bot: GuiBotController` is the controller that works with the screen;
- `elements: list[GuiElement]` is the list of elements prepared in Screph.

Each call to `load_project()` creates a separate controller. Loading another
project leaves the first controller open even if the new load fails. Immediately
after unpacking the pair, enter `with bot:` inside the window binding block.
If you only need the elements and their coordinates, use `load_project_elements()`.
It returns the list of elements without creating a controller.

Each `GuiElement` has:

- `id`, the element number as a string, for example `"3"`. The element template
  is registered under this name;
- `display_id`, the number for display; Screph makes it the same as `id`;
- `area`, a tuple `(x, y, width, height)`;
- `center`, the coordinates of the element center;
- `description`, the text description from Screph.

### 2.1. Where the project files must be

When a project is loaded through `load_project()`, the following rules apply:

- the absolute path to the project JSON is passed to the API;
- the folder with the canonical JSON file is considered the project folder;
- the templates (element images) must be accessible relative to this folder.

In the resulting working folder the canonical JSON is in
`SCREPH_SOURCE_PROJECT`. The JSON file with the same name in the root is only a
descriptor that refers to it. You can pass either file: the loader follows the
descriptor to the canonical JSON.
Saving checks the schema, images and source geometry without connecting
to a live window or monitor. The live target is checked when the program starts.

### 2.2. Match threshold (threshold)

Template search uses the match threshold `threshold` (from 0 to 1).

- a higher threshold → fewer false matches, but the element is "harder to find";
- a lower threshold → the element is easier to find, but the risk of clicking the wrong place is higher.

The threshold is taken from the first source that is set:

1. the `threshold=...` parameter of a search or click function;
2. the `threshold=...` parameter of `load_project()`;
3. the `AM_THRESHOLD` environment variable. Automation Manager fills it from
   the "Threshold" field; without the GUI you can set it yourself;
4. the default value 0.98.

### 2.3. Choosing the window at startup

```python
from pathlib import Path
from automation_runtime import load_project_elements, open_project_window_binding

project_path = Path(__file__).resolve().parent / "SCREPH_SOURCE_PROJECT" / "my_ui_project.json"
with open_project_window_binding(project_path) as window_binding:
    elements = load_project_elements(project_path, window_binding=window_binding)
    print(f"Elements loaded: {len(elements)}")
```

For a project prepared from a window, `open_project_window_binding()` opens
a dialog for a new selection. The saved window title and class help to find the right
row but do not select it automatically. Confirmation checks that the first frame
is received and stops its capture; the window binding remains available to the
program. Cancel stops the launch. For a region or monitor project the function
returns `None` without a window selection dialog.

Pass the binding to `load_project(..., window_binding=...)` or
`load_project_elements(..., window_binding=...)` and perform actions inside
`with`. The `main.py` templates created by Screph already do this. On each
read of `element.area`, `center` or `bounding_box` the coordinates of a window element
are recalculated from the current geometry of the selected window. A closed window is not
replaced with a similar one; the program gets an error and requires a new explicit launch
with a selection. Changing the JSON after the selection also requires a new launch.

Leaving `with bot:` closes the controller's frame source and input session.
The outer block then releases the window binding. If cleanup is not confirmed, the program
reports an error and keeps the previous binding; a new one cannot be opened until
cleanup completes. `retry_project_window_cleanup()` performs an explicit retry.
Call these functions from an ordinary program, not from the handlers
of a running Qt event loop. Start the first dialog from the main Python thread.

---

## 3. Quick start: a simple script

Below is an example of a minimal script that:

1. loads a project;
2. waits for the required button to appear by template and clicks it;
3. checks that the expected text has appeared in another marked area.

Replace the project name and the element numbers with your own. The numbers are the
`id` values in the `gui_elements` list of the project JSON.

```python
from pathlib import Path
from automation_runtime import (
    load_project,
    open_project_window_binding,
    wait_and_click_image,
    ensure_text_contains,
)

BUTTON_ID = "1"  # the "Start" button
STATUS_ID = "2"  # the area where the result appears


def main():
    project_path = Path(__file__).resolve().parent / "SCREPH_SOURCE_PROJECT" / "my_ui_project.json"
    with open_project_window_binding(project_path) as window_binding:
        bot, elements = load_project(project_path, window_binding=window_binding)
        with bot:
            by_id = {element.id: element for element in elements}

            ok = wait_and_click_image(
                bot,
                BUTTON_ID,
                timeout=20.0,
                desc="Clicking the Start button",
            )
            if not ok:
                print("The Start button was not found. Check the window and templates.")
                return

            text = ensure_text_contains(
                bot,
                region=by_id[STATUS_ID].area,
                expected_substring="Done",
                timeout=30.0,
                desc="Waiting for the text 'Done'",
            )
            if not text:
                print("The expected text did not appear.")
            else:
                print(f"Script finished, text found: {text}")


if __name__ == "__main__":
    main()
```

`element.area` is already in global physical coordinates. The raw
`bounding_box` in JSON usually refers to the source frame and must not
be used for clicking or OCR directly. For a window the library checks the current
binding on each read of the coordinate properties; do not keep `area` for long.
A monitor or window that has disappeared, or an unreliable coordinate context, gives an error.

Important:

- before running a script, open the required application window and make sure
  it is visible on the screen;
- the templates and coordinates must match the current screen resolution
  and monitor configuration;
- do not move windows and do not cover them while the script is running.

### 3.1. How to run a script from the console

A script is usually run like this:

```bash
python your_script.py
```

A script started this way controls the real mouse and keyboard. To check it without input,
use one of the safe modes from section 9.5.

It is convenient to compute the absolute path to the JSON relative to `Path(__file__).resolve().parent`,
as in the example. Template references in the JSON remain relative to the canonical project.

### 3.2. If Screph created the script

The `main.py` template loads the marked elements with `load_project_elements()` and
clicks each area once, with a pause of 0.5 seconds. It does not search for images,
type text or check the result. The **Screph Automate** template clicks through
`click_in_area(...)`; the **PyAutoGUI** template clicks through PyAutoGUI and does not
use the Screph input library.

`PROJECT_PATH` points to the descriptor in the root of the working folder. Keep the
`SCREPH_SOURCE_PROJECT` folder next to it: the project itself is stored there.

This is a good start for a "draft". If the interface changes, it is better to
switch to `load_project()` and template search.

---

## 4. Ready-made steps (high-level steps)

Run the examples in this section inside `with bot:` as in section 3.
Pass the controller as the first argument to search helpers. Use the same
controller's methods for scrolling and dragging.

- **Template name.** `load_project()` registers each template under `GuiElement.id`,
  so the name is an element number such as `"3"`. The numbers in the examples are arbitrary.
- **Search area.** The steps that search for images or for text to click accept
  `region=(left, top, right, bottom)`. By default they search all monitors.
  `wait_for_text_change` and `ensure_text_contains` read a given area and take
  `region=(x, y, width, height)`, the same format as `element.area`.
- **OCR language.** The steps that work with text use the language selected in
  Automation Manager. A script started without it recognizes English.
  For another language pass `lang`, for example `lang="rus"` or `lang="rus+eng"`.
  The data for this language must be installed in Tesseract.

### 4.1. `wait_and_click_image`

Waits for a template to appear on the screen and (optionally) clicks it.

```python
from automation_runtime import wait_and_click_image

ok = wait_and_click_image(
    bot,
    template_name="3",
    timeout=15.0,
    desc="Waiting for the sign-in button",
)
```

Arguments:

- `bot: GuiBotController` is the controller obtained from `load_project`;
- `template_name: str` is the template name (`GuiElement.id`);
- `timeout: float` is the maximum waiting time in seconds (10 by default);
- `interval: float` is the pause between search attempts in seconds (0.5 by default);
- `button: str` is `"left"` (default) or `"right"`;
- `clicks: int` is the number of clicks (1 by default; `0` only waits for appearance);
- `threshold: Optional[float]` is the match threshold; by default the controller threshold (section 2.2);
- `desc: str` is a human-readable description of the step;
- `region` is the search area `(left, top, right, bottom)`.

Returns `True` if the element is found (and the click is performed), otherwise `False`.

### 4.2. `wait_for_text_change`

Waits until the text in the given screen area changes.

```python
from automation_runtime import wait_for_text_change

new_text = wait_for_text_change(
    bot,
    region=(x, y, w, h),
    initial_text="Loading...",
    timeout=30.0,
)
```

The step accepts a new text after three identical readings in a row, one per `interval`
(1 second by default). Returns the new text, or `None` on timeout.

### 4.3. `wait_until_gone_image`

Waits for the given template to disappear from the screen.

```python
from automation_runtime import wait_until_gone_image

ok = wait_until_gone_image(
    bot,
    template_name="4",
    timeout=60.0,
    desc="Waiting for loading to finish",
)
```

Returns `True` if the template has disappeared, or `False` on timeout.

### 4.4. `ensure_text_contains`

Waits until text containing the given substring appears in the selected area.

```python
from automation_runtime import ensure_text_contains

text = ensure_text_contains(
    bot,
    region=(x, y, w, h),
    expected_substring="Success",
    timeout=20.0,
    case_sensitive=True,
)
if not text:
    print("The phrase 'Success' was not found.")
```

Returns the recognized text, or `None` on timeout.

### 4.5. `wait_and_click_text`

Waits for text to appear on the screen and clicks it.

```python
from automation_runtime import wait_and_click_text

ok = wait_and_click_text(
    bot,
    text="Sign in",
    timeout=15.0,
    desc="Waiting for the 'Sign in' button",
)
```

Returns `True` if the text is found (and the click is performed), otherwise `False`.

### 4.6. `find_all_images`

Finds ALL matches of a template on the screen (useful for lists and tables).

```python
from automation_runtime import find_all_images

items = find_all_images(bot, "5", max_count=20)
print(f"Elements found: {len(items)}")
for bbox in items:
    # bbox = (left, top, right, bottom)
    print(f"  Element: {bbox}")
```

### 4.7. `wait_for_any_image`

Waits for ANY of the specified templates to appear (script branching).

```python
from automation_runtime import wait_for_any_image

SUCCESS_ID, ERROR_ID = "6", "7"

found = wait_for_any_image(
    bot,
    templates=[SUCCESS_ID, ERROR_ID],
    timeout=30.0,
)
if found == SUCCESS_ID:
    print("Success!")
elif found == ERROR_ID:
    print("Error!")
```

Returns the name of the found template, or `None` on timeout.

### 4.8. Waiting for several templates

`wait_for_all_current` requires all templates to be found in
one frame. `wait_until_each_seen` is suitable if it is enough to see
each template at different times. The old name `wait_for_all_images`
works like `wait_until_each_seen`.

```python
from automation_runtime import wait_for_all_current

ok = wait_for_all_current(
    bot,
    templates=["8", "9", "10"],
    timeout=20.0,
)
if ok:
    print("All elements loaded")
```

### 4.9. `drag_from_to`

Performs drag and drop from one area to another.

```python
bot.drag_from_to(
    from_area=(100, 100, 50, 50),
    to_area=(400, 300, 50, 50),
    duration=0.5,
)
```

### 4.10. `scroll`

Scrolls the mouse wheel.

```python
# Scroll down by 5 "clicks"
bot.scroll(5, direction="down")

# Scroll up
bot.scroll(3, direction="up")
```

---

## 5. Low-level actions

If the ready-made steps are not enough, you can use the basic functions
exported from `automation_runtime`:

- `click_in_area(area)` clicks a rectangular area `(x, y, width, height)`;
- `move_to_area(area)` moves the cursor to a chosen point of the area;
- `move_to(x, y)` moves the cursor to a point;
- `get_cursor_position()` returns the current cursor coordinates (only with real input);
- `type_text("Hello", profile="exact")` types exact text in the selected layout;
- `press_key("enter")` presses a single key;
- `press_hotkey("ctrl", "s")` presses a key combination.

Coordinates are global coordinates of the virtual desktop.
The monitor selected in the settings serves as a strict limit of the input area and does not
add an offset. A target outside the selected monitor or in a gap between
monitors ends with an explicit error.

This standalone example uses the program's shared input interface. Entering
`with bot:` alone does not route these functions through the controller.
Use `run_verified_action(bot, ...)` to run a callback with the controller's
input settings and mode. Call `close_input()` after the program's last input
action. Further calls through the shared interface will fail.

```python
from automation_runtime import click_in_area, close_input, type_text

area = (100, 200, 150, 40)
try:
    click_in_area(area)
    type_text("demo@example.com")
finally:
    close_input()
```

---

## 6. Integration with Automation Manager (EVT events)

If you run a script through Automation Manager, the `automation_runtime` module sends
EVT events to standard output. They are used to visualize:

- the current screenshot;
- the templates used;
- the matches found;
- execution progress and steps.

Key functions:

- `emit_screen(path, desc)`
- `emit_template(path, desc)`
- `emit_match(confidence, x, y, w, h)`; `confidence` is `None` if it was not measured, as for text
- `emit_progress(current, total, label)`
- `emit_step(message)`

Usually you do not need to call them manually: the high-level steps
(`wait_and_click_image`, `ensure_text_contains` and others) already do it.
The built-in captions are in Russian; pass `desc` to the steps to see your own text.

Automation Manager sets the environment variables `AM_THRESHOLD`, `AM_TIMEOUT` and
`AM_INTERVAL` for the script. Events require both `AM_GUI_SESSION_ID` and
`AM_GUI_RUN_ID`, supplied by the manager. Save screenshots in `AM_GUI_OUTPUT_DIR`.
For a partial screen or a monitor with a negative origin, pass the screen coordinates
of the first pixel as `emit_screen(path, origin=(left, top))`. Use screen coordinates for matches.
`load_project()` applies the threshold itself. The steps do not read the timeout and
interval: get them with `get_am_parameters()` and pass them on.

```python
from automation_runtime import get_am_parameters, wait_and_click_image

threshold, timeout, interval = get_am_parameters()
wait_and_click_image(bot, "3", timeout=timeout, interval=interval)
```

Screenshot saving settings:

- `AM_IMAGE_FORMAT` (PNG/JPEG)
- `AM_IMAGE_QUALITY` (1-100, for JPEG)
- `AM_IMAGE_OPTIMIZE` (0/1)
- `AM_IMAGE_COMPRESS_LEVEL` (0-9, for PNG)
- `AM_IMAGE_STRIP_ALPHA` (0/1)
- `AM_IMAGE_SUBSAMPLING` (0/1/2, for JPEG)

---

## 7. Practical recommendations

- Prepare templates and projects at the same screen resolution
  at which you will run the script.
- Do not use elements that are too small or ambiguous
  (logos, icons that occur in different places).
- Add clear element descriptions in Screph: they end up
  in `GuiElement.description` and help you when debugging.
- Try to build a script from small "steps" and checks,
  so that problems are easier to localize.

If you need something more complex (branching, loops, error handling),
you can build your own "Page Object" classes on top of
`automation_runtime`: the module does not restrict the code architecture.

---

## 8. Automation Manager graphical interface

**Automation Manager** is a separate window that helps to run scripts,
watch their execution and debug problems.

### 8.1. What Automation Manager is for

Automation Manager:

- runs any Python script that uses `automation_runtime`;
- passes parameters to the script (match threshold, timeout, waiting interval)
  through the environment variables `AM_THRESHOLD`, `AM_TIMEOUT`, `AM_INTERVAL`;
- receives EVT events from the script (screen, template, match, progress, steps)
  and displays them visually;
- checks before launch that the Python environment, the recording source
  and the selected input mode are ready;
- can feed the script a recording (video or a folder with frames) instead of the live screen;
- shows the script log.

### 8.2. How to start Automation Manager

On Windows, choose **Automation Manager** in the quick actions of the Screph tray menu.
It is not in the menu by default: add it on the **Tray settings** page. The entry works
in the program modes that allow input automation.

From the root of the Screph source code, the window can also be started like this:

```bash
python -m automation_runtime.manager_gui.automation_manager.main
```

The window uses the theme and language from the Screph settings.

### 8.3. Main areas of the window

The window consists of two panels: the left one (control) and the right one (preview and log).

**Left:**

- **Script**
  - "Recent:": a list of scripts that were run before.
  - Input field for the path to the Python script.
  - A folder icon button ("Select script file") to choose a file through a dialog.
- **Parameters**
  - "Threshold:": a numeric field from 0.1 to 1.0 (0.98 by default).
  - "Timeout:": the maximum waiting time, from 1 to 300 seconds (30 by default).
  - "Interval:": the pause between search attempts, from 0.1 to 5 seconds (0.5 by default).
  - "Use recording instead of screenshots", "Recording source:" and "Loop recording":
    the script gets frames from a video file or a folder instead of the screen.
  - "Impact on input:": what happens to clicks and typing.
    - "Disabled" (default): the first input action stops with an error.
    - "Only record actions": actions are recorded but not performed.
    - "Real input": the script controls the mouse and keyboard. Each launch requires confirmation.
  - "Ready to launch:": the result of checking the selected Python environment,
    recording source and input backend. The check does not
    execute the script, does not move the mouse and does not replace
    confirmation of real input.
  - "Recognition:": OCR status and language. The language is used only to check that OCR
    is ready; the script sets its own language with the `lang` parameter. Unavailable OCR
    does not block the launch.
- **Playback**
  - "Speed:": the playback speed of a video recording. It is set before the launch.
- **Controls**
  - "Run script": starts the script with the specified parameters.
  - "Stop": stops the running script.
- **Progress**
  - Progress bar (0–100%).
  - Status line: "Ready", "Starting", "Running", "Finished" and so on, or the
    description of the current step.

**Right:**

- **Preview**
  - "Template": shows the template images that the script uses. During a text search
    it is replaced with "Text search" and the text being searched for.
  - "Screen": the latest screenshots passed by the script.
- **Script actions**
  - A list of steps that the script sends (for example,
    "Waiting for the sign-in button").
- **Log**
  - A text panel with the script logs (messages from `print` and the logger).
  - Icon buttons above it: "Clear log" also clears the action list, "Export log" saves
    both to a file.

### 8.4. How EVT events work in the interface

When Automation Manager receives an event, it updates the interface:

- `emit_screen` updates the "Screen" preview.
- `emit_template` updates the "Template" preview.
- `emit_match` highlights the match area on the latest screenshot
  and adds an entry to the log. The match percentage is shown only for images.
- `emit_progress` updates the progress bar and the status text.
- `emit_step` adds a description of the action to the "Script actions" list.

The waiting steps from section 4 send these events themselves:

- all of them send the step description and progress;
- the steps that search for images also show the template;
- `wait_and_click_image`, `wait_and_click_text`, `wait_for_any_image` and
  `wait_for_all_current` show the screenshot with the match area.

### 8.5. Typical workflow through the GUI

1. Start Automation Manager.
2. In the "Script" group, specify the path to a Python file.
3. If necessary, adjust "Threshold:", "Timeout:" and "Interval:".
   The timeout and interval take effect only if the script reads them (section 6).
4. In "Impact on input:", select "Real input" if the script must click and type.
5. Check that "Ready to launch:" shows "Ready", click "Run script" and
   confirm real input if you selected it.
6. Watch:
   - screenshots and templates appearing in the preview;
   - steps in the "Script actions" list and progress in the left panel;
   - messages in the log.
7. If necessary, stop the script with the "Stop" button (section 9.4).

---

## 9. Common problems and solutions

### 9.1. The script "clicks in the wrong place"

The most frequent reasons are:

- the code contains fixed coordinates, or the project was prepared from a region or
  monitor, and the application window has moved;
- the interface scale (DPI scaling), font size or theme has changed;
- the layout of elements inside the window has changed.

What to do:

- return the window to the expected position;
- check the resolution/scale;
- for a more robust script use `load_project()` and `wait_and_click_image(...)`.

### 9.2. A template is not found (`wait_and_click_image` returns `False`)

Possible reasons:

- `template_name` does not match the `id` of an element that has an image;
- the template has one colour: such an area cannot be found, and the log says so;
- the template is outdated (the button looks different);
- the element on the screen is covered by another window;
- the `threshold` is too high;
- the required interface state has not occurred yet.

What to do:

- check the template name;
- make sure the target window is visible and active;
- lower the threshold gradually (for example, from 0.98 to 0.95, then to 0.9);
- increase the waiting timeout;
- retake the template in Screph (if the UI has changed).

### 9.3. Text search does not work

Text search and the functions that read text from the screen use OCR.
OCR needs installed Tesseract and the Python package `pytesseract`.

If OCR is unavailable, `wait_for_text_change` and `ensure_text_contains` return `None`
at once, and `wait_and_click_text` stops with an `OCRError`.

What to do:

- open the **Components and environments** page in the Screph settings;
- check the **Tesseract OCR runtime** component (`ocr.runtime`);
- install or repair it locally in `ScrephData`;
- if you use your own or a system-wide Tesseract, make sure it is selected as the
  source of this component and passes the check;
- if OCR works but the text is not found, check the `lang` parameter (section 4).

### 9.4. How to stop a script safely

- In Automation Manager, click "Stop". The Manager first requests a soft stop.
  `GuiBotController` checks the request while waiting, then closes the frame source
  and the input device.
- In the console, stop the process (for example, `Ctrl+C` in the terminal).
- To stop input at once, press Esc three times (section 9.5).

If the script does not finish within about 1.5 seconds, for example because it does not use
`GuiBotController`, the Manager forcibly terminates it together with its child processes.
The Manager does not control detached processes, so a script must not create them.

### 9.5. The selected backend does not perform input

**Input mode.** In Automation Manager input is disabled by default: select "Real input"
(section 8.3). A script started from the console uses real input. The environment variable
`AM_ACTUATION_MODE` changes this: with `disabled` the first input action stops with a
`GuiActuationDisabled` error, with `record` actions are only recorded. Both modes
do not open the input device.

**Warning before input.** Before the first real input an indicator is shown and a sound is
played; input starts four seconds after the sound. On recognized virtual machines there is no
sound or pause by default. A script can change this with `configure_input_warning()`.

**Emergency stop.** Esc×3 within two seconds or Ctrl+Alt+Pause stop input in the whole
process. A window then asks whether to continue. Resuming allows
only new commands; the discarded queue is not replayed.

**Target check.** The mouse functions, `press_key`, `press_hotkey` and `type_text` accept
`before_dispatch`, a function called right before the input is sent. If it raises an error,
the input is not sent. To click without moving the cursor, use
`click_in_area((x, y, 1, 1), move=False)`; it still checks the cursor and target.

**Backend.** Real input uses one explicitly selected `connection_mode`:

- `hid`: Arduino Leonardo HID bridge (default);
- `serial`: Arduino Leonardo through a COM port;
- `faker_input`: FakerInput Virtual HID for Windows;
- `uinput`: Linux input device;
- `vhf` and `ps2_filter`: experimental Windows drivers. They are not in the settings list and
  require separate preparation and testing of the driver.

An unknown or unavailable backend ends with an explicit error. The library does not switch
to another backend and does not fall back to WinAPI or a DLL.

Automation Manager checks real input in two stages. The first check confirms that
the selected Python environment has the required modules and files. The second one checks
that the device itself is available. It does not send any input.

What to check:

- use the same Screph version and Python environment that the script is intended for;
  `automation_runtime` must be available there;
- on the **Input Emulation** settings page, check "Communication mode:" and save the settings;
- for `hid`, check the bundled HID firmware and the selected device;
- for `serial`, choose an available COM port and make sure it is not busy;
- for `faker_input`, complete the installation of the signed driver.

**Typing.** `type_text` checks the whole text against the layout selected in the settings
(`en_US` or `ru_RU`) before sending. On Windows, before each typed key it also checks that the
active window and its keyboard layout have not changed and that Caps Lock is off. The library
switches neither the layout nor Caps Lock. A mismatch, Caps Lock or an unsupported character ends with an error;
the text is not pasted through the clipboard or sent through another backend.
