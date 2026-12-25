import json

import pytest

from ai_agent.diff import (
    AgentDiff,
    DiffEntry,
    DiffKind,
    build_agent_diff,
    format_diff_pointer,
)


def test_recursive_diff_is_deterministic_and_serializable() -> None:
    before = {
        "z": 1,
        "items": [{"name": "first", "enabled": True}, "removed"],
        "gone": {"value": 3},
    }
    after = {
        "items": [{"enabled": False, "name": "first"}, "changed", "added"],
        "new": None,
        "z": "1",
    }

    result = build_agent_diff(before, after)

    assert result.changed is True
    assert [(entry.path, entry.kind) for entry in result.entries] == [
        (("gone",), DiffKind.REMOVED),
        (("items", 0, "enabled"), DiffKind.CHANGED),
        (("items", 1), DiffKind.CHANGED),
        (("items", 2), DiffKind.ADDED),
        (("new",), DiffKind.ADDED),
        (("z",), DiffKind.TYPE_CHANGED),
    ]
    payload = result.to_dict()
    assert payload["change_count"] == 6
    assert payload["entries"][0] == {
        "path": ["gone"],
        "pointer": "/gone",
        "kind": "removed",
        "has_before": True,
        "has_after": False,
        "before": {"value": 3},
    }
    assert json.loads(json.dumps(payload)) == payload
    assert build_agent_diff(before, after).to_dict() == payload


def test_equal_values_produce_empty_diff() -> None:
    result = build_agent_diff({"a": [1, None]}, {"a": [1, None]})

    assert result == AgentDiff(entries=())
    assert result.to_dict() == {
        "changed": False,
        "change_count": 0,
        "entries": [],
    }


def test_scalar_root_and_root_type_change_are_supported() -> None:
    changed = build_agent_diff("before", "after")
    replaced = build_agent_diff({"value": 1}, [1])

    assert changed.entries == (
        DiffEntry((), DiffKind.CHANGED, before="before", after="after"),
    )
    assert replaced.entries[0].path == ()
    assert replaced.entries[0].kind is DiffKind.TYPE_CHANGED
    assert replaced.entries[0].to_dict()["pointer"] == ""


def test_json_pointer_escapes_mapping_keys() -> None:
    assert format_diff_pointer(("a/b", "~key", 2)) == "/a~1b/~0key/2"


@pytest.mark.parametrize("value", [{1, 2}, b"bytes", ("tuple",)])
def test_unsupported_root_fails_explicitly(value: object) -> None:
    with pytest.raises(TypeError, match=r"does not support .* at <root>"):
        build_agent_diff(value, None)


def test_nested_unsupported_value_reports_its_path() -> None:
    with pytest.raises(TypeError, match=r"does not support set at /outer/0"):
        build_agent_diff({"outer": [set()]}, {"outer": []})


def test_non_string_mapping_key_fails_explicitly() -> None:
    with pytest.raises(
        TypeError,
        match=r"mapping keys must be strings at <root>; got int",
    ):
        build_agent_diff({1: "value"}, {})


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_non_finite_number_fails_explicitly(value: float) -> None:
    with pytest.raises(ValueError, match=r"non-finite numbers at /value"):
        build_agent_diff({"value": value}, {})
