# PearAI интеграция в Screph

## Назначение

Эта папка содержит интеграцию Screph с PearAI:
- запуск PearAI с нужными параметрами;
- отключение диалога доверия к рабочей папке;
- передачу контекста в PearAI через `pearai_artifacts`;
- предсобранное расширение, которое читает запросы и отправляет их в чат PearAI.

## Структура

- `pearai_launcher.py` — запуск PearAI, отключение trust‑диалога, автокопирование расширения.
- `pearai_protocol.py` — протокол генерации `pearai_artifacts/requests/*.json`.
- `screph_bridge_extension/` — исходники и предсобранный JS‑артефакт расширения.

```
ide_interaction/pearai/
  pearai_launcher.py
  pearai_protocol.py
  screph_bridge_extension/
    package.json
    tsconfig.json
    .vscodeignore
    src/extension.ts
    out/extension.js
```

## Как работает в рантайме

1. Screph запускает PearAI через `pearai_launcher.py`.
2. Перед запуском PearAI отключается диалог доверия:
   - создаётся `.vscode/settings.json` в рабочей папке проекта;
   - добавляется аргумент `--disable-workspace-trust`.
3. Автоустановка расширения:
   - папка `screph_bridge_extension` копируется в `~/.pearai/extensions`;
   - если расширение уже есть, но отсутствует `out/extension.js`, выполняется переустановка.
4. Screph записывает запросы в `pearai_artifacts/requests/*.json`.
5. Расширение отслеживает файлы в `pearai_artifacts` и отправляет `message` в чат PearAI.

## Сборка расширения (важно)

В поставке используется **предсобранный** `out/extension.js`.
Это нужно, чтобы установка работала без компиляции TypeScript на машине пользователя.

### Как пересобрать артефакт

1. Открыть PearAI репозиторий в режиме разработки (установлены зависимости PearAI).
2. Запустить задачу:

```
PearAI: Build Screph Bridge Extension
```

Она компилирует `src/extension.ts` в `out/extension.js`.

### Где лежит артефакт

```
ide_interaction/pearai/screph_bridge_extension/out/extension.js
```

Этот файл должен быть включён в сборку Screph.

## Сборка в CI/дистрибутив Screph

1. Собрать артефакт расширения:

```
PearAI: Build Screph Bridge Extension
```

2. Убедиться, что файл включён в дистрибутив:

```
ide_interaction/pearai/screph_bridge_extension/out/extension.js
```

3. (Опционально) Проверить установку на целевой машине:

```
powershell -ExecutionPolicy Bypass -File scripts\pearai\install-screph-bridge.ps1
```

## Установка расширения в установленном PearAI

### Автоматически (из Screph)

`pearai_launcher.py` копирует расширение в:

```
%USERPROFILE%\.pearai\extensions\screph.screph-bridge-<version>
```

### Вручную (скрипт)

```
powershell -ExecutionPolicy Bypass -File scripts\pearai\install-screph-bridge.ps1
```

Скрипт копирует расширение в `~/.pearai/extensions`, если оно ещё не установлено.

## Проверка установленного расширения

Расширение считается установленным, если существует:

```
~/.pearai/extensions/screph.screph-bridge-<version>/out/extension.js
```

При отсутствии файла Screph переустанавливает расширение.

## Нюансы

- PearAI должен быть установлен локально (exe определяется через registry/paths).
- В `pearai_artifacts` используется формат из `pearai_protocol.py`.
- Расширение сейчас обрабатывает запросы с `kind=generate_code`.
- В прод‑сборке **нельзя удалять** `out/extension.js`, иначе автокопирование не сработает.

## Где настроены задачи сборки

`.vscode/tasks.json`
- `PearAI: Build Screph Bridge Extension`
- `PearAI: Install Screph Bridge Extension`
