# Community Limitations

Дата: 2026-04-13

Этот документ фиксирует, что именно ожидается от public/community edition Screph после разделения на public/private части.

## Community edition включает

- desktop shell, selector/runtime, project persistence;
- public settings UI и базовые local integrations;
- generic CV/voice/LLM interfaces, которые не требуют private runtime;
- community-safe packaging, docs и update metadata.

## Community edition не включает

- premium Screph Code / `codegen` runtime;
- private prompt packs, tuned manifests, private weights и proprietary heuristics;
- private auth hardening, billing, activation и entitlement logic;
- private release tooling, update publishing ops и server-side admin modules.

## Что это означает на практике

1. Public checkout должен работать без private repositories.
2. Если `pro-agent` недоступен, community mode не делает скрытый fallback на private `codegen`.
3. Premium features могут быть видны только как capability-gated integrations, но не как встроенный обязательный runtime.
4. Public snapshot не должен содержать private packaging/runtime payload вроде `pro_agent_main.py` или `ide_interaction/codegen/`.

## Если нужна premium functionality

Premium/runtime additions должны приходить через отдельный private distribution, отдельный `pro-agent` payload или private update channel, а не через скрытые in-process imports в public core.
