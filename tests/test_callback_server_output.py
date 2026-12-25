import io
import logging
from urllib.parse import urlencode

from auth_core.callback_server import SecureAuthHandler


def _handler(query):
    handler = object.__new__(SecureAuthHandler)
    handler.path = "/auth/callback?" + urlencode(query)
    handler.requestline = "GET " + handler.path + " HTTP/1.1"
    handler.request_version = "HTTP/1.1"
    handler.command = "GET"
    handler.wfile = io.BytesIO()
    handler.allowed_paths = ["/auth/callback"]
    handler.callback_func = lambda data: True
    return handler


def test_callback_does_not_log_authorization_query(caplog):
    query = {"code": "test-secret-code", "state": "test-secret-state", "token": "test-secret-token"}
    handler = _handler(query)
    with caplog.at_level(logging.INFO, logger="auth_core.callback_server"):
        handler.do_GET()
    assert b"200 OK" in handler.wfile.getvalue()
    assert "/auth/callback" in caplog.text
    for value in query.values():
        assert value not in caplog.text


def test_callback_error_renders_untrusted_values_as_text(caplog):
    handler = _handler({"error": "<b>denied</b>", "error_description": "<script>untrusted</script>"})
    with caplog.at_level(logging.INFO, logger="auth_core.callback_server"):
        handler.do_GET()
    response = handler.wfile.getvalue().decode("utf-8")
    assert "400 Bad Request" in response
    assert "<script>" not in response
    assert "&lt;script&gt;untrusted&lt;/script&gt;" in response
    assert "&lt;b&gt;denied&lt;/b&gt;" in response
    assert "untrusted" not in caplog.text


def test_callback_can_report_malformed_request_without_a_parsed_path():
    handler = _handler({})
    del handler.path
    handler._send_error_response(414, "Request too long")
    assert b"414 Request-URI Too Long" in handler.wfile.getvalue()
