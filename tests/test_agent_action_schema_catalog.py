"""Every registered application action has a usable JSON tool boundary."""

from jsonschema import Draft202012Validator

from ai_agent.action_registry import _DEFAULT_ACTION_SPECS, build_default_action_registry
from ai_agent.adapters.owner_input_schemas import owner_input_schemas


def test_registry_has_typed_input_for_every_existing_action():
    specs = build_default_action_registry().specs()
    assert not [spec.kind for spec in specs if spec.input_schema is None]
    for spec in specs:
        Draft202012Validator.check_schema(spec.input_schema)


def test_new_json_publication_does_not_expand_existing_permissions():
    registry = build_default_action_registry()
    schemas = owner_input_schemas()
    for original in _DEFAULT_ACTION_SPECS:
        if original.kind not in schemas:
            continue
        published = registry.get(original.kind)
        assert (published.risk_level, published.permission_required, published.policy_gate,
                published.can_apply_directly, published.adapter_key) == (
                    original.risk_level, original.permission_required, original.policy_gate,
                    original.can_apply_directly, original.adapter_key)


def test_owner_schema_names_are_discoverable_in_the_registry():
    registry = build_default_action_registry()
    assert not (owner_input_schemas().keys() - {spec.kind for spec in registry.specs()})
