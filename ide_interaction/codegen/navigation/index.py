"""Bounded, rebuildable source index. Reading it never imports project code."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
from typing import Callable

from .contracts import CodeAnchor, CodeLink, ObjectCatalog, ObjectNode, ObjectRef, OwnerCodeAnchor, SourceRange, text_digest

MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_FILES = 2000
IGNORED = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache",
                     ".pytest_cache", "artifacts", "datasets", "checkpoints", "build", "dist", ".screph"})


def is_project_artifact_path(path: str | Path) -> bool:
    """Identify project-owned storage, including its transactional siblings.

    These trees hold immutable source snapshots, not workspace sources. Watching
    their descendants on Windows prevents the project owner from rotating them.
    Owner-provided source snapshots are indexed separately from filesystem paths.
    """
    return any(part.casefold().endswith(("_artifacts", "_artifacts.__staging",
                                        "_artifacts.__previous"))
               for part in Path(path).parts)


def contained_path(root: Path, relative: str) -> Path:
    from screen_selector.selector.persistence.project_location import safe_project_path
    if not relative or "\\" in relative or ":" in relative or ".." in Path(relative).parts:
        raise ValueError("Invalid workspace-relative navigation path")
    target = safe_project_path(root / relative)
    if not target.is_relative_to(root) or target == root:
        raise ValueError("Navigation path escapes its workspace")
    return target


def read_bounded(path: Path, limit: int = MAX_SOURCE_BYTES) -> bytes:
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Navigation file exceeds its read limit or is unavailable")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Navigation file exceeds its read limit")
    return data


def read_json(path: Path) -> dict:
    value = json.loads(read_bounded(path))
    if not isinstance(value, dict):
        raise ValueError("Navigation metadata must be an object")
    return value


def source_range(value: dict) -> SourceRange:
    if "start" in value:
        return SourceRange(value["start"]["line"], value["start"]["column"],
                           value["end"]["line"], value["end"]["column"])
    return SourceRange(**value)


def range_excerpt(text: str, span: SourceRange) -> str:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if span.end_line > len(lines):
        raise ValueError("Source range exceeds document")
    def cut(line, column):
        encoded = line.encode("utf-16-le")
        offset = (column - 1) * 2
        if offset > len(encoded):
            raise ValueError("Source column exceeds document")
        # decode rejects positions splitting an astral character.
        return len(encoded[:offset].decode("utf-16-le"))
    start = cut(lines[span.start_line - 1], span.start_column)
    end = cut(lines[span.end_line - 1], span.end_column)
    selected = lines[span.start_line - 1:span.end_line]
    if len(selected) == 1:
        return selected[0][start:end]
    selected[0], selected[-1] = selected[0][start:], selected[-1][:end]
    return "\n".join(selected)


def resolve_anchor(anchor: CodeAnchor, text: str, *, relocate: bool = False) -> CodeAnchor | None:
    """A stale generated range never opens at an arbitrary old line.

    Explicit manual links may relocate by a unique exact selected fragment.
    Automatic maps require a fresh producer or the constrained AST resolver.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    digest = text_digest(normalized)
    if digest == anchor.text_sha256:
        try:
            range_excerpt(normalized, anchor.range)
        except (ValueError, UnicodeError):
            return None
        return anchor
    if not relocate or not anchor.excerpt or normalized.count(anchor.excerpt) != 1:
        return None
    start = normalized.index(anchor.excerpt)
    end = start + len(anchor.excerpt)
    def position(offset):
        prefix = normalized[:offset]
        return prefix.count("\n") + 1, len(prefix.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2 + 1
    return replace(anchor, range=SourceRange(*position(start), *position(end)), text_sha256=digest)


@dataclass(frozen=True)
class NavigationIndex:
    catalog: ObjectCatalog
    links: tuple[CodeLink, ...] = ()
    issues: tuple[str, ...] = ()
    files_scanned: int = 0
    source_cache: dict = field(default_factory=dict, compare=False, repr=False)
    source_paths: tuple[str, ...] = ()

    @property
    def source_digests(self) -> dict[str, str]:
        """Indexed Python versions, including files with no semantic links."""
        return {relative: row[0][0] for relative, row in self.source_cache.items()}

    def for_object(self, key: str) -> tuple[CodeLink, ...]:
        return tuple(link for link in self.links if link.object_ref.key == key)

    def at_position(self, path: str, line: int, column: int) -> tuple[CodeLink, ...]:
        return tuple(link for link in self.links if isinstance(link.anchor, CodeAnchor)
                     and link.anchor.path == path and link.anchor.range.contains(line, column))


def build_index(root: Path, catalog: ObjectCatalog, *, buffers: dict[str, str] | None = None,
                checkpoint: Callable[[], None] = lambda: None, source_cache: dict | None = None) -> NavigationIndex:
    root = root.resolve()
    buffers = dict(buffers or {})
    nodes = {node.key: node for node in catalog.nodes}
    aliases: dict[str, ObjectNode | None] = {}
    for node in catalog.nodes:
        for alias in node.aliases:
            aliases[alias] = node if alias not in aliases else None
    issues = list(catalog.issues)
    links: dict[tuple, CodeLink] = {}
    texts: dict[str, str] = {}
    consumed = 0
    previous_cache = source_cache or {}
    next_cache = {}
    valid_cv_aliases = set()

    for node in catalog.nodes:
        checkpoint()
        source = node.owned_source
        if source is None:
            continue
        normalized = source.text.replace("\r\n", "\n").replace("\r", "\n")
        consumed += len(normalized.encode("utf-8"))
        if consumed > MAX_TOTAL_BYTES:
            issues.append("Owner source index budget reached")
            break
        lines = normalized.split("\n")
        span = SourceRange(1, 1, len(lines), len(lines[-1].encode("utf-16-le")) // 2 + 1)
        anchor = OwnerCodeAnchor(node.ref, span, text_digest(normalized), source.title, normalized[:8192])
        role = "implementation" if source.kind == "python_code" else "instruction"
        link = CodeLink(node.ref, anchor, role, "owner_snapshot")
        links[link.key] = link
        parent, visited = nodes.get(node.parent_key), {node.key}
        while parent is not None and parent.key not in visited:
            visited.add(parent.key)
            link = CodeLink(parent.ref, anchor, role, "owner_snapshot", node.label, True)
            links[link.key] = link
            parent = nodes.get(parent.parent_key)

    def text_for(relative):
        nonlocal consumed
        if is_project_artifact_path(relative):
            raise ValueError("Project artifact storage is not a workspace source")
        if relative in texts:
            return texts[relative]
        checkpoint()
        if relative in buffers:
            text = buffers[relative]
            size = len(text.encode("utf-8"))
            if size > MAX_SOURCE_BYTES:
                raise ValueError("Open source exceeds navigation limit")
        else:
            data = read_bounded(contained_path(root, relative))
            size = len(data)
            text = data.decode("utf-8-sig")
        consumed += size
        if consumed > MAX_TOTAL_BYTES or len(texts) >= MAX_FILES:
            raise ValueError("Source index budget reached")
        texts[relative] = text
        return text

    def add(ref, relative, span, role, provenance, label="", indirect=False):
        text = text_for(relative)
        excerpt = range_excerpt(text, span)
        anchor = CodeAnchor(relative, span, text_digest(text), excerpt[:8192])
        link = CodeLink(ref, anchor, role, provenance, label, indirect)
        links[link.key] = link

    main_map = contained_path(root, ".screph/source_maps/main.py.json")
    if main_map.exists():
        try:
            manifest = read_json(main_map)
            if manifest.get("schema_version") != "screph.generated_main_source_map.v1" or manifest["project_id"] != catalog.project_id:
                raise ValueError("Generated map belongs to another project/version")
            document = manifest["document"]
            relative = document["path"]
            disk = read_bounded(contained_path(root, relative))
            if hashlib.sha256(disk).hexdigest() != document["sha256"] or text_digest(text_for(relative)) != text_digest(disk.decode("utf-8-sig")):
                from .generated_resolver import generated_main_links
                resolved = generated_main_links(text_for(relative), relative, manifest, aliases)
                if not resolved:
                    raise ValueError("Generated source map is stale; supported bindings were not resolved")
                for link in resolved:
                    links[link.key] = link
            else:
                for row in manifest["anchors"]:
                    if node := aliases.get(row["entity_ref"]):
                        if row.get("element_uuid") != node.ref.object_id:
                            issues.append(f"Generated element identity changed: {row['entity_ref']}")
                            continue
                        add(node.ref, relative, source_range(row["range"]), row["role"], "generated")
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            SyntaxError,
            UnicodeError,
            RecursionError,
        ) as error:
            issues.append(f"main.py: {error}")

    cv_manifests = []
    delivered_subjects = {}
    delivered_files = {}
    registry_valid = False
    delivery_path = contained_path(root, "cv_delivery.json")
    if delivery_path.exists():
        try:
            delivery = read_json(delivery_path)
            if delivery.get("project_id") != catalog.project_id or delivery.get("json_role") != "cv_code_delivery_index":
                raise ValueError("CV delivery belongs to another project")
            cv_manifests = [contained_path(root, row["manifest_ref"]) for row in delivery.get("subjects", ())]
            delivered_subjects = {contained_path(root, row["manifest_ref"]): row["subject_id"]
                                  for row in delivery.get("subjects", ())}
            delivered_files = {row["target_ref"]: row["sha256"] for row in delivery.get("files", ())}
            if len(delivered_files) != len(delivery.get("files", ())):
                raise ValueError("CV delivery has duplicate source identities")
            registry_records = [row for row in delivery.get("files", ()) if row.get("target_ref") == "cv_methods/__init__.py"]
            if len(registry_records) == 1:
                registry_bytes = read_bounded(contained_path(root, "cv_methods/__init__.py"))
                registry_valid = (hashlib.sha256(registry_bytes).hexdigest() == registry_records[0]["sha256"]
                                  and text_digest(text_for("cv_methods/__init__.py")) == text_digest(registry_bytes.decode("utf-8-sig")))
            if cv_manifests and not registry_valid:
                issues.append("CV registry is missing or changed; automatic consumers cannot be resolved")
        except (OSError, ValueError, KeyError, TypeError) as error:
            issues.append(f"cv_delivery.json: {error}")
    # Explicit single-subject working copies are also opened by the CV panel.
    working_manifest = contained_path(root, "manifest.json")
    if working_manifest.exists():
        cv_manifests.append(working_manifest)
    for path in cv_manifests[:512]:
        checkpoint()
        try:
            manifest = read_json(path)
            if path in delivered_subjects:
                manifest_ref = path.relative_to(root).as_posix()
                if hashlib.sha256(read_bounded(path)).hexdigest() != delivered_files.get(manifest_ref):
                    raise ValueError("CV manifest differs from the declared delivery")
            if manifest.get("json_role") != "cv_code_manifest" or manifest.get("schema_version") != "2.0.0":
                raise ValueError("Unsupported CV source map")
            subject = str(manifest["subject_id"])
            captured_identities = manifest.get("input", {}).get("entity_identities", {})
            parents = [aliases[alias] for alias in manifest.get("input", {}).get("entity_refs", ())
                       if aliases.get(alias) and captured_identities.get(alias) == aliases[alias].ref.object_id]
            run_node = aliases.get(subject)
            if run_node is None:
                # A working export without a persisted run remains an operation.
                ref = ObjectRef(catalog.project_id, "operation", subject, str(manifest["plan_digest"]))
                run_node = ObjectNode(ref, subject, parents[0].key if parents else "", (subject,),
                                      "CV", False)
                nodes[run_node.key] = run_node
                aliases[subject] = run_node
            output_nodes = {}
            for output in manifest.get("outputs", ()):
                key = output["key"]
                alias = f"output:{subject.removeprefix('run:')}:{key}"
                node = aliases.get(alias)
                if node is None:
                    ref = ObjectRef(catalog.project_id, "cv_output",
                                    json.dumps([subject.removeprefix("run:"), key], ensure_ascii=False, separators=(",", ":")),
                                    "" if subject.startswith("run:") else str(manifest["plan_digest"]))
                    node = ObjectNode(ref, key, run_node.key, (alias,),
                                      f"{output['producer_id']} · {output['producer_port']}", run_node.can_reveal)
                    nodes[node.key] = node
                    aliases[alias] = node
                output_nodes[key] = node
            for row in manifest.get("source_map", ()):
                relative = (path.parent / row["file"]).relative_to(root).as_posix()
                disk = read_bounded(contained_path(root, relative))
                if hashlib.sha256(disk).hexdigest() != row["file_sha256"] or text_digest(text_for(relative)) != text_digest(disk.decode("utf-8-sig")):
                    raise ValueError(f"CV source map is stale: {relative}")
                span = source_range(row["range"])
                add(run_node.ref, relative, span, row["role"], "cv_manifest", str(row.get("node_id", "")))
                binding = row.get("output_binding", {})
                targets = ([output_nodes[binding["output_key"]]] if binding.get("output_key") in output_nodes
                           else [output_nodes[v["key"]] for v in manifest.get("outputs", ()) if v["producer_id"] == row.get("node_id")])
                for target in targets:
                    add(target.ref, relative, span, row["role"], "cv_manifest", target.detail)
                for parent in parents:
                    add(parent.ref, relative, span, row["role"], "cv_manifest", run_node.label, True)
            if registry_valid and delivered_subjects.get(path) == subject:
                valid_cv_aliases.add(subject)
                valid_cv_aliases.update(alias for node in output_nodes.values() for alias in node.aliases)
        except (OSError, ValueError, KeyError, TypeError) as error:
            issues.append(f"{path.name}: {error}")

    # A conservative Python resolver sees dirty buffers instead of their disk versions.
    from .python_resolver import python_links
    resolver_aliases = {key: value for key, value in aliases.items() if key in valid_cv_aliases}
    alias_revision = hashlib.sha256(json.dumps(sorted((key, value.key if value else "") for key, value in resolver_aliases.items())).encode()).hexdigest()
    candidates = {relative for relative in buffers if not is_project_artifact_path(relative)}
    for directory, dirs, files in os.walk(root, followlinks=False):
        checkpoint()
        dirs[:] = sorted(d for d in dirs if d not in IGNORED and not is_project_artifact_path(d)
                         and not (Path(directory) / d).is_symlink()
                         and not (Path(directory) / d).is_junction())
        for name in sorted(files):
            if name.endswith(".py"):
                candidates.add((Path(directory) / name).relative_to(root).as_posix())
        if len(candidates) > MAX_FILES:
            issues.append("Source file limit reached")
            break
    for relative in sorted(candidates)[:MAX_FILES]:
        try:
            text = text_for(relative)
            signature = (text_digest(text), alias_revision)
            cached = previous_cache.get(relative)
            found = cached[1] if cached and cached[0] == signature else python_links(text, relative, resolver_aliases)
            next_cache[relative] = (signature, found)
            for link in found:
                links.setdefault(link.key, link)
        except (OSError, ValueError, SyntaxError, UnicodeError, RecursionError) as error:
            issues.append(f"{relative}: {error}")
    from .manual_links import read_manual_links
    for link in read_manual_links(root, catalog.project_id, issues):
        if link.object_ref.key not in nodes:
            issues.append(f"Missing linked object: {link.object_ref.object_id}")
            continue
        try:
            resolved = resolve_anchor(link.anchor, text_for(link.anchor.path), relocate=True)
            if resolved is None:
                issues.append(f"Ambiguous or stale manual link: {link.anchor.path}")
            else:
                updated = replace(link, anchor=resolved)
                links[updated.key] = updated
        except (OSError, ValueError, UnicodeError) as error:
            issues.append(f"{link.anchor.path}: {error}")
    return NavigationIndex(replace(catalog, nodes=tuple(nodes.values())), tuple(links.values()),
                           tuple(dict.fromkeys(issues)), len(texts), next_cache, tuple(texts))
