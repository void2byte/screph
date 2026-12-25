---
name: gui-action-recording
description: Record what a person does in a program window, on this or another computer, with pictures before, at and after every action; put the recording on the Canvas timeline as a described clip and use it for markup, or call the recorder from an application program.
---

# Recordings of user actions

A person shows the way through a program once; the recording keeps every click, key press,
wheel movement and piece of typed text with the pictures of the window around it. Use it to
get screens for markup that an agent cannot reach by itself, to learn an order of actions
and to report where a program got stuck. A recording sends no input. It is available in the
program mode for GUI automation, on Windows.

## Choose the route

| You have | Use |
| --- | --- |
| A Screph task or an MCP client | The `capture.*` tools below |
| An application program or a shell with the Screph sources | `python -m screph_action_recording`, or the library `screph_action_recording`; both work without a running Screph |
| A person at Screph | Capture, source "Screen" or "Files / folders", the button that records into a folder |

Ask the person to perform the actions; tell them which window is recorded and that
`Ctrl+Alt+S` adds a picture, `Ctrl+Alt+P` pauses. Before a login the recording has to be
paused: typed characters are never written, but the pictures show whatever the window shows.

## With the tools

1. `capture.recording_status`: the machines, the running recordings, the `saved_recordings` of
   the chosen folder, the `blocker` of the current mode and the timeline with its `revision`,
   which the timeline commands take as `expected_revision`.
2. `capture.list_recording_windows` for the machine, then `capture.start_action_recording`
   with `window` and a `description` of the task. Every command returns `job_id`; read
   `capture.recording_status` with it until `state` is `completed` or `failed`. `running` is
   not completion.
3. The person works. `capture.control_action_recording` pauses, resumes, adds a `snapshot`,
   changes the description and stops. The recording outlives the task and Screph: end every
   recording that you started.
4. `capture.add_action_recording` puts an ended recording on the timeline as one clip: name it
   by its `recording` id from `capture.recording_status`, or give the `folder` of one made
   elsewhere. The pictures are copied beside the project, the folder stays.
5. `capture.read_recorded_steps`: the actions in order, each with its pictures and their
   current `frame_index`.

## Working on a recorded clip

- Read the clip's `description` first (`capture.inspect_clip_groups`): it is the person's
  request. Keep it true with `capture.edit_clip_text` when a part is done.
- Remove what the project does not need with `capture.remove_frames`: the repeated picture
  before the next action, a movement that did not finish, screens outside the task. Keep the
  pictures that prove a state before and after. The clip stays one, later frames get new
  indices: read the steps again before the next removal.
- Frames that already have markup are refused. Decide about the markup first.
- `pointer` is the place of the click inside the picture: a hint which control was used,
  not a coordinate to store in a program. Build an anchor or an area for the control.
- A menu or a dialog that is a window of its own is not in the pictures.

## In an application program

```python
from screph_action_recording import SshMachine, WindowChoice, start_recording

with start_recording(SshMachine("my-machine"), window=WindowChoice(process="notepad"),
                     output=folder, description="The report menu") as recording:
    ...                                   # the person works
print(recording.path)
```

Give the program a command of its own that starts and stops the recording with the program's
machine, window and temporary folder; do not copy the recorder. The recorder is a process of
its own: it may run beside a program that reads the same window. Input of Screph's emulators is
left out by its device, so a program and a person can be told apart. When the program clicks in
the window by itself, start with `--notice-seconds 0`: the notice on the screen takes a click on
its cross.

The folder can be read while it grows: `manifest.json` (`state`, `description`),
`action_events.jsonl` (one line per action) and `action_frame_index.jsonl` (one line per
picture with `phase` and `event_id`). The README of the package describes the fields.
`interrupted` means that the connection was lost; the pictures received before are complete.
Nothing deletes recordings automatically: the program that asked for them removes them.
