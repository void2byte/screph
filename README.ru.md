# Screph

[English](README.md) | [Русский](README.ru.md)

Screph - это настольная платформа для автоматизации и аннотирования экрана, ориентированная на захват UI, выбор элементов с помощью компьютерного зрения, голосовые сценарии и операторские инструменты.

В репозитории находятся пользовательское desktop-приложение, selector и CV-подсистемы, голосовые интеграции, automation runtime, скрипты сборки и внутренняя инфраструктура для подготовки публичных и приватных версий проекта.

## Что Делает Screph

- Захватывает области экрана и UI-элементы для дальнейшей обработки.
- Позволяет размечать экран с помощью структурированных инструментов и проектных workflow.
- Поддерживает локальные и облачные speech-recognition backend'ы для hands-free взаимодействия.
- Даёт CV-инструменты для detection, segmentation, OCR и model-assisted selection.
- Содержит LLM-related конфигурацию и точки интеграции для продвинутых automation-сценариев.
- Включает workflows для разработки, production-запуска, сборки, упаковки и синхронизации public-репозитория.

## Основные Части Репозитория

- `gui/` - основное desktop UI для настроек и управления приложением.
- `screen_selector/` - selector shell, canvas, CV panel и сценарии захвата.
- `vision/` - CV-утилиты, auto-tuning, OCR, управление моделями и guide-материалы.
- `voice_control/` - голосовая аннотация, recognizer'ы, settings tabs и audio-утилиты.
- `automation_runtime/` - runtime manager и automation-related tooling.
- `settings_modules/` - хранение настроек, диалоги и вкладки настроек.
- `utils/` - environment helpers, logging, update flow, runtime paths и общие утилиты.
- `scripts/` - скрипты сборки, упаковки, проверки, синхронизации и сопровождения.
- `docs/` - внутренняя документация проекта и implementation notes.

## Платформа И Особенности Окружения

- Основная целевая платформа - Windows.
- Для локальной разработки рекомендуется Python `3.12`.
- Стек зависимостей тяжёлый: Qt, OpenCV, PyTorch, Ultralytics, audio backend'ы и опциональные cloud SDK.
- Для части возможностей нужен дополнительный локальный софт или credentials:
  - `pytesseract` требует установленный в системе Tesseract.
  - audio-сценариям могут понадобиться драйверы микрофона, `ffmpeg` и credentials конкретных провайдеров.
  - model-based CV-функции могут скачивать веса при первом запуске.

## Установка

### Рекомендуемая Установка На Windows

```powershell
git clone https://github.com/void2byte/screph.git
cd screph
.\.python\python.exe -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Если `venv` уже создан, запускать проект лучше через `.\venv\Scripts\python.exe` или после активации `.\venv\Scripts\activate`.

`requirements.txt` теперь агрегирует desktop runtime из слоёв в `requirements/` (`base`, `windows`, `cv`, `voice_local`, `voice_cloud`, `llm`). Maintainer-only tooling вынесен в `requirements/dev.txt` и `requirements/build.txt`, а у не-desktop подпроектов остаются собственные изолированные requirements. Packaging metadata теперь живет в `pyproject.toml`, а `setup.py` оставлен только как compatibility wrapper для старых сценариев.

### Linux И macOS

В репозитории есть несколько кроссплатформенных скриптов, но проект пока Windows-first. Если запускаете его на Linux или macOS, лучше начать с чистого virtual environment и ожидать, что часть platform-specific зависимостей придётся адаптировать вручную.

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Запуск Приложения

Режим по умолчанию - development.

```bash
python main.py
python main.py --mode dev
python main.py --mode prod
python main.py --verbose
python main.py --log-file app.log
python main.py --config-dir /path/to/config
python main.py --server-only
python main.py --profile-startup
```

### Обзор Режимов

- `dev` - локальный режим разработки с development-логированием и локальным серверным flow.
- `prod` - production-режим, настроенный на `https://screph.com`.

Полезные entry points и вспомогательные скрипты:

