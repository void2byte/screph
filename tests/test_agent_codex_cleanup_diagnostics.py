"""Cleanup phase evidence remains bounded and does not assert termination."""

import logging

import pytest

from ai_agent.backends.codex.backend import _cleanup_phase, _logged_mcp_lease


@pytest.mark.parametrize("failure", [False, True])
def test_mcp_cleanup_phases_surround_actual_exit_even_when_it_fails(caplog, failure):
    events = []

    class Server:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            events.append("exit")
            assert "stage=mcp_drain_started" in caplog.text
            assert "stage=mcp_lifetime_returned" not in caplog.text
            if failure:
                raise RuntimeError("exit failed")

    caplog.set_level(logging.INFO, logger="ai_agent.backends.codex.backend")
    if failure:
        with pytest.raises(RuntimeError, match="exit failed"):
            with _logged_mcp_lease(Server(), "request-1"):
                pass
    else:
        with _logged_mcp_lease(Server(), "request-1"):
            pass
    assert events == ["exit"]
    assert "stage=mcp_lifetime_returned confirmed=None" in caplog.text
    assert "confirmed=True" not in caplog.text


def test_cleanup_request_identity_is_bounded_and_single_line(caplog):
    caplog.set_level(logging.INFO, logger="ai_agent.backends.codex.backend")
    _cleanup_phase("request\n" + "x" * 200, "native_cleanup_returned", False)
    message = caplog.records[-1].getMessage()
    identity = message.split("request=", 1)[1].split(" stage=", 1)[0]
    assert len(identity) == 96 and "\n" not in identity
    assert message.endswith("confirmed=False")
