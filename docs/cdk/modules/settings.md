# Screph settings for an external author

This module covers three separate things: a reusable Python library, the ports that a
running plugin receives, and the registration of settings inside the application. The
machine-readable companion is `settings.json`.

- `settings_core` is a public library that does not depend on Qt. Importing it does not
  give access to Screph's central settings.
- The `plugin.preferences` port stores the plugin's own values.
- The `settings.appearance` port reads the selected language and theme.
- Registering providers in the application and building the main settings window are
  internal to Screph. A plugin cannot do either.

## Reusable types

`settings_core` exports `SettingSpec`, `SettingsScope`, `FallbackPolicy`,
`SettingsValidationError`, `SettingsProvider`, `SettingsRegistry`, `SettingsService`,
`JsonSettingsStore`, `InMemorySettingsStore`, and the migration and issue types.

`SettingSpec` declares one setting: a dotted `key`, `value_type`, `default` or
`default_factory` (not both), `choices`, `validator`, `scope`, `owner`, `fallback_policy`,
`redact` and `description`. The validator and the default factory must have no side
effects. A value of another type is converted to `value_type` when possible, with two
exceptions: `bool` is not accepted as `int`, and nothing is converted to `dict`, `list` or
`tuple`. If a saved value is invalid, `SettingsService.get` reports an issue and returns
the default. With `FallbackPolicy.FAIL_CLOSED` it raises `SettingsValidationError` instead.

`SettingsScope` has the values `user`, `local_state`, `secret`, `runtime_override`, `cache`
and `project_state`. The scope only classifies a setting; it does not choose where the
value is stored. `secret` does not turn on encryption, and `project_state` does not add a
field to the canonical project. Do not keep credentials in ordinary plugin JSON; for their
boundary see [Accounts](accounts.md).

`redact=True` masks the value in `get_all(redact=True)` and in reported issues. It does not
protect the stored value. `get` and `get_all()` without arguments return unmasked data. Do
not disclose values, account settings or credentials through an ordinary diagnostic
snapshot.

## Your own library store

An external package can use the types with a store that it chooses itself:

```python
from settings_core import (
    FallbackPolicy, InMemorySettingsStore, SettingSpec,
    SettingsProvider, SettingsRegistry, SettingsService,
)

registry = SettingsRegistry()
registry.register_provider(SettingsProvider(
    owner="my_extension",
    specs=(SettingSpec(
        "extensions.my_extension.enabled", bool, default=False,
        owner="my_extension", fallback_policy=FallbackPolicy.FAIL_CLOSED,
    ),),
))
service = SettingsService(registry, InMemorySettingsStore())
service.set("extensions.my_extension.enabled", True)
```

This example changes only its own in-memory store. It does not register an extension in the
application and does not create a settings page.

`SettingsRegistry.register_provider` rejects a duplicate owner, a duplicate key and a spec
that names another owner. It then publishes the whole set under a lock. A provider cannot
be unregistered. The registry stores migrations but does not run them.

`SettingsService.get` validates the value and returns a copy. By default an unknown key
raises `KeyError`, unless the call to `get` passes its own `default`. The service does not
synchronize threads: the calling code must serialize access to it.

`set` and `update` have a significant limit. After validation they first change the live
session data and then save it. If the save fails, the new values stay active in this
instance. When you use this service, do not promise a rollback or that a value is saved
before it becomes active.

If the store cannot be loaded, the service reports an issue and uses the last loaded values
or the defaults. Without previously loaded values, reading a `FAIL_CLOSED` key raises
`SettingsValidationError`. Saving, including through `set` and `update`, raises the same
error until `load()` succeeds.

`JsonSettingsStore` writes its own JSON through a temporary file and then replaces the
target. It does not merge concurrent edits, keep a history or apply values in the running
application; the central writer does this for Screph's settings. Do not open the central
settings file through your own `JsonSettingsStore`.

## Versions and migrations

`SettingsMigration` contains `owner`, `from_version`, `to_version`, `description` and
`apply(data)`. `SettingsMigrationRunner.run(data, current_version)` applies, in order, the
migrations whose `from_version` matches the current version, and returns the resulting
version. It changes the passed data in place. It has no preview or rollback and does not
save the store.

