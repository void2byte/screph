# Screph Feature Matrix

Дата: 2026-04-13

Матрица фиксирует целевое разделение между community/public и private/pro частями проекта.

| Area | Community / Public | Private / Pro / Cloud | Notes |
| --- | --- | --- | --- |
| Desktop shell | `gui/`, settings UI, tray integration | premium entry points only through contracts | Public core must launch without private packages |
| Screen selector | `screen_selector/` shell, canvas, project persistence, capture UI | premium processing hooks only behind boundary layer | Selector is part of trust-building open core |
| Vision runtime | generic CV wrappers, open methods, public model management | tuned heuristics, private manifests, private weights, proprietary auto-tune assets | Keep DTO-level integration between core and premium logic |
| Voice control | local/offline voice flow, Vosk, generic recognizer interfaces | billing-aware cloud voice flows, premium provider glue | Cloud providers that are not moat can remain public adapters |
| LLM layer | provider interfaces, generic adapters, settings UI | private prompt packs, premium orchestration, ranking/post-processing | Prompt bundles should not be imported directly from public code |
| IDE interaction | `window_commander`, neutral IDE helpers | codegen engine, premium IDE adapters, patch/apply heuristics | Codegen is a primary moat candidate |
| Auth client | public-safe native auth flow, browser/device flow client code | server-side account policy, licensing, activation decisions | `auth_core` may remain compiled, but is not the main moat boundary |
| Monetization and licensing | stubs, capability flags, UI placeholders | billing, quota, activation, purchases, premium entitlement checks | Public code should depend on contracts, not private paths |
| Website | marketing pages, public docs, public download metadata if needed | account, billing, admin, telemetry, premium APIs | `WebSite/` should not ship in public snapshot as-is |
| Updates and packaging | public installer/update client integration, open metadata | repository publishing, private distribution ops, infra scripts | Existing IFW split should be extended, not removed |
| Internal tooling | none by default | `ops_center/`, deployment and release automation, server-side ops workflows | Keep outside community build surface |

## Implementation rules

1. Public checkout must install and run without private repositories.
2. Private features must attach through contracts, plugin discovery, or a separate process.
3. Public export should be driven by allowlist manifests, not only path denylist filters.
4. Community mode needs its own CI smoke tests.
5. Changes to this matrix must stay aligned with [ADR_001_OPEN_CORE_MODEL.md](ADR_001_OPEN_CORE_MODEL.md) and [PUBLIC_PRIVATE_SPLIT_ACTION_PLAN.md](PUBLIC_PRIVATE_SPLIT_ACTION_PLAN.md).
