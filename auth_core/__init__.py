"""Protected auth core for Screph.

This package contains the non-UI authentication flow and token-management
logic that we want to isolate from the rest of the desktop application.
"""

from importlib import import_module

# Diagnostics and device login use the lightweight TLS policy without
# needing the browser authorization clients or the callback server.
_EXPORTS = {
    "DeviceAuthClient": ".device_auth_client",
    "FallbackOAuthClient": ".oauth_client",
    "ModernAuthManager": ".auth_manager",
    "ModernCallbackServer": ".callback_server",
    "ModernOAuthClient": ".oauth_client",
    "SecureAuthHandler": ".callback_server",
    "SecureOAuthClient": ".secure_oauth_client",
    "create_oauth_client": ".oauth_client",
    "create_secure_oauth_client": ".secure_oauth_client",
    "create_self_signed_cert": ".callback_server",
}
__all__ = list(_EXPORTS)


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(_EXPORTS[name], __name__), name)
    globals()[name] = value
    return value
