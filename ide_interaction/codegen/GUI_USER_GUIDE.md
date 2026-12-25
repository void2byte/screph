# Screph Code user guide

## 1. What Screph Code is

`Screph Code` is the code editor built into Screph, with a coding agent. The agent
writes and edits the application program using the saved project: its images, areas,
processing results and annotations.

With each request the agent receives:

- your message and its attachments
- the active file, the selected text and unsaved changes in the open files
- the previous messages of the conversation
- the prepared project materials, when the project was handed off from Screph or its
  `JSON` is selected in the window and the agent works without commands (see section 7)

## 2. Before you start

Three things are needed:

1. **The code tool.** On the project panel click `Change...` to open the save
   settings. Set `Where to open code` to `Screph Code`. This is the default. If another
   tool is selected there (`Trae`, `PearAI`, `Codex VS Code`, `Codex for Windows`), the
   project is handed off to that tool.
2. **A model connection.** Set it up in `Model connections`. Screph Code works through
   Codex (a ChatGPT or OpenCodex connection) or through OpenHands (a connection profile
   for an API or a local model).
3. **A model.** Select it in the list under the message field of the Screph Code window.

The `Code editor` list in the `Code and IDE` settings is a separate setting. It does not
change the tool selected in the save settings.

## 3. How to open Screph Code

### The `Hand off to Code` button

The `Hand off to Code` button on the project panel saves the project and passes it to the
selected tool. The Screph Code window opens with the project folder. If a window for this
folder was already opened from the project panel, that window is used.

Before the handoff Screph asks how to pass the project files:

- use the original files: the agent and the created program can change the project itself
- create a full copy: changes to the copy are not returned to the original automatically
- copy only the selected categories: the rest stays shared with the project

You can save the answer and turn the question off. To change it later, open the
`Code and IDE` settings, the `Transferring the project to agents` block.

### Handoff on every save

The save settings contain two independent options:

- `Open Code after saving`: every ordinary save also hands the project off. Off by default.
- `Start agent when handing off to Code`: the agent starts immediately after the handoff.
  On by default. When it is off, the prepared request stays in the message field, and you
  send it yourself.

To save without a handoff, open the menu of the save button and choose `Save only`.

## 4. What the handoff fills in

After a handoff the Screph Code window already contains:

- the project `JSON` and the workspace folder
- the project instructions `AGENT_INSTRUCTIONS.md` and the other prepared materials, which
  are added to the first request
- the request text in the message field

To select a project in the window yourself:

1. Choose `File → Select project JSON…`. The folder of this file becomes the workspace
   folder.
2. If the code is in another folder, choose `File → Select workspace folder…`.

The current paths are shown on the left, under the collapsible `Project` heading.

## 5. Window map

### Left: files and objects

- `Files` shows the workspace folder. Double-click a file to open it. The context menu
  creates, renames and moves files to the recycle bin. These actions are unavailable while
  the agent is working.
- `Objects` lists the project objects and the places in the code related to them.

### Center: editor and tools

The editor keeps every open file on its own tab. The toolbar above it opens and saves
files, and runs, debugs, stops and restarts the program.

`Output and tools` is below the editor:

- `Output`: the messages of the running program
- `Terminal`: a command line in the workspace folder
- `Plan` and `Plan steps`: what the agent intends to do and has done
- `Agent requests`: questions and confirmations the agent is waiting for
- `Changes`: the changes of every edited file
- `Materials`: long answers of the agent
- `Debugging`: breakpoints, variables and the call stack

### Right: agent chat

The header contains the conversation history, search, the button that opens Codex Desktop
and the conversation actions menu. The message field is at the bottom. Under it are:

- `Attachments and tools`: files, skills and agent parameters
- `Agent access`: what the agent is allowed to do (see section 7)
- the model of this conversation
- voice input
- the send button, which becomes a stop button while the agent is working

### Panels and shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+B` | Show or hide the file explorer |
| `Ctrl+Alt+B` | Show or hide the agent chat |
| `Ctrl+J` | Show or hide `Output and tools` |
| ``Ctrl+` `` | Show or hide the terminal |
| ``Ctrl+Shift+` `` | New terminal |
| `Ctrl+O`, `Ctrl+S`, `Ctrl+Shift+S` | Open, save, save as |
| `F5`, `Shift+F5`, `Ctrl+Shift+F5` | Run, stop, restart |
| `F6`, `F9` | Start debugging, set or remove a breakpoint |

`Restore panel layout` returns the panels to their places. It is in the view menu, which
the English interface shows as `Kind`.

## 6. How to generate code

1. Hand the project off with `Hand off to Code`, or select the project in the window.
2. If the agent has started by itself, wait for the result. Otherwise check the request in
   the message field or write your own.
3. Select `Agent access` and the model.
4. Press `Enter` or the send button. `Shift+Enter` starts a new line.
5. Follow the work in the chat and on the `Plan steps` tab. If the agent asks a question,
   answer it on the `Agent requests` tab.
