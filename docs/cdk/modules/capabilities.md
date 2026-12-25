# Capabilities and readiness

Owners: `capability_registry`, `optional_features`.
Contract: [capabilities.json](capabilities.json).

## Definitions and snapshots

`CapabilityDefinition` describes a capability: its stable ID, owner, dependencies, maturity
and repair action IDs. `CapabilitySnapshot` records one observation of its availability:
`state`, `checked_at`, `ttl_seconds`, blockers, warnings, redacted evidence, `stale` and
`incomplete`. A snapshot gives no permission to install a component, change settings, start
a backend or send data.

`CapabilityRegistry` provides `definitions()`, `definition(capability_id)`,
`get_snapshot(capability_id)` and `snapshots()`. These methods return stored data and never
start a probe. `get_snapshot` returns `None` until the capability has been probed. The
registry keeps the latest accepted snapshot of each capability. It has no TTL timer, does
not compute the readiness of dependencies and does not execute repair actions.

The consumer checks the age of an observation and explicitly requests a new probe when it
needs one:

- `snapshot.is_fresh()` returns `False` if `stale` is set or `ttl_seconds` have passed since
  `checked_at`;
- `snapshot.effective_state()` returns `UNKNOWN` for an incomplete or outdated snapshot and
  the recorded `state` otherwise.

## Probes

| `ProbeClass` | Permitted category of effect |
| --- | --- |
| `passive` | Limited reading of a ready state |
| `passive_io` | Explicitly selected passive IO check |
| `active_local` | Active local check by the owner |
| `network` | Separately permitted network check |

The registry does not ask for permission. Obtain it before you request an `active_local` or
`network` probe. The providers of the default composition support only `passive` and
`passive_io`.

Probe calls wait for the providers, so make them in a worker thread:

- `probe_provider(provider_id, probe_class=..., context=..., is_cancelled=...)` queries one
  provider;
- `refresh_probe_class(probe_class)` queries every provider that supports the class;
- `refresh_passive()` queries only the `passive` class. It **does not include**
  `passive_io`.

If a probe gives no usable answer, the snapshot has `incomplete=True` and one of these
states:

| Case | `state` |
| --- | --- |
| `probe_provider` is called with an unsupported class | `UNKNOWN` |
| The provider raises an exception or returns an invalid response | `ERROR` |
| The provider omits a capability that it declared | `UNKNOWN` |
| The probe is cancelled | `UNKNOWN` |
| A newer probe of the same provider has started | `UNKNOWN` |

In the last case the registry returns this snapshot to the caller but does not store it. In
the other cases it replaces the previous stored snapshot. The registry never tries another
probe class instead.

Cancellation is cooperative: the provider checks `ProbeRequest.is_cancelled` and stops its
own work. Neither cancellation nor a newer probe terminates a hung provider.

The facts in `CapabilityEvidence` are masked when the object is created. Blocker messages
and warnings are not masked. A provider must not put secrets into any part of its output,
including evidence that will be masked.

## Owner registration

`CapabilityProvider` has `provider_id`, `supported_probe_classes`, `definitions()` and
`probe(request)`. `CapabilityRegistry.register(provider)` rejects a provider ID or
capability ID that is already registered. Register providers before consumers start using
the registry.

Every snapshot in a response must carry the `provider_id` of its provider and a capability
ID that this provider declared. One foreign or duplicate snapshot makes the whole response
invalid. `definition.owner_id` does not have to equal `snapshot.provider_id`; these are
different fields.

Registration applies only to the registry instance on which it is called. Each consumer in
the application builds its own instance from the default composition, which is a fixed list
of providers. There is no external discovery, and `ExtensionHost` has no service for
registering a provider. The operation therefore has the status `owner_spi`: an external
plugin cannot use it.

`optional_features.get_optional_feature_registry()` solves a different task: it selects the
implementation of an optional feature. The registry has one entry, `account_widget`, with
the fields `cls`, `available` and `reason`. If the implementation is disabled or cannot be
imported, `cls` is a stub, `available` is `False` and `reason` gives the cause. The
selection is cached for the process; `clear_optional_feature_registry_cache()` makes the
next call select again. This registry is not a catalog of extensions. `available` proves
neither readiness nor permission to run.

## Gap

An external provider needs a scoped host API of registration and revocation with finite
probe classes. Acceptance must prove duplicate ownership rejection, active/network
admission, stale TTL, provider failure, cancellation and teardown.
Creating your own registry does not connect a capability to a running Screph.
