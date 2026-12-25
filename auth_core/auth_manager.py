"""Modern authentication manager with OAuth 2.1 and PKCE"""

import logging
import os
import time
from typing import Optional, Dict, Any, Tuple, Callable
from functools import partial
from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import QWidget, QMessageBox
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl

from settings_core.requirements import require_settings_manager
from auth_core.oauth_client import create_oauth_client, ModernOAuthClient, FallbackOAuthClient
from auth_core.secure_oauth_client import SecureOAuthClient, create_secure_oauth_client
from auth_core.callback_server import ModernCallbackServer
from auth_core.simple_web_auth import SimpleWebAuth
from utils.environment import get_api_base_url
from auth_core.device_auth_client import DeviceAuthClient
from auth_core.oauth_pending_context import (
    OAuthPendingContextError,
    OAuthPendingContextStore,
)
from auth_core.oauth_callback_parameters import (
    OAuthCallbackError, callback_error_code, parse_oauth_callback,
)
from auth_core.tls_policy import resolve_auth_tls_policy
from auth_core.token_origin import TokenOriginStore, endpoint_origin, normalize_origin
from utils.secure_storage import SecureStorage
from utils.secret_types import SecretBackendError, SecretReadStatus

logger = logging.getLogger(__name__)
_LIVE_BACKGROUND_CALLS: set["_BackgroundCall"] = set()
_PROFILE_REFRESH_BACKOFF_DELAYS_S = (60.0, 120.0, 300.0)


