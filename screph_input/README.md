# screph_input — Screph input emulation library

Keyboard and mouse for programs without Qt and without the rest of Screph. The package lies in the
root of the Screph repository and needs Python 3.11 or newer. Install it together with
`screph_process` from the same repository:

```bash
# From a local copy of the repository
pip install ./screph_process "./screph_input[windows]"

# From Git
pip install "git+<url>#subdirectory=screph_process" "screph-input[windows] @ git+<url>#subdirectory=screph_input"
```

On Linux replace `windows` with `linux`. You can also copy both directories into your program.
Screph imports the library as a dependency; the settings tab, Input Lab and the settings mirror
for the Screph registry stay in
`automation_runtime/manager_gui/gui_automation/InputEmulationLibrary/`.

## What is inside

| Module | Purpose |
| --- | --- |
| `input_controller.py` | Single API: `click_in_area`, `move_to`, `type_text`, `press_hotkey`, `scroll`, `drag_from_to`, emergency stop |
| `input_devices/` | `InputActions`, `InputEmulatorWrapper` and backends: Arduino HID (`hid_transport`), Arduino serial (`serial_transport`), FakerInput, experimental PS/2 filter and VHF (`native_driver`), Linux uinput; mouse trajectories (`motion`, `relative_input`, `track_cache`), layouts, coordinates, pause and emergency stop |
| `windows_native/` | Windows driver transports (ctypes), FakerInput installation, driver files in `native_driver/` |
| `settings.py`, `settings_specs.py`, `paths.py` | Settings store `input_emulation_settings.json` with its own validation, the data directory and the resources inside the package |
| `backend_profiles.py`, `backend_qualification.py`, `preflight.py`, `backend_selection.py` | Closed list of supported backends, their check without devices, live input preflight, backend choice per process |
| `actuation.py`, `session.py`, `protocols.py` | `create_gui_actuator`, actuation modes, `GuiAutomationSession` with cancellation and a frame source |
| `input_warning.py` | Input takeover timer |
| `safety_presentation.py`, `safety_ui.py`, `safety_overlay.py`, `safety_x11.py` | Supervisory presentation of live input: warning, countdown, emergency Escape, stop dialog; Windows and Linux X11 |
| `linux_access/` | udev rule and a one-time setup script that gives an ordinary user access to `/dev/uinput` |
| `mouse_tracks.py`, `track_sampling.py`, `track_paths.py`, `MouseMoveData.xml` | Recorded mouse trajectories and their tempo |
| `pointer_progress.py`, `observation_events.py`, `control_state.py` | Progress of one mouse action, input observation events and the run control state |
| `timeout_profile.py`, `input_log.py` | Scaling of device timeouts for one process; the log file named in `SCREPH_INPUT_LOG` |
| `arduino/` | Arduino Leonardo firmware; `avrdude` uploads it |

The open source repository does not contain `avrdude`, the FakerInput installer and the PS/2 filter
driver. Get `avrdude` from its publisher. The compiled firmware is in `arduino/`, together with its
sources and [third-party notices](arduino/THIRD_PARTY_NOTICES.md). The FakerInput release and its checksum are listed in
[its description](windows_native/native_driver/faker_input/README.md).

<a id="input-warning"></a>
## Input takeover timer

Before live input the library shows a warning: a badge on Windows, a frame and a badge on Linux X11.
The timer sets how long input waits after the warning appears.

```python
from screph_input import configure_input_warning, move_to

configure_input_warning(input_warning_timer=False, input_warning_ms=1500)
move_to(x, y, input_warning_timer=True)  # Only this call waits 1500 ms
move_to(x2, y2)                           # No sound and no countdown
configure_input_warning()                 # Use the machine mode again
```

By default, on a recognised virtual machine input begins as soon as the warning is visible.
On other machines a signal sounds, and input begins 4000 ms after it.

Both parameters can be set for the process, for a `create_gui_actuator`
instance or `InputActions`, and for a single action. Each parameter is inherited
separately: an action overrides the instance, the instance overrides the process.
The duration is an integer from 1 to 60 000 ms. To switch the timer off, pass
`input_warning_timer=False`.

While the input permit is active, commands with the same duration do not start the timer again.
The library shows the warning anew and waits until it is visible when the duration changes,
when the user continues after an emergency stop, and in a new session.
The duration cannot be changed during a countdown, a running action or a pause, or while
another recipient uses the same permit: the call raises `InputEmulationError`.

