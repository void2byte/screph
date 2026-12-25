from copy import deepcopy
import json

from jsonschema import Draft202012Validator

from ai_agent.chat.catalog_projection import compact_tool_catalog
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import AgentToolSession
from ai_agent import AgentContextSnapshot
from tests.test_ai_agent_cv_param_patch_routes import _runtime_with_cv_panel


def _expand(projection):
    fragments = projection["schema_fragments"]

    def resolve(value, ancestors=()):
        if isinstance(value, dict):
            if set(value) == {"$catalog_ref"}:
                key = value["$catalog_ref"]
                assert key not in ancestors
                return resolve(fragments[key], ancestors + (key,))
            return {key: resolve(child, ancestors) for key, child in value.items()}
        if isinstance(value, (list, tuple)):
            return [resolve(child, ancestors) for child in value]
        return value

    return resolve(projection["tools"])


def test_custom_catalog_projection_is_lossless_and_all_references_resolve():
    runtime, _panel = _runtime_with_cv_panel()
    catalog = AgentToolSession(runtime, AgentChatRequest("unit", "unit", "unit"),
                               AgentContextSnapshot(source="cv", competence="cv")).catalog
    original = deepcopy(catalog)
    projection = compact_tool_catalog(catalog)
    assert _expand(projection) == json.loads(json.dumps(catalog))
    assert catalog == original
    # The catalog grows with the registry; the projection must stay a small part of it.
    assert len(json.dumps(projection)) < len(json.dumps(catalog)) / 3


def test_original_schema_references_keep_per_tool_scope_after_expansion():
    contract = {"$defs": {"number": {"type": "integer", "minimum": 1}},
                "type": "object", "properties": {"count": {"$ref": "#/$defs/number"}},
                "required": ["count"], "additionalProperties": False}
    catalog = [{"name": str(i), "input_schema": contract} for i in range(5)]
    restored = _expand(compact_tool_catalog(catalog))
    assert restored == catalog
    for item in restored:
        validator = Draft202012Validator(item["input_schema"])
        assert validator.is_valid({"count": 1})
        assert not validator.is_valid({"count": 0})


def test_small_catalog_stays_unchanged_and_projection_is_deterministic():
    small = [{"name": "unit", "input_schema": {"type": "object"}}]
    assert compact_tool_catalog(small) == small
    large = [{"name": str(i), "input_schema": {"description": "x" * 256}} for i in range(4)]
    assert compact_tool_catalog(large) == compact_tool_catalog(deepcopy(large))


def test_literal_reference_marker_never_changes_original_schema_meaning():
    catalog = [{"input_schema": {"const": {"$catalog_ref": "literal"}}}] * 4
    assert compact_tool_catalog(catalog) == catalog
