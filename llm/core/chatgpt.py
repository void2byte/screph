"""ChatGPT account connection, with Codex-owned OS credential storage."""

from __future__ import annotations

import atexit
import math
import threading
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlparse

from runtime.agent_hosts.codex.rpc import CodexRpcClient
from .errors import LLMAuthError, LLMCancelledError, LLMError
from .chatgpt_usage import ChatGPTCreditUsage, parse_credit_usage
from .codex_account_client import CodexAccountClient, llm_error
from runtime.agent_hosts.codex.errors import CodexError

CHATGPT_PROFILE_ID = "chatgpt_account"
CHATGPT_KIND = "chatgpt"
CHATGPT_ROLES = frozenset({"agent", "codegen", "test", "cv", "semantic_selection", "model_training"})


@dataclass(frozen=True)
class ChatGPTModel:
    id: str
    label: str
    modalities: tuple[str, ...]
    default: bool = False
    reasoning_efforts: tuple[str, ...] = ()  # empty: Codex did not tell
    default_effort: str = ""


def account_models_for_role(state: ChatGPTState, role: str) -> tuple[ChatGPTModel, ...]:
    """Apply the account's declared input capabilities to a local snapshot."""
    if not state.authenticated or role not in CHATGPT_ROLES:
        return ()
    return tuple(
        model for model in state.models
        if "text" in model.modalities and (role != "cv" or "image" in model.modalities)
    )


@dataclass(frozen=True)
class ChatGPTLimit:
    name: str
    used_percent: float
    window_minutes: int
    resets_at: int | None


@dataclass(frozen=True)
class ChatGPTState:
    status: str = "unchecked"
    email: str = ""
    plan: str = ""
    models: tuple[ChatGPTModel, ...] = ()
    limits: tuple[ChatGPTLimit, ...] = ()
    ordinary_usage_allowed: bool | None = None
    credit_usage: ChatGPTCreditUsage = ChatGPTCreditUsage()
    login_id: str = ""
    login_url: str = ""
    user_code: str = ""
    error_code: str = ""
    limits_error: str = ""
    refresh_needed: bool = False
    revision: int = 0

    @property
    def authenticated(self) -> bool:
        return self.status == "ready"

    @property
    def ordinary_usage_available(self) -> bool:
        return self.authenticated and self.ordinary_usage_allowed is True

    @property
    def credit_usage_available(self) -> bool:
        return self.authenticated and self.credit_usage.available

    @property
    def usage_available(self) -> bool:
        return self.ordinary_usage_available or self.credit_usage_available

    @property
    def usage_source(self) -> str:
        if self.ordinary_usage_available:
            return "included"
        return "credits" if self.credit_usage_available else "unavailable"


