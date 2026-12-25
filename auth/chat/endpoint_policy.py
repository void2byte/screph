"""Explicit guest-only loopback test transport, never a download-policy fallback."""

from urllib.parse import urlsplit


def validate_test_endpoint(url, auth=None):
    if not isinstance(url, str):
        raise ValueError("Test support endpoint must be a URL")
    parsed = urlsplit(url)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
        raise ValueError("Test support endpoint must be an exact 127.0.0.1 HTTP origin with a port")
    if auth is not None:
        if (type(auth) is not dict or set(auth) != {"mode", "guest_token"}
                or auth["mode"] != "guest" or not isinstance(auth["guest_token"], str)
                or len(auth["guest_token"]) != 32
                or any(character not in "0123456789abcdef" for character in auth["guest_token"])):
            raise ValueError("Test transport requires its isolated synthetic guest identity")