6. Check the result on the `Changes` tab and open the created file from `Files`.
7. Run the program with `F5`.

## 7. Working with the agent

### Agent access

| Mode | What the agent can do |
|---|---|
| `Read-only` | Read files and answer |
| `Editing` | Read and change files without running commands |
| `Agent` | Change files and run commands |

`Agent` is selected by default. It also needs the `Allow agent commands` checkbox in
`Attachments and tools → Agent parameters`. The checkbox is on by default. Selecting
another mode clears it; turn it on again when you return to `Agent`.

In `Agent` mode save all changed files before sending. With unsaved files the request is
not sent.

In `Read-only` and `Editing` modes Screph prepares the materials of the selected project
for every message and can ask how to pass the project files. In `Agent` mode this happens
only during a handoff from Screph.

### Files and selected text

The active file and the selected text are passed with the message automatically. To add
other files:

- drag them into the message field
- choose `Attachments and tools → Attach files…`
- use the context menu of the message field: `Attach current file` or
  `Attach selected project file`

The same menu inserts a reference to the current file or to the selected text.

### Engine and model

The engine is selected in `Attachments and tools → Agent parameters`: by connection,
`Codex` or `OpenHands`. The engine and the model cannot be changed while the agent is
working.

### Conversations

`Conversation history` opens earlier conversations and starts a new one. Each workspace
folder and each connection has its own list.

`Conversation log` in the conversation actions menu shows the steps of the last saved
request.

### Codex Desktop

The `Open workspace folder and draft in Codex Desktop` button passes the folder and the
text of the message field to the Codex application. Send the message there yourself. The
answer is not returned to Screph.

The transition requires a ChatGPT connection, saved files, no attachments and no running
request.

## 8. Checking changes

The agent writes its edits to the files directly, without a separate confirmation. After
the request:

1. Open the `Changes` tab and select a file. Added and removed lines are highlighted.
2. Click `Open in Code` to compare the two versions in the editor.
3. If the edit does not suit you, roll it back (see section 9) or describe the correction
   in the next message.

To discuss a change before it is made, use `Read-only`, then switch to another mode.

`Changes` does not include files changed by the agent's commands. Check those files
yourself.

## 9. Rollback and materials

### Rollback

- `Agent edits → Roll back the agent's latest edit` restores the file as it was before the
  latest edit.
- `Agent edits → Edit history` shows the list of edits. `↩️ Roll back selected` cancels the
  selected edit and all later ones.

The history keeps the latest 50 edits made by the agent with its file tools. Changes made
by commands are not in it.

A rollback is refused if the file has changed after the edit or has unsaved changes in the
editor. This protects your own work.

### Materials

An answer that contains code or is very long is also saved on the `Materials` tab.
`Open in Code` opens it as a new unsaved document. `Delete` removes it from the list.

## 10. Running and debugging

`F5` saves the active file and runs it. Only `.py` files can be run. The messages appear on
the `Output` tab. `Run → Run history` lists the runs of the current window.

`F6` starts the debugger for the open Python file. The agent does not accept requests while
the debugger is active.

If the program stops with an error, copy the message from the `Output` tab into the chat
and ask the agent to fix it.

## 11. Screph Code settings

Open them with `Agent → Screph Code settings…`.

- `New code tasks`: the general code tool, `Screph Code` or `Codex Desktop`. The project
  panel uses the tool from the save settings.
- `Model for Screph Code`: the model and local usage statistics.
- `Monaco editor`: theme, font, indentation, word wrap, minimap.
- `OpenHands workspace`: local execution or a remote agent server with a shared folder.
- `Default paths`: saved folder paths. They do not change the folder of the open window.
- `Runtime-dependencies`: a check of the components needed to run programs. `Set Python`
  and `Set automation` open the component manager, where the installation is done.

The model and the code tool are saved as soon as you select them. For the other settings
click `Save settings`.

Connections and access keys are configured separately: `Agent → Connections and models…`.

## 12. If something goes wrong

| Problem | What to do |
|---|---|
| `Hand off to Code` is disabled | Select a tool in the save settings, `Where to open code` |
| Screph reports that the code tool is unavailable | Screph Code is missing or turned off in this build. Select another tool |
| The project is saved but not handed off because of file conflicts | Resolve the conflicts of the result files and hand off again |
| No model or no connection | Choose `Agent → Connections and models…`, then `Agent → Check connection`. The result is shown in `Conversation details` in the conversation actions menu |
| The message is not sent | Read the status line under the message field. In `Agent` mode save the files and check `Allow agent commands` |
| The agent is waiting | Open `Agent requests` and choose `Reply` or `Reject` |
| The context was shortened | Shorten the message, remove attachments or start a new conversation |

### Stopping a request

The stop button cancels the current request. When a request is stopped or fails, Screph
restores the files changed by the agent's file tools. If a file cannot be restored safely,
the reason is shown on the `Changes` tab. Changes made by commands are not restored.