class ChatGPTAccountService:
    def __init__(self, *, home: Path, executable: str = "", client_factory=CodexRpcClient,
                 runtime_error: str = "", inherit_user_config: bool = False) -> None:
        self.home = home.resolve()
        self.executable = executable
        self.runtime_error = runtime_error
        self.inherit_user_config = inherit_user_config
        self._factory = client_factory
        self._client: CodexAccountClient | None = None
        self._lock = threading.RLock()
        self._client_lock = threading.Lock()
        self._operations = threading.Lock()
        self._state = ChatGPTState()
        self._login_starting = False
        self._early_login_result: dict | None = None
        self._runtime_users = 0

    @contextmanager
    def use_runtime(self):
        with self._client_lock:
            self._runtime_users += 1
        try:
            yield
        finally:
            with self._client_lock:
                self._runtime_users -= 1

    @property
    def snapshot(self) -> ChatGPTState:
        with self._lock:
            return self._state

    def _update(self, **changes) -> ChatGPTState:
        with self._lock:
            self._state = replace(self._state, revision=self._state.revision + 1, **changes)
            return self._state

    def _connect(self, role, *, cancelled=None) -> CodexAccountClient:
        from runtime.agent_hosts.codex.service import connect

        if self.runtime_error:
            raise LLMError("Select or install Codex in runtime settings.", code=self.runtime_error)
        try:
            return CodexAccountClient(connect(executable=self.executable, home=self.home,
                role=role, client_factory=self._factory, cancelled=cancelled,
                inherit_user_config=self.inherit_user_config))
        except CodexError as exc:
            raise llm_error(exc) from exc

    def client(self, *, cancelled=None) -> CodexAccountClient:
        with self._client_lock:
            if self._client is not None and self._client.running:
                return self._client
            if self._client is not None:
                self._client.close()
            client = self._connect("account", cancelled=cancelled)
            client.observe(self._notification)
            self._client = client
            return client

    @contextmanager
    def conversation(self, *, cancelled=None):
        client = self._connect("inference", cancelled=cancelled)
        try:
            yield client
        finally:
            if not client.close():
                self._update(error_code="stop_unconfirmed", refresh_needed=True)

    @contextmanager
    def _operation(self, cancelled):
        while not self._operations.acquire(timeout=0.1):
            if cancelled and cancelled():
                raise LLMCancelledError()
        try:
            if cancelled and cancelled():
                raise LLMCancelledError()
            yield
        finally:
            self._operations.release()

    def refresh(self, *, cancelled=None) -> ChatGPTState:
        with self._operation(cancelled):
            try:
                client = self.client(cancelled=cancelled)
                account = client.request("account/read", {"refreshToken": False}, cancelled=cancelled).get("account")
                if not isinstance(account, dict) or account.get("type") != "chatgpt":
                    return self._update(status="login_pending" if self.snapshot.login_id else "signed_out",
                                        email="", plan="", models=(), limits=(),
                                        refresh_needed=False, error_code="", limits_error="")
                models = []
                cursor = None
                seen_cursors = set()
                for _ in range(20):
                    page = client.request("model/list", {"cursor": cursor, "limit": 100}, cancelled=cancelled)
                    rows = page.get("data")
                    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                        raise LLMError("Invalid Codex model catalog.", code="protocol_error")
                    for row in rows:
                        if row.get("hidden"):
                            continue
                        model_id = row.get("model")
                        if not isinstance(model_id, str) or not model_id:
                            raise LLMError("Invalid Codex model catalog.", code="protocol_error")
                        models.append(ChatGPTModel(model_id, str(row.get("displayName") or model_id),
                                                   tuple(row.get("inputModalities") or ()),
                                                   bool(row.get("isDefault")),
                                                   _reasoning_efforts(row.get("supportedReasoningEfforts")),
                                                   str(row.get("defaultReasoningEffort") or "")))
                    cursor = page.get("nextCursor")
                    if not cursor:
                        break
                    if not isinstance(cursor, str) or cursor in seen_cursors:
                        raise LLMError("Invalid Codex model pagination.", code="protocol_error")
                    seen_cursors.add(cursor)
                else:
                    raise LLMError("Codex model catalog is too large.", code="protocol_error")
                limits: tuple[ChatGPTLimit, ...] = ()
                limits_error = ""
                ordinary_usage_allowed = None
                credit_usage = ChatGPTCreditUsage()
                try:
                    limit_payload = client.request("account/rateLimits/read", cancelled=cancelled)
                    limits = _parse_limits(limit_payload)
                    ordinary_usage_allowed = _parse_ordinary_usage(limit_payload)
                    credit_usage = parse_credit_usage(limit_payload)
                except LLMError as exc:
                    if exc.code == "cancelled":
                        raise
                    limits_error = exc.code
                return self._update(status="ready", email=str(account.get("email") or ""),
                                    plan=str(account.get("planType") or ""), models=tuple(models), limits=limits,
                                    ordinary_usage_allowed=ordinary_usage_allowed,
                                    credit_usage=credit_usage,
                                    login_id="", login_url="", user_code="", error_code="",
                                    limits_error=limits_error, refresh_needed=False)
            except LLMError as exc:
                self._update(status="error", email="", plan="", models=(), limits=(),
                             error_code=exc.code, refresh_needed=False)
                raise

    def start_login(self, *, device: bool = False, cancelled=None) -> ChatGPTState:
        with self._operation(cancelled):
            if self.snapshot.login_id:
                raise LLMError("A ChatGPT login is already pending.", code="login_pending")
            with self._lock:
                self._login_starting = True
                self._early_login_result = None
            try:
                response = self.client(cancelled=cancelled).request("account/login/start", {
                    "type": "chatgptDeviceCode" if device else "chatgpt",
                }, cancelled=cancelled)
            except BaseException:
                with self._lock:
                    self._login_starting = False
                # A timed-out start may still have created a login callback.
                self.close()
                raise
            url = str(response.get("verificationUrl" if device else "authUrl") or "")
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.hostname not in {"auth.openai.com", "chatgpt.com"}:
                self.close()
                raise LLMError("Invalid ChatGPT login URL.", code="protocol_error")
            login_id = response.get("loginId")
            if not isinstance(login_id, str) or not login_id:
                self.close()
                raise LLMError("Missing ChatGPT login identity.", code="protocol_error")
            with self._lock:
                self._update(status="login_pending", login_id=login_id, login_url=url,
                             user_code=str(response.get("userCode") or ""), models=(), limits=(),
                             error_code="", refresh_needed=False)
                self._login_starting = False
                early_result, self._early_login_result = self._early_login_result, None
                if early_result is not None:
                    self._notification("account/login/completed", early_result)
                return self.snapshot

    def cancel_login(self, *, cancelled=None) -> ChatGPTState:
        with self._operation(cancelled):
            login_id = self.snapshot.login_id
            if login_id:
                self.client().request("account/login/cancel", {"loginId": login_id}, cancelled=cancelled)
            return self._update(status="signed_out", login_id="", login_url="", user_code="",
                                refresh_needed=False, error_code="")

    def logout(self, *, cancelled=None) -> ChatGPTState:
        with self._operation(cancelled):
            self.client().request("account/logout", cancelled=cancelled)
            return self._update(status="signed_out", email="", plan="", models=(), limits=(),
                                login_id="", login_url="", user_code="", refresh_needed=False, error_code="")

    def require_account(self, *, cancelled=None) -> ChatGPTState:
        state = self.refresh(cancelled=cancelled)
        if not state.authenticated:
            raise LLMAuthError("Sign in to ChatGPT in Model connections.")
        return state

    def _notification(self, method: str, params: dict) -> None:
        if method == "account/login/completed":
            with self._lock:
                if self._login_starting:
                    self._early_login_result = params
                    return
            if params.get("loginId") != self.snapshot.login_id:
                return
            self._update(status="unchecked" if params.get("success") else "error",
                         refresh_needed=bool(params.get("success")), login_id="", login_url="", user_code="",
                         error_code="" if params.get("success") else "login_failed")
        elif method == "account/updated":
            self._update(status="unchecked", email="", plan="", models=(), limits=(), refresh_needed=True,
                         ordinary_usage_allowed=None, credit_usage=ChatGPTCreditUsage())
        elif method == "account/rateLimits/updated":
            ordinary = _parse_ordinary_usage(params)
            self._update(limits=_parse_limits(params), limits_error="",
                         ordinary_usage_allowed=self.snapshot.ordinary_usage_allowed if ordinary is None else ordinary,
                         credit_usage=parse_credit_usage(params, previous=self.snapshot.credit_usage),
                         refresh_needed=True)
        elif method == "screph/disconnected":
            self._update(status="error", models=(), limits=(), login_id="", login_url="", user_code="",
                         error_code=params.get("code", "runtime_disconnected"), refresh_needed=False)

    def close(self) -> None:
        # Do not hold the state lock while joining the reader/observer thread.
        with self._client_lock:
            client, self._client = self._client, None
            if client is not None:
                client.close()
        with self._lock:
            self._login_starting = False
            self._early_login_result = None


