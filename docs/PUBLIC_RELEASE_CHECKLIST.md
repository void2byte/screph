# Public Release Checklist

Дата: 2026-04-14

Чеклист нужен перед публикацией community/public snapshot.

## Автоматические проверки

1. Собрать public snapshot:
   `python scripts/sync_public_repo.py --target-root <snapshot-root>`
2. Прогнать public audit:
   `python scripts/public_release_audit.py --snapshot-root <snapshot-root>`
3. Прогнать secret scan по snapshot:
   `python scripts/security_scan.py --scan-root <snapshot-root> --fail-on-secrets`
4. Прогнать community CI smoke:
   `python -m pytest tests/test_optional_feature_fallbacks.py tests/test_codegen_optional_boundaries.py tests/test_public_codegen_visibility.py tests/test_sync_public_repo_manifest.py -q`

## Что проверить руками

1. В snapshot нет `tests/`, `scripts/`, private prompts, private weights, private manifests и internal release tooling.
2. В snapshot нет `pro_agent_main.py`, `ide_interaction/codegen/`, `requirements/private_codegen.txt`.
3. `README.md`, `README.ru.md`, `CONTRIBUTING.md`, `docs/FEATURE_MATRIX.md` и `docs/COMMUNITY_LIMITATIONS.md` согласованы между собой.
4. Лицензия, `pyproject.toml`, version metadata и installer docs не противоречат друг другу.
5. Community edition не обещает premium/codegen/auth behavior, который в public snapshot не поставляется.
6. В public docs нет production credentials, private URLs для release ops или server-side admin инструкций.

## Release decision

Snapshot можно считать готовым к публикации только если:

- automation checks прошли без ошибок;
- secret scan не нашел утечек;
- manual review не нашел premium/private путей в public artifact;
- community mode стартует без private repositories и private binaries.

## Follow-Ups

- После стабилизации релиза удалить миграционный путь чтения legacy `.ops_center.json`, оставив только `.ops_center.local.json` и `.ops_center.example.json`.
- Перед внешним release свериться с [BANDIT_REVIEW.md](BANDIT_REVIEW.md) и отдельно:
  - прогнать `python scripts/refresh_model_artifacts_manifest.py --write` и закоммитить обновленные pins при изменении upstream artifacts;
  - проверить, что `manual_artifacts.sam.fast_sam_s.source_url` в [vision/model_artifacts_manifest.json](../vision/model_artifacts_manifest.json) все еще ведет на официальный upstream checkpoint source;
  - убедиться, что community runtime не делает hidden provisioning для `FastSAM`, а только показывает manual instruction flow.
  - если policy для внешних operator-managed model paths будет меняться с `warning-only`, оформлять это отдельной миграцией с обновлением docs и UX.
- Если bootstrap-список Vosk моделей будет обновляться вручную, проверять, что в tracked JSON не возвращаются checksum-поля и другие шумные scanner false positives.
