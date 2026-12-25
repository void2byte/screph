# Screph

[English](README.md) | [Русский](README.ru.md) | [Website](https://screph.com/en/)

Screph is a desktop program for capturing, annotating and analyzing images.
You can hand the annotation, the configured processing and the task description
to a coding agent: it writes an application program that recognizes images and
controls the mouse and keyboard.

## Screph video overview

[**▶ Watch the full overview on YouTube · 16:53**](https://youtu.be/COyBEuIvtJ8)

**1. What Screph is for** · 1:41

https://github.com/user-attachments/assets/e1a668bd-7f7f-4655-8524-9c18908f33fd

<details>
<summary><strong>▶ Watch chapters 2–11 on GitHub</strong></summary>

**2. From an image to a program** · 0:48

https://github.com/user-attachments/assets/d75846bc-9a67-4fcd-bfde-b9e89dfa85be

**3. Capture and timeline** · 1:31

https://github.com/user-attachments/assets/a25f4eb3-3621-4f83-b11a-0937505bab15

**4. Annotating objects on the canvas** · 1:56

https://github.com/user-attachments/assets/080a3311-35c2-4b8c-821f-0373e8c8a916

**5. Computer vision** · 2:28

https://github.com/user-attachments/assets/45909b46-e308-43b5-a6e0-d82a912169f4

**6. Training your own model** · 0:51

https://github.com/user-attachments/assets/fa41d841-bbda-4b2c-8ad4-3b92c261df59

**7. Working with an AI agent** · 1:54

https://github.com/user-attachments/assets/2006aba6-38c0-4a13-9774-64a8096f5a4b

**8. Code and automation** · 2:12

https://github.com/user-attachments/assets/c9300ace-d541-4f5e-b227-15e885b4584a

**9. Machines, robots and extensions** · 1:35

https://github.com/user-attachments/assets/c916cddd-dd7a-43fb-97a7-bc2359e96d0d

**10. Project files and privacy** · 1:23

https://github.com/user-attachments/assets/48aa3733-254c-4908-80de-4c90c4c98f00

**11. Your first project** · 0:33

https://github.com/user-attachments/assets/572fe2e9-171b-44ee-a05a-edb35ec35f67

</details>

**YouTube chapters**

- [▶ 3:59 · Annotating objects on the canvas](https://youtu.be/COyBEuIvtJ8?t=239)
- [▶ 5:55 · Computer vision](https://youtu.be/COyBEuIvtJ8?t=355)
- [▶ 11:09 · Code and automation](https://youtu.be/COyBEuIvtJ8?t=669)

### Video examples on YouTube

| [▶ Sort parts by size · 5:15](https://youtu.be/_uaJHmuJcmw) | [▶ Align CNC toolpaths with a camera · 5:43](https://youtu.be/RX5qv1N1Fqw) |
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