def _reasoning_efforts(rows) -> tuple[str, ...]:
    if rows is None:
        return ()
    if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("reasoningEffort"), str) for row in rows):
        raise LLMError("Invalid Codex model catalog.", code="protocol_error")
    return tuple(row["reasoningEffort"] for row in rows)


def _parse_ordinary_usage(payload: dict) -> bool | None:
    value = payload.get("ordinaryUsageAllowed")
    if value is not None and type(value) is not bool:
        raise LLMError("Invalid Codex ordinary usage permission.", code="protocol_error")
    return value


def _parse_limits(payload: dict) -> tuple[ChatGPTLimit, ...]:
    buckets = payload.get("rateLimitsByLimitId")
    if isinstance(buckets, dict):
        snapshots = list(buckets.values())
    else:
        # Notifications carry one bucket even on the current protocol.
        snapshots = [payload.get("rateLimits") or {}]
    result = []
    for bucket in snapshots:
        if not isinstance(bucket, dict):
            raise LLMError("Invalid Codex rate limit bucket.", code="protocol_error")
        for period in ("primary", "secondary"):
            window = bucket.get(period)
            if not isinstance(window, dict):
                continue
            percent = window.get("usedPercent")
            minutes = window.get("windowDurationMins")
            resets_at = window.get("resetsAt")
            if (not isinstance(percent, (int, float)) or not math.isfinite(percent) or percent < 0
                    or (minutes is not None and (not isinstance(minutes, int) or minutes < 0))
                    or (resets_at is not None and (not isinstance(resets_at, int) or not 0 <= resets_at <= 253402300799))):
                raise LLMError("Invalid Codex rate limit window.", code="protocol_error")
            result.append(ChatGPTLimit(str(bucket.get("limitName") or bucket.get("limitId") or "Codex"),
                                       float(percent), minutes or 0, resets_at))
    return tuple(result)


