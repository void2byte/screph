# Screph

[English](README.md) | [Русский](README.ru.md) | [Website](https://screph.com/en/)

Screph is a desktop program for capturing, annotating and analyzing images.
You can hand the annotation, the configured processing and the task description
to a coding agent: it writes an application program that recognizes images and
controls the mouse and keyboard.

## Video overview

[**Screph — from an image to a working program**](https://youtu.be/COyBEuIvtJ8) · 16:53

Jump to [object annotation](https://youtu.be/COyBEuIvtJ8?t=239),
[computer vision](https://youtu.be/COyBEuIvtJ8?t=355) or
[code and automation](https://youtu.be/COyBEuIvtJ8?t=669).

### Examples

| [Sort parts by size](https://youtu.be/_uaJHmuJcmw) · 5:15 | [Align CNC toolpaths with a camera](https://youtu.be/RX5qv1N1Fqw) · 5:43 |
| --- | --- |
| [![Build a sorting extension with an AI agent](https://i.ytimg.com/vi/_uaJHmuJcmw/mqdefault.jpg)](https://youtu.be/_uaJHmuJcmw) | [![Use a camera to locate the workpiece](https://i.ytimg.com/vi/RX5qv1N1Fqw/mqdefault.jpg)](https://youtu.be/RX5qv1N1Fqw) |

## What Screph Does

- Captures screens, windows, cameras, network streams and files; records them on a timeline.
- Lets users annotate images on a canvas: elements, features, areas and relations.
- Provides computer vision: single operations, chains and graphs for detection,
  segmentation, OCR and sequences.
- Prepares datasets and trains models on annotated images.
- Accepts voice annotations through local and cloud speech recognition.
- Passes the project, the configured processing and the task to an AI agent or to
  the built-in Screph Code editor.
- Supplies application programs with libraries for capture, recognition and
  mouse/keyboard input.

## Requirements

- Windows 11 is the primary platform. Linux support is partial. On Linux and macOS,
  `python3.12 scripts/portable_source.py setup` prepares a limited source environment:
  files, annotation and basic computer vision. Macs with an Intel processor are not supported.
- Git and `winget`. The setup script installs one Python package from a Git repository
  and gets missing system tools through `winget`.
- Python `3.12`. The setup script installs version 3.12.10 when it is missing.
- Several gigabytes for Qt, OpenCV, PyTorch and other dependencies.
- Optional: Node.js for the Screph Code editor, a Tesseract installation, a microphone,
  API keys of the AI and speech services you want to use. Models may be downloaded
  on first use.

## Installation On Windows

Clone the repository into a short folder: some paths inside it are longer than 200
characters, and Windows limits a full path to 260 by default.

```powershell
git clone -c core.longpaths=true https://github.com/void2byte/screph.git C:\screph
cd C:\screph
.\setup.cmd
```

If you received a ZIP archive instead, unpack it into a short folder such as `C:\screph`
with a program that supports long paths, for example 7-Zip: File Explorer may fail on
them. Then run `.\setup.cmd` in the folder that contains this file. The setup needs Git
here too, and such a copy cannot be updated with `git pull`.

The script can be run again at any time. Through `winget` it installs the missing
system tools: Git, Python 3.12.10, PowerShell 7 and 7-Zip. Then it creates the `.python`
and `.venv` environments, installs the Python packages and checks the result. The versions
and hashes of the packages are listed in `requirements/locks`; pip refuses a package that
is missing from the list or has another hash. One package comes from Git, and the list
names its exact commit. The script also
builds the Screph Code editor if Node.js is installed, and adds the PowerShell, Python
and Pylance extensions if VS Code is installed.

It may ask for administrator rights to enable long paths in Windows. If you decline,
the setup shows a warning and continues; keep Screph in a short folder in that case.

| Option | Effect |
| --- | --- |
| `-RuntimeOnly` | Install only the packages that the program needs: no test tools, no Screph Code packages or editor |
| `-Run` | Start Screph after a successful check |
| `-InstallOCR` | Also install Tesseract OCR |
| `-SkipVSCodeExtensions` | Do not add extensions to VS Code |
| `-DryRun` | Show the planned commands without changing anything |

## Running

```powershell
.\.venv\Scripts\python.exe main.py
```

`main.py --help` lists the other options.

A project, a template or a model file (`.pt`) from someone else can contain code that
runs with your rights. Open only those you trust.

Account sign-in, the chat with the developer and crash reports use `https://screph.com`.
The chat and crash reports work without an account. A crash report is sent only after
you agree to it.

## Changes From The Developer

You can ask for a change in the chat with the developer, inside the program. If the
developer prepares one, you see what it does and which files it changes, and you decide
whether to turn it on. It works after a restart, only in this copy, and does not edit your files.
The program accepts only a change signed with the developer's key and made for your request.

If something goes wrong, start the original program:

```powershell
.\.venv\Scripts\python.exe main.py --without-changes
```

`python -m runtime.program_changes list` shows the received changes, and
`python -m runtime.program_changes off 214` turns off the change for request 214. Use the
Python from `.venv` here too.

## Checking Your Copy

`git status` and `git diff` show the edits in a cloned copy. They do not show ignored files
and packages in `.venv`.

## Documentation

- The **Documentation** tab of the program opens the full help from the Screph
  website in English, Russian and Simplified Chinese. Without a network it shows
  the saved help: a table of contents and the five main guides in the same languages.
- [docs/README.md](docs/README.md) lists the additional guides in this repository.

## What You Need To Add

The build scripts and the installer are not part of this repository: it is meant for
running the program from source.

The code editor of Screph Code is not stored here in built form. It needs Node.js: 20.19
or later in the 20.x line, or 22.12 or later. Install Node.js and run `.\setup.cmd` again,
or build the editor yourself:

```powershell
cd ide_interaction\codegen\editor_host\monaco_frontend
npm.cmd ci
npm.cmd run build
```

Without the editor, Screph Code and the Python editor of the computer vision node do not
open; the rest of the program works.

Third-party binaries are not stored in this repository. They matter only for the
hardware and driver input modes. Get `avrdude` and the FakerInput driver from their
publishers. The compiled Arduino firmware and its sources are in `screph_input/arduino`.

The plugin development kit (CDK) is an archive built from this repository. Screph
cannot create a new plugin without it. Build it once after installation:

```powershell
.\.venv\Scripts\python.exe scripts\dev\export_screph_cdk.py --output application_plugins\resources\screph-cdk-v1.zip
```

To rebuild it after a change in `docs/cdk`, delete the old archive first.

## License

Copyright (C) 2025-2026 void2byte

Screph is licensed under the GNU Affero General Public License, version 3 only
(`AGPL-3.0-only`), see [LICENSE](LICENSE). Third-party components keep their own licenses
and notices, which are stored next to them and in
[third_party_notices/](third_party_notices).
