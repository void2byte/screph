# Screph Pro Agent IPC Spec

Дата: 2026-04-13

Статус: phase 4 starter spec

## Цель

Этот документ фиксирует минимальный IPC-контракт между `screph-core` и будущим `screph-pro-agent`.

Первая мигрируемая premium-функция: `codegen`.

Текущий transport для MVP:

- `stdio`
- один JSON-RPC request на запуск процесса
- один JSON response в `stdout`

Это intentionally простой стартовый контракт, чтобы:

- убрать premium boundary из прямых in-process imports;
- дать public core стабильный client-side adapter;
- не блокировать дальнейший вынос `codegen`, licensing и premium orchestration.

## Запуск агента

Public core ищет агент через:

- `SCREPH_PRO_AGENT_ENABLED`
- `SCREPH_PRO_AGENT_COMMAND`
- `SCREPH_PRO_AGENT_TIMEOUT_MS`

`SCREPH_PRO_AGENT_COMMAND` может быть:

- обычной строкой команды;
- JSON-массивом аргументов, например:

```json
["python", "-m", "screph_pro_agent"]
```

Если `SCREPH_PRO_AGENT_COMMAND` не задан:

- в source/dev среде core пытается запускать агент как
  `python -m ide_interaction.codegen.pro_agent_server`;
- в packaged/full runtime core пытается запускать агент как
  `pro_agent\pro_agent.exe`.

При этом сам `codegen.open` внутри агента по умолчанию запускает:

- в source/dev среде:
  `python -m ide_interaction.codegen.gui_entry`
- в packaged/full runtime:
  `pro_agent.exe --codegen-gui`

## Envelope

Request:

```json
{
  "jsonrpc": "2.0",
  "id": "request-id",
  "method": "initialize",
  "params": {
    "client": "screph-core"
  }
}
```

Success response:

```json
{
  "jsonrpc": "2.0",
  "id": "request-id",
  "result": {}
}
```

Error response:

```json
{
  "jsonrpc": "2.0",
  "id": "request-id",
  "error": {
    "code": 5001,
    "message": "human readable message"
  }
}
```

## Required Methods For MVP

### `initialize`

Назначение:

- handshake;
- версия агента;
- capability negotiation.

Expected result:

```json
{
  "server": {
    "name": "screph-pro-agent",
    "version": "0.1.0"
  },
  "capabilities": {
    "codegen": {
      "enabled": true,
      "transport": "stdio",
      "version": "1"
    }
  }
}
```

### `codegen.open`

Назначение:

- открыть premium codegen UI/session/worker.

Params:

```json
{
  "workspace": "C:/path/to/workspace"
}
```

Result:

```json
{
  "accepted": true
}
```

### `codegen.send_context`

Назначение:

- передать агенту подготовленный project context.

Params:

```json
{
  "workspace": "C:/path/to/workspace",
  "context": {
    "project_json": "C:/path/to/project.json",
    "output_dir": "C:/path/to/output",
    "guide_path": "C:/path/to/guide.md",
    "guide_paths": [],
    "include_project_json": true,
    "include_guides": true,
    "auto_generate": true,
    "message": "Сгенерируй код для проекта.",
    "mode": "codegen",
    "context_path": "C:/path/to/runtime/settings_modules/codegen_context.json"
  }
}
```

Result:

```json
{
  "accepted": true,
  "request_path": "C:/path/to/runtime/settings_modules/codegen_context.json"
}
```

### `codegen.instances.list`

Назначение:

- получить процессы/сессии codegen для graceful shutdown перед update.

Params:

```json
{
  "clean_stale": true
}
```

Result:

```json
{
  "instances": [
    {
      "pid": 12345,
      "started_at": "2026-04-13T10:00:00Z",
      "executable": "python.exe",
      "cwd": "C:/path/to/workspace"
    }
  ]
}
```

### `codegen.request_shutdown`

Назначение:

- попросить агент корректно закрыть premium codegen.

Params:

```json
{
  "reason": "update"
}
```

Result:

```json
{
  "request_id": "shutdown-request-id",
  "reason": "update",
  "created_at": "2026-04-13T10:00:00Z"
}
```

### `codegen.instances.terminate`

Назначение:

- fallback path для принудительного завершения.

Params:

```json
{
  "pids": [12345]
}
```

Result:

```json
{
  "terminated": [12345]
}
```

## Compatibility Rules

1. Public core не импортирует внутренние Python-объекты агента.
2. Обмен идет только через JSON DTO.
3. Новые capability keys добавляются backward-compatible образом.
4. Если `initialize` не проходит, core обязан gracefully деградировать.
5. `codegen` работает только через strict `pro-agent` boundary:
   если agent недоступен, `codegen` считается недоступным.

## Что уже реализовано в core

- public-side `optional_features.pro_agent` client;
- общий builder `optional_features.codegen_context`;
- `optional_features.codegen` умеет:
  - использовать `pro-agent` как единственный runtime route;
  - отправлять shutdown/list/terminate через agent, если он доступен.
- packaged/full runtime уже запускает dedicated launcher `main.dist\pro_agent\pro_agent.exe`, а не маршрутизирует agent через `main.exe`.
- compatibility wrapper `utils.codegen_runtime` уже удален: shared runtime path больше не маскирует private ownership.

## Следующий шаг

Следующий практический этап фазы 4:

1. дожать packaging split до полностью независимого update path для `app.pro_agent`;
2. закрепить release/version flow так, чтобы `app.pro_agent` можно было выпускать без rebuild `app.core`;
3. затем дочистить остаточные release/compliance шаги фазы 6.

## Backlog Phase 4

Статус на 2026-04-13:

- `pro-agent` уже выдает `session_id` для `codegen.open`;
- `codegen.send_context` и `codegen.request_shutdown` больше не обязаны делить общий global runtime file;
- `codegen` GUI теперь может работать через session-specific `context.json` и `shutdown_request.json`.
- source/dev launch target для `codegen` уже вынесен из `ide_interaction.codegen.main` в отдельный `ide_interaction.codegen.gui_entry`.
- instance registry и shutdown orchestration уже перенесены из shared `utils.codegen_runtime` в private `ide_interaction.codegen.agent_runtime`.
- full/private build pipeline уже собирает отдельный `main.dist\pro_agent\pro_agent.exe` и прогоняет packaged smoke через него.
- IFW package preparation уже поддерживает nested component paths и выделяет `com.screph.boteye.app.core` и `com.screph.boteye.app.pro_agent` как отдельные updateable payload slices.
- app-side update pre-check уже читает installed `components.xml` и может предлагать component-only updates для split IFW packages.
- explicit `inprocess` override для `codegen` уже удален: остается только strict `pro-agent` route.
- compatibility wrapper `utils.codegen_runtime` уже удален: private runtime ownership теперь не дублируется через shared shim.
- `ide_interaction.codegen.main.CodegenInteraction` уже удален: legacy launcher path больше не участвует в runtime.
- для `app.pro_agent` уже есть отдельный release wrapper `scripts/release_pro_agent_update.ps1`, который публикует update repository из текущего `main.dist` и печатает component version delta.

Поддерживаемый manual debug workflow сейчас такой:

- source/dev `pro-agent`:
  `python main.py --pro-agent`
- source/dev `codegen` GUI:
  `python main.py --codegen-gui`
- принудительная команда агента для core:
  `SCREPH_PRO_AGENT_COMMAND=["python","-m","ide_interaction.codegen.pro_agent_server"]`

Оставшиеся действия, которые нужно выполнить дальше:

- после этого закрыть release/compliance хвосты: secret scanning, public release checklist и финальную ревизию public snapshot.
