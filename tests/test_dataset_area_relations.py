from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt

from project_core import ArtifactStore
from settings_core import JsonSettingsStore, SettingsRegistry, SettingsService
from screen_selector.settings_schema import get_screen_selector_provider
from screen_selector.selector.application.dataset_area_policy import (
    DATASET_RELATION_PREFER_MODEL_KEY,
    DATASET_RELATION_WARNING_SUPPRESSED_KEY,
)
from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.domain.dataset_relations import (
    DATASET_BINDING_FORMAT,
    dataset_model_properties,
    project_dataset_model_relation,
    visual_endpoint,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.persistence.serializers import (
    edge_from_dict,
    edge_to_dict,
)
from screen_selector.selector.ui.dataset_area_relation_warning import (
    DatasetAreaRelationWarning,
    DatasetRelationChoice,
    choose_dataset_area_relation,
)
from training_experiments.dataset_model_resolution import resolve_dataset_model

TASK = "classification.single_label.v1"


def _sample(*, bound=True):
    properties = {
        "learning_handoff": {
            "format": "screph.learning-canvas-handoff.v1",
            "route": "dataset_direct",
        }
    }
    if bound:
        properties["learning_dataset"] = {
            "format": DATASET_BINDING_FORMAT,
            "dataset_id": "dataset:parts",
            "task_ref": TASK,
            "name": "Детали",
        }
    return ScreenElement(
        10, 10, 30, 30, id="sample", uuid_val="sample", properties=properties
    )


class _Settings:
    def __init__(self, path):
        registry = SettingsRegistry()
        registry.register_provider(get_screen_selector_provider())
        self.service = SettingsService(registry, JsonSettingsStore(path))
        self.settings_path = path

    def get_setting(self, *args, **kwargs):
        return self.service.get(*args, **kwargs)

    def set_setting(self, key, value):
        self.service.set(key, value)
        self.service.save()
        return True


@pytest.mark.parametrize(
    "choice,checkbox",
    [
        (DatasetRelationChoice.IMAGE, "dont_show_again"),
        (DatasetRelationChoice.DATASET, "dont_show_again"),
        (DatasetRelationChoice.DATASET, "always_dataset"),
    ],
)
def test_dialog_remembers_actual_target_across_restart(
    tmp_path, qtbot, monkeypatch, choice, checkbox
):
    settings = _Settings(tmp_path / "settings.json")

    def interact(dialog):
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.mouseClick(getattr(dialog, checkbox), Qt.MouseButton.LeftButton)
        button = (
            dialog.dataset_button
            if choice == DatasetRelationChoice.DATASET
            else dialog.image_button
        )
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        return dialog.result()

    monkeypatch.setattr(DatasetAreaRelationWarning, "exec", interact)
    assert (
        choose_dataset_area_relation(
            parent=None, elements=[_sample()], settings_manager=settings
        )
        == choice
    )
    restarted = _Settings(settings.settings_path)
    assert restarted.get_setting(DATASET_RELATION_WARNING_SUPPRESSED_KEY) is True
    assert restarted.get_setting(DATASET_RELATION_PREFER_MODEL_KEY) is (
        choice == DatasetRelationChoice.DATASET
    )
    monkeypatch.setattr(
        DatasetAreaRelationWarning,
        "exec",
        lambda _: pytest.fail("Unexpected repeat warning"),
    )
    assert (
        choose_dataset_area_relation(
            parent=None, elements=[_sample()], settings_manager=restarted
        )
        == choice
    )


def test_cancel_preserves_preferences_and_missing_dataset_never_falls_back_silently(
    tmp_path, qtbot, monkeypatch
):
    settings = _Settings(tmp_path / "settings.json")
    settings.set_setting(DATASET_RELATION_PREFER_MODEL_KEY, True)
    before = settings.settings_path.read_bytes()
    seen = []

    def cancel(dialog):
        qtbot.addWidget(dialog)
        seen.append(dialog)
        dialog.show()
        assert not dialog.dataset_button.isEnabled()
        assert not dialog.always_dataset.isEnabled()
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        return dialog.result()

    monkeypatch.setattr(DatasetAreaRelationWarning, "exec", cancel)
    assert (
        choose_dataset_area_relation(
            parent=None, elements=[_sample(bound=False)], settings_manager=settings
        )
        is None
    )
    assert seen
    assert settings.settings_path.read_bytes() == before


def test_dialog_expands_help_and_forced_choice_can_reset_preference(
    tmp_path, qtbot, monkeypatch
):
    settings = _Settings(tmp_path / "settings.json")
    settings.set_setting(DATASET_RELATION_PREFER_MODEL_KEY, True)
    settings.set_setting(DATASET_RELATION_WARNING_SUPPRESSED_KEY, True)

    def interact(dialog):
        qtbot.addWidget(dialog)
        dialog.show()
        assert not dialog.help_text.isVisible()
        qtbot.mouseClick(dialog.help_button, Qt.MouseButton.LeftButton)
        assert dialog.help_text.isVisible()
        assert dialog.layout().contentsRect().contains(dialog.buttons.geometry())
        qtbot.mouseClick(dialog.image_button, Qt.MouseButton.LeftButton)
        return dialog.result()

    monkeypatch.setattr(DatasetAreaRelationWarning, "exec", interact)
    assert (
        choose_dataset_area_relation(
            parent=None,
            elements=[_sample()],
            settings_manager=settings,
            force_prompt=True,
        )
        == DatasetRelationChoice.IMAGE
    )
    assert settings.get_setting(DATASET_RELATION_PREFER_MODEL_KEY) is False
    assert settings.get_setting(DATASET_RELATION_WARNING_SUPPRESSED_KEY) is False


def _relation():
    graph = GraphManager()
    sample = _sample()
    owner = ScreenElement(0, 0, 100, 100, id="owner", uuid_val="owner")
    graph.add_element(sample)
    graph.add_element(owner)
    service = RelationService(
        graph_manager=graph, elements_map=graph.elements, allow_unguarded_mutation=True
    )
    source, target = EdgeEndpoint.element(owner.id), EdgeEndpoint.element(sample.id)
    edge = service.create_edge(
        source,
        target,
        edge_type=EdgeType.DATASET_MODEL,
        properties=dataset_model_properties(source, target, graph.elements),
    )
    return graph, service, edge


def test_dataset_endpoint_is_canonical_and_anchor_deletion_keeps_relation():
    graph, _service, edge = _relation()
    anchor_id = edge.properties["dataset_model"]["canvas_anchors"]["target"]["id"]

    assert edge.target == EdgeEndpoint.dataset_model("dataset:parts")
    assert visual_endpoint(edge, "target", graph.elements) == EdgeEndpoint.element(anchor_id)
    assert graph.remove_element(anchor_id)
    assert graph.edge_objects[edge.id].target == EdgeEndpoint.dataset_model("dataset:parts")
    assert visual_endpoint(graph.edge_objects[edge.id], "target", graph.elements) is None


def test_dataset_canonicalization_only_converts_explicit_metadata_roles():
    graph = GraphManager()
    physical_dataset = _sample()
    graph.add_element(physical_dataset)
    service = RelationService(
        graph_manager=graph, elements_map=graph.elements, allow_unguarded_mutation=True
    )
    binding = deepcopy(physical_dataset.properties["learning_dataset"])
    target = EdgeEndpoint.dataset_model(binding["dataset_id"])
    target_only = {
        "dataset_model": {
            "format": "screph.dataset-model-relation.v1",
            "model_selection": "active_for_dataset",
            "endpoints": {"target": binding},
        }
    }
    edge = service.create_edge(
        EdgeEndpoint.element(physical_dataset.id), target,
        edge_type=EdgeType.DATASET_MODEL, properties=target_only,
    )
    assert edge is not None
    assert edge.source == EdgeEndpoint.element(physical_dataset.id)
    assert edge.target == target

    declared_source = deepcopy(target_only)
    declared_source["dataset_model"]["endpoints"] = {"source": binding}
    physical_target = ScreenElement(0, 0, 5, 5, id="physical-target")
    graph.add_element(physical_target)
    edge = service.create_edge(
        EdgeEndpoint.element(physical_dataset.id), EdgeEndpoint.element(physical_target.id),
        edge_type=EdgeType.DATASET_MODEL, properties=declared_source,
    )
    assert edge is not None
    assert edge.source == EdgeEndpoint.dataset_model(binding["dataset_id"])


def test_visual_endpoint_rejects_stale_anchor_and_repoint_requires_matching_binding():
    graph, service, edge = _relation()
    anchor_id = edge.properties["dataset_model"]["canvas_anchors"]["target"]["id"]
    graph.elements[anchor_id].properties["learning_dataset"]["dataset_id"] = "dataset:other"
    assert visual_endpoint(edge, "target", graph.elements) is None

    before = edge_to_dict(edge)
    assert service.repoint_edge_endpoint(
        edge.id,
        "target",
        EdgeEndpoint.dataset_model("dataset:other"),
    ) is None
    assert edge_to_dict(graph.edge_objects[edge.id]) == before

    properties = deepcopy(edge.properties)
    properties["dataset_model"]["endpoints"]["target"]["dataset_id"] = "dataset:other"
    assert service.repoint_edge_endpoint(
        edge.id,
        "target",
        EdgeEndpoint.dataset_model("dataset:other"),
        properties=properties,
    ) is not None


def test_dataset_relation_can_be_created_without_canvas_frame():
    graph = GraphManager()
    service = RelationService(
        graph_manager=graph, elements_map=graph.elements, allow_unguarded_mutation=True
    )
    binding = {
        "format": DATASET_BINDING_FORMAT,
        "dataset_id": "dataset:unanchored",
        "task_ref": TASK,
        "name": "Unanchored",
    }
    edge = service.create_edge(
        EdgeEndpoint.dataset_model("dataset:unanchored"),
        EdgeEndpoint.element("missing-model-node"),
        edge_type=EdgeType.DATASET_MODEL,
        properties={"dataset_model": {
            "format": "screph.dataset-model-relation.v1",
            "model_selection": "active_for_dataset",
            "endpoints": {"source": binding},
        }},
    )
    assert edge is None  # non-dataset endpoints remain real Selector subjects

    second = dict(binding, dataset_id="dataset:other", name="Other")
    edge = service.create_edge(
        EdgeEndpoint.dataset_model("dataset:unanchored"),
        EdgeEndpoint.dataset_model("dataset:other"),
        edge_type=EdgeType.DATASET_MODEL,
        properties={"dataset_model": {
            "format": "screph.dataset-model-relation.v1",
            "model_selection": "active_for_dataset",
            "endpoints": {"source": binding, "target": second},
        }},
    )
    assert edge is not None
    assert visual_endpoint(edge, "source", graph.elements) is None


def test_dialog_live_language_switch_preserves_choices_and_has_compiled_translations(
    qtbot, qapp
):
    import ast
    import re
    from collections import Counter
    from pathlib import Path
    from PySide6.QtCore import QTranslator
    import screen_selector.selector.ui.dataset_area_relation_warning as ui

    module = ast.parse(Path(ui.__file__).read_text(encoding="utf-8"))
    sources = {
        node.args[0].value
        for node in ast.walk(module)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "tr"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    dialog = DatasetAreaRelationWarning(("<example>",), model_available=True)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.help_button.setChecked(True)
    dialog.dont_show_again.setChecked(True)
    for locale in ("en_US", "zh_CN", "ru_RU"):
        translator = QTranslator()
        assert translator.load(str(Path("i18n") / f"{locale}_auto.qm"))
        for source in sources:
            translated = translator.translate("DatasetAreaRelationWarning", source)
            assert translated
            assert Counter(re.findall(r"\{[^{}]*\}", translated)) == Counter(
                re.findall(r"\{[^{}]*\}", source)
            )
        qapp.installTranslator(translator)
        try:
            qapp.processEvents()
            assert dialog.dataset_button.text() == translator.translate(
                "DatasetAreaRelationWarning", "Датасет → модель"
            )
            assert dialog.help_text.isVisible() and dialog.dont_show_again.isChecked()
            assert "<example>" in dialog.prompt.text()
        finally:
            qapp.removeTranslator(translator)


def test_saved_relation_owns_dataset_identity_and_rejects_malformed_bindings():
    from schemas.project_validation import canonical_project_schema_validator
    from screen_selector.selector.persistence.serializers import (
        screen_element_to_dict,
        screen_element_from_dict,
    )
    from ide_interaction.agent_handoff_v2.snapshot.publisher import _compact_entity

    graph, _service, edge = _relation()
    anchor_id = edge.properties["dataset_model"]["canvas_anchors"]["target"]["id"]
    graph.elements[anchor_id].properties["learning_dataset"][
        "dataset_id"
    ] = "dataset:another"
    payload = edge_to_dict(edge)
    assert (
        edge_from_dict(payload).properties["dataset_model"]["endpoints"]["target"][
            "dataset_id"
        ]
        == "dataset:parts"
    )
    projected = project_dataset_model_relation(payload)
    compact = _compact_entity(payload, kind="relation")["details"]
    for key in ("source", "target", "properties", "canvas_anchors"):
        assert compact[key] == projected[key]
    assert projected["target"]["kind"] == "dataset_model"
    assert projected["target"]["dataset_id"] == "dataset:parts"
    assert projected["canvas_anchors"]["target"] == {
        "kind": "element",
        "id": anchor_id,
    }
    sample = graph.elements[anchor_id]
    assert (
        screen_element_from_dict(screen_element_to_dict(sample)).properties[
            "learning_dataset"
        ]
        == sample.properties["learning_dataset"]
    )
    validator = canonical_project_schema_validator()
    assert not list(
        validator.evolve(
            schema={"$ref": validator.schema["$id"] + "#/$defs/edge"}
        ).iter_errors(payload)
    )
    bad = deepcopy(payload)
    bad["edge_type"] = "hierarchy"
    with pytest.raises(ValueError, match="Hierarchy edge"):
        edge_from_dict(bad)
    assert list(
        validator.evolve(
            schema={"$ref": validator.schema["$id"] + "#/$defs/edge"}
        ).iter_errors(bad)
    )
    bad = deepcopy(payload)
    bad["properties"]["dataset_model"]["endpoints"]["target"]["task_ref"] = []
    with pytest.raises(ValueError, match="dataset task"):
        edge_from_dict(bad)


def test_metadata_only_transition_respects_guard_and_invalid_repoint_is_atomic():
    graph, service, edge = _relation()
    properties = deepcopy(edge.properties)
    properties["dataset_model"]["endpoints"]["target"]["dataset_id"] = "dataset:second"
    before = edge_to_dict(edge)
    service.mutation_guard = lambda *_args, **_kwargs: False
    assert service.set_edge_type(edge.id, edge.edge_type, properties=properties) is None
    assert (
        service.repoint_edge_endpoint(
            edge.id, "target", edge.target, properties=properties
        )
        is None
    )
    service.mutation_guard = lambda *_args, **_kwargs: True
    assert (
        service.repoint_edge_endpoint(
            edge.id, "invalid", edge.target, edge_type=EdgeType.HIERARCHY, properties={}
        )
        is None
    )
    assert edge_to_dict(graph.edge_objects[edge.id]) == before


def _catalog(tmp_path, monkeypatch):
    artifacts = ArtifactStore(tmp_path.resolve())
    models = []
    for token, dataset_id in (
        ("first", "dataset:parts"),
        ("other", "dataset:other"),
        ("second", "dataset:parts"),
    ):
        version = artifacts.write_json(
            f"datasets/{token}/version.json",
            {
                "dataset_id": dataset_id,
                "task_ref": TASK,
            },
            producer="test.dataset_relations",
        )
        card = artifacts.write_json(
            f"models/{token}/card.json",
            {
                "dataset_version_ref": version.artifact_ref,
                "dataset_version_digest": version.content_sha256,
            },
            producer="test.dataset_relations",
        )
        models.append(
            SimpleNamespace(
                model_id=token,
                model_card_ref=card.artifact_ref,
                model_card_digest=card.content_sha256,
                manifest_ref=f"models/{token}/manifest.json",
                manifest_digest="sha256:" + "1" * 64,
                include_in_final_program=True,
            )
        )
    catalog = SimpleNamespace(models=tuple(models), active_model_id="first")
    monkeypatch.setattr(
        "training_experiments.dataset_model_resolution.load_promoted_model_catalog",
        lambda *_args, **_kwargs: catalog,
    )
    return artifacts, catalog


def test_resolution_follows_primary_only_within_exact_dataset(tmp_path, monkeypatch):
    _artifacts, catalog = _catalog(tmp_path, monkeypatch)
    resolve = lambda: resolve_dataset_model(
        artifact_root=tmp_path, dataset_id="dataset:parts", task_ref=TASK
    )
    assert resolve()["model_id"] == "first"
    catalog.active_model_id = "second"
    assert resolve()["model_id"] == "second"
    catalog.active_model_id = "other"
    assert resolve() == {"status": "no_matching_active_model"}
    catalog.active_model_id = "first"
    catalog.models[0].include_in_final_program = False
    assert resolve()["status"] == "model_not_enabled"
    assert resolve_dataset_model(
        artifact_root=tmp_path, dataset_id="dataset:future", task_ref=TASK
    ) == {"status": "awaiting_training"}
    assert resolve_dataset_model(
        artifact_root=tmp_path / "absent", dataset_id="dataset:future", task_ref=TASK
    ) == {"status": "awaiting_training"}


def test_handoff_carries_logical_dataset_endpoint_before_and_after_training(
    tmp_path, monkeypatch
):
    from ide_interaction.agent_handoff_v2.model_delivery import (
        _dataset_relation_resources,
    )

    _graph, _service, edge = _relation()
    payload = {"edges": [edge_to_dict(edge)]}
    project_id = str(uuid4())
    (resource,) = _dataset_relation_resources(
        payload, tmp_path / "absent", project_id, ()
    )
    relation = json.loads(resource.data)["relations"][0]
    assert resource.availability == "startup" and resource.necessity == "required"
    assert relation["target"]["resolution"] == {"status": "awaiting_training"}
    assert relation["target"]["dataset_id"] == "dataset:parts"
    artifacts, _catalog_state = _catalog(tmp_path, monkeypatch)
    (resource,) = _dataset_relation_resources(payload, tmp_path, project_id, ("first",))
    assert (
        json.loads(resource.data)["relations"][0]["target"]["resolution"]["model_id"]
        == "first"
    )
    with pytest.raises(ValueError, match="changed during handoff"):
        _dataset_relation_resources(payload, tmp_path, project_id, ("second",))
    # Simulate corruption outside the immutable store API.
    artifacts.resolve_ref("datasets/first/version.json").write_text(
        "{}", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="digest changed"):
        _dataset_relation_resources(payload, tmp_path, project_id, ("first",))
