# Screph CDK: contracts of the whole program

The CDK is for an AI agent that is asked to extend Screph and has the installed program
and this archive, but no source code. It describes the connection points, library APIs,
data, effects and lifecycle of all the main subsystems. The contract covers the whole
program; an extension for one domain uses only a part of it.

The archive contains these machine-readable files:

- `contract.json`: the common catalog of modules and operations;
- `api-index.json`: declarations of public Python symbols with their import, signatures,
  fields and methods. They are extracted from the current code without importing it and
  without function bodies;
- `schemas/`: versioned JSON Schemas;
- `manifest.json`: the SHA-256 and size of every other file in the archive.

They are added when the CDK is exported, so the `docs/cdk` folder of the source repository
does not contain them. A description of an interface grants no authority over the running
application.

The [data map](DATA_ACCESS_MAP.md) and its
[machine-readable catalog](DATA_ACCESS_MAP.json) list, by owner, the data you can read or
change, the actions you can start, the preconditions and the data that is closed. For a live
host check `host.describe()`. If a service is not listed there, it is unavailable: do not
look for a private owner instead. Extensions cannot change the main settings and account
window. The other work areas are connected by their owners.

## What is called a module here

The word "module" has several meanings in Screph. The entities below have different
registries and lifecycles.

- A **program module** is a subsystem with its own owner of data and operations, for
  example Capture or Learning. The files `modules/*.json` describe the contracts of these
  subsystems. Their `id` does not register a plugin.
- A **Selector tree module** is a saved slice of a markup subtree: `module.json`, a Python
  helper and links to assets. It is used to automate a separate part of an interface.
- A **project data module** in `project_core` is a registered project document with its own
  identity, version, owner and materiality (`material` or `derived`).
- A **connected extension** is a local folder with `screph-plugin.json` or an installed
  Python package with the entry point `screph.mode_plugins`.

## Program map

| Owner | Contract |
| --- | --- |
| Extensions, discovery, lifecycle, Qt jobs | [Extensions](modules/extensions.md) |
| Windows, tabs, docks, menus and visibility | [Shell](modules/shell.md) |
| Settings schemas, providers, storage and a plugin's own values | [Settings](modules/settings.md) |
| Sources, frames, windows, video and timeline | [Capture](modules/capture.md) |
| Canvas, areas, objects and markup | [Selector](modules/selector.md) |
| CV operations, OCR, workflows, results and custom code | [Vision](modules/vision.md) |
| Canonical project, versions, snapshots and artifacts | [Project](modules/project.md) |
| Application programs, recognition, input and runtime | [Automation](modules/automation.md) |
| LLM, Agent, tools, roles, session leases | [Agent](modules/agent.md) |
| Code, editors, Handoff and running the result | [Code](modules/code.md) |
| Datasets, training, evaluation and model delivery | [Learning](modules/learning.md) |
| Capabilities, probes and readiness | [Capabilities](modules/capabilities.md) |
| Data inventory, cleanup, support and feedback | [Privacy](modules/privacy.md) |
| Accounts, OAuth and the credentials boundary | [Accounts](modules/accounts.md) |
| ROS, CNC and domain integrations | [Integrations](modules/integrations.md) |
| Delivery, documentation and translations | [Delivery](modules/delivery.md) |
| Voice sessions and providers | [Voice](modules/voice.md) |
| Application checks and reports | [Testing](modules/testing.md) |

## How to read availability

| `status` | What the agent may rely on |
| --- | --- |
| `public_python` | A named library API. Working with data of the running application may also require an object or a session supplied by its owner. |
| `host_port` | A service issued by a specific active host, which checks its scope. |
| `leased_transport` | An existing transport, for example the Agent tools. It works only with a current session issued by the application, and the session can be revoked. |
| `owner_spi` | An internal connection between parts of the program. An external package cannot use it. |
| `proposed` | A description of a missing contract. The call is not implemented. |

The status applies to one operation, so operations of the same module can differ. For
example, an extension can use the settings library with its own store and keep its own values
through `plugin.preferences`. It cannot register a settings provider in the running Screph:
that needs a new owner port. The common catalog shows both cases. A module described in the
CDK can therefore still have internal parts that are closed to extensions.

## Starting to implement an extension

1. Describe the result in terms of the domain and list the effects: own window, reading a
   frame, markup, changing CV, saving, starting a process, input, network.
2. Match each effect with an operation ID from `contract.json` and check its `status`.
3. Work in the personal folder of the extension. To create it, the user opens
   "Extensions…" → "Create with the Agent…". Screph creates the folder with the CDK, a
   manifest and a code template, then opens a "Code work" task in Screph Code. The task is a
   draft until the user sends it.
4. After the extension is checked, the user connects its folder in the same "Extensions"
   window with "Connect folder…" and restarts Screph.

A mode or context can also be installed as a Python package in the Screph environment. The
package declares the entry point `screph.mode_plugins` and is found at the next start. Other
owners provide library calls, formats and the current Agent transport under the terms of
their contracts.

For UI use only the published slots and surfaces. The QWidgets you create belong to the
extension. The visibility of existing blocks belongs to the shell owner; an extension hides
a block through a separate reversible overlay. Persistent settings, local window geometry,
project documents and secrets have different owners. Do not gather them in a database of
your own.

To call application tools, use the limited session that the application issues. Request its
current catalog and exact schemas with `screph_catalog`. The CDK files do not open a
permanent MCP port and do not create an access token.

If the external interface you need is missing, describe it in `extension-requirements.json`
according to the [schema](extension-requirements.schema.json). This gives the Screph
developers a request they can verify. Do not guess how the closed part is implemented.

Continue with the [instructions for the agent](AGENTS.md),
[end-to-end processes](WORKFLOWS.md) and
[versions and availability](COMPATIBILITY.md).

If an installation fails or an interface disappears, see
[extension diagnostics](modules/extensions.md#diagnostics-for-the-author-and-the-agent).
"Refresh" in the "Extensions" window shows connection errors and the latest errors of all
live hosts. `runtime_diagnostics()`, called in the GUI thread, returns the host errors as
machine-readable records. They contain no exception text or paths and give no access to
the owners.
