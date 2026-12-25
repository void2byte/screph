# Application Test Lab: controlled verification of the application

Application Test Lab runs test scenarios against the full Screph application with an isolated configuration and workspace. Its CLI needs a compatible installed developer environment. The CDK contains only the description of the contract and data; it does not include the harness sources or a ready launcher.

To list the available scenarios:

```text
python -m application_test_lab catalog
```

The command returns JSON with stable scenario IDs, parameters and profiles without starting Screph. For an already existing session that belongs to you:

```text
python -m application_test_lab control --session SESSION/control.json status
python -m application_test_lab control --session SESSION/control.json report
```

`SESSION/control.json` is the descriptor of your own panel. The panel writes it to its session folder when it opens and deletes it when it closes. The descriptor contains `format` (`screph.test-lab-control.v1`), `protocol_version` (**2**), `server_name` and `pid`. The first message from the panel (hello) must have the role `test-lab-control`. A stale descriptor, or one that belongs to someone else, gives no right to control any process, including an ordinary Screph instance.

Among the `control` commands, only `run` and `replay` execute scenarios. They start the managed Screph process if it is not running and change the isolated test workspace. Example for the same session:

```text
python -m application_test_lab control --session SESSION/control.json run --scenario SCENARIO_ID --repetitions 2
```

Take the scenario ID and its parameters from the catalog. The command waits for the report for up to `--timeout` seconds (600 by default). When this time runs out, the command returns an error but the plan keeps running: read the result with `status` and `report`, or stop the plan with `cancel`. With `--no-wait` the command submits the plan and returns at once.

`--plan`, `--profile` and `--scenario` are mutually exclusive. Without any of them, the `canvas` profile runs. `--parameter NAME=VALUE` applies to every selected scenario that accepts this parameter; `--parameter SCENARIO_ID:NAME=VALUE` applies to one scenario.

The protocol accepts only a fixed set of commands. It does not accept arbitrary Python, a PID or a UI action. Approval of published code (`approve-reviewed-code`) requires a completed review and the exact source and contract digests; calling the command does not replace the review.

To finish a session:

1. Save the evidence you need.
2. Run `shutdown` and repeat `status` until it shows `process_running=false`.
3. Read `report` again. When the process exits, `process_exit_code` and `shutdown_status` are added to the report, and a nonzero code changes the report status to `failed`.
4. Run `close`. It is rejected while the managed process is running.

Use this sequence only for your own session and its managed process. Do not close the user's Screph or IDE, or other people's panels.

Evaluate the steps, the report status, restoration and the final `process_exit_code` and `shutdown_status` separately. A passed check on a fixture, a replay, a live system or an installed package qualifies only that kind of check.

## Operations and limitations

`public_python` is an existing library API or a documented Python CLI; `leased_transport` is the commands of a specific owned endpoint; `owner_spi` is internal integration without promised external access. A `library_only` entry in the API inventory does not give access to the current application owner.

### testing.catalog

Status: `public_python`. Scope: `installed_developer_tool_catalog`. Thread/lifecycle: `caller_without_screph_launch`.

Returns JSON scenarios/profiles with stable scenario IDs and supported parameters without starting the application.

Access: CLI: python -m application_test_lab catalog

Contract: `python -m application_test_lab catalog`.

Effects: `read_static_scenario_catalog`, `serialize_supported_parameters`.

- A compatible developer tool environment must be installed. The CDK reference does not contain the tool and does not prove that it works in a packaged Screph build.
- A scenario in the catalog does not prove that its model, driver, GUI process or other prerequisite is available and works.
- Do not use `--profile all` by default for an ordinary check.

### testing.owned_session_descriptor

Status: `leased_transport`. Scope: `one_explicit_owned_test_lab_panel`. Thread/lifecycle: `qt_local_control_connection`.

The `screph.test-lab-control.v1` descriptor contains `protocol_version` 2, `server_name` and `pid`. Hello must have `role=test-lab-control`. `control` connects only to the panel named in the descriptor; it does not search for an ordinary Screph or attach to it.

Access: CLI with exact existing session descriptor

Contract: `python -m application_test_lab control --session SESSION/control.json status|catalog|report`.

Effects: `attach_to_explicit_control_endpoint`, `read_session_status_and_report`.

- Use only the descriptor of your assigned session; a stale descriptor grants no authority over another process.
- One agent connection is accepted at a time; the user can still operate the panel.
- The descriptor is deleted when the panel closes; the server name is session-specific.
- Wire protocol version 2 uses JSON lines: a request up to 1 MiB, a response up to 16 MiB. `request_id`, `command` and the version are checked.
- This local transport serves one session. It provides no generic RPC, Python evaluation or control of arbitrary processes.

### testing.run_plan

Status: `leased_transport`. Scope: `explicit_owned_test_session_and_selected_scenarios`. Thread/lifecycle: `sequential_managed_application_lifecycle`.

Runs the same validated RunPlan that the panel and the batch command use. `--plan`, `--profile` and `--scenario` are mutually exclusive; `--scenario` can be repeated.

