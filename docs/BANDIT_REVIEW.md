# Bandit Review

Дата: 2026-04-14

Документ фиксирует разбор `bandit` после cleanup public/private split.

## Что уже исправлено

- удален дублирующий launcher-код в [main.py](../main.py), который держал `verify=False`;
- health-check локального HTTPS dev server переведен на проверяемый сертификат в [utils/dev_server_launcher.py](../utils/dev_server_launcher.py);
- update check переведен на `requests` + `defusedxml` в [utils/update_service.py](../utils/update_service.py);
- XML tooling переведено на `defusedxml`:
  - [gui/search/_rebuild_data.py](../gui/search/_rebuild_data.py)
  - [i18n/tools/llm_translator/extract_strings.py](../i18n/tools/llm_translator/extract_strings.py)
  - [i18n/tools/llm_translator/fix_unfinished_translations.py](../i18n/tools/llm_translator/fix_unfinished_translations.py)
  - [i18n/tools/llm_translator/insert_translations.py](../i18n/tools/llm_translator/insert_translations.py)
- runtime-only hashes переведены на `usedforsecurity=False`:
  - [llm/core/cache.py](../llm/core/cache.py)
  - [ide_interaction/extensions/clickermann_integration/runtime_assets.py](../ide_interaction/extensions/clickermann_integration/runtime_assets.py)
- local model/endpoint checks убраны с `urllib` fallback:
  - [llm/core/local_provider.py](../llm/core/local_provider.py)
- streaming model pull больше не использует бесконечный `timeout=None`:
  - [gui/llm_settings/workers.py](../gui/llm_settings/workers.py)
- direct YOLO download теперь идет с явным timeout:
  - [vision/vision_modules/recognition/download_yolo.py](../vision/vision_modules/recognition/download_yolo.py)

## Текущий статус

- свежий public snapshot проходит `public_release_audit` без замечаний;
- `detect-secrets` по public snapshot: `0`;
- `bandit` по public snapshot: `MEDIUM=0`, `HIGH=0`;
- current/community model artifacts уже зафиксированы immutable `revision` и `sha256` в [vision/model_artifacts_manifest.json](../vision/model_artifacts_manifest.json);
- legacy `microsoft/OmniParser` path mapping нормализован в version-specific local layout без runtime guessing;
- оставшиеся `LOW` findings сейчас не блокируют public release и в основном относятся к общему repo noise вне model-download trust boundary.

## Что остается осознанным риском

Текущий риск уже не в красных `bandit` находках, а в release-hardening деталях вокруг загрузки внешних ML-моделей:

- custom operator-managed model paths сознательно оставлены в `warning-only` режиме как проектная policy.

Это не случайный хвост: здесь действительно проходит trust boundary между приложением и внешними model artifacts.

## Что уже введено для model artifacts

- единый manifest доверенных артефактов: [vision/model_artifacts_manifest.json](../vision/model_artifacts_manifest.json);
- общий helper-слой загрузки и проверки: [vision/model_artifacts.py](../vision/model_artifacts.py);
- maintenance-script для обновления pinned значений: [scripts/refresh_model_artifacts_manifest.py](../scripts/refresh_model_artifacts_manifest.py);
- `SAM` и `OmniParser` переведены на manifest-driven Hugging Face download с явным `revision`;
- `SAM` runtime больше не делает hidden network fetch: загрузка для managed backends идет только через явный provisioning flow, а `FastSAM` переведен на manual-only provisioning с инструкцией из manifest;
- policy для кастомных operator-managed model paths зафиксирована в коде как явный `warning-only` contract, а не как неявное permissive поведение;
- `OmniParser` captioning загружается только из локальных файлов с `local_files_only=True`;
- legacy `OmniParser` артефакты приводятся к явному canonical local layout на этапе download/registry, а не через runtime fallback;
- legacy `torch.hub.load(...)` убран из YOLO download/runtime точек, а загрузка идет через явный trusted release asset helper.

## Следующие действия

1. При изменении этой policy в будущем рассматривать это как явное breaking change: обновлять UX, docs и поддержку импортированных кастомных моделей вместе.
2. При обновлении FastSAM вручную проверять, что `manual_artifacts.sam.fast_sam_s.source_url` по-прежнему указывает на официальный upstream checkpoint source.
3. Там, где возможно, переходить на `safetensors` или `weights_only=True`.
4. Для мест, где `weights_only=False` нужен по ограничению сторонней библиотеки, оставлять это только с явным комментарием о trust boundary и ссылкой на manifest.
