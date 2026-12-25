"""Formal current Task Catalog and CV recipe schema contracts."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource
import pytest

from screen_selector.cv.task_catalog.builtins import build_builtin_task_catalog
from screen_selector.cv.task_catalog.loader import (
    catalog_document,
    load_catalog_document,
)

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas"


def _schemas() -> tuple[dict, dict]:
    catalog = json.loads(
        (_SCHEMA_DIR / "screph-task-catalog-0.2.0.schema.json").read_text(
            encoding="utf-8"
        )
    )
    recipe = json.loads(
        (_SCHEMA_DIR / "screph-cv-recipe-0.2.0.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(catalog)
    Draft202012Validator.check_schema(recipe)
    return catalog, recipe


def _validators() -> tuple[Draft202012Validator, Draft202012Validator]:
    catalog, recipe = _schemas()
    registry = Registry().with_resource(recipe["$id"], Resource.from_contents(recipe))
    return Draft202012Validator(catalog, registry=registry), Draft202012Validator(
        recipe
    )


def test_builtin_catalog_document_passes_formal_schemas_and_runtime_loader() -> None:
    catalog_validator, recipe_validator = _validators()
    original = build_builtin_task_catalog()
    document = catalog_document(original)
    catalog_validator.validate(document)
    for recipe in document["recipes"]:
        recipe_validator.validate(recipe)
    restored = load_catalog_document(document)
    assert [task.task_id for task in restored.tasks()] == [
        task.task_id for task in original.tasks()
    ]
    assert [recipe.digest for recipe in restored.recipes()] == [
        recipe.digest for recipe in original.recipes()
    ]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda doc: doc.update({"schema_version": "0.1.0"}),
        lambda doc: doc.update({"python": "module.run"}),
        lambda doc: doc["tasks"][0].update({"expression": "unsafe"}),
        lambda doc: doc["recipes"][0].update({"script": "unsafe"}),
        lambda doc: doc["recipes"][0]["native_ref"].update({"command": "unsafe"}),
    ],
)
def test_catalog_schema_rejects_old_version_and_unknown_executable_fields(
    mutation,
) -> None:
    validator, _ = _validators()
    document = deepcopy(catalog_document(build_builtin_task_catalog()))
    mutation(document)
    with pytest.raises(ValidationError):
        validator.validate(document)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda parameter: parameter.update({"expression": "x * 2"}),
        lambda parameter: parameter["bindings"][0].update({"callable": "module.fn"}),
        lambda parameter: parameter.update({"bindings": []}),
        lambda parameter: parameter.update({"bindings": parameter["bindings"] * 33}),
        lambda parameter: parameter.update({"key": "Bad key"}),
        lambda parameter: parameter.update({"minimum": 1e13}),
    ],
)
def test_recipe_schema_rejects_unbounded_or_executable_parameter_contracts(
    mutation,
) -> None:
    _, validator = _validators()
    document = catalog_document(build_builtin_task_catalog())
    recipe = deepcopy(next(item for item in document["recipes"] if item["parameters"]))
    mutation(recipe["parameters"][0])
    with pytest.raises(ValidationError):
        validator.validate(recipe)


def test_recipe_parameter_kind_and_choice_shape_are_checked() -> None:
    _, validator = _validators()
    document = catalog_document(build_builtin_task_catalog())
    recipe = deepcopy(next(item for item in document["recipes"] if item["parameters"]))
    parameter = recipe["parameters"][0]
    parameter["kind"] = "bool"
    parameter["default"] = 1
    with pytest.raises(ValidationError):
        validator.validate(recipe)
    parameter["kind"] = "choice"
    parameter["choices"] = []
    with pytest.raises(ValidationError):
        validator.validate(recipe)


def test_recipe_schema_requires_kind_specific_native_material() -> None:
    _, validator = _validators()
    document = catalog_document(build_builtin_task_catalog())
    recipe = deepcopy(
        next(item for item in document["recipes"] if item["kind"] != "linear_pipeline")
    )
    recipe["native_ref"] = {}
    with pytest.raises(ValidationError):
        validator.validate(recipe)
    recipe["kind"] = "linear_pipeline"
    recipe["steps"] = []
    with pytest.raises(ValidationError):
        validator.validate(recipe)
