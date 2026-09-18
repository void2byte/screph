# Screph

[English](README.md) | [Русский](README.ru.md)

Screph - это настольная платформа для автоматизации и аннотирования экрана, ориентированная на захват UI, выбор элементов с помощью компьютерного зрения, голосовые сценарии и операторские инструменты.

В этом публичном репозитории находятся исходники приложения, selector и
CV-подсистем, голосовых интеграций, automation runtime, файлы Python packaging
и технические документы. Каталога `scripts/` и средств сборки установщика здесь
нет. Наличие исходников не подтверждает, что этот checkout воспроизводит полную
программу или установщик, распространяемые отдельно.

## Что Делает Screph

- Захватывает области экрана и UI-элементы для дальнейшей обработки.
- Позволяет размечать экран с помощью структурированных инструментов и проектных workflow.
- Поддерживает локальные и облачные speech-recognition backend'ы для hands-free взаимодействия.
- Даёт CV-инструменты для detection, segmentation, OCR и model-assisted selection.
- Содержит LLM-related конфигурацию и точки интеграции для продвинутых automation-сценариев.

## Основные Части Репозитория

- `gui/` - основное desktop UI для настроек и управления приложением.
- `screen_selector/` - selector shell, canvas, CV panel и сценарии захвата.
- `vision/` - CV-утилиты, auto-tuning, OCR, управление моделями и guide-материалы.
- `voice_control/` - голосовая аннотация, recognizer'ы, settings tabs и audio-утилиты.
- `automation_runtime/` - runtime manager и automation-related tooling.
- `settings_modules/` - хранение настроек, диалоги и вкладки настроек.
- `utils/` - environment helpers, logging, update flow, runtime paths и общие утилиты.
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

Заранее установите Python 3.12 и убедитесь, что команда `python` в PATH выбирает
этот интерпретатор. Публичный клон не содержит `.python/python.exe`. Команды ниже
готовят окружение исходников и пробуют запуск; это не проверенный установщик
и не гарантия доступности всех зависимостей и runtime-интеграций.

```powershell
git clone https://github.com/void2byte/screph.git
cd screph
python -m venv venv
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

Точки входа исходников, присутствующие в этом checkout:

- `python main.py --help`
- `python -u screen_selector/selector/app.py`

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
```

Запускайте проверки из активированного окружения исходников и выбирайте
существующие тесты по изменённому поведению. В публичном дереве нет помощников
`scripts/test_load_project.py`, `typecheck.ps1` и `lint.ps1`. В этой ревизии также
нет GitHub Actions workflows в `.github/workflows`; пример команды не является
доказательством успешного прогона.

### Проверка Окружения

```bash
python utils/environment.py
```

Скрипт печатает активный режим, API base URL, настройки логирования, callback port и другие environment-derived параметры.

## Сборка И Упаковка

В публичном дереве есть `pyproject.toml`, `setup.py` и декларации зависимостей.
Скриптов `scripts/build_full.ps1`, `scripts/build_full_pyinstaller.ps1`,
`scripts/build_installer_ifw.ps1` и `scripts/build_update_repository_ifw.ps1`
в нём нет; запустить эти команды из клона нельзя. Файлы Python packaging сами
по себе не заменяют отсутствующий конвейер сборки установщика и не подтверждают
качество опубликованного установщика.

## Документация

- Внутренние заметки проекта лежат в [docs/](docs/).
- Границы Community и ожидаемое поведение описаны в [Community Limitations](docs/COMMUNITY_LIMITATIONS.md); это целевой контракт, не результат выполненной runtime-проверки.
- Материалы по LLM и UI также есть внутри подмодулей, например в [llm/core/README.md](llm/core/README.md).

## Синхронизация Публичного Репозитория

Это сам публичный репозиторий исходников. Файлы `scripts/sync_public_repo.py` и
`scripts/public_repo_manifest.json` здесь отсутствуют, поэтому ранее указанная
команда sync/dry-run недоступна в этом checkout. Состав этого дерева нельзя
выводить из манифеста другого репозитория. Изменения предлагайте по
[руководству для участников](CONTRIBUTING.md); этот README не задаёт процедуру
экспорта или развёртывания.

## Текущие Ограничения И Нюансы

- `pyproject.toml` теперь является основным packaging entry point; `setup.py` оставлен только как compatibility wrapper.
- точки входа исходников присутствуют, но вспомогательные команды запуска, сборки и экспорта из `scripts/` в checkout не включены.
- Часть модулей и документов носит внутренний характер и описывает work in progress, а не стабильный public API.
- Некоторые optional интеграции полезны только при наличии provider credentials или заранее подготовленных локальных моделей.

## Лицензия

Screph распространяется под GNU Affero General Public License v3.0. Подробности см. в [LICENSE](LICENSE).

Лицензия исходников и наличие установщика — разные вопросы. В репозитории доступны следующие архитектурные документы о разделении public/private:

- [docs/ADR_001_OPEN_CORE_MODEL.md](docs/ADR_001_OPEN_CORE_MODEL.md)
- [docs/FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md)