Pause (`Ctrl+Alt+S+T`) and emergency stop (`Esc` three times within 2 seconds or
`Ctrl+Alt+Pause`) work with the timer on and off. In a program without Qt the text of the warning
and of the stop dialog is Russian.

A program that must stop more than input subscribes to the same keys: `input_safety_coordinator()`
from `screph_input.input_devices.emergency` has `subscribe_stop_keys(listener)`. `listener(reason)` hears `Ctrl+Alt+Pause` at every
press, also after input has stopped, and `Esc` three times only while input is open in this process. It is
called from the keyboard observer and must return at once. A stop by a program is not reported. The call returns
a function that unsubscribes.

## Moving around an area

```python
from screph_input import move_to, move_to_area

panel = (350, 240, 280, 320)  # x, y, width, height
badge = {"shape": "circle", "center": (710, 300), "radius": 28}
move_to(950, 410, avoid=panel)
move_to_area((840, 420, 40, 30), avoid=[panel, badge])
```

`avoid` applies to one move. It accepts a single `parse_area` shape or a sequence,
including polygons with holes. Obstacles use absolute physical desktop pixels
even for `move_relative`. A free part of an area target is preferred. If a
detour is impossible the pointer still moves to the target, following an edge
where possible. This is a routing preference and cannot guarantee exclusion.

The speed field shows the reciprocal of the stored duration factor
`mouse_move_duration`. At speed 1 the planner uses the prepared recording clock.
Device step and timing limits can extend playback.

For accelerated free moves of 216 pixels or more, the planner uses the
original recording timestamps where available. Held paths retain their
requested timing. Leonardo HID advertises its single-report limit during
HELLO. Free movement may use up to nine counts per axis on a qualified
pointer. Without the capability, the host stays at five. A USB write
failure leaves delivery uncertain and never triggers an automatic resend.

## Preparing the first movement

Creating a live actuator starts one background request for the recorded paths
and their timing data. Window admission waits for it before the decision frame.
With a direct API, call `screph_input.prepare_mouse_tracks()` during startup
if the first move is time-sensitive. It waits for the data without opening
an input device, showing a warning or sending reports. An early command waits
for any remaining work. Imports, recording and disabled mode start no reader.
The first action still checks the current file and speed.

## Pauses after movement and checking the result

At the end of a movement the cursor must remain still within one pixel per
axis of the target for **40 ms**. The live executor then waits **70–100 ms**.
This applies to ordinary and relative movement, to moving to the point of a click,
a scroll or the start of a drag, and to restoring focus. If the cursor is already at the
target or a click uses `move=False`, there is no movement and no such pause.

A drag has two more pauses with the button held:

1. After pressing the button the executor waits **70–100 ms** at the start point.
2. After the path and its usual 70–100 ms pause the executor waits another **350–500 ms**,
   then releases the button.

The intervals are chosen independently. After confirming that the cursor is
stable, the executor waits **420–600 ms** in total before releasing the button.

For clicks and drags each omitted pause (`None`) is sampled independently
between **45 and 55 ms**. A click applies `pause_before` after aiming and before
pressing. A drag applies it before the approach. Both apply `pause_after` after
release. Explicit numerical values keep their specified duration.

The library chooses the delay anew at each movement. The rule is the same
for all devices. There is no need to change node settings or add `sleep`
to the application. `pause_before=0` and `pause_after=0` do not remove these delays.
`duration` and mouse speed affect the trajectory. There are no additional
pauses between its points.

To learn how far an action got, pass `progress=PointerProgress()` from
`screph_input.pointer_progress` to `LiveGuiActuator`. It covers one click, one double
click without modifiers, one drag or one scroll; create a new object for each call.
After the call, also after an interrupted one, read `phase` and `release`:

- `not_held`: the button was not pressed;
- `unknown`: the release is not confirmed;
- `confirmed`: the device confirmed the release.

The object is not sent over the network.

Movement and waiting use one input permit. Cancellation and STOP interrupt the wait,
and the button is released in `finally`. While it is held,
you must not call CV or start another command. After a command returns,
check the effect with a fresh observation of the target program. The cursor
hitting the target does not by itself prove that the interface has changed.

## Example