_services: dict[tuple[str, str, bool], ChatGPTAccountService] = {}
_services_lock = threading.Lock()


def get_chatgpt_service(settings_manager) -> ChatGPTAccountService:
    from runtime.dependencies.codex import selected_executable, CodexRuntimeError
    from runtime.agent_hosts.codex.account_profile import selected_account_profile
    profile = selected_account_profile(settings_manager)
    home = profile.home
    error = ""
    try:
        executable = str(selected_executable(settings_manager))
    except CodexRuntimeError as exc:
        executable, error = "", exc.code
    key = (str(home.resolve()), executable + ":" + error, profile.inherit_user_config)
    with _services_lock:
        if key not in _services:
            _services[key] = ChatGPTAccountService(home=home, executable=executable, runtime_error=error,
                                                  inherit_user_config=profile.inherit_user_config)
        return _services[key]


def release_idle_chatgpt_runtimes() -> None:
    """Release idle account processes; never interrupt inference or a pending login."""
    from runtime.dependencies.codex import CodexRuntimeError
    with _services_lock:
        services = tuple(_services.values())
    for service in services:
        if not service._operations.acquire(blocking=False):
            raise CodexRuntimeError("Finish the current ChatGPT operation first.", "runtime_busy")
        try:
            with service._client_lock:
                client = service._client
                if service._runtime_users or service.snapshot.login_id or (client is not None and client.in_use):
                    raise CodexRuntimeError("Finish the current ChatGPT operation first.", "runtime_busy")
                if client is not None:
                    client.close()
                    service._client = None
            service._update(status="unchecked", email="", plan="", models=(), limits=(),
                            error_code="", refresh_needed=False)
        finally:
            service._operations.release()


def close_chatgpt_services() -> None:
    with _services_lock:
        services = tuple(_services.values())
        _services.clear()
    for service in services:
        service.close()


atexit.register(close_chatgpt_services)
