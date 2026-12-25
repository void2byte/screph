"""Review journals must fail closed without rewriting damaged evidence."""

import pytest

from screen_selector.cv.industrial.store import IndustrialCvRunStore


@pytest.mark.parametrize(
    ("reader", "relative_path"),
    [
        ("list_review_decisions", "review/decisions.jsonl"),
        ("list_review_decision_audits", "review/audits.jsonl"),
        ("list_promotion_apply_audits", "promotion/apply_audits.jsonl"),
    ],
)
def test_review_journals_preserve_empty_and_reject_corrupt_evidence(
    tmp_path, reader, relative_path,
):
    store = IndustrialCvRunStore.at(tmp_path, session_id="review-journal")
    read = getattr(store, reader)
    assert read() == ()
    journal = tmp_path / relative_path
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_bytes(b"\n \t\r\n")
    assert read() == ()
    assert journal.read_bytes() == b"\n \t\r\n"

    for damaged in (b"\n[]\n", b"null\n", b'{"unfinished":\n'):
        journal.write_bytes(damaged)
        with pytest.raises(ValueError):
            read()
        assert journal.read_bytes() == damaged
