"""Contracts for optional Screph features."""

from __future__ import annotations

from typing import Any, Iterable, Protocol, runtime_checkable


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
        *, project_file_policy: dict | None = None,
    ) -> Any: ...

    def send_generation_request(
        self,
        workspace: Any,
        project_json_path: Any,
        guide_path: Any,
        *,
        delivery_resources: Iterable[Any] = (),
        objective: str | None = None,
        auto_generate: bool = True,
        coding_scope: Any = None,
        project_file_policy: dict | None = None,
    ) -> Any: ...


@runtime_checkable
class ProAgentClientContract(Protocol):
    def invoke(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...