Access: CLI control run on the same descriptor

Contract: `python -m application_test_lab control --session SESSION/control.json run --scenario ID [--parameter [ID:]NAME=VALUE] [--repetitions N] [--no-wait]`.

Effects: `mutate_isolated_test_workspace`, `drive_test_gui`, `possible_explicit_model_or_hardware_checks`, `write_evidence_reports`.

- Without `--no-wait` the command waits for the report until `--timeout` expires. It returns 0 only if the report status is `passed`, otherwise 2. After `--no-wait`, use `status`, `report` and `cancel`.
- Parameters are strictly checked against the catalog. `--repetitions` accepts 1 to 20 (default 1), `--timeout-multiplier` 1 to 10 (default 3).
- Scenarios use an isolated config and workspace and save restoration results, diagnostics and evidence. A fixture does not replace the ordinary application or project.
- External checks, ML checks and checks that spend model usage need their own prerequisites and authorization. Do not replace a `blocked` result with a passing simulation.
- Fixture, replay, live and package qualification are separate. Passed steps do not qualify a run whose process exited with a nonzero code.
- `approve-reviewed-code` requires a real review of the exact task, action and step IDs and the source and contract digests; the CLI does not create such a review. The command works only while the `agent.explorer-items.external` scenario is active.

### testing.replay_and_diagnostics

Status: `leased_transport`. Scope: `same_owned_session_and_report`. Thread/lifecycle: `managed_endpoint_with_bounded_requests`.

`replay` takes the validated plan from a saved report and runs it again with the same parameters and seed, so it also has the effects of `testing.run_plan`. It does not restore a process checkpoint. `thread-snapshot` covers only the current managed process.

Access: python -m application_test_lab control

Contract: `control --session SESSION/control.json replay --report-file REPORT; control --session SESSION/control.json --timeout 15 thread-snapshot; control --session SESSION/control.json verification-log --after-sequence N`.

Effects: `restore_validated_plan_parameters`, `read_report`, `capture_bounded_python_thread_locations`.

- `thread-snapshot` does not accept arbitrary code, a PID or an output destination. The snapshot contains no local variables, source lines or absolute source paths.
- Snapshot limits: 64 threads, 24 frames per thread, 128 KiB per file, 32 snapshots per session. Check the returned `pid`, `path` and `sha256`.
- A snapshot needs a GUI that still responds. A failed snapshot does not prove the state of the worker.
- `verification-log` returns up to 100 events whose sequence number is greater than `--after-sequence`. To continue, pass the returned `next_sequence`.
- The report format is `screph.application-test-run-report.v1`. Keep `failed`, `cancelled` and `blocked` results and incomplete model usage data.
- Fixtures must remain available: `replay` does not restore deleted inputs or silently replace them.

### testing.session_shutdown

Status: `leased_transport`. Scope: `owned_panel_and_its_managed_child`. Thread/lifecycle: `bounded_controller_cleanup`.

`cancel` stops the plan. `shutdown` asks the managed application to exit and first cancels a plan that is still running. `close` closes your own panel.

Access: python -m application_test_lab control

Contract: `control --session SESSION/control.json cancel|shutdown|status|close`.

Effects: `cancel_current_plan`, `shutdown_owned_screph`, `close_owned_panel`.

- First collect evidence, then run `shutdown`, check that `status` shows `process_running=false`, then run `close`.
- Do not close the user's ordinary Screph, IDE or someone else's panel.
- Evaluate the report status and the final `process_exit_code` and `shutdown_status` separately.
- After a forced termination, `failed`, `cancelled` or incomplete evidence does not become `passed`.

### testing.explicit_gui_or_batch_start

Status: `public_python`. Scope: `new_explicit_isolated_test_session`. Thread/lifecycle: `qt_panel_or_batch_controller_with_managed_child`.

`gui` opens a panel for a new session and writes `control.json` to `--session-root`. `run` executes a plan without a panel, through the same controller. Both are real actions; `catalog` and `control status` never start them.

Access: CLI gui/run commands; caller must explicitly request this lifecycle

Contract: `python -m application_test_lab gui --session-root SESSION; python -m application_test_lab run --scenario ID --config-root CONFIG --workspace-root WORKSPACE --report REPORT [--platform windows|offscreen]`.

Effects: `open_test_panel`, `launch_managed_screph`, `run_selected_plan`, `write_session_descriptor_and_report`.

- Use `--project-root`, `--python` and `--model-config-root` only as explicit settings of a compatible installed tool; `gui` accepts only the first of them. Do not present the reference package as a ready launcher.
- `run` requires `--config-root`, `--workspace-root` and `--report`. The default platform `offscreen` shows no windows but still starts a real Qt process.
- For a new independent run, use fresh isolated roots. To repeat a plan within one session, use `--repetitions`.
- If you already own a session, shut it down and close it before you open another panel.

### testing.dto_library

Status: `public_python`. Scope: `library_owned_plan_and_report_metadata`. Thread/lifecycle: `caller`.

The library DTOs describe the identity, parameters, status and evidence of a scenario and the format versions. They give no authority to control a process.

