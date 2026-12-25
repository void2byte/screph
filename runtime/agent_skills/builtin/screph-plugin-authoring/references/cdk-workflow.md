# Choosing an available contract

In the root of the supplied CDK read `AGENTS.md`, `START_HERE.md`, `WORKFLOWS.md`
and `COMPATIBILITY.md`. Verify the files against SHA-256 in `manifest.json`: this is an
integrity check, not a digital signature or permission to execute Python.

`contract.json` links owners and operations. `modules/<id>.md` and `modules/<id>.json`
describe effects, lifecycle and limitations. `api-index.json` contains imports,
signatures and DTO declarations. The version of the common CDK does not replace the version of each API,
project schema or transport. Use the actual versions of the supplied
artifact and of the installed application; do not install a foreign SDK of the same name.

| Operation status | Permissible use |
| --- | --- |
| `public_python` | A documented library call. Check its dependencies and what must be injected explicitly. |
| `host_port` | Only a service of the active host that Screph passed to the plugin. |
| `leased_transport` | Only the current revocable session issued by the owner, with its catalog. |
| `owner_spi` | Internal composition. External registration is not published. |
| `proposed` | A future requirement. There is no runtime call. |

`audience=library_only` permits creating your own library instance
on your own data. It does not give access to an owner of the open application. A constructor,
a Python import, a Qt object or a private attribute gives no live authority.

For each effect record the operation ID, status, input/output, scope, current
availability and check. Opening UI, reading pixels, changing markup, CV apply,
Save, Code delivery, launching a process, input and network are separate effects.

Screph passes the active host to `install(host)` of the plugin. `host.describe()` lists the
slots, surfaces and services of the current context. The tools of the Agent are a separate channel: they are
read through `screph_catalog` and called through `screph_call` with the exact schema.
Naming these tools in a document does not add them to a Code turn, which has its own tool
list: check that list first. Do not create a second MCP server, bearer or new turn
to obtain missing rights.

If there is no port, prepare `extension-requirements.json` according to
`extension-requirements.schema.json` from the supplied CDK. List the operation IDs you
already use. For each missing contract state the owner, effect, serializable input and
output, scope, lifecycle and verifiable acceptance criteria. Move the
independent domain logic into an external package and mark the unavailable API explicitly as
not connected. Do not fill the gap by searching for a QWidget, importing private owners,
editing canonical JSON or substituting the chosen backend.
