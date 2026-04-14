# Screph

[English](README.md) | [Русский](README.ru.md)

Screph is a desktop automation and screen-annotation platform focused on UI capture, computer-vision-assisted selection, voice-driven workflows, and operator tooling.

The repository contains the end-user desktop application, selector and CV subsystems, voice-control integrations, automation runtime components, packaging scripts, and internal tooling used to build public and private distributions.

## What Screph Does

- Captures screen regions and UI elements for further processing.
- Lets users annotate screens with structured tools and project-based workflows.
- Supports local and cloud speech recognition backends for hands-free interaction.
- Provides CV helpers for detection, segmentation, OCR, and model-assisted selection.
- Includes LLM-related configuration and integration points for advanced automation flows.
- Ships with development, production, packaging, and public-repo sync workflows.

## Main Areas Of The Repo

- `gui/` - main desktop settings and control UI.
- `screen_selector/` - selector shell, canvas, CV panel, and capture workflows.
- `vision/` - CV utilities, auto-tuning helpers, OCR, model management, and guides.
- `voice_control/` - voice annotation, recognizers, settings tabs, and audio utilities.
- `automation_runtime/` - runtime manager and automation-related tooling.
- `settings_modules/` - application settings storage, dialogs, and settings tabs.
- `utils/` - environment helpers, logging, update flow, runtime paths, and shared utilities.
- `scripts/` - build, packaging, verification, sync, and maintenance scripts.
- `docs/` - internal project documentation and implementation notes.

## Platform And Runtime Notes

- Windows is the primary target platform.
- Python `3.12` is the recommended interpreter for local development.
- The dependency stack is heavy: Qt, OpenCV, PyTorch, Ultralytics, audio backends, and optional cloud SDKs.
- Some features require additional local software or credentials:
  - `pytesseract` requires a Tesseract installation available on the system.
  - audio workflows may need microphone drivers, `ffmpeg`, and provider-specific credentials.
  - model-based CV features may download weights on first use.

## Installation

### Recommended Windows Setup

```powershell
git clone https://github.com/void2byte/screph.git
cd screph
.\.python\python.exe -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

If the venv already exists, prefer launching via `.\venv\Scripts\python.exe` or after activating `.\venv\Scripts\activate`.

`requirements.txt` now aggregates the default desktop runtime from layered files in `requirements/` (`base`, `windows`, `cv`, `voice_local`, `voice_cloud`, `llm`). Maintainer-only tooling is split out into `requirements/dev.txt` and `requirements/build.txt`, and non-desktop subprojects keep their own isolated requirements. Packaging metadata now lives in `pyproject.toml`, while `setup.py` remains only as a compatibility wrapper for older workflows.

### Linux Or macOS

The repository contains some cross-platform scripts, but the project is still Windows-first. If you experiment on Linux or macOS, start with a clean virtual environment and expect to adapt platform-specific dependencies.

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Running The App

The default mode is development.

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

### Mode Overview

- `dev` - local development mode with development-oriented logging and local server flow.
- `prod` - production-oriented mode configured for `https://screph.com`.

Useful entry points and helper scripts:

- `python main.py --help`
- `python -u screen_selector/selector/app.py`
- `scripts/run_prod.bat`
- `scripts/run_prod.sh`
- `scripts/dev/run_dev.bat`
- `scripts/dev/run_dev.sh`

## Dependencies At A Glance

The project currently depends on:

- UI and desktop runtime: `PySide6`, `pywin32`, `mss`, `keyboard`, `psutil`
- CV and imaging: `opencv-python`, `numpy`, `Pillow`, `torch`, `torchvision`, `ultralytics`, `pytesseract`
- network and auth: `requests`, `httpx`, `cryptography`, `keyring`, `authlib`
- LLM integrations: `openai`, `anthropic`, `google-generativeai`, `litellm`, `langgraph`
- voice and audio: `vosk`, `google-cloud-speech`, `yandex-speechkit`, `pyaudio`, `pydub`
- packaging and tooling: `pytest`, `black`, `flake8`, `isort`, `nuitka`, `pyinstaller`

See [requirements.txt](requirements.txt) and the layered files under [requirements/](requirements) for the exact pinned runtime and optional tool stacks.

## Development Workflow

### Useful Checks

```powershell
python -m pytest
python scripts/test_load_project.py
.\scripts\typecheck.ps1
.\scripts\lint.ps1
```

`scripts/test_load_project.py` is a quick smoke test that creates a `QApplication`, launches the selector window, and attempts to load a sample autosave project.

### Environment Inspection

```bash
python utils/environment.py
```

This prints the active mode, API base URL, logging setup, callback port, and other environment-derived settings.

## Build And Packaging

The repository includes PowerShell-based build scripts for local packaging and installer generation.

Common entry points:

- `scripts/build_full.ps1`
- `scripts/build_full_pyinstaller.ps1`
- `scripts/build_installer_ifw.ps1`
- `scripts/build_update_repository_ifw.ps1`

The current build workflow assumes a Windows environment, a prepared virtual environment, and Qt Installer Framework for installer creation. See [РАБОТА_И_СБОРКА.md](РАБОТА_И_СБОРКА.md) for the detailed build notes and mode-specific behavior.

## Documentation

- Internal project notes live under [docs/](docs/).
- Build and mode notes live in [РАБОТА_И_СБОРКА.md](РАБОТА_И_СБОРКА.md).
- LLM-related notes and UI references also exist inside submodules such as [llm/core/README.md](llm/core/README.md).

## Public Repository Sync

The public-repo copy is prepared with:

```bash
python scripts/sync_public_repo.py
```

The sync script now builds the public snapshot from an explicit allowlist manifest and then applies targeted excludes for secrets, private integrations, runtime artifacts, and internal-only files. Review both [scripts/sync_public_repo.py](scripts/sync_public_repo.py) and [scripts/public_repo_manifest.json](scripts/public_repo_manifest.json) before publishing if you add new modules or sensitive files.

## Current Caveats

- `pyproject.toml` is the primary packaging metadata entry point; `setup.py` remains only as a compatibility wrapper.
- the real day-to-day workflow is driven by the application entry point and the scripts in `scripts/`.
- Several modules and docs in the repository are internal-facing and may describe work in progress rather than stable public APIs.
- Some optional integrations are only useful with provider credentials or local models already configured.

## License

This repository is licensed under the GNU Affero General Public License v3.0. See [LICENSE](LICENSE) for the full text.

The repository also contains tooling used to prepare public and private distributions, but that does not change the license of the source code present here. The current split strategy is documented in:

- [docs/PUBLIC_PRIVATE_SPLIT_ACTION_PLAN.md](docs/PUBLIC_PRIVATE_SPLIT_ACTION_PLAN.md)
- [docs/ADR_001_OPEN_CORE_MODEL.md](docs/ADR_001_OPEN_CORE_MODEL.md)
- [docs/FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md)