- `python main.py --help`
- `python -u screen_selector/selector/app.py`
- `scripts/run_prod.bat`
- `scripts/run_prod.sh`
- `scripts/dev/run_dev.bat`
- `scripts/dev/run_dev.sh`

## Ключевые Зависимости

Сейчас проект опирается на:

- UI и desktop runtime: `PySide6`, `pywin32`, `mss`, `keyboard`, `psutil`
- CV и работу с изображениями: `opencv-python`, `numpy`, `Pillow`, `torch`, `torchvision`, `ultralytics`, `pytesseract`
- сеть и auth: `requests`, `httpx`, `cryptography`, `keyring`, `authlib`
- LLM-интеграции: `openai`, `anthropic`, `google-generativeai`, `litellm`, `langgraph`
- голос и аудио: `vosk`, `google-cloud-speech`, `yandex-speechkit`, `pyaudio`, `pydub`
- упаковку и tooling: `pytest`, `black`, `flake8`, `isort`, `nuitka`, `pyinstaller`

Точный список pinned runtime и optional tool-стеков см. в [requirements.txt](requirements.txt) и в слоях каталога [requirements/](requirements).

## Workflow Разработки

### Полезные Проверки

```powershell
python -m pytest
python scripts/test_load_project.py
.\scripts\typecheck.ps1
.\scripts\lint.ps1
```

`scripts/test_load_project.py` - это быстрый smoke test, который создаёт `QApplication`, запускает selector window и пытается загрузить sample autosave project.

### Проверка Окружения

```bash
python utils/environment.py
```

Скрипт печатает активный режим, API base URL, настройки логирования, callback port и другие environment-derived параметры.

## Сборка И Упаковка

В репозитории есть PowerShell-скрипты для локальной сборки и создания установщиков.

Основные entry points:

- `scripts/build_full.ps1`
- `scripts/build_full_pyinstaller.ps1`
- `scripts/build_installer_ifw.ps1`
- `scripts/build_update_repository_ifw.ps1`

Текущий build workflow предполагает Windows, подготовленный virtual environment и установленный Qt Installer Framework. Подробности по режимам и сборке см. в [РАБОТА_И_СБОРКА.md](РАБОТА_И_СБОРКА.md).

## Документация

- Внутренние заметки проекта лежат в [docs/](docs/).
- Заметки по сборке и режимам лежат в [РАБОТА_И_СБОРКА.md](РАБОТА_И_СБОРКА.md).
- Материалы по LLM и UI также есть внутри подмодулей, например в [llm/core/README.md](llm/core/README.md).

## Синхронизация Публичного Репозитория

Публичная копия репозитория готовится так:

```bash
python scripts/sync_public_repo.py
```

Теперь скрипт синхронизации строит public snapshot по явному allowlist-манифесту, а затем применяет точечные исключения для секретов, private-интеграций, runtime-артефактов и internal-only файлов. Если вы добавляете новые модули или чувствительные файлы, сначала проверьте [scripts/sync_public_repo.py](scripts/sync_public_repo.py) и [scripts/public_repo_manifest.json](scripts/public_repo_manifest.json).

## Текущие Ограничения И Нюансы

- `pyproject.toml` теперь является основным packaging entry point; `setup.py` оставлен только как compatibility wrapper.
- реальный повседневный workflow строится вокруг `main.py` и скриптов в `scripts/`.
- Часть модулей и документов носит внутренний характер и описывает work in progress, а не стабильный public API.
- Некоторые optional интеграции полезны только при наличии provider credentials или заранее подготовленных локальных моделей.

## Лицензия

Screph распространяется под GNU Affero General Public License v3.0. Подробности см. в [LICENSE](LICENSE).

В репозитории есть tooling для подготовки публичных и приватных дистрибутивов, но это не меняет лицензию исходного кода, который находится здесь.

Текущая стратегия разделения описана в документах:

- [docs/PUBLIC_PRIVATE_SPLIT_ACTION_PLAN.md](docs/PUBLIC_PRIVATE_SPLIT_ACTION_PLAN.md)
- [docs/ADR_001_OPEN_CORE_MODEL.md](docs/ADR_001_OPEN_CORE_MODEL.md)
- [docs/FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md)
