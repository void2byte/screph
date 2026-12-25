"""Modern OAuth 2.1 client with PKCE for desktop applications"""

import logging
import secrets
import hashlib
import base64
import webbrowser
from typing import Optional, Dict, Any
from urllib.parse import urlencode, parse_qs, urlparse
from screph_process.messages import translate

try:
    from authlib.integrations.requests_client import OAuth2Session
    from authlib.oauth2.rfc7636 import create_s256_code_challenge
except ImportError:
    OAuth2Session = None
    create_s256_code_challenge = None

logger = logging.getLogger(__name__)


class ModernOAuthClient:
    """Modern OAuth 2.1 client with PKCE support and security best practices"""
    
    def __init__(self, 
                 client_id: str,
                 authorization_endpoint: str,
                 token_endpoint: str,
                 redirect_uri: str,
                 scope: Optional[str] = None):
        """
        OAuth client initialization

        Args:
            client_id: OAuth client ID
            authorization_endpoint: Authorization URL
            token_endpoint: URL for obtaining tokens
            redirect_uri: Callback URL
            scope: Access scopes
        """
        if OAuth2Session is None:
            raise ImportError(translate(
                "AccountMessages",
                "authlib не установлен. Установите: pip install authlib",
            ))
            
        self.client_id = client_id
        self.authorization_endpoint = authorization_endpoint
        self.token_endpoint = token_endpoint
        self.redirect_uri = redirect_uri
        self.scope = scope or "read"
        
        # PKCE parameters
        self.code_verifier: Optional[str] = None
        self.code_challenge: Optional[str] = None
        self.state: Optional[str] = None
        
        # OAuth session
        self.session: Optional[OAuth2Session] = None
        
        logger.info(f"OAuth client initialized for {client_id}")
    
    def _generate_pkce_params(self) -> tuple[str, str]:
        """Generating PKCE parameters for security"""
        # Generate the code_verifier (43-128 characters)
        self.code_verifier = base64.urlsafe_b64encode(
            secrets.token_bytes(32)
        ).decode('utf-8').rstrip('=')
        
        # Generate the code_challenge
        self.code_challenge = create_s256_code_challenge(self.code_verifier)
        
        logger.debug("PKCE parameters generated")
        return self.code_verifier, self.code_challenge
    
    def _generate_state(self) -> str:
        """Generating the state parameter for CSRF protection"""
        self.state = secrets.token_urlsafe(32)
        logger.debug("State parameter generated")
        return self.state
    
    def get_authorization_url(self) -> str:
        """Getting the authorization URL with PKCE and state"""
        try:
            # Generate the PKCE and state parameters
            self._generate_pkce_params()
            self._generate_state()
            
            # Create the OAuth session
            self.session = OAuth2Session(
                client_id=self.client_id,
                redirect_uri=self.redirect_uri,
                scope=self.scope
            )
            
            # Authorization parameters with PKCE
            auth_params = {
                'code_challenge': self.code_challenge,
                'code_challenge_method': 'S256',
                'state': self.state
            }
            
            # Get the authorization URL
            authorization_url, state = self.session.create_authorization_url(
                self.authorization_endpoint,
                **auth_params
            )
            
            logger.info(f"Authorization URL created: {authorization_url[:100]}...")
            return authorization_url
            
        except Exception as e:
            logger.error(f"Error creating the authorization URL: {e}")
            raise
    
    def exchange_code_for_token(self, authorization_response_url: str) -> Dict[str, Any]:
        """Exchanging the authorization code for an access token"""
        try:
            if not self.session:
                raise ValueError(translate("AccountMessages", "OAuth сессия не инициализирована"))
            
            if not self.code_verifier:
                raise ValueError(translate("AccountMessages", "PKCE code_verifier не найден"))
            
            # Parse the callback URL
            parsed_url = urlparse(authorization_response_url)
            params = parse_qs(parsed_url.query)
            
            # Check state for CSRF protection
            received_state = params.get('state', [''])[0]
            if received_state != self.state:
                raise ValueError(translate(
                    "AccountMessages",
                    "State параметр не совпадает - возможная CSRF атака",
                ))
            
            # Check for errors
            if 'error' in params:
                error = params['error'][0]
                error_description = params.get('error_description', [''])[0]
                raise ValueError(translate(
                    "AccountMessages",
                    "OAuth ошибка: {error} - {error_description}",
                ).format(error=error, error_description=error_description))
            
            # Get the authorization code
            auth_code = params.get('code', [''])[0]
            if not auth_code:
                raise ValueError(translate(
                    "AccountMessages",
                    "Authorization code не найден в callback URL",
                ))
            
            # Exchange the code for a token with PKCE
            token_data = self.session.fetch_token(
                self.token_endpoint,
                authorization_response=authorization_response_url,
                code_verifier=self.code_verifier,
                timeout=(5, 15),
            )
            
            logger.info("Token obtained successfully")
            return token_data
            
        except Exception as e:
            logger.error(f"Error exchanging the code for a token: {e}")
            raise
    
    def refresh_token(self, refresh_token: str) -> Dict[str, Any]:
        """Refreshing the access token with the refresh token"""
        try:
            if not self.session:
                self.session = OAuth2Session(
                    client_id=self.client_id,
                    redirect_uri=self.redirect_uri
                )
            
            # Refresh the token
            token_data = self.session.refresh_token(
                self.token_endpoint,
                refresh_token=refresh_token,
                timeout=(5, 15),
            )
            
            logger.info("Token refreshed successfully")
            return token_data
            
        except Exception as e:
            logger.error(f"Token refresh error: {e}")
            raise
    
    def validate_token(self, access_token: str) -> bool:
        """Checking the validity of the access token"""
        try:
            # Token verification through the introspection endpoint can be added here
            # For now, a simple check of presence and format
            return bool(access_token and len(access_token) > 10)
            
        except Exception as e:
            logger.error(f"Token validation error: {e}")
            return False
    
    def open_browser_for_auth(self) -> str:
        """Opening the browser for authorization"""
        try:
            auth_url = self.get_authorization_url()
            webbrowser.open(auth_url)
            logger.info("Browser opened for authorization")
            return auth_url
            
        except Exception as e:
            logger.error(f"Error opening the browser: {e}")
            raise
    
    def cleanup(self):
        """Clearing sensitive data"""
        self.code_verifier = None
        self.code_challenge = None
        self.state = None
        if self.session:
            self.session.close()
            self.session = None
        logger.debug("OAuth client cleared")


