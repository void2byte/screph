# Codex VS Code интеграция в Screph

Эта папка содержит bridge-интеграцию Screph с Codex в VS Code:
- запуск VS Code с нужным workspace;
- автокопирование bridge-extension в каталог расширений VS Code;
- передачу контекста через `codex_artifacts/requests`;
- предсобранный `out/extension.js`, который открывает чат Codex и подхватывает файлы.

## Структура

- `codex_vscode_launcher.py` - запуск VS Code и установка bridge-extension.
- `codex_protocol.py` - формат запросов в `codex_artifacts`.
- `codex_vscode_bridge_extension/` - исходники и готовый JS-артефакт расширения.

## Runtime-поток

1. Screph запускает VS Code с нужной рабочей папкой.
2. Перед запуском в workspace записываются safe-настройки доверия.
3. Bridge-extension копируется в `~/.vscode/extensions` или `~/.vscode-insiders/extensions`.
4. Screph пишет запросы в `codex_artifacts/requests/*.json`.
5. Расширение открывает sidebar Codex, создает новый тред, прикрепляет guide/project JSON и отправляет prompt в чат.

## Важно для сборки

В дистрибутив должен попасть предсобранный файл:

```text
ide_interaction/codex_vscode/codex_vscode_bridge_extension/out/extension.js
```

Если его нет, автокопирование расширения не сработает.
