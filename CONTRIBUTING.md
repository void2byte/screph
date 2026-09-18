# Contributing

## Scope

Community contributions should target the public/open-core surface of Screph.

Preferred areas:

- GUI and selector usability
- public-safe settings and docs
- community packaging and installer metadata
- public CV/voice/LLM adapters
- tests and CI for community mode

Out of scope for the public repository:

- private prompts and premium `codegen`
- billing, activation, entitlement logic
- internal release ops and private deployment tooling
- server-side admin flows

## Before opening a PR

1. Keep changes compatible with community mode.
2. Do not add direct imports from private-only paths.
3. Update docs when public behavior changes.
4. Run targeted tests for the touched area.
5. If your change affects public source composition, describe the affected files
   and boundaries in the PR. This checkout does not include
   `scripts/sync_public_repo.py` or its manifest; its `--dry-run` is not a local
   verification command. Do not claim an export or release check passed when
   that tooling is unavailable.

## Public/private boundary

If a feature belongs to the premium/private side, prefer contracts, capability flags, or a separate process boundary instead of wiring private runtime directly into public code.
