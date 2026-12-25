from dataclasses import replace

import pytest

from ide_interaction.codegen.navigation.contracts import ObjectCatalog, ObjectNode, ObjectRef, OwnedSource, OwnerCodeAnchor
from ide_interaction.codegen.navigation.index import build_index
from screen_selector.cv.programmable.contracts import default_params, publish_source
from screen_selector.selector.application.code_navigation_sources import operation_sources


def test_owned_python_source_checks_contract_and_selects_active_configuration():
    source = 'def process(inputs):\n    return {"image": inputs["image"]}\n'
    params = publish_source(default_params("python_code"), source)
    config = {"json_role": "cv_config_snapshot", "run_kind": "advanced_method_flow",
              "advanced_method_flow_spec": {"nodes": [{"id": "n1", "node_type": "python_code", "title": "Маска", "params": params}]},
              "linear_pipeline_spec": {"steps": [{"id": "unused", "type": "python_code", "params": {}}]}}
    found = operation_sources(config)
    assert len(found) == 1 and found[0][0] == "n1"
    assert found[0][1].text == source
    params["source"] = source + "# changed"
    with pytest.raises(ValueError, match="changed"):
        operation_sources(config)


def test_owned_instruction_has_no_invented_python_implementation():
    config = {"json_role": "cv_config_snapshot", "run_kind": "single_method", "method_key": "ai_request",
              "single_method_params": {"instruction": "Выбери объекты", "source": "irrelevant"}}
    assert operation_sources(config) == (("single", OwnedSource("ai_request", "ai_request", "Выбери объекты")),)


def test_owner_documents_are_separate_from_paths_and_link_to_exact_run(tmp_path):
    element = ObjectNode(ObjectRef("p", "element", "uuid"), "Область")
    run = ObjectNode(ObjectRef("p", "cv_run", "run1"), "Запуск", element.key)
    operation = ObjectNode(ObjectRef("p", "operation", '["run1","n1"]', "a" * 64), "Маска", run.key,
                           owned_source=OwnedSource("python_code", "Код Python", "# 😀\nx = 1"))
    catalog = ObjectCatalog("p", (element, run, operation))
    assert ObjectCatalog.from_dict(catalog.to_dict()) == catalog
    index = build_index(tmp_path, catalog)
    assert len(index.links) == 3 and index.files_scanned == 0
    direct = index.for_object(operation.key)[0]
    assert isinstance(direct.anchor, OwnerCodeAnchor) and direct.anchor.owner_ref == operation.ref
    assert not hasattr(direct.anchor, "path")
    assert direct.anchor.range.end_line == 2 and direct.anchor.range.end_column == 6
    assert index.for_object(element.key)[0].indirect
    assert not index.at_position("operation.py", 1, 1)
    assert not list(tmp_path.iterdir())
    assert not index.for_object(replace(operation.ref, revision="b" * 64).key)