Access: from application_test_lab import ScenarioDefinition, ScenarioResult; application_test_lab.contracts

Contract: `ScenarioDefinition; ScenarioResult; ScenarioParameter; PROTOCOL_VERSION=2`.

Effects: `construct_scenario_metadata`, `serialize_results`.

- The RunPlan format `screph.application-test-plan.v1` is validated by the code that the CLI and the panel share.
- DTO construction does not register a new scenario in the finite catalog.
- Do not import live controller/window internals to bypass the descriptor session boundary.

### testing.external_scenario_registration

Status: `owner_spi`. Scope: `first_party_test_catalog_and_managed_journeys`. Thread/lifecycle: `scenario_owner_application_context`.

Current scenarios are added by the catalog owner and executed by the standard application harness.

Access: There is no external test-scenario entry point or host service.

Effects: `register_internal_scenarios`, `exercise_real_owner_flows`.

- Do not test a separate widget instead of the full application and report the result as a check of the live composition.
- An external plugin cannot run arbitrary code through the Test Lab protocol.

### testing.plugin_conformance_fixture

Status: `public_python`. Scope: `new_external_disposable_plugin_folder`. Thread/lifecycle: `caller_worker_filesystem`.

Creates a working copy of the conformance plugin with disposable test data outside Git. It does not connect the plugin or import its factories.

Access: from application_test_lab.plugin_conformance_fixture import emit_fixture, verify_fixture

Contract: `emit_fixture(destination=None, *, project_id=None, bindings=None) -> dict`.

Effects: `create_disposable_fixture`, `write_integrity_receipt`.

- `destination` must be a new folder outside any Git working tree, with no symlink or junction in its path. An existing folder is not overwritten; the call fails. Without `destination`, the call creates a uniquely named folder under the user's home directory.
- The returned dictionary is also saved as `fixture-receipt.json`. It contains the folder path and the SHA-256 of every created file except the receipt itself. `verify_fixture(path)` checks the files against this receipt.
- The `plugins.personal.connect`, `plugins.conformance.exercise` and `plugins.conformance.absent` scenarios check the plugin in an explicit isolated Test Lab session.
- The fixture does not prove that a packaged Screph build can load external plugins.

## External contracts not yet delivered

### testing.external_scenario_packs

Required: Versioned registration of external scenarios with fixture ownership, parameters, effects/permissions, budgets, evidence and cleanup.

Acceptance: An external package adds a scenario without private controller imports; it is executed by the same managed lifecycle, forbids unrelated app access and proves restoration/exit.

### testing.installed_tool_qualification

Required: A description of a source-free delivery of the developer CLI/managed launch adapter with exact runtime compatibility and process admission.

Acceptance: On an installed environment without a checkout, catalog/control and an explicit managed launch pass qualification; a missing tool/runtime remains explicitly unavailable, not a source fallback.

These gaps are not an implemented API. An external package must not bypass them through the private runtime, widget or controller.

## Test plugin and standard scenarios

The [conformance example](../examples/plugin-conformance/README.md) contains the source of
a plugin that uses only the public Python interfaces. The `examples/` folder is added when
the CDK is exported, so the link does not open in the source repository. The example shows
all four kinds of contribution (`application`, `mode`, `code`, `workspace`), scoped data
access, preview and apply, and UI restoration. To get a copy for testing, call
`emit_fixture()`, described in `testing.plugin_conformance_fixture`.

Run the scenarios in one isolated Test Lab session:

1. Run `plugins.personal.connect` with `plugin_path` set to the absolute path of the
   created folder and `plugin_id=lab.conformance`.
2. Restart Screph: run `shutdown` and wait for `process_running=false`. The next `run`
   starts a new process.
3. Run `plugins.conformance.exercise` with `fixture_path`, `fixture_receipt_sha256` (the
   SHA-256 of `fixture-receipt.json`) and `disable_after=true`. The last parameter disables
   the plugin through the "Extensions" window after the check and saves a disable receipt.
4. Restart Screph again.
5. Run `plugins.conformance.absent` with the same `fixture_path`. Take `disable_receipt` and
   `disable_receipt_sha256` from the evidence of step 3. If step 3 used
   `require_writable=true`, it changed `fixture-receipt.json`: pass
   `rebound_fixture_receipt_sha256` from the same evidence as `fixture_receipt_sha256`.
   Otherwise pass the value from step 3.

In step 3, `required_kinds` and `optional_kinds` select the areas to check from
`application,mode,code,selector,capture,cv,learning,agent,runtime`. By default the first six
are required and the last three are optional. If a required area is unavailable, the scenario
ends as `blocked`. An unavailable optional area is recorded separately, and the check
continues. `require_writable=true` creates temporary data for the write checks; the Capture
timeline must be empty. No real devices, game client or model requests are needed. The full
list of parameters is in the current CLI catalog.

These built-in scenarios do not let an external package register its own code in Test Lab.
Check an external plugin through its own controls and the receipts described in the CDK.
Test Lab runs the scenarios and prepares the disposable data.
