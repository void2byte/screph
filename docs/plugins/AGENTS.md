# Creating a Screph plugin with an agent

This SDK package is intended for an agent without the application sources. First read
`GUIDE.md` and `api-contract.json`; `typing/` contains reference types. The `example/`
directory is an independent installable package. Do not add `typing/` to
`PYTHONPATH`: Screph provides the runtime modules.

1. Define the domain, your own context ID, the user result and the required effects.
2. Use only the slots, surfaces and services declared in `api-contract.json`. In the
   running plugin, check them against `host.describe()`; it works only while the
   plugin context is active. Treat a missing port as an SDK gap and describe it as
   explained at the end of this document.
3. Return a passive `PluginSpec` from the factory. In `install(host)`, start no work
   and call `host.own_lifecycle(handle)` before mounting the interface.
4. Take operations and their parameters from `catalog()` of the `cv.authoring`
   service. Take markup types from `markup_catalog` in the result of `capture()` of
   the `selector.authoring` service. Do not guess parameters.
5. Show a preview and apply it only on an explicit user action. Keep the same service
   instance until its token is applied or discarded. After a change of project, source,
   markup, workflow or context, prepare a new preview instead of applying the old one.
6. Run heavy work through `mode_plugins.jobs`, off the GUI thread.
7. Check disabling the plugin, returning to its mode, Undo, stale input data, job
   cancellation and starting Screph without the package. Do not call widget tests a
   check of the final external system.

Forbidden workarounds:

- using private fields of `host` or `host.parent`;
- controlling the application through `findChild` with internal names;
- monkey patching and importing internal application modules;
- editing project JSON or application settings directly;
- hidden input execution.

`host.parent` serves only Qt ownership. A Python plugin runs as trusted code, without
a sandbox.

If the API is missing something, describe the required effect, its owner, the input and
output shape, the lifecycle and a test for the Screph developer. Do not replace a missing
contract with a workaround through a private implementation.
