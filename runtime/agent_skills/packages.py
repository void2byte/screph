"""Read-only builtin resources and optional, bounded specialization metadata."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path, PurePosixPath
import re

from .models import MAX_SKILLS, SkillEntry, SkillError, read_document, read_text
from .settings_schema import AGENTS, MODES, valid_subset

BUILTIN_ROOT = Path(__file__).resolve().parent / "builtin"
STAGES = ("image_analysis", "cv_authoring", "code_authoring")
MANIFEST = "screph-specialization.json"


def resource_path(root, relative):
    if (not isinstance(relative, str) or not 0 < len(relative) <= 512
            or any(c in relative for c in "\\:\x00\r\n")
            or PurePosixPath(relative).is_absolute()
            or any(part in {"", ".", ".."} for part in relative.split("/"))):
        raise SkillError("Invalid package resource path.", code="invalid_metadata")
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise SkillError("Package resource is unavailable or outside its directory.", code="invalid_metadata")
    return path


def package_metadata(path):
    text = read_text(path)
    try:
        value = json.loads(text)
        allowed = {"schema_version", "id", "name", "title", "description", "version", "skill_entry",
                   "modes", "stages", "agents", "files"}
        if not isinstance(value, dict) or set(value) - allowed:
            raise ValueError()
        if value["schema_version"] != "1.0" or value["skill_entry"] != "SKILL.md":
            raise ValueError()
        for key in ("id", "name"):
            if not isinstance(value[key], str) or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,127}", value[key]):
                raise ValueError()
        if not isinstance(value["version"], str) or not re.fullmatch(r"\d+\.\d+\.\d+", value["version"]):
            raise ValueError()
        for key, limit in (("description", 8192), ("title", 256)):
            content = value.get(key, "")
            if not isinstance(content, str) or len(content) > limit or "\x00" in content:
                raise ValueError()
        for key, choices in (("modes", MODES), ("stages", STAGES), ("agents", AGENTS)):
            if not valid_subset(value[key], choices) or not value[key]:
                raise ValueError()
        files = value["files"]
        if not isinstance(files, dict) or not 1 <= len(files) <= 64 or "SKILL.md" not in files:
            raise ValueError()
        folded = set()
        for relative, digest in files.items():
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError()
            resource_path(path.parent, relative)
            if relative.casefold() in folded:
                raise ValueError()
            folded.add(relative.casefold())
    except (ValueError, TypeError, KeyError) as exc:
        raise SkillError("Invalid specialization metadata.", code="invalid_metadata") from exc
    return value, hashlib.sha256(text.encode("utf-8")).hexdigest()


def with_metadata(entry, *, required=False):
    manifest = Path(entry.path).parent / MANIFEST
    if not manifest.is_file() and not required:
        return replace(entry, id=entry.path)
    value, digest = package_metadata(resource_path(manifest.parent, MANIFEST))
    if value["name"] != entry.name:
        raise SkillError("The package and SKILL.md names differ.", code="invalid_metadata")
    return replace(entry, id=value["id"] if entry.scope == "builtin" else entry.path,
                   modes=tuple(value["modes"]), stages=tuple(value["stages"]),
                   agents=tuple(value["agents"]), version=value["version"],
                   content_digest=digest, files=dict(value["files"]),
                   interface={**entry.interface, "displayName": value.get("title") or entry.name})


def document_metadata(path):
    """Only safe YAML metadata, never SDK hooks/MCP/script discovery."""
    import yaml

    text = read_text(path)
    lines = text.splitlines()
    try:
        if not lines or lines[0].strip() != "---":
            raise ValueError()
        end = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
        if end is None:
            raise ValueError()
        data = yaml.safe_load("\n".join(lines[1:end]))
        name, description = data["name"], data["description"]
        if (not isinstance(name, str) or not 0 < len(name) <= 128
                or any(c in name for c in "\x00\r\n")
                or not isinstance(description, str) or len(description) > 8192):
            raise ValueError()
    except (ValueError, TypeError, KeyError, yaml.YAMLError) as exc:
        raise SkillError("Invalid SKILL.md frontmatter.", code="invalid_metadata") from exc
    return name, description


def builtin_entries():
    # Resolve next to the installed module, never the current working directory.
    try:
        catalog = json.loads(read_text(BUILTIN_ROOT / "catalog.json"))
        names = catalog["skills"]
        if (set(catalog) != {"schema_version", "skills"} or catalog["schema_version"] != "1.0"
                or not isinstance(names, list) or len(names) > MAX_SKILLS
                or any(not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,127}", name)
                       for name in names) or len(set(names)) != len(names)):
            raise ValueError()
    except (ValueError, TypeError, KeyError) as exc:
        raise SkillError("Invalid builtin skills catalogue.", code="invalid_inventory") from exc
    entries, errors, ids = [], [], set()
    for directory in names:
        try:
            path = resource_path(BUILTIN_ROOT, directory + "/SKILL.md")
            name, description = document_metadata(path)
            entry = with_metadata(SkillEntry(name, description, str(path), "builtin", True,
                                            native_toggle_supported=False), required=True)
            if entry.id in ids:
                raise SkillError("Duplicate builtin skill identity.", code="invalid_metadata")
            ids.add(entry.id)
            verified_text(entry, "SKILL.md")
            entries.append(entry)
        except SkillError as exc:
            errors.append(f"Builtin skill {directory}: {exc.code}")
    return entries, errors


def verified_text(entry, relative):
    path = resource_path(Path(entry.path).parent, relative)
    text, data = read_document(path)
    if entry.files:
        expected = entry.files.get(relative)
        if expected is None or hashlib.sha256(data).hexdigest() != expected:
            raise SkillError("The skill resource differs from its package inventory.", code="changed_skill")
    return text
