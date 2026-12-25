import os
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

import pathspec
import PySide6
from defusedxml import ElementTree as DefusedET

project_dir = Path(__file__).resolve().parents[2]


def _resolve_lupdate_path() -> Path:
    name = "lupdate.exe" if os.name == "nt" else "lupdate"
    tool = Path(PySide6.__file__).resolve().with_name(name)
    if not tool.is_file():
        raise FileNotFoundError(f"Qt translation extractor is missing: {tool}")
    return tool


lupdate_path = _resolve_lupdate_path()


def _snapshot_translations(ts_path: Path) -> dict[tuple[str, str], ET.Element]:
    if not ts_path.exists():
        return {}
    root = DefusedET.parse(ts_path).getroot()
    snapshot: dict[tuple[str, str], ET.Element] = {}
    for context_node in root.findall("context"):
        context_name = context_node.findtext("name")
        if not context_name:
            continue
        for message_node in context_node.findall("message"):
            source = message_node.findtext("source")
            translation = message_node.find("translation")
            if source is None or translation is None:
                continue
            if translation.get("type") == "unfinished":
                continue
            text_content = "".join(translation.itertext()).strip()
            if not text_content and not list(translation):
                continue
            snapshot[(context_name, source)] = deepcopy(translation)
    return snapshot


def _restore_translations(ts_path: Path, snapshot: dict[tuple[str, str], ET.Element]) -> int:
    if not snapshot or not ts_path.exists():
        return 0
    tree = DefusedET.parse(ts_path)
    root = tree.getroot()
    restored = 0
    for context_node in root.findall("context"):
        context_name = context_node.findtext("name")
        if not context_name:
            continue
        for message_node in context_node.findall("message"):
            source = message_node.findtext("source")
            if source is None:
                continue
            key = (context_name, source)
            preserved_translation = snapshot.get(key)
            if preserved_translation is None:
                continue
            translation = message_node.find("translation")
            if translation is None:
                continue
            current_text = "".join(translation.itertext()).strip()
            if translation.get("type") != "unfinished" and (current_text or list(translation)):
                continue
            message_node.remove(translation)
            message_node.append(deepcopy(preserved_translation))
            restored += 1
    if restored:
        ET.indent(tree, space="    ")
        tree.write(ts_path, encoding="utf-8", xml_declaration=True)
    return restored


def get_gitignore_spec(path):
    patterns = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            patterns = f.read().splitlines()
    patterns.extend(
        [
            ".venv/",
            ".local/",
            ".idea/",
            ".vscode/",
            "__pycache__/",
            "tests/",
            "public_commit_candidate/",
            ".tmp-py/",
            ".pytest_tmp/",
            "codegen_file_explorer_tmp/",
            "i18n/tools/",
            "*_rc.py",
            "screen_selector/capture/modes/ffv1/dxcam_pyav_capture/quick_test.py",
        ]
    )
    return pathspec.PathSpec.from_lines("gitwildmatch", patterns)


gitignore_path = project_dir / ".gitignore"
spec = get_gitignore_spec(gitignore_path)

sources = []
for root, dirs, files in os.walk(project_dir, topdown=True):
    excluded_dirs = []
    for d in dirs:
        full_path = os.path.join(root, d)
        relative_path = os.path.relpath(full_path, project_dir).replace("\\", "/")
        if spec.match_file(relative_path + "/"):
            excluded_dirs.append(d)
    for d in excluded_dirs:
        dirs.remove(d)

    for file in files:
        if file.endswith(".py"):
            full_path = os.path.join(root, file)
            relative_path = os.path.relpath(full_path, project_dir).replace("\\", "/")
            if not spec.match_file(relative_path):
                sources.append(relative_path)
ts_files = [
    project_dir / "i18n" / "ru_RU_auto.ts",
    project_dir / "i18n" / "en_US_auto.ts",
    project_dir / "i18n" / "zh_CN_auto.ts",
]

lupdate_sources_fd = tempfile.NamedTemporaryFile(
    mode="w",
    encoding="utf-8",
    prefix="lupdate_sources_",
    suffix=".lst",
    delete=False,
)
try:
    for source in sources:
        lupdate_sources_fd.write(f"{source}\n")
finally:
    lupdate_sources_fd.close()

lupdate_dir = lupdate_path.parent
env = os.environ.copy()
env["PATH"] = f"{lupdate_dir};{env['PATH']}"

for ts_path in ts_files:
    snapshot = _snapshot_translations(ts_path)
    ts_file = os.path.relpath(ts_path, project_dir)
    command = [
        str(lupdate_path),
        f"@{lupdate_sources_fd.name}",
        "-ts",
        ts_file,
        "-no-obsolete",
    ]

    print(f"Running command: {' '.join(command)}")

    try:
        # Using encoding that can handle Russian characters from shell
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            errors="replace",
            check=True,
            cwd=str(project_dir),
            env=env,
        )
        print(f"lupdate ran successfully for {os.path.basename(ts_file)}.")
        restored = _restore_translations(ts_path, snapshot)
        if restored:
            print(f"Restored {restored} preserved translation(s) into {os.path.basename(ts_file)}.")
        print("stdout:")
        print(result.stdout)
        print("stderr:")
        print(result.stderr)
    except FileNotFoundError:
        print(f"Error: lupdate.exe not found at {lupdate_path}")
    except subprocess.CalledProcessError as e:
        print(
            f"lupdate failed for {os.path.basename(ts_file)} with exit code {e.returncode}"
        )
        print("stdout:")
        print(e.stdout)
        print("stderr:")
        print(e.stderr)
    except Exception as e:
        print(f"An unexpected error occurred with {os.path.basename(ts_file)}: {e}")

try:
    os.unlink(lupdate_sources_fd.name)
except OSError:
    pass

