"""Decision negatives from the shipped inert example, not decoder accuracy."""
from pathlib import Path
import runpy

import pytest


EXAMPLE = Path(__file__).resolve().parents[1] / (
    "runtime/agent_skills/builtin/industrial-inspection-program/references/mark-decision.py.txt"
)
classify = runpy.run_path(str(EXAMPLE))["classify_mark"]


@pytest.mark.parametrize("presence, status", [
    ("present", "unreadable"), ("absent", "no_mark"), ("unknown", "unknown"),
])
def test_empty_result_needs_independent_presence(presence, status):
    assert classify(presence=presence, decoding="complete", candidates=[], expected=b"001") == status


@pytest.mark.parametrize("decoding,status", [
    ("timeout", "unobserved_timeout"), ("unknown", "decoder_unobserved"),
    ("error", "decoder_error"),
])
def test_partial_expected_symbol_cannot_hide_unobserved_remainder(decoding, status):
    assert classify(presence="present", decoding=decoding, candidates=[b"001"], expected=b"001") == status


def test_same_payload_twice_is_still_ambiguous():
    assert classify(presence="present", decoding="complete", candidates=[b"001", b"001"],
                    expected=b"001") == "ambiguous"


@pytest.mark.parametrize("observed", [b"1", b"OO1", b"001\x00", b"002"])
def test_wrong_valid_payload_is_not_normalized_to_expected(observed):
    assert classify(presence="present", decoding="complete", candidates=[observed],
                    expected=b"001") == "wrong_payload"


def test_exact_and_conflicting_evidence_are_distinct():
    assert classify(presence="unknown", decoding="complete", candidates=[b"001"],
                    expected=b"001") == "matched"
    assert classify(presence="absent", decoding="complete", candidates=[b"001"],
                    expected=b"001") == "inconsistent_evidence"


def test_text_and_invalid_completion_cannot_impersonate_raw_observation():
    with pytest.raises(ValueError):
        classify(presence="present", decoding="complete", candidates=["001"], expected=b"001")
    with pytest.raises(ValueError):
        classify(presence="present", decoding="probably_done", candidates=[], expected=b"001")