Live input needs a saved settings file. The Screph settings tab writes it. A separate program
saves it once:

```python
import screph_input

settings = screph_input.load_input_emulation_settings(allow_missing=True)
screph_input.save_input_emulation_settings({**settings, "connection_mode": "hid"})
```

`connection_mode` is the backend: `hid`, `serial` (also set `port`), `faker_input`, `uinput`, `vhf`
or `ps2_filter`. `configure_process_backend` chooses another backend for the current process
and does not change the file. The library never switches backends by itself.

```python
import screph_input

config = dict(actuation_mode="live", allow_live_actuation=True,
              allowed_input_backends=["hid", "serial"])
ready = screph_input.preflight_gui_actuation(config)
if not ready.ready:
    raise RuntimeError(ready.detail)
actuator = screph_input.create_gui_actuator(config)
try:
    actuator.click_area((100, 200, 30, 20))  # x, y, width, height
finally:
    actuator.close()
```

`allowed_input_backends` limits the backends the program accepts; it does not choose one.

The library looks for its data directory in this order: the host function
`screph_input.paths.set_data_dir_resolver(fn)`, the `SCREPH_CONFIG_DIR` variable, then
`%LOCALAPPDATA%/Screph/ScrephData` on Windows and `$XDG_DATA_HOME/screph` or
`~/.local/share/screph` on Linux. Settings lie in its `screph_input/` subdirectory. If that file has
not been created yet and a file of an earlier Screph version exists, the library reads and writes
the earlier file. A host can also connect a settings change journal:
`screph_input.register_settings_history(provider)`.

Dependencies: `numpy`, `Pillow`, `defusedxml`, `screph_process`. The `windows` extra adds
`pywin32`, `hidapi` and `psutil`, the `linux` extra adds `hidapi` and `psutil`; they are imported
on first use. Live input on Windows needs Windows 10 version 2004 or newer, because the badge
must stay outside screen capture.

## Linux (X11)

The `uinput` backend creates two devices in the kernel: `Screph virtual keyboard` and
`Screph virtual mouse` (virtual bus, zero vendor and product).
It requires no additional Python packages: kernel calls and requests to the X server
go through `ctypes` and the system `libxcb.so.1`. The Arduino backends `hid` and `serial`
also work in an X11 session.

`uinput` needs a setup with administrator rights once; after that programs run as an ordinary
user:

```bash
sudo sh screph_input/linux_access/install_uinput_access.sh
sh screph_input/linux_access/install_uinput_access.sh --check
```

The script installs a udev rule, loads the `uinput` module now and at every start, and adds the
user to the `uinput` group. Every program of this user gets access, and so does whoever is logged in
at the computer's own screen. Sessions opened earlier get the group after the next login.
`--remove` deletes the rule and the module loading; the group and its members stay.

Input needs a local X11 session, the `xserver-xorg-input-libinput` driver (installed before the
X server starts), and `fontconfig` with a Cyrillic font for the warning. Input begins
after the X server has opened both devices; otherwise the error names the reason.
Pointer acceleration is turned off only for the library's own mouse.

| Windows | Linux X11 |
| --- | --- |
| `GetLastInputInfo` | MIT-SCREEN-SAVER: time since the last input |
| Active window, its process and thread | `_NET_ACTIVE_WINDOW`, process by X-Resource, its start time |
| Raw Input for the emergency stop and pause keys | Raw XInput 2 events; keys of the library's own keyboard are not counted |
| Window HKL; Caps Lock forbids text | Characters of the active XKB layout; Caps Lock forbids text |
| Badge outside screen capture | Window frames do not contain the frame and badge of the warning; frames of the whole desktop do |

In `screph_input.input_devices.linux_desktop`, `activate_window(window_identity(window))` asks the
window manager to activate exactly this window. It returns `True` after confirmation and `False` if
there is none within 3 seconds. Wine and Proton windows are ordinary X11 windows.

Wayland is not supported: it does not tell a client the pointer position, the active
window and the input of other windows. `uinput` works there, but observation, pause, Escape
and the warning need compositor protocols (`libei` and portals, `ext-idle-notify`,
`layer-shell`), and frames need PipeWire.

To check a desktop, run `python tools/linux_desktop_check.py read` from the repository root: it changes
nothing. With `live` instead of `read` the script controls the mouse and keyboard in its own window
for about a minute.
