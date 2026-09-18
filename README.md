# Screph

[English](README.md) | [Русский](README.ru.md)

Screph is a desktop automation and screen-annotation platform focused on UI capture, computer-vision-assisted selection, voice-driven workflows, and operator tooling.

This public repository contains application source, selector and CV subsystems,
voice-control integrations, automation runtime components, Python packaging files
and technical documents. It does not contain a `scripts/` directory or installer
build tooling. Source availability does not establish that this checkout can
reproduce the complete application or installer distributed separately.

## What Screph Does

- Captures screen regions and UI elements for further processing.
- Lets users annotate screens with structured tools and project-based workflows.
- Supports local and cloud speech recognition backends for hands-free interaction.
- Provides CV helpers for detection, segmentation, OCR, and model-assisted selection.
- Includes LLM-related configuration and integration points for advanced automation flows.

## Main Areas Of The Repo

- `gui/` - main desktop settings and control UI.
- `screen_selector/` - selector shell, canvas, CV panel, and capture workflows.
- `vision/` - CV utilities, auto-tuning helpers, OCR, model management, and guides.
- `voice_control/` - voice annotation, recognizers, settings tabs, and audio utilities.
- `automation_runtime/` - runtime manager and automation-related tooling.
- `settings_modules/` - application settings storage, dialogs, and settings tabs.
- `utils/` - environment helpers, logging, update flow, runtime paths, and shared utilities.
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

Install Python 3.12 separately and ensure `python` on PATH selects that interpreter.
The public clone does not supply `.python/python.exe`. The commands below are
source-environment preparation and a launch attempt, not a verified installer
or a guarantee that every dependency and runtime integration is available.

```powershell
git clone https://github.com/void2byte/screph.git
cd screph
python -m venv venv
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

Source entry points present in this checkout:

- `python main.py --help`
- `python -u screen_selector/selector/app.py`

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
```

Run checks from the activated source environment and select existing tests for
the changed behavior. The `scripts/test_load_project.py`, `typecheck.ps1` and
`lint.ps1` helpers are not included in this public tree. No GitHub Actions
workflows are included under `.github/workflows` in this revision; a command
example is not evidence of a passing test run.

### Environment Inspection

```bash
python utils/environment.py
```

This prints the active mode, API base URL, logging setup, callback port, and other environment-derived settings.

## Build And Packaging

The public tree includes `pyproject.toml`, `setup.py` and dependency declarations.
It does not include `scripts/build_full.ps1`, `scripts/build_full_pyinstaller.ps1`,
`scripts/build_installer_ifw.ps1` or `scripts/build_update_repository_ifw.ps1`.
Those commands cannot be run from this clone. Python packaging files alone do
not provide the absent installer build pipeline or qualify a published installer.

## Documentation

- Internal project notes live under [docs/](docs/).
- Community boundaries and expected behavior are described in [Community Limitations](docs/COMMUNITY_LIMITATIONS.md); this is a target contract, not a completed runtime qualification.
- LLM-related notes and UI references also exist inside submodules such as [llm/core/README.md](llm/core/README.md).

## Public Repository Sync

This is the public source repository itself. `scripts/sync_public_repo.py` and
`scripts/public_repo_manifest.json` are not included here, so the previously
listed sync/dry-run command is not available in this checkout. Do not infer the
contents of this tree from a manifest in another repository. Use the
[contribution guide](CONTRIBUTING.md) for proposed changes; this README does not
provide an export or deployment procedure.

## Current Caveats

- `pyproject.toml` is the primary packaging metadata entry point; `setup.py` remains only as a compatibility wrapper.
- source entry points are present, but maintainer launch/build/export helpers under `scripts/` are not included.
- Several modules and docs in the repository are internal-facing and may describe work in progress rather than stable public APIs.
- Some optional integrations are only useful with provider credentials or local models already configured.

## License

This repository is licensed under the GNU Affero General Public License v3.0. See [LICENSE](LICENSE) for the full text.

The source license is separate from installer availability. The repository includes the following architectural documents about the public/private split:

- [docs/ADR_001_OPEN_CORE_MODEL.md](docs/ADR_001_OPEN_CORE_MODEL.md)
- [docs/FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md)
