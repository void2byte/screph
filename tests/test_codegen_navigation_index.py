from dataclasses import replace
import hashlib
import json

import pytest

from ide_interaction.codegen.navigation.contracts import (
    CodeAnchor, CodeLink, ObjectCatalog, ObjectNode, ObjectRef, SourceRange, text_digest,
)
from ide_interaction.codegen.navigation.history import NavigationHistory, NavigationPoint
from ide_interaction.codegen.navigation.index import build_index, contained_path, range_excerpt, resolve_anchor
from ide_interaction.codegen.navigation.manual_links import read_manual_links, save_manual_link
from ide_interaction.codegen.navigation.python_resolver import python_links


def catalog():
    element = ObjectNode(ObjectRef("project", "element", "uuid-element"), "Кнопка", aliases=("gui_elements:1",))
    run = ObjectNode(ObjectRef("project", "cv_run", "r1"), "Run r1", element.key, ("run:r1",))
    output = ObjectNode(ObjectRef("project", "cv_output", '["r1","mask"]'), "Mask", run.key, ("output:r1:mask",))
    return ObjectCatalog("project", (element, run, output))


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_generated_map_rejects_foreign_and_dirty_text(tmp_path):
    text = 'target = "кнопка😀"\n'
    (tmp_path / "main.py").write_bytes(text.encode())
    span = SourceRange(1, 1, 1, len(text.rstrip().encode("utf-16-le")) // 2 + 1)
    payload = {"schema_version": "screph.generated_main_source_map.v1", "project_id": "project",
               "document": {"path": "main.py", "sha256": hashlib.sha256(text.encode()).hexdigest()},
               "anchors": [{"entity_ref": "gui_elements:1", "element_uuid": "uuid-element", "role": "definition", "range": span.__dict__}]}
    path = tmp_path / ".screph/source_maps/main.py.json"
    write_json(path, payload)
    index = build_index(tmp_path, catalog())
    assert len(index.links) == 1
    assert index.links[0].object_ref.object_id == "uuid-element"
    assert not build_index(tmp_path, catalog(), buffers={"main.py": "# inserted\n" + text}).links
    payload["project_id"] = "other"
    write_json(path, payload)
    rejected = build_index(tmp_path, catalog())
    assert not rejected.links and rejected.issues


def test_cv_output_and_parent_links_are_distinct_and_version_bound(tmp_path):
    text = 'mask = result["mask"]\n'
    (tmp_path / "pipeline.py").write_bytes(text.encode())
    row = {"node_id": "n1", "role": "output_use", "file": "pipeline.py",
           "file_sha256": hashlib.sha256(text.encode()).hexdigest(),
           "range": {"start": {"line": 1, "column": 1}, "end": {"line": 1, "column": 22}},
           "output_binding": {"producer_node_id": "n1", "producer_port": "mask", "output_key": "mask"}}
    write_json(tmp_path / "manifest.json", {"json_role": "cv_code_manifest", "schema_version": "2.0.0",
               "subject_id": "run:r1", "plan_digest": "hash", "input": {"entity_refs": ["gui_elements:1"], "entity_identities": {"gui_elements:1": "uuid-element"}},
               "outputs": [{"key": "mask", "producer_id": "n1", "producer_port": "mask"}], "source_map": [row]})
    index = build_index(tmp_path, catalog())
    assert not index.issues
    by_kind = {link.object_ref.kind: link for link in index.links}
    assert set(by_kind) == {"element", "cv_run", "cv_output"}
    assert by_kind["element"].indirect and not by_kind["cv_output"].indirect
    assert by_kind["cv_output"].object_ref.object_id == '["r1","mask"]'
    (tmp_path / "pipeline.py").write_text("# changed\n" + text, encoding="utf-8")
    assert not build_index(tmp_path, catalog()).links


def test_ast_resolves_aliases_outputs_and_utf16_without_importing_code():
    aliases = {alias: node for node in catalog().nodes for alias in node.aliases}
    text = ('from cv_methods import CV_METHODS as methods\n'
            'def run(image):\n'
            '    result = methods["run:r1"](image)\n'
            '    mask = result["ports"]["mask"]["value"]\n'
            '    text = "😀"; consume(mask)\n')
    links = python_links(text, "test.py", aliases)
    assert any(item.role == "call" and item.object_ref.kind == "cv_run" for item in links)
    use = next(item for item in links if item.object_ref.kind == "cv_output" and item.anchor.range.start_line == 5)
    assert range_excerpt(text, use.anchor.range) == "mask"
    assert use.anchor.range.start_column == len('    text = "😀"; consume('.encode("utf-16-le")) // 2 + 1
    assert not python_links('text = "run:r1"\n', "test.py", aliases)


@pytest.mark.parametrize("text", [
    'from cv_methods import CV_METHODS\ndef f(CV_METHODS):\n    return CV_METHODS["run:r1"](x)\n',
    'from cv_methods import CV_METHODS\nCV_METHODS = other\ndef f():\n    return CV_METHODS["run:r1"](x)\n',
    'from cv_methods import CV_METHODS\ndef f():\n    y = CV_METHODS["run:r1"](x)\n    CV_METHODS = other\n',
    'from another import CV_METHODS\nCV_METHODS["run:r1"](x)\n',
])
def test_ast_shadowing_never_guesses_identity(text):
    aliases = {alias: node for node in catalog().nodes for alias in node.aliases}
    assert not python_links(text, "test.py", aliases)


def test_manual_link_unique_relocation_ambiguity_and_removal(tmp_path):
    ref = catalog().nodes[0].ref
    original = 'mask = make_mask()\n'
    anchor = CodeAnchor("program.py", SourceRange(1, 1, 1, 19), text_digest(original), original.rstrip())
    link = CodeLink(ref, anchor, "manual", "manual")
    save_manual_link(tmp_path, link)
    moved = "# insertion\n" + original
    (tmp_path / "program.py").write_text(moved, encoding="utf-8")
    index = build_index(tmp_path, catalog())
    assert index.links[0].anchor.range.start_line == 2
    assert resolve_anchor(anchor, moved) is None
    assert resolve_anchor(anchor, original * 2, relocate=True) is None
    save_manual_link(tmp_path, index.links[0], remove=True)
    assert read_manual_links(tmp_path, "project", []) == ()


def test_ranges_and_workspace_paths_reject_wrong_units_or_escape(tmp_path):
    assert range_excerpt("a😀б\r\nnext", SourceRange(1, 2, 1, 4)) == "😀"
    with pytest.raises(UnicodeError):
        range_excerpt("a😀б", SourceRange(1, 2, 1, 3))
    for path in ("../outside.py", "C:/outside.py", "folder\\code.py", "/outside.py"):
        with pytest.raises(ValueError):
            contained_path(tmp_path, path)


def test_history_only_advances_after_acknowledgement():
    history = NavigationHistory()
    a, b, c = [NavigationPoint(object_ref=ObjectRef("p", "element", name)) for name in "abc"]
    history.record(a, b)
    target = history.target(-1)
    assert target == (0, a) and history.position == 1
    history.acknowledge(target[0])
    history.record(a, c)
    assert history.points == [a, c] and history.target(1) is None


def test_object_catalog_does_not_alias_equal_labels():
    node = catalog().nodes[0]
    other = replace(node, ref=ObjectRef("project", "element", "different-uuid"))
    assert ObjectCatalog("project", (node, other)).nodes[0].key != other.key
    with pytest.raises(ValueError):
        ObjectCatalog("project", (node, node))


def test_automatic_cv_consumers_require_the_exact_delivered_registry_and_manifest(tmp_path):
    pipeline = 'mask = result["mask"]\n'
    registry = 'from .cv_test.pipeline import run\nCV_METHODS = {"run:r1": run}\n'
    package = tmp_path / "cv_methods/cv_test"
    package.mkdir(parents=True)
    (package / "pipeline.py").write_bytes(pipeline.encode())
    registry_path = tmp_path / "cv_methods/__init__.py"
    registry_path.write_bytes(registry.encode())
    manifest_path = package / "manifest.json"
    write_json(manifest_path, {"json_role": "cv_code_manifest", "schema_version": "2.0.0",
        "subject_id": "run:r1", "plan_digest": "hash", "outputs": [], "source_map": [{
        "node_id": "n1", "role": "implementation", "file": "pipeline.py",
        "file_sha256": hashlib.sha256(pipeline.encode()).hexdigest(),
        "range": {"start": {"line": 1, "column": 1}, "end": {"line": 1, "column": 22}}}]})
    write_json(tmp_path / "cv_delivery.json", {"json_role": "cv_code_delivery_index", "project_id": "project",
        "subjects": [{"subject_id": "run:r1", "manifest_ref": "cv_methods/cv_test/manifest.json"}],
        "files": [{"target_ref": path.relative_to(tmp_path).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                  for path in (registry_path, manifest_path)]})
    (tmp_path / "use.py").write_text('from cv_methods import CV_METHODS\nresult = CV_METHODS["run:r1"](image)\n', encoding="utf-8")
    found = build_index(tmp_path, catalog())
    assert any(link.provenance == "python_ast" for link in found.links)
    dirty_registry = build_index(tmp_path, catalog(), buffers={"cv_methods/__init__.py": registry + 'CV_METHODS = {}\n'})
    assert not any(link.provenance == "python_ast" for link in dirty_registry.links)
    assert any(link.provenance == "cv_manifest" for link in dirty_registry.links)
    manifest_path.write_text(manifest_path.read_text() + " ")
    assert not build_index(tmp_path, catalog()).links


@pytest.mark.parametrize("artifact_directory", (
    "revision_artifacts",
    "revision_artifacts.__staging",
    "Revision_ARTIFACTS.__PREVIOUS",
))
def test_navigation_indexes_working_python_without_archived_or_dirty_copies(tmp_path, artifact_directory):
    working = tmp_path / "cv_methods" / "current.py"
    working.parent.mkdir()
    working.write_text("value = 1\n", encoding="utf-8")
    archived = tmp_path / "SCREPH_SOURCE_PROJECT" / artifact_directory / "agent_documents" / "v2" / "archive" / "sha256" / "ab" / "snapshot.py"
    archived.parent.mkdir(parents=True)
    archived.write_text("value = 0\n", encoding="utf-8")
    archived_ref = archived.relative_to(tmp_path).as_posix()
    dirty_ref = archived_ref.replace("snapshot.py", "dirty.py")

    index = build_index(tmp_path, catalog(), buffers={
        archived_ref: "value = 2\n",
        dirty_ref: "value = 3\n",
        "cv_methods/current.py": "value = 4\n",
    })

    assert index.source_paths == ("cv_methods/current.py",)
    assert index.files_scanned == 1


def test_navigation_rejects_manual_and_generated_links_into_archived_python(tmp_path):
    archived_ref = "SCREPH_SOURCE_PROJECT/revision_artifacts/agent_documents/v2/archive/sha256/ab/snapshot.py"
    archived = tmp_path / archived_ref
    archived.parent.mkdir(parents=True)
    archived.write_text("mask = 1\n", encoding="utf-8")
    working = tmp_path / "main.py"
    working.write_text("mask = 2\n", encoding="utf-8")
    link = CodeLink(catalog().nodes[0].ref,
                    CodeAnchor(archived_ref, SourceRange(1, 1, 1, 5), text_digest("mask = 1\n"), "mask"),
                    "manual", "manual")
    save_manual_link(tmp_path, link)
    write_json(tmp_path / ".screph/source_maps/main.py.json", {
        "schema_version": "screph.generated_main_source_map.v1",
        "project_id": "project",
        "document": {"path": archived_ref, "sha256": hashlib.sha256(archived.read_bytes()).hexdigest()},
        "anchors": [],
    })

    index = build_index(tmp_path, catalog())

    assert archived_ref not in index.source_paths
    assert "main.py" in index.source_paths
    assert not any(link.provenance == "manual" for link in index.links)
    assert index.issues
