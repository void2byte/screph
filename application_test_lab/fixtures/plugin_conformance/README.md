# Checking Screph's Public Interfaces

This folder contains the source of a test plugin with the ID `lab.conformance`. Screph
does not install it automatically. The plugin uses only public contracts and does not need
the Screph sources.

`application_test_lab.plugin_conformance_fixture.emit_fixture` creates a new copy outside
any Git working tree. Besides the plugin, the copy contains `source.png`,
`workspace/probe.txt`, `package/README.md`, the ownership marker `.conformance-owner.json`
and the receipt `fixture-receipt.json` with the SHA-256 of the other files. The call does
not connect the plugin. Connect the created folder with "Connect folder…" in the
"Extensions" window, then restart Screph.

Installing the plugin does not trigger any of its buttons. The plugin does not use the
network, install dependencies, launch an application program, call a model, run CV
processing or simulate input. It does not open or change the main settings or the account.
`DATA_ACCESS.json` lists everything the plugin reads and changes.

## Panels and names

The manifest has four entry points. The plugin titles shown in the interface are in Russian;
they are set in `screph-plugin.json` and in the entry point modules.

| Entry point | Where the panel appears | Panel object name |
| --- | --- | --- |
| `application` | "Extensions" window | `conformanceApplicationPanel` |
| `mode` | CV panel, context `lab_conformance` of the GUI automation mode | `conformanceModePanel` |
| `code` | Screph Code | `conformanceCodePanel` |
| `workspace` | Selector, Capture, CV, Learning, Agent and Runtime | `conformanceSelectorPanel`, `conformanceCapturePanel`, `conformanceCvPanel`, `conformanceLearningPanel`, `conformanceAgentPanel`, `conformanceRuntimePanel` |

The `workspace` entry takes the middle part of the name from `workspace_kind` in
`host.describe()`. Code uses only its own entry and does not get a second panel.

All objects of a panel share its prefix, for example `conformanceMode`:

- buttons: prefix and operation, for example `conformanceModeIncrement`;
- menu command: `…MenuIncrement`. In the `workspace` entry, the menu command, the toolbar
  command `…ToolbarIncrement` and the toolbar label `…ToolbarLabel` are added only if
  `host.describe()` lists the slot;
- `…Status`: a short status. Its `conformanceReceipt` property contains the exact JSON
  receipt;
- `…Receipts`: the last 100 JSON receipts.

The `mode` entry also adds the label `conformanceModeHeader`, and the `code` entry adds
`conformanceCodeSidebar`.

## Receipt statuses

- `ok`: the operation succeeded.
- `rejected`: the interface refused a deliberately invalid call, as expected.
- `unavailable`: the host does not offer the interface, or a prerequisite is missing.
- `error`: an unexpected failure, including an invalid call that was accepted.

If the host does not offer an interface, its buttons are not created. The panel records an
`unavailable` receipt for each of them instead.

## Common buttons

Every panel has these buttons:

- `UI` tab: `Increment`, `MutateChild`, `HideChild`, `AddChild`, `Describe`. They change
  only the plugin's own elements. `HideChild` toggles visibility. A second `AddChild` in the
  same panel gives `error`.
- `Negative` tab: `RequireActive`, `UnknownService`, `InvalidSlot`. `RequireActive` gives
  `ok` while the host is active. This tab also contains the invalid calls of the other
  groups.
- `Lifecycle` tab: `StartJob`, `CancelJob`, `Lifecycle`.

`StartJob` runs a bounded job through the public `mode_plugins.jobs.QtJobController`:
150 checkpoint passes of 10 ms each, with a 3 s timeout. When it ends, the panel records a
`JobFinished` receipt with the status of the job itself, for example `succeeded` or
`cancelled`.

When the host closes, the plugin requests shutdown once. The transition blocker stays until
the job has actually stopped, and a late result does not change the UI. The panel cannot
confirm its own removal, so a checking scenario must verify from the host side that the Qt
objects are destroyed and the surfaces are restored.

## Mode panel

These buttons are on the `Data` tab; the invalid calls are on `Negative`.

- Image and regions: `ImageSnapshot`, `Capture`, `PreviewRegions`, `ApplyRegions`,
  `DiscardRegions`. Invalid calls: `ReuseRegionToken`, `InvalidRegions`.
- CV pipeline: `CVRead`, `CVPreview`, `CVApply`, `CVDiscard`, `CVPublish`. Invalid calls:
  `CVReuseToken`, `CVInvalid`, `CVPublishAgain`.
- Target platform: `TargetRead`, `TargetSelect`, `TargetRestore`, `TargetPrepare`,
  `TargetOpenCode`, `TargetOpenPackage`. Invalid call: `TargetInvalid`.

Changes require the `project_id` of an **already created disposable project**, passed to
`emit_fixture`. That project must be open. For region and pipeline changes, the
`source.png` from the same copy must also be open: the plugin compares the SHA-256 of its
RGBA pixels. Otherwise the buttons return `unavailable`.

`PreviewRegions` proposes a rectangle of type `REGION`. `CVPreview` proposes one `canny`
step with the default parameters from the catalog. Both check the catalogs returned by the
ports first and return `unavailable` if the ID is missing. Do the same in your own plugin:
a type such as `OBJECT` does not exist in every mode.

Apply consumes the preview token, so each new apply needs a new preview. Applying regions
also makes the captured image stale: click `Capture` again before the next preview. To undo
applied regions, use the standard undo in Selector.

`CVPublish` works only after `CVApply`, while the applied pipeline is unchanged.
`CVPublishAgain` repeats the publication under the same name without overwrite and must be
rejected.

`TargetPrepare` saves the project. `TargetOpenCode` saves it and opens Code.
`TargetOpenPackage` opens the `package` folder in Code.

