# Working through Screph

For an agent which was asked to connect to Screph or to do something in it. Screph is a desktop
program for image markup, recognition and screen capture. You keep your own chat, model and rights
and work in the running program through its MCP tools. Its source code is not needed for that.

## Connect

If you already have tools named `screph_app_…`, use them and go to "Work".

Otherwise call the same tools from a terminal; no settings are changed:

```text
<python> <program>/ai_agent/external/client.py --data-dir <data> status
```

| Part | Where it is |
| --- | --- |
| `<program>` | The folder which holds `ai_agent`: `app` inside an installed Screph, the root of a source checkout |
| `<python>` | Any Python 3.10 or newer, without packages; in a source checkout the one in `.venv` |
| `<data>` | The folder `ScrephData` in the root of the installed program or of the checkout. Linux: `~/.local/share/screph`, macOS: `~/Library/Application Support/Screph`. `SCREPH_CONFIG_DIR` replaces it |

A personal skill named `screph`, if you have one, holds this command with the paths filled in.

- `ui_ready: true` in the answer: Screph is ready.
- The request failed: put `--discover` in place of `status`. An empty list means that Screph is closed.
  Start `<program>/screph.exe`, in a checkout `<python> main.py`, in the background, because it is a
  window which stays open. Repeat `status` until `ui_ready` is true.
- Several instances: ask the person which one, then add `--instance-id <id>` to every call.

## Work

```text
<client command> tool screph_app_instructions
<client command> tool screph_app_skills
<client command> tool screph_app_skills --arguments -
<client command> catalog
```

1. Read `screph_app_instructions` first: the complete rules.
2. `screph_app_skills` lists the skills. Read the ones for your task, beginning with
   `{"operation": "read", "skill_id": "screph.project-workflow"}`. Without a running Screph the same
   texts lie in `<program>/runtime/agent_skills/builtin/<name>/SKILL.md`.
3. `catalog` gives `{"tools": [...]}`, every tool with its schema. It is long: write it to a file and
   search there.
4. To open a project take `sha256` from `screph_app_inspect_project` and `revision` from
   `screph_app_inspect_document`, and give both to `screph_app_open_document`. A new project needs
   only the revision. Then read `screph_app_document_operation_status` until it is completed.
5. Change a project inside a task: `screph_app_open_task`, then `screph_app_task_tool` with its
   `control_task_id`, at the end `screph_finish`.

`--arguments -` reads the JSON from standard input, so no shell has to quote it.

From a terminal every call is a new client which remembers no conversation. Give `screph_app_inbox`
the `conversation_id` which `screph_app_open_task` returned or the person told you; without it the
answer is `conversation_required`.

`screph_app_view` tells in words what the person has open. The picture of the shown frame comes with
`screph_context` of a task, if the person allows it in Settings → Agents: "Allow images" and
"Default context contents: Text and images", both off at first. Without them `delivered_images` is
empty: ask the person, do not look for a way round. `--images <folder>` saves the pictures of an answer
as files and puts their paths into it: open those files to see them.

## For every new chat

Only the person decides about your settings. For a permanent connection they open
Settings → Agents → Connect agent… in Screph. Do not write into your settings unasked.
