"""Secure OAuth client with a custom URI scheme for desktop applications"""

import logging
import secrets
import hashlib
import base64
import webbrowser
import sys
from typing import Optional, Dict, Any
from urllib.parse import urlencode
import certifi

from auth_core.oauth_callback_parameters import (
    OAuthCallbackError, callback_error_code, parse_oauth_callback,
)
from auth_core.oauth_launch import resolve_oauth_launch, windows_oauth_command

try:
    from authlib.integrations.requests_client import OAuth2Session
    from authlib.oauth2.rfc7636 import create_s256_code_challenge
except ImportError:
    OAuth2Session = None
    create_s256_code_challenge = None

logger = logging.getLogger(__name__)


class SecureOAuthClient:
    """Secure OAuth client with a custom URI scheme"""
    
    def __init__(self, 
                 client_id: str,
                 authorization_endpoint: str,
                 token_endpoint: str,
                 custom_scheme: str = "screph",
                 scope: Optional[str] = None):
        """
        Secure OAuth client initialization

        Args:
            client_id: OAuth application ID
            authorization_endpoint: Authorization endpoint URL
            token_endpoint: Token endpoint URL
            custom_scheme: Custom URI scheme (for example, "screph")
            scope: Access scope
        """
        self.client_id = client_id
        self.authorization_endpoint = authorization_endpoint
        self.token_endpoint = token_endpoint
        self.custom_scheme = custom_scheme
        self.scope = scope or "read"
        
        # PKCE parameters
        self.code_verifier: Optional[str] = None
        self.code_challenge: Optional[str] = None
        self.state: Optional[str] = None
        
        # OAuth session
        self.session: Optional[OAuth2Session] = None
        
        # Register the custom URI scheme
        self._register_uri_scheme()
        
        logger.info(f"Secure OAuth client initialized with scheme: {custom_scheme}://")
    
    def _register_uri_scheme(self):
        """Registering the custom URI scheme in the system"""
        try:
            if sys.platform == "win32":
                self._register_uri_scheme_windows()
            elif sys.platform == "darwin":
                self._register_uri_scheme_macos()
            elif sys.platform.startswith("linux"):
                self._register_uri_scheme_linux()
            else:
                logger.warning(f"Unsupported platform: {sys.platform}")
        except Exception as e:
            logger.error(f"Error registering the URI scheme: {e}")
    
    def _register_uri_scheme_windows(self):
        """Registering the URI scheme in the Windows Registry"""
        try:
            import winreg
            
            command = windows_oauth_command(resolve_oauth_launch(module_globals=globals()))
            
            # Create the registry keys
            key_path = f"Software\\Classes\\{self.custom_scheme}"
            
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f"URL:{self.custom_scheme} Protocol")
                winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
            
            command_path = f"{key_path}\\shell\\open\\command"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, command_path) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
            
            logger.info(f"URI scheme {self.custom_scheme}:// registered in Windows")
            
        except Exception as e:
            logger.error(f"Error registering the URI scheme in Windows: {e}")
    
    def _register_uri_scheme_macos(self):
        """Registering the URI scheme in macOS"""
        try:
            # For macOS you need to create an .app bundle or use LSSetDefaultHandlerForURLScheme
            logger.warning("Registering a URI scheme in macOS requires creating an .app bundle")
        except Exception as e:
            logger.error(f"Error registering the URI scheme in macOS: {e}")
    
    def _register_uri_scheme_linux(self):
        """Registering the URI scheme in Linux"""
        try:
            from auth_core.linux_uri_handler import register_uri_scheme
            spec = resolve_oauth_launch(module_globals=globals())
            register_uri_scheme(self.custom_scheme, executable=spec.executable,
                                source_main=spec.source_main, mode=spec.mode)
            
            logger.info(f"URI scheme {self.custom_scheme}:// registered in Linux")
            
        except Exception as e:
            logger.error(f"Error registering the URI scheme in Linux: {e}")
    
    def _generate_pkce_params(self) -> tuple[str, str]:
        """Generating PKCE parameters"""
        # Generate the code_verifier
        code_verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode('utf-8')
        code_verifier = code_verifier.rstrip('=')
        
        # Generate the code_challenge
        if create_s256_code_challenge:
            code_challenge = create_s256_code_challenge(code_verifier)
        else:
            # Fallback implementation
            digest = hashlib.sha256(code_verifier.encode('utf-8')).digest()
            code_challenge = base64.urlsafe_b64encode(digest).decode('utf-8').rstrip('=')
        
        return code_verifier, code_challenge
    
    def _generate_state(self) -> str:
        """Generating the state parameter for CSRF protection"""
        return secrets.token_urlsafe(32)
    
    def get_redirect_uri(self) -> str:
        """Getting the redirect URI with the custom scheme"""
        return f"{self.custom_scheme}://oauth/callback"
    
    def get_authorization_url(self) -> str:
        """Creating the authorization URL with PKCE and a custom redirect URI"""
        try:
            # Generate the PKCE parameters
            self.code_verifier, self.code_challenge = self._generate_pkce_params()
            self.state = self._generate_state()
            
            # Create an OAuth session if authlib is available
            if OAuth2Session:
                self.session = OAuth2Session(
                    client_id=self.client_id,
                    redirect_uri=self.get_redirect_uri(),
                    scope=self.scope,
                    code_challenge=self.code_challenge,
                    code_challenge_method='S256',
                    state=self.state
                )
                
                authorization_url, _ = self.session.create_authorization_url(
                    self.authorization_endpoint
                )
            else:
                # Fallback without authlib
                auth_params = {
                    'response_type': 'code',
                    'client_id': self.client_id,
                    'redirect_uri': self.get_redirect_uri(),
                    'scope': self.scope,
                    'state': self.state,
                    'code_challenge': self.code_challenge,
                    'code_challenge_method': 'S256'
                }
                
                authorization_url = f"{self.authorization_endpoint}?{urlencode(auth_params)}"
            
            logger.info(f"Authorization URL created with custom redirect URI: {self.get_redirect_uri()}")
            return authorization_url
            
        except Exception as e:
            logger.error(f"Error creating the authorization URL: {e}")
            raise
    
    def handle_callback_uri(self, callback_uri: str) -> Dict[str, Any]:
        """Handling the callback URI from the custom scheme"""
        try:
            callback = parse_oauth_callback(callback_uri, redirect_uri=self.get_redirect_uri())
            operation = self.prepare_callback_exchange(
                callback, expected_state=self.state, code_verifier=self.code_verifier,
            )
            return operation()
        except Exception as exc:
            code = callback_error_code(exc)
            logger.error("OAuth callback rejected: code=%s", code)
            raise OAuthCallbackError(code) from None
    
    def prepare_callback_exchange(self, callback, *, expected_state: str, code_verifier: str):
        """Capture one validated login; later client changes cannot replace it."""
        if not expected_state or not secrets.compare_digest(
                callback.state.encode("utf-8"), expected_state.encode("utf-8")):
            raise OAuthCallbackError("oauth_callback_state_mismatch")
        if callback.code is None:
            raise OAuthCallbackError("oauth_authorization_denied")
        return self._token_exchange(callback.code, code_verifier)

    def _token_exchange(self, auth_code, code_verifier):
        from auth_core.oauth_token_exchange import OAuthTokenExchange

        return OAuthTokenExchange(
            token_endpoint=self.token_endpoint, client_id=self.client_id,
            redirect_uri=self.get_redirect_uri(), code=auth_code,
            code_verifier=code_verifier,
            session=self.session if OAuth2Session else None,
        )

    def refresh_token(self, refresh_token: str) -> Dict[str, Any]:
        """Refreshing the access token by refresh_token"""
        try:
            if OAuth2Session and self.session:
                # Use authlib to refresh the token if the session is already created
                token = self.session.refresh_token(
                    self.token_endpoint,
                    refresh_token=refresh_token,
                    client_id=self.client_id,
                    timeout=(5, 15),
                )
                return token
            else:
                import requests
                data = {
                    'grant_type': 'refresh_token',
                    'client_id': self.client_id,
                    'refresh_token': refresh_token,
                }
                resp = requests.post(self.token_endpoint, data=data, timeout=10, verify=certifi.where())
                resp.raise_for_status()
                return resp.json()
        except Exception as e:
            logger.error(f"Token refresh error: {e}")
            raise

    def open_browser_for_auth(self) -> str:
        """Opening the browser for authorization"""
        try:
            auth_url = self.get_authorization_url()
            return self.open_authorization_url(auth_url)
            
        except Exception as e:
            logger.error(f"Error opening the browser: {e}")
            raise

    def open_authorization_url(self, auth_url: str) -> str:
        """Open one prepared authorization URL without regenerating PKCE."""
        normalized_url = str(auth_url or "").strip()
        if not normalized_url:
            raise ValueError("Authorization URL is empty")
        if not webbrowser.open(normalized_url):
            raise RuntimeError("System browser rejected the OAuth URL")
        logger.info("Browser opened for secure authorization")
        logger.info("Redirect URI: %s", self.get_redirect_uri())
        return normalized_url
    
    def cleanup(self):
        """Clearing sensitive data"""
        self.code_verifier = None
        self.code_challenge = None
        self.state = None
        if self.session:
            self.session.close()
            self.session = None
        logger.debug("Secure OAuth client cleared")


def create_secure_oauth_client(client_id: str, 
                              base_url: str, 
                              custom_scheme: str = "screph") -> SecureOAuthClient:
    """Factory for creating a secure OAuth client"""
    return SecureOAuthClient(
        client_id=client_id,
        authorization_endpoint=f"{base_url}/o/authorize/",
        token_endpoint=f"{base_url}/o/token/",
        custom_scheme=custom_scheme
    )
