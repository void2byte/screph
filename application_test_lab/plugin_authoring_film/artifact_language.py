"""Verify actual displayed workspace files, not translated copies for filming."""
from hashlib import sha256
import json
from pathlib import Path
import re

LOCALES = {"ru-RU", "en-US", "zh-CN"}


def require_text_language(text, locale, label, *, prose=True):
    if locale not in LOCALES or not isinstance(text, str) or not text.strip():
        raise ValueError("Missing text or unsupported language: " + label)
    if locale != "ru-RU" and re.search(r"[\u0400-\u04ff]", text):
        raise ValueError("Russian text remains in a displayed " + locale + " artifact: " + label)
    if prose and locale == "zh-CN" and not re.search(r"[\u3400-\u9fff]", text):
        raise ValueError("Chinese prose is absent from: " + label)


def workspace_language(root, locale, *, authored=False):
    root = Path(root).resolve(strict=True)
    metadata = json.loads((root / "authoring.json").read_bytes())
    if metadata != {"format": "screph.plugin-authoring.v1", "locale": locale}:
        raise ValueError("Workspace metadata does not identify the requested native language")
    paths = [(root / name, True) for name in ("README.md", "AGENTS.md", "UI_TASK.md", "CDK_GUIDE.md")]
    if authored:
        from .presentation import panel_source
        paths += [(root / "AUTHORING_REPORT.md", True), (root / "plugin_src/plugin.py", False),
                  (panel_source(root), False)]
    files = []
    for path, prose in paths:
        if path.is_symlink() or not path.resolve().is_relative_to(root) or path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("Invalid displayed workspace artifact")
        raw = path.read_bytes()
        require_text_language(raw.decode("utf-8"), locale, path.name, prose=prose)
        files.append({"path": str(path), "sha256": sha256(raw).hexdigest(), "bytes": len(raw)})
    manifest = json.loads((root / "screph-plugin.json").read_bytes())
    require_text_language(manifest["title"], locale, "manifest title")
    return {"locale": locale, "status": "passed", "native_workspace": True,
            "displayed_files": files, "check": "locale metadata, nonempty prose, no Cyrillic in EN/ZH, Chinese prose presence"}