## Code panel

Open in Code the exact `workspace` folder named in the receipt.

- `Data` tab: `Snapshot`, `OpenFile`, `StageTask`. Invalid calls on `Negative`:
  `OutsidePath`, `BadGeneration`, `InvalidTask`.
- `Ports` tab: `Documents`, `DocumentRead`, `DocumentPreview`, `DocumentApply`,
  `DocumentDiscard`, `DocumentSave`, `DocumentStatus`, `DocumentCancel`. Invalid calls on
  `Negative`: `DocumentReusePreview`, `DocumentStale`.

`OpenFile` opens `probe.txt` or switches to the already open document without reloading it.
Use it to check that unsaved changes are kept. `StageTask` appends text to the task draft
and never sends the task.

The document buttons work only with the open `workspace/probe.txt`. The plugin finds its
document ID by the exact path in the Code snapshot. If a receipt has the state `pending`,
click `DocumentStatus` until the state changes, and limit the number of attempts. After
`DocumentSave`, `verify_fixture` accepts the changed `probe.txt` only with
`allow_owned_changes=True`.

## `Ports` tab

- `UiCatalog`, `UiHide`, `UiRename`, `UiReset`, `UiAction`; on `Negative`: `UiStale`,
  `UiUnknownAction`. Code and the `workspace` panels have them. Click `UiCatalog` first: it
  fills the `…Surface` list with the surfaces published by the host, except settings and
  account. `UiRename` returns `unavailable` if the title is read-only. `UiAction` runs one
  available action from a fixed list: a Selector or Code panel toggle or Runtime refresh.
  It does not launch a target.
- `PreferencesRead`, `PreferencesWrite`, `PreferencesRestore`; on `Negative`:
  `PreferencesStale`. They change only the preferences of this plugin ID.
- `AppearanceRead` reads only `language` and `ui.theme`. It is available in every host that
  offers `settings.appearance`, including the "Extensions" window. It cannot change settings
  or control the main window.
- `AgentRead`, `AgentStage`; on `Negative`: `AgentStale`. They work with the draft of their
  own Agent window and never send it.
- `SelectorRead`, `CaptureRead`, `LearningRead`, `LearningClasses`, `LearningSamples`,
  `RuntimeRead`, `RuntimeActions` only read data.

## `Data ports` tab

| Area | Buttons | Invalid calls on `Negative` |
| --- | --- | --- |
| Selector | `SelectorQuery`, `SelectorQueryPage`, `SelectorInspect`, `SelectorPreviewRename`, `SelectorApply`, `SelectorDiscard` | `SelectorReuseToken` |
| Capture | `CapturePreview`, `CaptureApply`, `CaptureDiscard`, `CaptureRestore` | `CaptureReuseToken` |
| Learning | `LearningPreviewExcluded`, `LearningPreviewReview`, `LearningPreviewLabel`, `LearningApply`, `LearningDiscard`, `LearningRestore` | `LearningReuseToken` |
| Runtime | `RuntimeIncrement` | `RuntimeStale`, `RuntimeUnknownAction` |

Selector changes have the same `project_id` and `source.png` requirements as the mode
panel. `SelectorPreviewRename` proposes a new name for the rectangle created by
`ApplyRegions`, so apply the regions first.

For Capture and Learning changes, pass the IDs of already prepared disposable data to
`emit_fixture`: `bindings={"capture_timeline_id": …, "learning_draft_id": …}`. Both keys are
optional. If the open timeline or dataset has a different ID, the buttons return
`unavailable` and its data does not change. `LearningPreviewLabel` works only with
classification datasets; the excluded flag and review state work with other supported
dataset types too.

`RuntimeIncrement` and `RuntimeStale` work only with the target `lab.plugin_conformance`,
which the Test Lab scenario creates. The `increment` action with an empty payload increases
a counter in memory. Any other target gives `unavailable`. No devices, processes, models or
network are needed. `RuntimeUnknownAction` launches nothing.

## Interface restrictions

The mode policy hides `cv.automatic` and `cv.secondary`, allows only the `canny` and
`adaptive_threshold` steps, and sets `allow_temporal_structure=False`. The Code entry hides
`code.objects` and `code.materials`. The plugin's policies hide no other surfaces.

## Test Lab scenarios

`plugins.conformance.exercise` checks the connected plugin after a restart. It needs an
isolated Test Lab session, `fixture_path` and `fixture_receipt_sha256` (the SHA-256 of
`fixture-receipt.json`). Run it once per Screph process: panels that stay open keep the
result of `AddChild`, and a second run fails. The CDK guide `modules/testing.md` gives the
full order of runs.

`require_writable=true` makes the scenario prepare its own disposable data: a known Canvas
image, one PNG frame in Capture and a classification draft with one class and one sample.
Before the run, Capture must be empty and inactive, and Learning must be idle. The scenario
writes the IDs of this data only to the ownership marker and `fixture-receipt.json`; the
plugin sources and manifest do not change. The previous receipt is kept in the evidence as
`original-fixture-receipt.json`. Cleanup restores the Canvas, the Learning dataset and the
Capture selection. Without this parameter, write checks that lack data are recorded as
`unavailable`.

`disable_after=true` selects this plugin in the "Extensions" window and clicks "Disable".
The scenario saves `disable.json`, its SHA-256 and the restart notice.

`plugins.conformance.absent` then checks in a new process that the plugin is gone. It takes
`fixture_path`, `disable_receipt`, `disable_receipt_sha256` and `fixture_receipt_sha256`.
If the first run used `require_writable=true`, pass the value of
`rebound_fixture_receipt_sha256` from its evidence as `fixture_receipt_sha256`.
