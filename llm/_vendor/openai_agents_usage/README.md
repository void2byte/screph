# OpenAI Agents SDK: usage

Only the unmodified `agents/usage.py` from `openai-agents==0.22.3` (MIT) is included,
without installing or importing the agent runner, tracing exporters, MCP, tools and the
network transports of the SDK. Screph uses `Usage.add` to sum actual provider usage.
Unknown, the event scope and deduplication belong to the adapter.

Source: https://github.com/openai/openai-agents-python/blob/v0.22.3/src/agents/usage.py
Package: https://pypi.org/project/openai-agents/0.22.3/
API: https://openai.github.io/openai-agents-python/ref/usage/

Check 2026-09-20: the wheel SHA-256 was verified against PyPI; `usage.py` and the MIT
LICENSE matched byte for byte between the wheel and the upstream tag. PyPI provenance
points to `openai/openai-agents-python`, GitHub workflow `publish.yml`, environment `pypi`.
This is a check of published metadata, not an independent Sigstore verification.
The OSV query for the exact version and PyPI vulnerabilities returned empty lists.
The whole included module was reviewed: only data transformations and arithmetic;
there is no file/network I/O, process launching, eval/exec or code loading.
This is not a guarantee that there are no unknown vulnerabilities in all dependencies.

The module imports the already used OpenAI Python and Pydantic. Compatibility of this
module with the installed OpenAI 2.26.0 is checked by focused tests; the full Agents
SDK 0.22.3 requires OpenAI >=3 and is not installed/qualified here.
An update is an explicit change of version/hashes with a repeated check of code and tests.
Do not modify the vendor file; do the adaptation in `llm/core/usage_totals.py`.

The candidate comparison was done through a web search. It also suggested
`genai-prices 0.1.7` for normalization and cost estimation. Price calculation from an
external reference is not needed here: only provider-reported counts/cost are displayed. Therefore a small, already checked
arithmetic module with existing dependencies was chosen. The full Agents SDK was not added.