# Fallback implementation without authlib for backward compatibility
class FallbackOAuthClient:
    """Simplified OAuth implementation without authlib"""
    
    def __init__(self, client_id: str, base_url: str, redirect_uri: str):
        self.client_id = client_id
        self.base_url = base_url
        self.redirect_uri = redirect_uri
        self.state = None
        logger.warning("Using the fallback OAuth client without authlib")
    
    def get_authorization_url(self) -> str:
        """Simple authorization URL without PKCE"""
        self.state = secrets.token_urlsafe(16)
        params = {
            'response_type': 'code',
            'client_id': self.client_id,
            'redirect_uri': self.redirect_uri,
            'state': self.state,
            'scope': 'read'
        }
        return f"{self.base_url}/oauth/authorize/?{urlencode(params)}"
    
    def open_browser_for_auth(self) -> str:
        auth_url = self.get_authorization_url()
        webbrowser.open(auth_url)
        return auth_url
    
    def cleanup(self):
        self.state = None


def create_oauth_client(client_id: str, 
                       base_url: str, 
                       redirect_uri: str,
                       use_modern: bool = True) -> ModernOAuthClient | FallbackOAuthClient:
    """Factory for creating an OAuth client"""
    if use_modern and OAuth2Session is not None:
        return ModernOAuthClient(
            client_id=client_id,
            authorization_endpoint=f"{base_url}/o/authorize/",
            token_endpoint=f"{base_url}/o/token/",
            redirect_uri=redirect_uri
        )
    else:
        return FallbackOAuthClient(client_id, base_url, redirect_uri)
