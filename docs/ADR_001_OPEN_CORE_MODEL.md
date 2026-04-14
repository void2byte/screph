# ADR 001: Open Core Model And Private Boundary

Дата: 2026-04-13

Статус: working decision

## Контекст

Screph уже содержит признаки смешанной public/private архитектуры:

- public-repo sync через `scripts/sync_public_repo.py`;
- optional imports для `auth` и `monetization`;
- отдельный update repository;
- componentized IFW packaging;
- выделенный `auth_core` protected layer.

При этом текущая граница между public и private частями пока недостаточно формализована:

- public GUI знает private import paths;
- public export строится в основном через denylist;
- часть "закрытия" достигается только тем, что модуль отсутствует в окружении или собран в compiled package.

Для дальнейшего разделения этого недостаточно.

## Решение

Для Screph принимается модель `open core + private premium/runtime/cloud`.

### 1. Исходный код в этом репозитории

Код, который находится в данном репозитории, рассматривается как AGPL-licensed source code.

Наличие tooling для сборки private distributions не меняет лицензию уже опубликованного кода внутри этого репозитория.

### 2. Public core

`screph-core` должен включать:

- GUI shell;
- `screen_selector`;
- project schema и persistence;
- базовые CV, voice и LLM interfaces;
- community-режим без private пакетов.

Public checkout должен:

- устанавливаться;
- запускаться;
- проходить smoke tests;
- работать без private repositories/packages.

### 3. Private premium parts

Private-части должны выноситься из public core в один из вариантов:

- отдельные plugin packages с явными контрактами;
- отдельный локальный process/agent/service;
- private cloud/backend.

Для Screph целевой вариант для moat-функций: отдельный `screph-pro-agent` или аналогичный boundary process.

### 4. Что не считается достаточной границей

Следующие механизмы сами по себе не считаются финальной public/private границей:

- `try/except ImportError`;
- прямое знание private import paths в public-коде;
- compiled in-process Python modules;
- скрытие файлов только через denylist sync.

Они допустимы как временные переходные меры, но не как целевая архитектура premium moat.

### 5. Contracts first

Все optional/premium integrations должны подключаться через:

- contracts;
- capability registry;
- stubs/fallback implementations;
- versioned IPC/plugin boundary.

## Последствия

### Положительные

- public/core и private/premium части станут разделяться предсказуемо;
- community build станет проверяемым;
- уменьшится риск случайной утечки private файлов в public snapshot;
- IFW components и update topology можно будет согласовать с реальной архитектурой;
- premium moat будет легче обновлять и поддерживать отдельно.

### Отрицательные

- потребуется дополнительный слой контрактов и совместимости;
- часть существующих optional imports придется переписать;
- появится дополнительная сложность вокруг `pro-agent` и capability negotiation.

## Практические правила для следующих шагов

1. Не добавлять новые прямые private imports в public GUI/runtime код.
2. Новые premium-фичи сразу проектировать через contracts или отдельный process boundary.
3. Public export двигать от denylist к allowlist manifest.
4. `auth_core` считать hardening/build optimization, а не основным moat boundary.
5. Любое изменение в split-архитектуре сверять с:
   - [PUBLIC_PRIVATE_SPLIT_ACTION_PLAN.md](PUBLIC_PRIVATE_SPLIT_ACTION_PLAN.md)
   - [FEATURE_MATRIX.md](FEATURE_MATRIX.md)
   - [PRO_AGENT_IPC_SPEC.md](PRO_AGENT_IPC_SPEC.md)
