"""The probe owns its data. The registry snapshots it without interpreting project content."""

from capability_registry.contracts import CapabilityEvidence


def test_evidence_keeps_field_names_paths_and_urls_and_detaches_nested_values():
    facts = {"objects": [{"token_count": 123, "path": "C:/cv/input.png"}],
             "service": "https://example.test:8443/models?token=sample#part"}
    evidence = CapabilityEvidence("synthetic", facts)
    assert evidence.to_dict()["facts"] == facts
    facts["objects"].clear()
    assert evidence.facts["objects"][0]["token_count"] == 123