class _BackgroundCall(QThread):
    """Run one blocking auth operation without stalling Qt's event loop."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(
        self, operation: Callable[[], object], label: str, *, generation: int,
        owner_attribute: str, on_success: Callable[[object], None],
        on_failure: Callable[[str], None],
    ):
        # Deliberately do not parent a running QThread to the auth QObject.  The
        # manager can be closed while requests is still honoring its timeout.
        super().__init__()
        self._operation = operation
        self._label = label
        self.generation = generation
        self.owner_attribute = owner_attribute
        self.on_success = on_success
        self.on_failure = on_failure
        _LIVE_BACKGROUND_CALLS.add(self)
        self.finished.connect(self._release_lifetime_guard)

    def run(self) -> None:
        try:
            self.succeeded.emit(self._operation())
        except Exception as exc:
            logger.exception("Background auth operation failed: %s", self._label)
            self.failed.emit(f"{type(exc).__name__}: {exc}")

    def _release_lifetime_guard(self) -> None:
        _LIVE_BACKGROUND_CALLS.discard(self)


def _request_account_profile(
    base_url: str,
    token: str,
    verify_ssl: str | bool,
) -> dict[str, Any]:
    """Fetch the account profile in a worker thread.

    Trying Bearer after Token is useful only for an authentication rejection.
    Retrying timeouts and server failures with a different header merely doubles
    the time spent on an unavailable endpoint.
    """
    import requests

    url = f"{base_url}/api/v1/profile/"
    attempts: list[dict[str, Any]] = []
    for scheme in ("Token", "Bearer"):
        try:
            response = requests.get(
                url,
                headers={"Authorization": f"{scheme} {token}"},
                timeout=(3.0, 10.0),
                verify=verify_ssl,
            )
        except requests.RequestException as exc:
            return {
                "kind": "network_error",
                "error": f"{type(exc).__name__}: {exc}",
                "attempts": attempts,
            }
        attempts.append({"scheme": scheme, "status": response.status_code})
        if response.ok:
            return {"kind": "success", "data": response.json(), "attempts": attempts}
        if response.status_code not in (401, 403):
            return {
                "kind": "http_error",
                "status": response.status_code,
                "attempts": attempts,
            }
    return {"kind": "unauthorized", "attempts": attempts}


class ModernAuthManager(QObject):
    """Modern authentication manager with OAuth 2.1, PKCE and improved security"""
    
    # Signals for change notification
    account_updated = Signal(dict)  # Account data updated
    auth_error = Signal(str)       # Authentication error
    auth_success = Signal(dict)    # Successful authentication
    oauth_callback_terminal = Signal(bool, str)
    # New signal: device flow started, with data for showing the code and links
    device_flow_started = Signal(dict)
    
    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        settings_manager=None,
    ):
        super().__init__(parent)
        self.parent_widget = parent
        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="ModernAuthManager",
        )
        self.secure_storage = SecureStorage(namespace="tokens")
        self._token_origins = TokenOriginStore()
        self._oauth_pending_context_store = OAuthPendingContextStore(
            SecureStorage(namespace="oauth", persistence="persistent_only")
        )
        # None means "not read yet"; an empty string is a cached miss.  Without
        # negative caching, a logged-out app queried Windows Credential Manager
        # on every refresh timer tick in the GUI thread.
        self._access_token_cache: Optional[str] = None
        self._refresh_token_cache: Optional[str] = None
        self._last_account_update_key: Optional[tuple[tuple[str, object], ...]] = None
        self._profile_failure_streak = 0
        self._profile_backoff_until_monotonic = 0.0
        self._profile_access_success_count = 0
        self._profile_access_failure_count = 0
        self._profile_access_last_error = ""
        self._profile_access_summary_logged = False
        self._insecure_tls_notice_emitted = False
        
        # OAuth client
        self.oauth_client: Optional[ModernOAuthClient | FallbackOAuthClient | SecureOAuthClient] = None
        self.secure_oauth_client: Optional[SecureOAuthClient] = None
        self.use_secure_flow = True  # Use the secure flow by default
        
        # Simple web authentication
        self.simple_web_auth = SimpleWebAuth()
        
        # Callback server (only for the legacy flow)
        self._callback_server: Optional[ModernCallbackServer] = None
        if not self.use_secure_flow:
            self._start_callback_server()
        
        # Timer for automatic updates
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh_account)
        self.refresh_timer.start(30000)  # Update every 30 seconds

        self._profile_worker: Optional[_BackgroundCall] = None
        self._token_refresh_worker: Optional[_BackgroundCall] = None
        self._oauth_callback_worker: Optional[_BackgroundCall] = None
        self._device_start_worker: Optional[_BackgroundCall] = None
        self._device_poll_worker: Optional[_BackgroundCall] = None
        self._stopping = False
        self._auth_generation = 0
        
        # Current session data
        self._current_auth_data: Dict[str, Any] = {}
        
        # Device Authorization flow
        self.device_auth_client: Optional[DeviceAuthClient] = None
        self._device_poll_timer = QTimer(self)
        # Set the polling intervals from the settings (seconds)
        try:
            self._default_poll_interval = int(self.settings_manager.get_setting("auth.device_poll.interval", 5) or 5)
        except Exception:
            self._default_poll_interval = 5
        try:
            self._max_poll_interval = int(self.settings_manager.get_setting("auth.device_poll.max_interval", 15) or 15)
        except Exception:
            self._max_poll_interval = 15
        self._device_poll_timer.setInterval(self._default_poll_interval * 1000)
        self._device_poll_timer.timeout.connect(self._device_poll_tick)
        self._device_poll_state: Dict[str, Any] = {}
        
        logger.info("Modern authentication manager initialized")
        
    def _invalidate_auth_operations(self) -> None:
        """Keep late I/O results outside the current login/logout boundary."""
        self._auth_generation += 1
        self._device_poll_timer.stop()
        self._device_poll_state.clear()
        self.device_auth_client = None

    def _has_current_worker(self, attribute: str) -> bool:
        worker = getattr(self, attribute)
        return worker is not None and worker.generation == self._auth_generation

    def _start_background_call(
        self, attribute: str, operation: Callable[[], object], label: str,
        on_success: Callable[[object], None], on_failure: Callable[[str], None],
    ) -> bool:
        if self._stopping or self._has_current_worker(attribute):
            return False
        worker = _BackgroundCall(
            operation, label, generation=self._auth_generation,
            owner_attribute=attribute, on_success=on_success, on_failure=on_failure,
        )
        worker.succeeded.connect(self._on_background_success)
        worker.failed.connect(self._on_background_failure)
        worker.finished.connect(self._on_background_finished)
        setattr(self, attribute, worker)
        try:
            worker.start()
        except Exception:
            setattr(self, attribute, None)
            _LIVE_BACKGROUND_CALLS.discard(worker)
            worker.deleteLater()
            raise
        return True

    def _current_result_worker(self) -> Optional[_BackgroundCall]:
        worker = self.sender()
        if (
            self._stopping or not isinstance(worker, _BackgroundCall)
            or worker.generation != self._auth_generation
            or getattr(self, worker.owner_attribute) is not worker
        ):
            return None
        return worker

    @Slot(object)
    def _on_background_success(self, result: object) -> None:
        worker = self._current_result_worker()
        if worker is not None:
            worker.on_success(result)

    @Slot(str)
    def _on_background_failure(self, error: str) -> None:
        worker = self._current_result_worker()
        if worker is not None:
            worker.on_failure(error)

    @Slot()
    def _on_background_finished(self) -> None:
        worker = self.sender()
        if isinstance(worker, _BackgroundCall):
            if getattr(self, worker.owner_attribute) is worker:
                setattr(self, worker.owner_attribute, None)
            worker.deleteLater()

    # --- Helper methods for secure token storage ---
    def _load_access_token(self) -> str:
        """Loads the access token from secure storage."""
        if self._access_token_cache is not None:
            return self._access_token_cache
        result = self.secure_storage.read_secret("access_token")
        if result.status is SecretReadStatus.BACKEND_ERROR:
            raise SecretBackendError("access_token", result.error)
        token = result.value.strip() if result.status is SecretReadStatus.FOUND else ""
        self._access_token_cache = token
        return token

    def _load_refresh_token(self) -> str:
        """Loads the refresh token from secure storage."""
        if self._refresh_token_cache is not None:
            return self._refresh_token_cache
        result = self.secure_storage.read_secret("refresh_token")
        if result.status is SecretReadStatus.BACKEND_ERROR:
            raise SecretBackendError("refresh_token", result.error)
        token = result.value.strip() if result.status is SecretReadStatus.FOUND else ""
        self._refresh_token_cache = token
        return token

    def _save_tokens(self, access_token: Optional[str] = None, refresh_token: Optional[str] = None,
                     *, origin: str | None = None) -> bool:
        """Saves the tokens in secure storage. Empty values delete the keys."""
        try:
            if access_token is not None:
                if access_token:
                    if not self.secure_storage.set_secret("access_token", access_token):
                        raise SecretBackendError(
                            "access_token",
                            "secret backend rejected the write",
                        )
                else:
                    if not self.secure_storage.delete_secret("access_token"):
                        raise SecretBackendError(
                            "access_token",
                            "secret backend rejected the delete",
                        )
                self._access_token_cache = str(access_token or "").strip()
                if not (self._token_origins.bind("access", access_token, origin) if access_token and origin
                        else self._token_origins.clear("access")):
                    raise SecretBackendError("access origin", "secret backend rejected the write")
                self._auth_generation += 1
            if refresh_token is not None:
                if refresh_token:
                    if not self.secure_storage.set_secret("refresh_token", refresh_token):
                        raise SecretBackendError(
                            "refresh_token",
                            "secret backend rejected the write",
                        )
                else:
                    if not self.secure_storage.delete_secret("refresh_token"):
                        raise SecretBackendError(
                            "refresh_token",
                            "secret backend rejected the delete",
                        )
                self._refresh_token_cache = str(refresh_token or "").strip()
                if not (self._token_origins.bind("refresh", refresh_token, origin) if refresh_token and origin
                        else self._token_origins.clear("refresh")):
                    raise SecretBackendError("refresh origin", "secret backend rejected the write")
            return True
        except Exception as e:
            logger.exception("Error saving tokens in SecureStorage")
            return False

    def _clear_tokens(self) -> None:
        """Clear the tokens completely without hiding a secret backend failure."""
        access_deleted = self.secure_storage.delete_secret("access_token")
        refresh_deleted = self.secure_storage.delete_secret("refresh_token")
        if not access_deleted or not refresh_deleted:
            raise SecretBackendError(
                "auth tokens",
                "secret backend rejected token deletion",
            )
        self._access_token_cache = ""
        self._refresh_token_cache = ""
        access_origin_deleted = self._token_origins.clear("access")
        refresh_origin_deleted = self._token_origins.clear("refresh")
        if not access_origin_deleted or not refresh_origin_deleted:
            raise SecretBackendError("auth origins", "secret backend rejected provenance deletion")
    
    def _start_callback_server(self):
        """Starting the callback server"""
        try:
            self._callback_server = ModernCallbackServer(
                use_https=True,
                callback_func=self._handle_oauth_callback
            )
            
            if self._callback_server.start():
                logger.info(f"Callback server started: {self._callback_server.get_callback_url()}")
            else:
                logger.error("Failed to start the callback server")
                
        except Exception as e:
            logger.error(f"Error starting the callback server: {e}")
    
    def _handle_oauth_callback(self, auth_data: Dict[str, Any]) -> bool:
        """Handling the OAuth callback"""
        try:
            logger.info(f"OAuth callback received: {list(auth_data.keys())}")
            
            # Handling the modern OAuth flow with an authorization code
            if auth_data.get('code') and self.oauth_client:
                return self._handle_modern_oauth_callback(auth_data)
            
            # Handling the legacy flow with a direct token (for backward compatibility)
            elif auth_data.get('token'):
                return self._handle_legacy_token_callback(auth_data)
            
            else:
                logger.warning("The callback contains neither code nor token")
                return False
                
        except Exception as e:
            logger.error(f"Error handling the OAuth callback: {e}")
            self.auth_error.emit(self.tr("Ошибка обработки авторизации: {e}").format(e=e))
            return False
    
    def _handle_modern_oauth_callback(self, auth_data: Dict[str, Any]) -> bool:
        """Handling a modern OAuth callback with an authorization code"""
        try:
            if not isinstance(self.oauth_client, ModernOAuthClient):
                logger.error("The OAuth client does not support the modern flow")
                return False
            
            # Build the callback URL for exchanging the code for a token
            callback_url = self._callback_server.get_callback_url()
            query_params = '&'.join([f"{k}={v}" for k, v in auth_data.items() if v])
            full_callback_url = f"{callback_url}?{query_params}"
            
            # Exchange the authorization code for an access token
            token_data = self.oauth_client.exchange_code_for_token(full_callback_url)
            # Save the tokens securely
            access_token = token_data.get('access_token')
            refresh_token = token_data.get('refresh_token')
            if access_token:
                if not self._save_tokens(
                    access_token=access_token,
                    refresh_token=refresh_token,
                    origin=endpoint_origin(self.oauth_client.token_endpoint),
                ):
                    raise RuntimeError(QCoreApplication.translate(
                        "AccountMessages",
                        "Не удалось сохранить OAuth токены",
                    ))
                # Get the user information
                self._fetch_user_profile(access_token)
                logger.info("Modern OAuth authorization succeeded")
                self.auth_success.emit(token_data)
                return True
            return False
        except Exception as e:
            logger.error(f"Modern OAuth flow error: {e}")
            return False
    
    def _handle_legacy_token_callback(self, auth_data: Dict[str, Any]) -> bool:
        """Handling a legacy callback with a direct token"""
        try:
            token = auth_data.get('token', '').strip()
            username = auth_data.get('username', '').strip()
            email = auth_data.get('email', '').strip()
            remaining_minutes = auth_data.get('remaining_minutes', '0').strip()
            
            if not token:
                logger.warning("Legacy callback without a token")
                return False
            # Save the data securely
            # This direct-token callback carries no issuer proof. Keep its
            # provenance unknown so the chat cannot forward it to either host.
            if not self._save_tokens(access_token=token):
                raise RuntimeError(QCoreApplication.translate(
                    "AccountMessages",
                    "Не удалось сохранить legacy auth token",
                ))
            if username:
                self.settings_manager.set_setting("user_profile.username", username)
            if email:
                self.settings_manager.set_setting("user_profile.email", email)
            if remaining_minutes:
                try:
                    self.settings_manager.set_setting("user_profile.remaining_minutes", int(remaining_minutes))
                except ValueError:
                    logger.warning(f"Invalid remaining_minutes value: {remaining_minutes}")
            
            logger.info(f"Legacy authorization succeeded for user: {username}")
            self.auth_success.emit(auth_data)
            # Update the account information
            self.refresh_account()
            return True
        except Exception as e:
            logger.error(f"Legacy callback error: {e}")
            return False
    
    def _fetch_user_profile(self, access_token: str):
        """Schedule a profile refresh after authorization."""
        self.refresh_account(access_token=access_token)
    
    def _get_base_url_and_token(self) -> Tuple[str, str]:
        """Getting the base URL and token from secure storage (with migration from legacy)"""
        base_url = get_api_base_url()
        token = self.get_access_token()  # Use get_access_token for the correct dev mode logic
        return base_url, token
    
    def _init_secure_oauth_client(self):
        """Lazy initialization of the secure OAuth client"""
        try:
            base_url, _ = self._get_base_url_and_token()
            client_id = os.environ.get('OAUTH_CLIENT_ID', 'h5u6xf9KN5HlsnxFFXCGV6dIBo8m84rhE19nFGJe')
            self.secure_oauth_client = create_secure_oauth_client(
                client_id=client_id,
                base_url=base_url,
                custom_scheme="screph"
            )
            logger.info("Secure OAuth client initialized successfully")
        except Exception as e:
            logger.error(f"Error initializing the secure OAuth client: {e}")
            self.secure_oauth_client = None
    
    def open_login_page(self):
        """Opening the authorization page with the secure OAuth flow"""
        if self._stopping:
            return
        self._invalidate_auth_operations()
        try:
            base_url, _ = self._get_base_url_and_token()
            client_id = os.environ.get('OAUTH_CLIENT_ID', 'h5u6xf9KN5HlsnxFFXCGV6dIBo8m84rhE19nFGJe')
            
            if self.use_secure_flow:
                # Use the secure flow with a custom URI scheme
                if not self.secure_oauth_client:
                    self._init_secure_oauth_client()
                
                if not self.secure_oauth_client:
                    logger.error("Failed to initialize the Secure OAuth client")
                    self.auth_error.emit(self.tr("Ошибка инициализации OAuth клиента"))
                    return
                
                # Persist PKCE before the browser can launch a new callback
                # process through the custom URI scheme.
                auth_url = self.secure_oauth_client.get_authorization_url()
                self._oauth_pending_context_store.save(
                    state=self.secure_oauth_client.state or "",
                    code_verifier=self.secure_oauth_client.code_verifier or "",
                )
                try:
                    self.secure_oauth_client.open_authorization_url(auth_url)
                except Exception:
                    self._oauth_pending_context_store.discard()
                    raise
                
                logger.info("Browser opened for secure authorization")
                logger.info(
                    "Redirect URI: %s",
                    self.secure_oauth_client.get_redirect_uri(),
                )
                
            else:
                # Legacy flow with a callback server
                if not self._callback_server or not self._callback_server.is_running():
                    logger.error("The callback server is not running")
                    self.auth_error.emit(self.tr("Callback сервер недоступен"))
                    return
                
                redirect_uri = self._callback_server.get_callback_url()
                
                self.oauth_client = create_oauth_client(
                    client_id=client_id,
                    base_url=base_url,
                    redirect_uri=redirect_uri,
                    use_modern=True
                )
                
                # Open the browser for authorization
                auth_url = self.oauth_client.open_browser_for_auth()
                
                logger.info(f"Browser opened for authorization: {auth_url[:100]}...")
                logger.info(f"Callback URL: {redirect_uri}")
            
        except Exception as e:
            error_msg = self.tr("Ошибка открытия страницы авторизации: {e}").format(e=e)
            logger.error(error_msg)
            self.auth_error.emit(error_msg)
    
    def _prepare_oauth_callback(self, callback_uri: str):
        if not self.secure_oauth_client:
            self._init_secure_oauth_client()
        client = self.secure_oauth_client
        if client is None:
            raise OAuthCallbackError("oauth_callback_failed")
        callback = parse_oauth_callback(callback_uri, redirect_uri=client.get_redirect_uri())
        context = self._oauth_pending_context_store.consume(expected_state=callback.state)
        operation = client.prepare_callback_exchange(
            callback, expected_state=context.state, code_verifier=context.code_verifier,
        )
        return operation, endpoint_origin(operation.token_endpoint)

    def handle_secure_oauth_callback(self, callback_uri: str) -> bool:
        """Complete only the captured login, with safe callback diagnostics."""
        if self._stopping:
            return False
        generation = self._auth_generation
        try:
            operation, issuer_origin = self._prepare_oauth_callback(callback_uri)
            result = operation()
            if generation != self._auth_generation or self._stopping:
                return False
            return self._on_oauth_callback_result(result, issuer_origin=issuer_origin)
        except Exception as exc:
            self._on_oauth_callback_failure(exc)
            return False

    def handle_secure_oauth_callback_async(
        self, callback_uri: str, *, refresh_profile_after_success: bool = True,
    ) -> bool:
        """Exchange a frozen attempt without blocking the Qt GUI thread."""
        if self._stopping:
            return False
        if self._has_current_worker("_oauth_callback_worker"):
            self._on_oauth_callback_failure(OAuthCallbackError("oauth_callback_failed"))
            return False
        try:
            operation, issuer_origin = self._prepare_oauth_callback(callback_uri)
        except Exception as exc:
            self._on_oauth_callback_failure(exc)
            return False
        try:
            return self._start_background_call(
                "_oauth_callback_worker", operation, "OAuth callback token exchange",
                partial(self._on_oauth_callback_result, issuer_origin=issuer_origin,
                        refresh_profile_after_success=refresh_profile_after_success),
                lambda _error: self._on_oauth_callback_failure(
                    OAuthCallbackError("oauth_token_exchange_failed")),
            )
        except Exception:
            self._on_oauth_callback_failure(OAuthCallbackError("oauth_callback_failed"))
            return False

    def _on_oauth_callback_result(
        self,
        result: object,
        *,
        issuer_origin: str,
        refresh_profile_after_success: bool = True,
    ) -> bool:
        if self._stopping:
            return False
        token_data = result if isinstance(result, dict) else {}
        access_token = str(token_data.get("access_token") or "").strip()
        if not access_token:
            self._on_oauth_callback_failure(OAuthCallbackError("oauth_token_exchange_failed"))
            return False
        refresh_token = token_data.get("refresh_token")
        if not self._save_tokens(
            access_token=access_token,
            refresh_token=refresh_token,
            origin=issuer_origin,
        ):
            self._on_oauth_callback_failure(OAuthCallbackError("oauth_callback_failed"))
            return False
        auth_data = {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": token_data.get("token_type", "Bearer"),
            "expires_in": token_data.get("expires_in"),
            "scope": token_data.get("scope"),
        }
        logger.info("Secure OAuth authorization succeeded")
        generation = self._auth_generation
        self.auth_success.emit(auth_data)
        self.oauth_callback_terminal.emit(True, "")
        if (refresh_profile_after_success and not self._stopping
                and generation == self._auth_generation):
            self.refresh_account(access_token=access_token)
        return True

    def _on_oauth_callback_failure(self, error: object) -> None:
        code = ("oauth_pending_" + error.code.value
                if isinstance(error, OAuthPendingContextError) else callback_error_code(error))
        logger.error("OAuth callback processing failed: code=%s", code)
        message = self.tr("Ошибка обработки авторизации: {e}").format(e=code)
        self.auth_error.emit(message)
        self.oauth_callback_terminal.emit(False, code)

    def refresh_account(self, *, access_token: Optional[str] = None) -> None:
        """Update account information without blocking the GUI thread."""
        if self._stopping:
            return
        if access_token is None and self._profile_refresh_backoff_remaining_s() > 0:
            logger.debug(
                "Account refresh skipped: backend backoff remains %.1fs",
                self._profile_refresh_backoff_remaining_s(),
            )
            return
        if self._has_current_worker("_profile_worker"):
            logger.debug("Account refresh skipped: previous request is still running")
            return
        try:
            base_url, stored_token = self._get_base_url_and_token()
            token = str(access_token or stored_token or "").strip()

            if not token:
                account_data = {
                    "logged_in": False,
                    "username": "",
                    "email": "",
                    "remaining_minutes": 0,
                    "status": "not_logged_in"
                }
                self._reset_profile_refresh_backoff()
                self._emit_account_updated(account_data)
                return

            tls_policy = resolve_auth_tls_policy(base_url)
            if tls_policy.insecure_loopback and not self._insecure_tls_notice_emitted:
                self._insecure_tls_notice_emitted = True
                warning = self.tr(
                    "Проверка TLS отключена только для локального auth endpoint: {url}"
                ).format(url=base_url)
                logger.warning(warning)
                self.auth_error.emit(warning)
            self._start_background_call(
                "_profile_worker",
                lambda: _request_account_profile(
                    base_url,
                    token,
                    tls_policy.verify_ssl,
                ),
                "account profile refresh",
                self._on_profile_result, self._on_profile_failure,
            )
        except Exception as e:
            self._on_profile_failure(f"{type(e).__name__}: {e}")

    def _on_profile_failure(self, error: str) -> None:
        if self._profile_failure_streak == 0:
            logger.error("Account refresh failed: %s", error)
        self._record_profile_access_failure(error)
        self._record_profile_refresh_failure()
        self._emit_account_updated({
            "logged_in": False,
            "username": "",
            "email": "",
            "remaining_minutes": 0,
            "status": "error",
            "error": error,
        })

    def _on_profile_result(self, result: object) -> None:
        if self._stopping:
            return
        if not isinstance(result, dict):
            self._on_profile_failure("Profile worker returned an invalid result")
            return
        kind = result.get("kind")
        if kind == "success":
            data = result.get("data")
            user_data = data.get("user", data) if isinstance(data, dict) else None
            if not isinstance(user_data, dict):
                self._on_profile_failure("Profile response contains no user object")
                return
            self._record_profile_access_success()
            self._reset_profile_refresh_backoff()
            account_data = {
                "logged_in": True,
                "username": user_data.get("username", ""),
                "email": user_data.get("email", ""),
                "remaining_minutes": data.get("total_minutes_remaining", 0),
                "status": "success",
            }
            self._emit_account_updated(account_data)
            logger.debug("Account updated: %s", account_data["username"])
            return
        if kind == "unauthorized":
            self._start_token_refresh()
            return
        detail = result.get("error") or f"HTTP {result.get('status', 'unknown')}"
        self._on_profile_failure(str(detail))
    
    def _start_token_refresh(self) -> None:
        if self._has_current_worker("_token_refresh_worker"):
            logger.debug("Token refresh skipped: previous request is still running")
            return
        refresh_token = self._load_refresh_token()
        client = None
        if self.use_secure_flow and self.secure_oauth_client:
            client = self.secure_oauth_client
        elif isinstance(self.oauth_client, ModernOAuthClient):
            client = self.oauth_client
        if not refresh_token or client is None:
            self._emit_invalid_token()
            return
        refresh_origin = (endpoint_origin(client.token_endpoint)
                          if hasattr(client, "token_endpoint") else getattr(client, "base_url", ""))
        if not self._token_origins.matches("refresh", refresh_token, refresh_origin):
            self._emit_invalid_token()
            return
        self._refresh_issuer_origin = refresh_origin
        self._start_background_call(
            "_token_refresh_worker",
            lambda: client.refresh_token(refresh_token),
            "OAuth token refresh",
            self._on_token_refresh_result, self._on_token_refresh_failure,
        )

    def _on_token_refresh_result(self, result: object) -> None:
        if self._stopping:
            return
        token_data = result if isinstance(result, dict) else {}
        access_token = str(token_data.get("access_token") or "")
        if not access_token:
            logger.error("OAuth token refresh returned no access token")
            self._emit_invalid_token()
            return
        if not self._save_tokens(
            access_token=access_token,
            refresh_token=token_data.get("refresh_token"),
            origin=getattr(self, "_refresh_issuer_origin", None),
        ):
            self._on_token_refresh_failure("SecureStorage rejected refreshed tokens")
            return
        logger.info("OAuth token refreshed")
        self.refresh_account(access_token=access_token)

    def _on_token_refresh_failure(self, error: str) -> None:
        logger.error("OAuth token refresh failed: %s", error)
        self.auth_error.emit(self.tr("Не удалось обновить токен авторизации: {error}").format(error=error))
        self._emit_invalid_token()

    def _emit_invalid_token(self) -> None:
        self._reset_profile_refresh_backoff()
        self._emit_account_updated({
            "logged_in": False,
            "username": "",
            "email": "",
            "remaining_minutes": 0,
            "status": "token_invalid",
        })

    def _emit_account_updated(self, account_data: Dict[str, Any]) -> None:
        key = self._account_update_dedupe_key(account_data)
        if self._last_account_update_key == key:
            logger.debug(
                "Duplicate account_updated suppressed: status=%s",
                account_data.get("status"),
            )
            return
        self._last_account_update_key = key
        self.account_updated.emit(dict(account_data))

    def _account_update_dedupe_key(self, account_data: Dict[str, Any]) -> tuple[tuple[str, object], ...]:
        normalized = dict(account_data)
        if normalized.get("status") == "error" and "error" in normalized:
            normalized["error"] = self._canonical_account_error(normalized.get("error"))
        return tuple(sorted(normalized.items()))

    def _canonical_account_error(self, error: object) -> str:
        text = str(error or "").strip()
        if text.startswith("HTTP "):
            return text
        if ":" in text:
            return text.split(":", 1)[0].strip()
        return text

    def _profile_refresh_backoff_remaining_s(self) -> float:
        return max(0.0, self._profile_backoff_until_monotonic - time.monotonic())

    def _record_profile_access_success(self) -> None:
        self._profile_access_success_count += 1

    def _record_profile_access_failure(self, error: str) -> None:
        self._profile_access_failure_count += 1
        self._profile_access_last_error = str(error or "").strip()

    def _record_profile_refresh_failure(self) -> None:
        self._profile_failure_streak += 1
        index = min(self._profile_failure_streak - 1, len(_PROFILE_REFRESH_BACKOFF_DELAYS_S) - 1)
        delay_s = _PROFILE_REFRESH_BACKOFF_DELAYS_S[index]
        self._profile_backoff_until_monotonic = time.monotonic() + delay_s
        logger.debug(
            "Account refresh backoff enabled for %.0fs after %d consecutive failure(s)",
            delay_s,
            self._profile_failure_streak,
        )

    def _reset_profile_refresh_backoff(self) -> None:
        if self._profile_failure_streak or self._profile_backoff_until_monotonic:
            logger.debug("Account refresh backoff reset")
        self._profile_failure_streak = 0
        self._profile_backoff_until_monotonic = 0.0

    def _log_profile_access_summary_on_shutdown(self) -> None:
        if self._profile_access_summary_logged:
            return
        self._profile_access_summary_logged = True
        if self._profile_access_failure_count <= 0:
            return
        logger.warning(
            "Account backend access warning at shutdown: failed_attempts=%d "
            "successful_attempts=%d consecutive_failures=%d last_error=%s",
            self._profile_access_failure_count,
            self._profile_access_success_count,
            self._profile_failure_streak,
            self._profile_access_last_error or "-",
        )
    
    def logout(self):
        """Sign out with clearing of all data"""
        self._invalidate_auth_operations()
        self._current_auth_data.clear()
        self.simple_web_auth.logout()
        try:
            # Clear credentials before optional client cleanup can fail.
            self._clear_tokens()
            self._oauth_pending_context_store.discard()
            # Clear the OAuth client
            if self.oauth_client:
                self.oauth_client.cleanup()
                self.oauth_client = None
            if self.secure_oauth_client:
                self.secure_oauth_client.cleanup()
                self.secure_oauth_client = None
            
            # Clear the profile
            settings_to_clear = [
                "user_profile.username",
                "user_profile.email",
                "user_profile.remaining_minutes"
            ]
            for setting in settings_to_clear:
                self.settings_manager.set_setting(setting, "")
            
            self.settings_manager.set_setting("user_profile.remaining_minutes", 0)
            
            # Update the state
            account_data = {
                "logged_in": False,
                "username": "",
                "email": "",
                "remaining_minutes": 0,
                "status": "logged_out"
            }
            self._reset_profile_refresh_backoff()
            self._emit_account_updated(account_data)
            
            logger.info("The user signed out")
            
        except Exception as e:
            logger.error(f"Sign-out error: {e}")
            self.auth_error.emit(self.tr("Ошибка выхода: {e}").format(e=e))
    
    def is_logged_in(self) -> bool:
        """Checking user authorization"""
        import os

        # In development mode check the real token
        if os.environ.get('SCREPH_MODE') == 'development':
            real_token = self._load_access_token()
            if real_token:
                return True

            # There is no real token, check the dev user token
            if os.environ.get('SCREPH_DEV_USER_TOKEN'):
                return True

        _, token = self._get_base_url_and_token()
        return bool(token.strip())
    
    def get_access_token(self) -> str:
        """Returns the current access token from secure storage."""
        import os

        # In development mode first check the real token from secure storage
        if os.environ.get('SCREPH_MODE') == 'development':
            real_token = self._load_access_token()
            if real_token:
                # logger.info("Using real token from secure storage in dev mode")
                return real_token

            # There is no real token, check the dev user token
            dev_user_token = os.environ.get('SCREPH_DEV_USER_TOKEN')
            if dev_user_token:
                logger.info("Using development user token from environment")
                return dev_user_token

        return self._load_access_token()

    def get_access_token_for_origin(self, origin: str) -> str:
        """Return only an access token with verified issuance for this origin."""
        expected = normalize_origin(origin)
        bound_origin = self._token_origins.origin_for("access")
        if bound_origin not in (expected, None):
            return ""
        if bound_origin is None and expected != "https://127.0.0.1:8000":
            return ""
        token = self._load_access_token()
        if token and bound_origin == expected and self._token_origins.matches("access", token, expected):
            return token
        if (not token and expected == "https://127.0.0.1:8000"
                and normalize_origin(get_api_base_url()) == expected):
            return str(os.environ.get("SCREPH_DEV_USER_TOKEN") or "") if os.environ.get("SCREPH_MODE") == "development" else ""
        return ""
    
    def get_user_info(self) -> Dict[str, Any]:
        """Getting user information from the settings"""
        # Always return data from the settings, regardless of the mode
        return {
            "username": self.settings_manager.get_setting("user_profile.username", ""),
            "email": self.settings_manager.get_setting("user_profile.email", ""),
            "remaining_minutes": self.settings_manager.get_setting("user_profile.remaining_minutes", 0)
        }
    
    def get_callback_url(self) -> str:
        """Getting the callback server URL"""
        if self._callback_server:
            return self._callback_server.get_callback_url()
        return "http://127.0.0.1:8765/auth/callback"
    
    def stop(self):
        """Stopping the authentication manager"""
        try:
            self._stopping = True
            self._log_profile_access_summary_on_shutdown()
            # Safely stop the timers (they may already have been deleted by this moment)
            try:
                if hasattr(self, "refresh_timer") and self.refresh_timer:
                    try:
                        if self.refresh_timer.isActive():
                            self.refresh_timer.stop()
                    except Exception:
                        pass
            except Exception:
                pass

            try:
                if hasattr(self, "_device_poll_timer") and self._device_poll_timer:
                    try:
                        if self._device_poll_timer.isActive():
                            self._device_poll_timer.stop()
                    except Exception:
                        pass
            except Exception:
                pass

            # Clear the polling state
            try:
                if hasattr(self, "_device_poll_state") and isinstance(self._device_poll_state, dict):
                    self._device_poll_state.clear()
            except Exception:
                pass
            
            # Clear the OAuth clients
            if self.oauth_client:
                try:
                    self.oauth_client.cleanup()
                finally:
                    self.oauth_client = None
            
            if self.secure_oauth_client:
                try:
                    self.secure_oauth_client.cleanup()
                finally:
                    self.secure_oauth_client = None
            
            # Stop the callback server
            if self._callback_server:
                try:
                    self._callback_server.stop()
                finally:
                    self._callback_server = None
            
            logger.info("Authentication manager stopped")
            
        except Exception as e:
            logger.error(f"Error stopping the authentication manager: {e}")
    
    def __del__(self):
        """Destructor for automatic cleanup"""
        self.stop()
    
    # Simple web authentication methods
    
    def open_simple_auth_page(self) -> bool:
        """Opens a simple authentication page in the browser

        Returns:
            True if the browser was opened successfully
        """
        try:
            callback_url = "screph://auth/simple"
            return self.simple_web_auth.open_auth_page(callback_url)
        except Exception as e:
            logger.error(f"Error opening simple authentication: {e}")
            self.auth_error.emit(self.tr("Ошибка открытия браузера: {e}").format(e=e))
            return False
    
    def handle_simple_auth_callback(self, callback_data: str) -> bool:
        """Handles the callback from simple web authentication

        Args:
            callback_data: Data from the callback URL

        Returns:
            True if authentication succeeded
        """
        try:
            if self.simple_web_auth.handle_callback(callback_data):
                # Update the session data
                self._current_auth_data = {
                    'access_token': self.simple_web_auth.get_token(),
                    'user_info': self.simple_web_auth.get_user_info(),
                    'auth_type': 'simple_web'
                }
                
                # Save the token securely
                if self.simple_web_auth.get_token():
                    if not self._save_tokens(
                        access_token=self.simple_web_auth.get_token(), origin=self.simple_web_auth.base_url
                    ):
                        raise RuntimeError(QCoreApplication.translate(
                            "AccountMessages",
                            "Не удалось сохранить auth token",
                        ))
                
                # Notify about successful authentication
                self.auth_success.emit(self._current_auth_data)
                self._reset_profile_refresh_backoff()
                self._emit_account_updated(self._current_auth_data.get('user_info', {}))
                
                logger.info("Simple web authentication succeeded")
                return True
            else:
                self.auth_error.emit(self.tr("Ошибка обработки callback"))
                return False
                
        except Exception as e:
            logger.error(f"Error handling the simple callback: {e}")
            self.auth_error.emit(self.tr("Ошибка аутентификации: {e}").format(e=e))
            return False
    
    def authenticate_simple_direct(self, username: str, password: str) -> bool:
        """Direct authentication through the API without a browser

        Args:
            username: User name
            password: Password

        Returns:
            True if authentication succeeded
        """
        try:
            if self.simple_web_auth.authenticate_direct(username, password):
                # Update the session data
                self._current_auth_data = {
                    'access_token': self.simple_web_auth.get_token(),
                    'user_info': self.simple_web_auth.get_user_info(),
                    'auth_type': 'simple_direct'
                }
                
                # Save the token securely
                if self.simple_web_auth.get_token():
                    if not self._save_tokens(
                        access_token=self.simple_web_auth.get_token(), origin=self.simple_web_auth.base_url
                    ):
                        raise RuntimeError(QCoreApplication.translate(
                            "AccountMessages",
                            "Не удалось сохранить auth token",
                        ))
                
                # Notify about successful authentication
                self.auth_success.emit(self._current_auth_data)
                self._reset_profile_refresh_backoff()
                self._emit_account_updated(self._current_auth_data.get('user_info', {}))
                
                logger.info("Direct simple authentication succeeded")
                return True
            else:
                self.auth_error.emit(self.tr("Неверные учетные данные"))
                return False
                
        except Exception as e:
            logger.error(f"Direct authentication error: {e}")
            self.auth_error.emit(self.tr("Ошибка аутентификации: {e}").format(e=e))
            return False


    def login_with_device_flow(self, scope: str = "profile support diagnostics") -> None:
        """Start RFC 8628 without doing network I/O in the GUI thread."""
        if self._stopping:
            return
        try:
            if self._has_current_worker("_device_start_worker"):
                logger.warning("Device authorization start ignored: request already running")
                return
            self._invalidate_auth_operations()

            base_url, _ = self._get_base_url_and_token()
            client_id = os.environ.get('OAUTH_CLIENT_ID', 'h5u6xf9KN5HlsnxFFXCGV6dIBo8m84rhE19nFGJe')

            tls_policy = resolve_auth_tls_policy(base_url)
            if tls_policy.insecure_loopback and not self._insecure_tls_notice_emitted:
                self._insecure_tls_notice_emitted = True
                warning = self.tr(
                    "Проверка TLS отключена только для локального auth endpoint: {url}"
                ).format(url=base_url)
                logger.warning(warning)
                self.auth_error.emit(warning)
            client = DeviceAuthClient(
                base_url=base_url,
                client_id=client_id,
                verify=tls_policy.verify_ssl,
            )
            self._start_background_call(
                "_device_start_worker",
                lambda: (client, client.start_device_authorization(scope=scope or "")),
                "device authorization start",
                self._on_device_start_result, self._on_device_start_failure,
            )
        except Exception as e:
            logger.error(f"Error starting Device Flow: {e}")
            self.auth_error.emit(self.tr("Не удалось запустить вход через устройство: {e}").format(e=e))

    def _on_device_start_failure(self, error: str) -> None:
        logger.error("Device authorization start failed: %s", error)
        self.auth_error.emit(
            self.tr("Не удалось запустить вход через устройство: {error}").format(error=error)
        )

    def _on_device_start_result(self, result: object) -> None:
        if self._stopping:
            return
        if not isinstance(result, tuple) or len(result) != 2 or not isinstance(result[1], dict):
            self._on_device_start_failure(QCoreApplication.translate(
                "AccountMessages",
                "Сервер вернул некорректный ответ",
            ))
            return
        client, data = result
        device_code = data.get("device_code")
        if not device_code:
            self._on_device_start_failure(QCoreApplication.translate(
                "AccountMessages",
                "device_code не получен от сервера",
            ))
            return
        self.device_auth_client = client
        interval = data.get("interval")
        if isinstance(interval, int) and interval > 0:
            self._device_poll_timer.setInterval(interval * 1000)
        else:
            self._device_poll_timer.setInterval(self._default_poll_interval * 1000)
        self._device_poll_state.update({
            "pending": True,
            "device_code": device_code,
            "user_code": data.get("user_code"),
            "expires_in": data.get("expires_in"),
            "scope": data.get("scope"),
        })
        payload = {
            "user_code": data.get("user_code"),
            "verification_uri": data.get("verification_uri"),
            "verification_uri_complete": data.get("verification_uri_complete"),
            "expires_in": data.get("expires_in"),
            "interval": interval or self._default_poll_interval,
        }
        self.device_flow_started.emit(payload)
        open_url = payload["verification_uri_complete"] or payload["verification_uri"]
        if open_url:
            QDesktopServices.openUrl(QUrl(open_url))
        else:
            logger.error("Device authorization response has no verification URI")
            self.auth_error.emit(self.tr("Сервер не вернул ссылку подтверждения авторизации"))
        self._device_poll_timer.start()
        logger.info("Device Authorization Flow started; token polling enabled")


    def _device_poll_tick(self) -> None:
        """Schedule one device-token poll outside the GUI thread."""
        try:
            if not getattr(self, "device_auth_client", None) or not self._device_poll_state.get("pending"):
                self._device_poll_timer.stop()
                return
            if self._has_current_worker("_device_poll_worker"):
                logger.warning("Device token poll skipped: previous request is still running")
                return
            client = self.device_auth_client
            self._start_background_call(
                "_device_poll_worker", client.poll_token, "device token poll",
                self._on_device_poll_result, self._on_device_poll_failure,
            )
        except Exception as e:
            self._on_device_poll_failure(f"{type(e).__name__}: {e}")

    def _on_device_poll_failure(self, error: str) -> None:
        self._device_poll_timer.stop()
        self._device_poll_state.clear()
        logger.error("Device token poll failed: %s", error)
        self.auth_error.emit(
            self.tr("Ошибка опроса авторизации устройства: {error}").format(error=error)
        )

    def _on_device_poll_result(self, result: object) -> None:
        if self._stopping:
            return
        if not isinstance(result, dict):
            self._on_device_poll_failure(QCoreApplication.translate(
                "AccountMessages",
                "Сервер вернул некорректный ответ",
            ))
            return
        access_token = result.get("access_token")
        if access_token:
            refresh_token = result.get("refresh_token")
            if not self._save_tokens(
                access_token=access_token,
                refresh_token=refresh_token,
                origin=self.device_auth_client.base_url,
            ):
                self._on_device_poll_failure("SecureStorage rejected device token")
                return
            self._device_poll_timer.stop()
            self._device_poll_state.clear()
            self.auth_success.emit({
                "access_token": access_token,
                "refresh_token": refresh_token or "",
                "token_type": result.get("token_type", "Bearer"),
                "expires_in": result.get("expires_in"),
            })
            self.refresh_account(access_token=str(access_token))
            return
        status = result.get("error") or result.get("status")
        if status in (None, "authorization_pending"):
            return
        if status == "slow_down":
            current_sec = max(1, int(self._device_poll_timer.interval() / 1000))
            new_sec = min(current_sec + 5, self._max_poll_interval)
            self._device_poll_timer.setInterval(new_sec * 1000)
            return
        if status in ("access_denied", "expired_token"):
            self._device_poll_timer.stop()
            self._device_poll_state.clear()
            self.auth_error.emit(self.tr("Авторизация отклонена или истекла"))
            return
        self._on_device_poll_failure(
            self.tr("Неизвестный ответ сервера: {status}").format(status=status)
        )

# Alias for backward compatibility
AuthManager = ModernAuthManager
