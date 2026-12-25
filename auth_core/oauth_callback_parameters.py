"""Validate untrusted OAuth redirects without exposing their contents."""

from dataclasses import dataclass, field
import re
from urllib.parse import parse_qs, urlsplit


class OAuthCallbackError(ValueError):
    """A finite diagnostic reason, safe for logs and callback process results."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class OAuthCallbackParameters:
    state: str = field(repr=False)
    code: str | None = field(repr=False)


def parse_oauth_callback(callback_uri: str, *, redirect_uri: str) -> OAuthCallbackParameters:
    """Accept one exact redirect route and one unambiguous response/state.

    Provider error descriptions and URLs deliberately never enter the result or
    diagnostic text. A valid denial still has a state and consumes its own login.
    """
    if (type(callback_uri) is not str or not callback_uri or len(callback_uri) > 16_384
            or any(ord(character) <= 32 or ord(character) == 127 for character in callback_uri)
            or "#" in callback_uri or re.search(r"%(?![0-9A-Fa-f]{2})", callback_uri)):
        raise OAuthCallbackError("oauth_callback_invalid_uri")
    try:
        parsed = urlsplit(callback_uri)
        expected = urlsplit(redirect_uri)
        if (parsed.scheme != expected.scheme or parsed.netloc != expected.netloc
                or parsed.path != expected.path):
            raise OAuthCallbackError("oauth_callback_invalid_route")
        params = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True,
                          max_num_fields=32, encoding="utf-8", errors="strict")
    except OAuthCallbackError:
        raise
    except (TypeError, ValueError, UnicodeError):
        raise OAuthCallbackError("oauth_callback_invalid_uri") from None
    if any(len(values) != 1 for values in params.values()):
        raise OAuthCallbackError("oauth_callback_ambiguous_parameters")
    state = params.get("state", [""])[0]
    has_code, has_error = "code" in params, "error" in params
    if (not state.strip() or len(state) > 4_096 or has_code == has_error
            or not params.get("code" if has_code else "error", [""])[0].strip()):
        raise OAuthCallbackError("oauth_callback_invalid_parameters")
    return OAuthCallbackParameters(state=state, code=params["code"][0] if has_code else None)


def callback_error_code(error: object) -> str:
    """Only known local reason codes may cross the callback diagnostic boundary."""
    if isinstance(error, OAuthCallbackError):
        return error.code if error.code in _SAFE_CODES else "oauth_callback_failed"
    return "oauth_callback_failed"


_SAFE_CODES = frozenset({
    "oauth_callback_invalid_uri", "oauth_callback_invalid_route",
    "oauth_callback_ambiguous_parameters", "oauth_callback_invalid_parameters",
    "oauth_callback_state_mismatch", "oauth_authorization_denied",
    "oauth_token_exchange_failed", "oauth_callback_failed",
})
