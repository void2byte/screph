# Versions and actual availability

The format version of the common CDK is `screph.application-cdk.v1`. It is not the version
of the application, of a project, of every wire protocol or of every Python API.
Individual contracts keep their own versions; for example, Mode Plugins API 1 and its
contract revision 3 do not replace the versions of the Selector project, Agent Handoff or
dataset schemas. Look up the current version of a contract in the guide of its module and
in `schemas/`.

The program is under development. Old internal APIs are not kept for compatibility. The
contract producer, the current consumers, the guide, the machine-readable catalog and the
checks are updated together. An agent must not guess obsolete import paths or names of
private methods, or change the backend to get around a missing capability.

## Check before use

1. Verify the SHA-256 of the files against `manifest.json`. This is an integrity check of
   the archive, not a digital signature and not proof of trust in the Python package.
2. Match the required operation IDs and schema versions against `contract.json`.
3. In a running host read `host.describe()`. In the Agent request the current
   `screph_catalog`; it may offer less than the static CDK describes.
4. Keep an explicit error for a missing version or operation, a source mismatch, an unknown
   context or an unknown platform. Do not fall back to `default` or to a wider policy.
5. Install an external Python package only into the selected Screph environment.
   Connecting, updating or removing an extension takes effect after a restart. Hot unload
   and third-party Python in a frozen EXE are not qualified by this contract.

`api-index.json` is obtained statically: generating it does not import the listed owners,
create services, open accounts or check device readiness. A `library_only` API may require
an explicitly injected owner, configuration, filesystem root or cancellation token; the
CDK does not provide them automatically.

For a dataclass `api-index.json` keeps the decorators and the fields with their defaults.
`constructor_kind=dataclass_declaration` means that the `__init__` signature is not
computed: work it out from the fields, the base classes and the `init` and `kw_only`
options. Functions and explicitly declared methods have their declared signatures. A
default that contains a lambda or a comprehension is omitted. A signature then shows
`OMITTED_COMPUTED_DEFAULT`, and a field shows
`<computed expression; omitted from contract>`. Do not copy these marks into a call.

`schemas/` contains current, foundation and historical formats. Choose the version stated
by the owner of the data, not the largest number in a file name. For example, the current
Selector project uses schema 0.3.0, while `screph-project-1.0.0.schema.json` describes the
separate foundation envelope; see [Project](modules/project.md).

## Verifying an extension

First check the declaration, the serializable payload and the standalone logic.
For UI check mounting, re-entry, the hidden-state overlay and retranslation.
For a change of owner data check a stale source or project, a conflict, a partial failure,
Undo, cancellation and the terminal outcome. Qualify the data source, the model, the device
and the external program separately. The CDK package and widget tests do not confirm a full
build, installation, native transport or network integration.

For a missing interface use the
[requirements format](extension-requirements.schema.json). The `gaps` list in
`modules/*.json` records the missing contracts of a module and their acceptance criteria.
It is a working specification for the development of the whole program. Do not import or
call an operation with the status `proposed`: it is not implemented yet.
