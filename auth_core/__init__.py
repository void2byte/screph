"""Protected auth core for Screph.

This package contains the non-UI authentication flow and token-management
logic that we want to isolate from the rest of the desktop application.
"""

from .auth_manager import ModernAuthManager
from .callback_server import ModernCallbackServer, SecureAuthHandler, create_self_signed_cert
from .device_auth_client import DeviceAuthClient
from .oauth_client import FallbackOAuthClient, ModernOAuthClient, create_oauth_client
from .secure_oauth_client import SecureOAuthClient, create_secure_oauth_client
from .simple_web_auth import SimpleWebAuth

__all__ = [
    "DeviceAuthClient",
    "FallbackOAuthClient",
    "ModernAuthManager",
    "ModernCallbackServer",
    "ModernOAuthClient",
    "SecureAuthHandler",
    "SecureOAuthClient",
    "SimpleWebAuth",
    "create_oauth_client",
    "create_secure_oauth_client",
    "create_self_signed_cert",
]
