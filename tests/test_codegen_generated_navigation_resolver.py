from __future__ import annotations

import copy
import hashlib
import json

import pytest

from ide_interaction.codegen.navigation.contracts import (
    ObjectCatalog,
    ObjectNode,
    ObjectRef,
)
from ide_interaction.codegen.navigation.generated_resolver import generated_main_links
from ide_interaction.codegen.navigation.index import build_index, range_excerpt


PROJECT_ID = "project-generated-resolver"
ELEMENT_ID = "button-1"
ELEMENT_UUID = "5b65c754-28d8-41ee-a8f6-2d3a0c257b33"


def _text(*, prefix: str = "") -> str:
    return prefix + """from pathlib import Path
from automation_runtime import click_in_area, load_project_elements, open_project_window_binding

PROJECT_NAME = "demo"
PROJECT_PATH = Path(__file__).with_name('demo.json')
TARGETS = [
    ('button-1', 'Button'),
]

def run_automation():
    with open_project_window_binding(PROJECT_PATH) as window_binding:
        print("start")
        elements = {str(item.id): item for item in load_project_elements(PROJECT_PATH, window_binding=window_binding)}

        for target_id, name in TARGETS:
            element = elements.get(target_id)
            if element is None:
                raise RuntimeError(name)
            click_in_area(element.area)
"""


def _node() -> ObjectNode:
    return ObjectNode(
        ObjectRef(PROJECT_ID, "element", ELEMENT_UUID),
        "Button",
        aliases=(f"gui_elements:{ELEMENT_ID}",),
    )


def _aliases():
    node = _node()
    return {node.aliases[0]: node}


def _manifest() -> dict:
    anchors = []
    for role in ("definition", "read"):
        anchors.append(
            {
                "entity_ref": f"gui_elements:{ELEMENT_ID}",
                "element_uuid": ELEMENT_UUID,
                "role": role,
                "range": {
                    "start": {"line": 1, "column": 1},
                    "end": {"line": 1, "column": 2},
                },
            }
        )
    return {
        "json_role": "screph_generated_main_source_map",
        "schema_version": "screph.generated_main_source_map.v1",
        "project_id": PROJECT_ID,
        "project_file": "demo.json",
        "document": {"path": "main.py", "sha256": "0" * 64},
        "anchors": anchors,
    }


def _resolve(text: str, manifest: dict | None = None):
    return generated_main_links(
        text,
        "main.py",
        manifest or _manifest(),
        _aliases(),
    )


def test_comments_move_exact_generated_definition_and_read_ranges(tmp_path):
    from screen_selector.selector.application.project_script_service import (
        _generated_main_source_map,
    )

    original = _text()
    moved = _text(prefix="# user note\n# second note\n")
    project_path = tmp_path / "demo.json"
    project_path.write_text(
        json.dumps(
            {
                "project_info": {"project_id": PROJECT_ID},
                "gui_elements": [{"id": ELEMENT_ID, "uuid_val": ELEMENT_UUID}],
            }
        ),
        encoding="utf-8",
    )
    manifest = json.loads(
        _generated_main_source_map(original, project_path, (ELEMENT_ID,))
    )

    links = _resolve(moved, manifest)

    assert {(link.role, link.object_ref.object_id) for link in links} == {
        ("definition", ELEMENT_UUID),
        ("read", ELEMENT_UUID),
    }
    excerpts = {link.role: range_excerpt(moved, link.anchor.range) for link in links}
    assert excerpts == {
        "definition": "('button-1', 'Button')",
        "read": "elements.get(target_id)",
    }
    assert min(link.anchor.range.start_line for link in links) > min(
        link.anchor.range.start_line for link in _resolve(original, manifest)
    )


@pytest.mark.parametrize(
    "changed",
    [
        lambda text: text.replace("with_name('demo.json')", "with_name('other.json')"),
        lambda text: text.replace("load_project_elements(PROJECT_PATH,", "load_project_elements(other,"),
        lambda text: text.replace("open_project_window_binding(PROJECT_PATH)", "open_project_window_binding(other)"),
        lambda text: text.replace("window_binding=window_binding", "window_binding=other"),
        lambda text: text.replace("as window_binding:", "as different_binding:"),
        lambda text: text.replace("        print(\"start\")", "        window_binding = other\n        print(\"start\")"),
        lambda text: text.replace("('button-1', 'Button')", "('other', 'Button')"),
        lambda text: text.replace(
            "from automation_runtime import click_in_area, load_project_elements",
            "from automation_runtime import click_in_area\nfrom other import load_project_elements",
        ),
        lambda text: text.replace(
            "def run_automation():",
            "str = custom_string\n\ndef run_automation():",
        ),
        lambda text: text.replace(
            "from pathlib import Path",
            "from pathlib import Path\nimport custom_string as str",
        ),
        lambda text: text.replace(
            "def run_automation():",
            "def run_automation(load_project_elements):",
        ),
        lambda text: text.replace(
            "            element = elements.get(target_id)",
            "            target_id = other\n            element = elements.get(target_id)",
        ),
        lambda text: text.replace(
            "            element = elements.get(target_id)",
            '            elements["button-1"] = other\n            element = elements.get(target_id)',
        ),
        lambda text: text.replace(
            "            element = elements.get(target_id)",
            "            elements.update(other)\n            element = elements.get(target_id)",
        ),
        lambda text: text.replace(
            "            element = elements.get(target_id)",
            "            consume(elements)\n            element = elements.get(target_id)",
        ),
        lambda text: text.replace(
            "            element = elements.get(target_id)",
            "            consume(target_id)\n            element = elements.get(target_id)",
        ),
    ],
)
def test_changed_identity_flow_fails_closed(changed):
    assert _resolve(changed(_text())) == ()


@pytest.mark.parametrize(
    "name", ["window_binding", "PROJECT_PATH", "TARGETS", "elements", "target_id", "item"]
)
@pytest.mark.parametrize("statement", ["from arbitrary_module import {name}", "import arbitrary_module as {name}"])
def test_imported_flow_binding_invalidates_generated_navigation(name, statement):
    text = _text().replace(
        '        print("start")',
        "        " + statement.format(name=name),
    )
    assert _resolve(text) == ()


def test_manifest_uuid_must_match_live_catalog_identity():
    manifest = copy.deepcopy(_manifest())
    for anchor in manifest["anchors"]:
        anchor["element_uuid"] = "different-uuid"

    assert _resolve(_text(), manifest) == ()

    manifest = copy.deepcopy(_manifest())
    manifest["project_id"] = "different-project"

    assert _resolve(_text(), manifest) == ()


def test_dirty_generated_syntax_becomes_index_issue(tmp_path):
    text = _text()
    (tmp_path / "main.py").write_text(text, encoding="utf-8")
    map_path = tmp_path / ".screph" / "source_maps" / "main.py.json"
    map_path.parent.mkdir(parents=True)
    manifest = _manifest()
    manifest["document"]["sha256"] = hashlib.sha256(text.encode()).hexdigest()
    map_path.write_text(json.dumps(manifest), encoding="utf-8")

    index = build_index(
        tmp_path,
        ObjectCatalog(PROJECT_ID, (_node(),)),
        buffers={"main.py": "def broken(:\n"},
    )

    assert not index.links
    assert any(issue.startswith("main.py:") for issue in index.issues)
