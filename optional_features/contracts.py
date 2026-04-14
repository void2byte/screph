"""Contracts for optional Screph features."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class AuthManagerContract(Protocol):
    def get_access_token(self) -> str: ...

    def handle_secure_oauth_callback(self, callback_uri: str) -> bool: ...

    def get_callback_url(self) -> str: ...

    def refresh_account(self) -> dict[str, Any]: ...

    def login_with_device_flow(self, scope: str = "") -> None: ...

    def logout(self) -> None: ...

    def stop(self) -> None: ...

    def is_logged_in(self) -> bool: ...

    def get_user_info(self) -> dict[str, Any]: ...


@runtime_checkable
class AccountWidgetContract(Protocol):
    auth_manager: AuthManagerContract

    def cleanup(self) -> None: ...


@runtime_checkable
class MonetizationServiceContract(Protocol):
    def is_monetization_enabled(self) -> bool: ...

    def get_current_balance(self) -> int: ...

    def consume_minutes(self, minutes: int) -> bool: ...


@runtime_checkable
class BalanceWidgetContract(Protocol):
    def update_balance(self, balance: int) -> None: ...


@runtime_checkable
class MonetizationTabContract(Protocol):
    def retranslate_ui(self) -> None: ...


@runtime_checkable
class CodegenBackendContract(Protocol):
    mode: str
    display_name: str

    def is_enabled(self) -> bool: ...

    def open(self, workspace: Any = None) -> bool: ...

    def send_context(
        self,
        workspace: Any,
        project_json_path: Any,
        guide_path: Any,
    ) -> Any: ...


@runtime_checkable
class ProAgentClientContract(Protocol):
    def invoke(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...
