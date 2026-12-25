"""Export the same module as a standalone Industrial source package.

No source scanning for imports, no generated implementation, no embedded agent.
The caller owns the new directory and its cleanup.
"""
import hashlib
import json
from pathlib import Path

# Host adaptation is optional and must not add Screph imports to the standalone
# application's exact source payload. Runtime algorithms retain one owner.
HOST_INTEGRATION_FILES = frozenset({
    "plugin.py", "plugin_workspace.py", "processing_authoring.py",
})


def export_package(destination):
    root = Path(destination)
    root.mkdir(parents=True, exist_ok=False)
    source = Path(__file__).resolve().parent
    if not (source/'entry.py').is_file():
        raise ValueError('CNC Runtime source payload is missing from this application installation')
    files = {}
    paths = sorted(source.glob("*.py")) + sorted((source / "assets").rglob("*"))
    for path in paths:
        if not path.is_file() or "__pycache__" in path.parts or path.name in HOST_INTEGRATION_FILES:
            continue
        if path.is_symlink():
            raise ValueError("CNC Runtime distribution does not accept symlinks")
        name = "cnc_runtime/" + path.relative_to(source).as_posix()
        files[name] = path.read_bytes()
    files["requirements.txt"] = (source / "requirements.txt").read_bytes()
    for name in ('LICENSE','THIRD_PARTY_NOTICES.md','README.md','README.en.md','README.zh-CN.md'):
        files[name]=(source/name).read_bytes()
    files["main.py"] = b"from cnc_runtime.entry import main\nif __name__ == '__main__':\n    raise SystemExit(main())\n"
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    manifest = {
        "schema": "screph.industrial-package.v1", "identity": "screph.cnc-runtime",
        "title": "CNC Runtime", "mode": "industrial",
        "runtime": {"kind": "python", "minimum_version": "3.12", "requirements": "requirements.txt"},
        "entrypoint": "main.py", "arguments": ["--host-transport"],
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    path = root / "industrial-program.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