Do not run migrations over someone else's project or the central settings. Update the
schema, the writer and the code that reads the values together. The `project_state` scope
gives no right to migrate a canonical project.

## Central application settings

The application has a fixed list of settings providers. `SettingsManager` builds the
registry from this list before it loads the values. There is no entry point through which
an external package can add a provider. Do not access the central JSON file or the private
registry and service of `SettingsManager`, and do not create a second manager. To store
your own values, use `plugin.preferences`, described below.

Inside the application, `SettingsManager.apply_settings_patch(patch, expected_values)`
saves a settings draft. `patch` contains full keys of registered public user settings;
`expected_values` contains the expected current value of each of them. The method rejects a
conflicting edit, keeps unrelated edits and saves the new values before they become active.
If the save fails, it returns `False` and does not activate the draft. This method is
internal and is not given to a plugin.

Saving a setting and applying it are different events. The code that uses the setting
determines whether a new value takes effect immediately, after an object is recreated or
after a restart. `SettingSpec` has no field that guarantees this. A click on a button or a
successful write does not prove that a device is ready, an SDK is installed or a launch
succeeded.

Project data, user settings, window layout, caches and secrets each keep their own owner. A
new extension UI does not get its own canonical store for a document that already exists.

## Access through an issued Agent turn

An agent with a valid Screph application-tool lease can use only the tools listed in the
current `screph_catalog`. The settings tools include `settings.explain_registry`,
`settings.explain_key`, `settings.list_pages`, `settings.search_pages`,
`settings.open_page`, `settings.list_values`, `settings.read_value`,
`settings.set_non_secret_value`, `settings.reset_value_to_default` and
`settings.patch_values`.

Read the exact argument schema and execution mode in the catalog, then call `screph_call`
with the full tool name. To change a setting, first read its `revision` with
`settings.read_value` or `settings.list_values`. Pass it as `expected_revision`;
`settings.patch_values` takes an `expected_revisions` object with a revision for each key.
Screph rejects an outdated revision. A proposed change is not applied yet. Opening a page
does not change a setting.

These tools do not return or change secrets. Settings that control the agent's own
permissions can be changed only by the user in the Screph interface.

The set of tools depends on competence, policy, the connected window and the state of the
turn. This documentation package does not contain an access token, does not create a lease
and does not extend the model's rights.

## Your own preferences and reading the theme

In this section `host` is the object that Screph passes to the plugin's `install` function;
see [Extensions](extensions.md).

`prefs = host.service('plugin.preferences')` returns a store bound to the plugin ID.
`snapshot()` returns `{plugin_id,revision,values}`. Before the first write `revision` is 0
and `values` is empty. `replace(values, expected_revision=...)` atomically replaces the
whole `values` object and returns the same structure with the new revision. All hosts of
one plugin share these values. The plugin cannot choose another namespace or file, and
this port does not change application settings or the permission policy.

`values` is a JSON object of up to 65536 UTF-8 bytes and up to depth 8, without
NaN/Infinity. Each object can have up to 256 keys of up to 128 characters, and each list up
to 1024 items.

If the values have changed since `expected_revision` was read, including from another
process, `replace` raises `ValueError("plugin_preferences_stale_revision")`. Call
`snapshot()` again and repeat the change on the new values. A write error keeps the
previous values. When `replace` returns, the values are saved on disk. The plugin itself
applies them to its UI and runtime. Do not keep secrets in this store.

The `settings.appearance` port is available when `host.describe()` lists it. `describe()`
returns the permitted keys and their choices. `snapshot()["values"]` contains `language` and
`ui.theme`. These are the configured values: the theme can be `system`, and the port does
not provide a computed palette. The port cannot write settings and does not read
credentials, provider configuration, permissions or the account profile. It is issued in
the "Extensions" window and in the Selector, Capture, CV, Learning, Code and Agent
workspaces. The Runtime workspace does not issue it.

The main settings and account window is closed to plugin UI. Show your own settings in the
workspaces where the plugin is permitted to add its UI; see [Shell](shell.md).
