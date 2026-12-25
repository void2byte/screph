"""The program and the site read one request document with independent validators."""

import json
from pathlib import Path
import runpy

import pytest

from runtime.program_changes.documents import ChangeRefused, canonical, new_request, read_request

PROGRAM = {"version": "0.3.51", "execution": "source", "revision": "snapshot-2026.12"}


@pytest.fixture(scope="module")
def site():
    path = Path(__file__).parents[1] / "WebSite/src/user_management/profile_support/change_request_contract.py"
    if not path.is_file():
        pytest.skip("the website backend is not part of this copy")
    return runpy.run_path(str(path), run_name="change_request_contract")


@pytest.mark.parametrize("text", ["Hide the button", " \t😀\r\nстрока \u202e\0 \u2028", "x" * 4000, "\\\"" * 2000])
@pytest.mark.parametrize("kind, context", [("error", None), ("change", "c" * 64)])
def test_the_site_accepts_the_programs_document_with_the_same_hash(site, text, kind, context):
    made = new_request(installation="b" * 64, kind=kind, text=text, program=PROGRAM, context_sha256=context)
    received = site["read_request"](json.loads(json.dumps(made.raw.decode("utf-8"))))
    assert (received.text.encode("utf-8"), received.sha256, received.kind) == (made.raw, made.sha256, kind)


def test_both_sides_refuse_the_same_documents(site):
    good = json.loads(new_request(installation="b" * 64, kind="change", text="Text", program=PROGRAM).raw)
    changes = [{"schema": "screph.change-request.v2"}, {"kind": "question"}, {"nonce": "A" * 64},
               {"installation": None}, {"text": " "}, {"text": "x" * 4001}, {"context_sha256": ""},
               {"program": {**PROGRAM, "execution": "exe"}}, {"program": {**PROGRAM, "revision": "a b"}},
               {"program": {"version": "1"}}, {"created_at": "2026-12-24"}, {"extra": 1}]
    wrong = [canonical({**good, **change}) for change in changes]
    wrong += [json.dumps(good).encode(), canonical(good) + b"\n", b"{}", b"[]", b"", b"null",
              canonical(good).replace(b"null", b"NaN"), canonical(good).replace(b'"Text"', b'"\\ud800"')]
    for raw in wrong:
        with pytest.raises(ChangeRefused):
            read_request(raw)
        with pytest.raises(site["ContractError"]):
            site["read_request"](raw.decode("utf-8"))
