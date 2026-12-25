from pathlib import Path

from scripts.settings_inventory import build_inventory


def test_settings_inventory_has_no_unknown_literal_keys():
    inventory = build_inventory(Path(__file__).resolve().parents[1])

    assert inventory["missing_from_schema"] == []
    assert inventory["missing_from_schema_count"] == 0
