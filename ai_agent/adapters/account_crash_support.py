"""Agent adapters for updates, local diagnostics and in-app docs."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner, file_scope

logger = logging.getLogger(__name__)

ACCOUNT_EXPLAIN_STATE_ACTION = "account.explain_state"
ACCOUNT_EXPLAIN_AUTH_ERROR_ACTION = "account.explain_auth_error"
ACCOUNT_OPEN_PAGE_ACTION = "account.open_page"
UPDATES_EXPLAIN_CHECK_RESULT_ACTION = "updates.explain_check_result"
UPDATES_OPEN_SETTINGS_ACTION = "updates.open_settings"
CRASH_EXPLAIN_LATEST_REPORT_ACTION = "crash.explain_latest_report"
CRASH_OPEN_REPORT_FOLDER_ACTION = "crash.open_report_folder"
SUPPORT_PREPARE_DIAGNOSTICS_BUNDLE_ACTION = "support.prepare_diagnostics_bundle"
SUPPORT_EXPLAIN_LOCAL_BUNDLE_REQUIREMENTS_ACTION = (
    "support.explain_local_bundle_requirements"
)
SUPPORT_OPEN_CHAT_ACTION = "support.open_chat"
SUPPORT_OPEN_WITH_BUNDLE_CONTEXT_ACTION = "support.open_with_bundle_context"
I18N_EXPLAIN_LANGUAGE_STATE_ACTION = "i18n.explain_language_state"
I18N_EXPLAIN_UNTRANSLATED_TEXT_ACTION = "i18n.explain_untranslated_text"
DOCS_EXPLAIN_CURRENT_PAGE_ACTION = "docs.explain_current_page"
DOCS_SUMMARIZE_PAGE_ACTION = "docs.summarize_page"
DOCS_SEARCH_ACTION = "docs.search"
DOCS_OPEN_PAGE_ACTION = "docs.open_page"
SETTINGS_OPEN_LANGUAGE_PAGE_ACTION = "settings.open_language_page"
I18N_DOCS_OPEN_DOC_ACTION = "i18n_docs.open_doc"


class UpdatesAgentAdapter(PlatformActionPreviewOwner):
    key = "updates"
    competence = "updates"

    def __init__(self, *, settings_manager: Any, host_main_window: Any | None = None):
        self._init_action_previews()
        self.settings_manager = settings_manager
        self.host_main_window = host_main_window

    def _preview_scope(self, request, spec):
        return {"host": id(self.host_main_window), "settings": id(self.settings_manager),
                "page": id(getattr(self.host_main_window, "updates_tab", None))}

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == UPDATES_EXPLAIN_CHECK_RESULT_ACTION:
            return self._explain_check_result(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == UPDATES_OPEN_SETTINGS_ACTION:
            return self._open_settings(request, spec, status=ActionStatus.PREVIEW)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == UPDATES_EXPLAIN_CHECK_RESULT_ACTION:
            return self._explain_check_result(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == UPDATES_OPEN_SETTINGS_ACTION:
            return self._open_settings(request, spec, status=ActionStatus.APPLIED)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        kind = str(revert_token.get("kind") or "updates.revert")
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _explain_check_result(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            from utils import update_service

            state = update_service.get_update_manager_state()
            timeout_sec = _safe_float(request.input_payload.get("timeout_sec"), 5.0)
            run_network_check = bool(request.input_payload.get("run_check", False))
            check_payload: dict[str, Any] | None = None
            if run_network_check:
                check_payload = _update_check_result_payload(
                    update_service.check_for_updates(timeout_sec=timeout_sec)
                )
            payload = {
                "adapter_key": self.key,
                "state": _update_manager_state_payload(state),
                "check_result": check_payload,
                "run_check": run_network_check,
                "timeout_sec": timeout_sec,
                "guardrails": {
                    "opens_update_manager": False,
                    "starts_maintenance_tool": False,
                },
                "context_summary": {
                    "current_version": str(getattr(state, "version", "") or ""),
                    "channel": str(getattr(state, "channel", "") or ""),
                    "maintenance_tool_available": bool(
                        getattr(state, "maintenance_tool_path", None)
                    ),
                    "repository_configured": bool(
                        str(getattr(state, "update_repository_url", "") or "").strip()
                    ),
                    "network_check_run": run_network_check,
                    "update_available": bool(
                        check_payload and check_payload.get("is_update_available")
                    ),
                    "error_message": str(
                        (check_payload or {}).get("error_message") or ""
                    ),
                },
            }
            message = "Update state: "
            message += f"version={payload['context_summary']['current_version'] or 'unknown'}"
            message += f" | channel={payload['context_summary']['channel'] or 'unknown'}"
            if check_payload is not None:
                message += (
                    " | update_available="
                    f"{payload['context_summary']['update_available']}"
                )
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=message,
                preview_payload=payload if status is ActionStatus.PREVIEW else {},
                output_payload=payload if status is ActionStatus.APPLIED else {},
            )
        except Exception as exc:
            logger.exception("agent.updates.explain_check_result_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.updates.explain_check_result_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось прочитать состояние обновлений: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )

    def _open_settings(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        resolved = _resolve_settings_tab(self.host_main_window, "account_page")
        if not resolved.get("available"):
            logger.error(
                "agent.updates.open_settings_unavailable reason=%s",
                resolved.get("reason"),
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.updates.open_settings_unavailable",
                message=str(
                    resolved.get("message")
                    or QCoreApplication.translate(
                        "AgentMessages",
                        "Окно настроек обновлений не подключено к agent runtime.",
                    )
                ),
                details={"adapter_key": self.key, "reason": resolved.get("reason")},
            )
        if status is ActionStatus.APPLIED:
            ok, error = _select_host_page(
                self.host_main_window,
                int(resolved.get("page_index") or 0),
            )
            if ok:
                ok, error = _select_account_section(self.host_main_window, "updates")
            if not ok:
                logger.error("agent.updates.open_settings_failed error=%s", error)
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.updates.open_settings_failed",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось открыть настройки обновлений: {error}",
                    ).format(error=error),
                    details={"adapter_key": self.key},
                )
        payload = {
            "adapter_key": self.key,
            "page_index": resolved.get("page_index"),
            "page_name": QCoreApplication.translate("AgentMessages", "Личный кабинет"),
            "target_group": "updates_group",
            "context_summary": {
                "page": "account_page",
                "target_group": "updates_group",
                "page_index": resolved.get("page_index"),
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Update settings page: Личный кабинет > Обновления",
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )


class CrashSupportAgentAdapter(PlatformActionPreviewOwner):
    key = "crash_support"
    competence = "crash_support"

    def __init__(self, *, settings_manager: Any, host_main_window: Any | None = None):
        self._init_action_previews()
        self.settings_manager = settings_manager
        self.host_main_window = host_main_window
        self._path_opener = _open_local_path

    def _preview_scope(self, request, spec):
        scope = {"host": id(self.host_main_window), "settings": id(self.settings_manager),
                 "account_page": id(getattr(self.host_main_window, "account_widget", None)),
                 "support_page": id(getattr(self.host_main_window, "support_widget", None))}
        if spec.kind == CRASH_OPEN_REPORT_FOLDER_ACTION:
            scope["report"] = file_scope(_resolve_crash_report_folder(request.input_payload), content=False)
        if spec.kind == SUPPORT_PREPARE_DIAGNOSTICS_BUNDLE_ACTION:
            from utils import crash_reporting
            scope["manifest"] = [file_scope(getattr(entry, "source_path", ""))
                                 for entry in crash_reporting.get_diagnostics_manifest()]
            scope["destination"] = file_scope(request.input_payload.get("destination"))
        if spec.kind == SUPPORT_OPEN_WITH_BUNDLE_CONTEXT_ACTION and self._can_write_to_support():
            draft = self.host_main_window._feedback_binding.workspace.draft
            message = self._support_message(request)
            scope["draft"] = [draft.draft_id, draft.revision]
            # Logs of the running program grow all the time, so only the names of files count.
            scope["message"] = [message["error"], message["added"], message["report_number"],
                                [entry["archive_path"] for entry in message["files"]]]
        return scope

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == ACCOUNT_EXPLAIN_STATE_ACTION:
            return self._explain_account_state(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == ACCOUNT_EXPLAIN_AUTH_ERROR_ACTION:
            return self._explain_auth_error(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == ACCOUNT_OPEN_PAGE_ACTION:
            return self._open_host_page(
                request,
                spec,
                attr_name="account_page",
                page_name=QCoreApplication.translate("AgentMessages", "Личный кабинет"),
                section="profile",
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CRASH_EXPLAIN_LATEST_REPORT_ACTION:
            return self._explain_latest_crash_report(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CRASH_OPEN_REPORT_FOLDER_ACTION:
            return self._open_crash_report_folder(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == SUPPORT_PREPARE_DIAGNOSTICS_BUNDLE_ACTION:
            return self._prepare_diagnostics_bundle(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == SUPPORT_EXPLAIN_LOCAL_BUNDLE_REQUIREMENTS_ACTION:
            return self._explain_local_bundle_requirements(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == SUPPORT_OPEN_CHAT_ACTION:
            return self._open_host_page(
                request,
                spec,
                attr_name="account_page",
                page_name=QCoreApplication.translate("AgentMessages", "Поддержка"),
                section="support",
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == SUPPORT_OPEN_WITH_BUNDLE_CONTEXT_ACTION:
            return self._open_with_bundle_context(request, spec, status=ActionStatus.PREVIEW)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == ACCOUNT_EXPLAIN_STATE_ACTION:
            return self._explain_account_state(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == ACCOUNT_EXPLAIN_AUTH_ERROR_ACTION:
            return self._explain_auth_error(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == ACCOUNT_OPEN_PAGE_ACTION:
            return self._open_host_page(
                request,
                spec,
                attr_name="account_page",
                page_name=QCoreApplication.translate("AgentMessages", "Личный кабинет"),
                section="profile",
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CRASH_EXPLAIN_LATEST_REPORT_ACTION:
            return self._explain_latest_crash_report(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CRASH_OPEN_REPORT_FOLDER_ACTION:
            return self._open_crash_report_folder(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == SUPPORT_PREPARE_DIAGNOSTICS_BUNDLE_ACTION:
            return self._prepare_diagnostics_bundle(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == SUPPORT_EXPLAIN_LOCAL_BUNDLE_REQUIREMENTS_ACTION:
            return self._explain_local_bundle_requirements(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == SUPPORT_OPEN_CHAT_ACTION:
            return self._open_host_page(
                request,
                spec,
                attr_name="account_page",
                page_name=QCoreApplication.translate("AgentMessages", "Поддержка"),
                section="support",
                status=ActionStatus.APPLIED,
            )
        if spec.kind == SUPPORT_OPEN_WITH_BUNDLE_CONTEXT_ACTION:
            return self._open_with_bundle_context(request, spec, status=ActionStatus.APPLIED)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        kind = str(revert_token.get("kind") or "support.revert")
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _explain_account_state(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            payload = _account_state_payload(self.host_main_window, self.settings_manager)
        except Exception as exc:
            logger.exception("agent.account.explain_state_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.account.explain_state_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось прочитать состояние аккаунта: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Account state: "
                f"logged_in={payload['context_summary']['logged_in']} | "
                f"status={payload['context_summary']['status'] or 'unknown'}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _open_host_page(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        attr_name: str,
        page_name: str,
        section: str,
        status: ActionStatus,
    ) -> ActionResult:
        resolved = _resolve_settings_tab(self.host_main_window, attr_name)
        if section == "support" and not getattr(getattr(self.host_main_window, "account_page", None), "support_available", False):
            resolved = {"available": False, "reason": "support_unavailable", "message": QCoreApplication.translate(
                "AgentMessages",
                "Поддержка недоступна в этой сборке.",
            )}
        if not resolved.get("available"):
            logger.error(
                "agent.host_page_unavailable action=%s attr=%s reason=%s",
                spec.kind,
                attr_name,
                resolved.get("reason"),
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.host_page_unavailable",
                message=str(resolved.get("message") or QCoreApplication.translate(
                    "AgentMessages",
                    "Страница недоступна: {page_name}",
                ).format(page_name=page_name)),
                details={
                    "adapter_key": self.key,
                    "attr_name": attr_name,
                    "reason": resolved.get("reason"),
                },
            )
        if status is ActionStatus.APPLIED:
            ok, error = _select_host_page(
                self.host_main_window,
                int(resolved.get("page_index") or 0),
            )
            if ok:
                ok, error = _select_account_section(self.host_main_window, section)
            if not ok:
                logger.error(
                    "agent.host_page_open_failed action=%s attr=%s error=%s",
                    spec.kind,
                    attr_name,
                    error,
                )
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.host_page_open_failed",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось открыть страницу: {error}",
                    ).format(error=error),
                    details={"adapter_key": self.key, "attr_name": attr_name},
                )
        payload = {
            "adapter_key": self.key,
            "attr_name": attr_name,
            "page_index": resolved.get("page_index"),
            "page_name": page_name,
            "context_summary": {
                "page": attr_name,
                "page_index": resolved.get("page_index"),
                "page_name": page_name,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Settings page: {page_name}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_auth_error(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            payload = _auth_error_payload(self.host_main_window)
        except Exception as exc:
            logger.exception("agent.account.explain_auth_error_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.account.explain_auth_error_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось прочитать состояние auth error: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Account auth error: "
                f"{payload['context_summary']['status'] or 'unknown'}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_latest_crash_report(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            from utils import crash_reporting

            report = crash_reporting.get_latest_saved_crash_report()
            reports = crash_reporting.get_saved_crash_reports(exclude_current=True)
            payload = {
                "adapter_key": self.key,
                "latest_report": _saved_crash_report_payload(report),
                "saved_report_count": len(reports),
                "actionable": bool(crash_reporting.is_actionable_saved_crash_report(report)),
                "context_summary": {
                    "has_latest_report": report is not None,
                    "saved_report_count": len(reports),
                    "latest_session_id": str(getattr(report, "session_id", "") or ""),
                    "latest_state": str(getattr(report, "state", "") or ""),
                    "latest_exception_type": str(
                        getattr(report, "exception_type", "") or ""
                    ),
                    "actionable": bool(
                        crash_reporting.is_actionable_saved_crash_report(report)
                    ),
                },
            }
        except Exception as exc:
            logger.exception("agent.crash.explain_latest_report_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.crash.explain_latest_report_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось прочитать crash reports: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Latest crash report: "
                f"{payload['context_summary']['latest_session_id'] or 'none'}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _open_crash_report_folder(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            target = _resolve_crash_report_folder(request.input_payload)
        except Exception as exc:
            logger.exception("agent.crash.report_folder_resolve_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.crash.report_folder_resolve_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось определить папку crash report: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        if target is None:
            logger.error("agent.crash.report_folder_missing")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.crash.report_folder_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Нет сохраненного crash report для открытия.",
                ),
                details={"adapter_key": self.key},
            )
        if status is ActionStatus.APPLIED:
            opened = bool(self._path_opener(target))
            if not opened:
                logger.error("agent.crash.report_folder_open_failed path=%s", target)
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.crash.report_folder_open_failed",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось открыть папку crash report: {target}",
                    ).format(target=target),
                    details={"adapter_key": self.key, "path": os.fspath(target)},
                )
        payload = {
            "adapter_key": self.key,
            "path": os.fspath(target),
            "context_summary": {"path": os.fspath(target), "exists": target.exists()},
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Crash report folder: {target}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _prepare_diagnostics_bundle(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            from utils import crash_reporting

            destination = _optional_path(request.input_payload.get("destination"))
            manifest = crash_reporting.get_diagnostics_manifest()
            manifest_payload = [_diagnostics_entry_payload(entry) for entry in manifest]
            payload: dict[str, Any] = {
                "adapter_key": self.key,
                "destination": os.fspath(destination) if destination is not None else "",
                "entry_count": len(manifest_payload),
                "total_size_bytes": sum(
                    int(item.get("size_bytes", 0) or 0) for item in manifest_payload
                ),
                "entries": manifest_payload[:100],
                "truncated_entries": max(0, len(manifest_payload) - 100),
                "local_only": True,
                "uploads_to_backend": False,
                "context_summary": {
                    "entry_count": len(manifest_payload),
                    "destination": os.fspath(destination)
                    if destination is not None
                    else "",
                    "local_only": True,
                },
            }
            if status is ActionStatus.APPLIED:
                bundle_path = crash_reporting.export_diagnostics_bundle(
                    destination=destination
                )
                if bundle_path is None:
                    logger.error("agent.support.diagnostics_bundle_unavailable")
                    return ActionResult.blocked(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.support.diagnostics_bundle_unavailable",
                        message=(
                            QCoreApplication.translate(
                                "AgentMessages",
                                "Нет текущего или сохраненного crash report для локального "
                                "diagnostics bundle.",
                            )
                        ),
                        details=payload,
                    )
                payload["bundle_path"] = os.fspath(bundle_path)
                payload["context_summary"]["bundle_path"] = os.fspath(bundle_path)
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    "Local support diagnostics bundle: "
                    f"entries={len(manifest_payload)}"
                    + (
                        f" | path={payload.get('bundle_path')}"
                        if payload.get("bundle_path")
                        else ""
                    )
                ),
                preview_payload=payload if status is ActionStatus.PREVIEW else {},
                output_payload=payload if status is ActionStatus.APPLIED else {},
                requires_confirmation=status is ActionStatus.PREVIEW,
            )
        except Exception as exc:
            logger.exception("agent.support.prepare_diagnostics_bundle_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.support.prepare_diagnostics_bundle_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить diagnostics bundle: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )

    def _can_write_to_support(self) -> bool:
        from gui.support_request import support_available

        return self.host_main_window is not None and support_available(self.host_main_window)

    def _support_message(self, request: ActionRequest) -> dict[str, Any]:
        """The exact text for the chat and the files that its diagnostics bundle would hold."""
        from gui.support_request import draft_with_request
        from utils import crash_reporting
        from utils.diagnostics_upload import RECEIPT_NAME, get_uploaded_report

        summary = text = str(request.input_payload.get("summary") or "").strip()
        session_id = str(request.input_payload.get("session_id") or "").strip()
        report, files, uploaded = None, [], None
        if request.input_payload.get("include_report", True):
            reports = crash_reporting.get_saved_crash_reports(exclude_current=True)
            report = next((item for item in reports if not session_id or item.session_id == session_id), None)
        if report is not None:
            files = [{"archive_path": entry.archive_path, "size_bytes": int(entry.size_bytes)}
                     for entry in crash_reporting.get_diagnostics_manifest_for_report(report.report_dir)
                     # The number is saved after the upload, so the bundle on the site has no such file.
                     if not entry.archive_path.endswith(f"/{RECEIPT_NAME}")]
            uploaded = get_uploaded_report(report.report_dir)
            if report.exception_type:
                text += "\n" + QCoreApplication.translate(
                    "AgentMessages", "Ошибка при сбое: {name}").format(name=report.exception_type)
        draft = self.host_main_window._feedback_binding.workspace.draft
        result = draft_with_request(draft.text, text, report=uploaded) if summary else None
        error = ""
        if not summary:
            error = "message_empty"
        elif session_id and report is None:
            error = "report_missing"
        elif result is None:
            error = "message_too_long"
        return {"error": error, "text": text, "added": result[1] if result else "", "uploaded": uploaded,
                "report_number": uploaded.report_id if uploaded else None,
                "report_session_id": report.session_id if report is not None else "",
                "files": files, "keeps_typed_text": bool(draft.text.strip())}

    def _open_with_bundle_context(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        """Fill the message to the developer. Neither the message nor the bundle is sent."""
        def blocked(code, message):
            return ActionResult.blocked(
                kind=spec.kind, competence=spec.competence, code=f"agent.support.{code}",
                message=message, details={"adapter_key": self.key})

        if not self._can_write_to_support():
            return blocked("chat_unavailable", QCoreApplication.translate(
                "AgentMessages", "Поддержка недоступна в этой сборке."))
        message = self._support_message(request)
        if message["error"]:
            return blocked(message["error"], {
                "message_empty": QCoreApplication.translate(
                    "AgentMessages", "Нет текста для сообщения разработчику."),
                "report_missing": QCoreApplication.translate(
                    "AgentMessages", "Сохранённый отчёт этого запуска не найден."),
                "message_too_long": QCoreApplication.translate(
                    "AgentMessages", "В сообщении разработчику не хватает места. Сократите текст."),
            }[message["error"]])
        if status is ActionStatus.APPLIED:
            from gui.support_request import prepare_support_request

            if not prepare_support_request(
                    self.host_main_window, text=message["text"], report=message["uploaded"]):
                return blocked("message_not_prepared", QCoreApplication.translate(
                    "AgentMessages", "Чат не принял текст. Причина показана в окне чата."))
        files = message["files"]
        payload = {
            "adapter_key": self.key,
            "message_text": message["added"],
            "keeps_typed_text": message["keeps_typed_text"],
            "report_number": message["report_number"],
            "report_session_id": message["report_session_id"],
            "bundle_files": files[:100],
            "bundle_file_count": len(files),
            "truncated_bundle_files": max(0, len(files) - 100),
            "sends_message": False,
            "uploads_to_backend": False,
            "context_summary": {
                "report_number": message["report_number"],
                "bundle_file_count": len(files),
                "sends_message": False,
                "uploads_to_backend": False,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                QCoreApplication.translate(
                    "AgentMessages", "Текст добавлен в сообщение разработчику. Проверьте и отправьте его сами.")
                if status is ActionStatus.APPLIED
                else QCoreApplication.translate(
                    "AgentMessages", "Добавить текст в сообщение разработчику. Отправите его вы.")
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
            requires_confirmation=status is ActionStatus.PREVIEW,
        )

    def _explain_local_bundle_requirements(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            from utils import crash_reporting

            manifest = crash_reporting.get_diagnostics_manifest()
            latest = crash_reporting.get_latest_saved_crash_report()
            requirements = {
                "local_manifest_available": bool(manifest),
                "latest_saved_report_available": latest is not None,
                "policy_gate": "support_prepare_diagnostics",
                "policy_enabled_by_default": False,
                "requires_confirmation": True,
                "uploads_to_backend": False,
                "uses_existing_crash_reporting_helpers": True,
            }
            payload = {
                "adapter_key": self.key,
                "requirements": requirements,
                "entry_count": len(manifest),
                "latest_report": _saved_crash_report_payload(latest),
                "context_summary": {
                    "entry_count": len(manifest),
                    "latest_report_available": latest is not None,
                    "requires_confirmation": True,
                    "uploads_to_backend": False,
                },
            }
        except Exception as exc:
            logger.exception("agent.support.bundle_requirements_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.support.bundle_requirements_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось прочитать требования diagnostics bundle: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Local support bundle requirements: "
                f"entries={payload['entry_count']} | upload=False"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )


class I18nDocsAgentAdapter(PlatformActionPreviewOwner):
    key = "i18n_docs"
    competence = "i18n_docs"

    def __init__(self, *, settings_manager: Any, host_main_window: Any | None = None):
        self._init_action_previews()
        self.settings_manager = settings_manager
        self.host_main_window = host_main_window

    def _preview_scope(self, request, spec):
        return {"host": id(self.host_main_window), "language": _read_language(self.settings_manager),
                "docs_page": id(getattr(self.host_main_window, "documentation_tab", None)),
                "settings_page": id(getattr(self.host_main_window, "settings_tab", None))}

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == I18N_EXPLAIN_LANGUAGE_STATE_ACTION:
            return self._explain_language_state(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == I18N_EXPLAIN_UNTRANSLATED_TEXT_ACTION:
            return self._explain_untranslated_text(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == DOCS_EXPLAIN_CURRENT_PAGE_ACTION:
            return self._explain_current_doc_page(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == DOCS_SUMMARIZE_PAGE_ACTION:
            return self._summarize_doc_page(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == DOCS_SEARCH_ACTION:
            return self._search_docs(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind in {DOCS_OPEN_PAGE_ACTION, I18N_DOCS_OPEN_DOC_ACTION}:
            return self._open_doc(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == SETTINGS_OPEN_LANGUAGE_PAGE_ACTION:
            return self._open_language_settings(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == I18N_EXPLAIN_LANGUAGE_STATE_ACTION:
            return self._explain_language_state(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == I18N_EXPLAIN_UNTRANSLATED_TEXT_ACTION:
            return self._explain_untranslated_text(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == DOCS_EXPLAIN_CURRENT_PAGE_ACTION:
            return self._explain_current_doc_page(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == DOCS_SUMMARIZE_PAGE_ACTION:
            return self._summarize_doc_page(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == DOCS_SEARCH_ACTION:
            return self._search_docs(request, spec, status=ActionStatus.APPLIED)
        if spec.kind in {DOCS_OPEN_PAGE_ACTION, I18N_DOCS_OPEN_DOC_ACTION}:
            return self._open_doc(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == SETTINGS_OPEN_LANGUAGE_PAGE_ACTION:
            return self._open_language_settings(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        kind = str(revert_token.get("kind") or "i18n_docs.revert")
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _explain_language_state(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        language = _read_language(self.settings_manager)
        manager = getattr(self.host_main_window, "translation_manager", None)
        if manager is not None and callable(getattr(manager, "get_current_language", None)):
            try:
                language = str(manager.get_current_language() or language)
            except Exception:
                logger.exception("agent.i18n_docs.host_language_read_failed")
        payload = {
            "adapter_key": self.key,
            "language": language,
            "available_languages": _available_languages(manager),
            "can_change_language": False,
            "context_summary": {
                "language": language,
                "available_language_count": len(_available_languages(manager)),
                "can_change_language": False,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"UI language: {language}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_untranslated_text(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        language = _read_language(self.settings_manager)
        query = str(request.input_payload.get("text") or request.input_payload.get("query") or "").strip()
        payload = {
            "adapter_key": self.key,
            "language": language,
            "query": query,
            "runtime_untranslated_collector_available": False,
            "translation_tooling_started": False,
            "findings": [],
            "context_summary": {
                "language": language,
                "query": query,
                "finding_count": 0,
                "collector_available": False,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Untranslated UI text: runtime collector is not attached; "
                "translation tooling was not started."
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_current_doc_page(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        tab = getattr(self.host_main_window, "documentation_tab", None)
        if tab is None:
            logger.error("agent.docs.current_page_unavailable")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.docs.current_page_unavailable",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "DocumentationTab не прикреплен к agent runtime.",
                ),
                details={"adapter_key": self.key},
            )
        language = _read_language(self.settings_manager)
        page_key = str(getattr(tab, "_current_page_key", "") or "index")
        anchor = str(getattr(tab, "_current_anchor", "") or "")
        try:
            from gui.docs.data import get_doc_page

            page = get_doc_page(page_key)
            title = page.title_for_language(language)
            section_count = len(page.sections)
        except Exception as exc:
            logger.exception("agent.docs.current_page_resolve_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.docs.current_page_resolve_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось прочитать текущую страницу документации: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "page_key": page_key},
            )
        payload = {
            "adapter_key": self.key,
            "page_key": page_key,
            "anchor": anchor,
            "title": title,
            "language": language,
            "section_count": section_count,
            "context_summary": {
                "page_key": page_key,
                "anchor": anchor,
                "title": title,
                "language": language,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Current documentation page: {page_key}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _search_docs(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        query = str(request.input_payload.get("query") or "").strip()
        language = _read_language(self.settings_manager)
        try:
            results = _search_documentation(query, language)
        except Exception as exc:
            logger.exception("agent.docs.search_failed query=%s", query)
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.docs.search_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось выполнить поиск по документации: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "query": query},
            )
        payload = {
            "adapter_key": self.key,
            "query": query,
            "language": language,
            "matches": results,
            "match_count": len(results),
            "context_summary": {
                "query": query,
                "language": language,
                "match_count": len(results),
                "top_page_key": str(results[0].get("page_key") or "") if results else "",
                "top_anchor": str(results[0].get("anchor") or "") if results else "",
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Documentation search: query={query} | matches={len(results)}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _summarize_doc_page(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        doc_id = str(
            request.input_payload.get("doc_id")
            or request.input_payload.get("page")
            or request.input_payload.get("page_key")
            or ""
        ).strip()
        language = _read_language(self.settings_manager)
        try:
            from gui.docs.data import filter_html_for_language, get_doc_page, normalize_doc_target

            page_key, _anchor = normalize_doc_target(doc_id, None)
            page = get_doc_page(page_key)
            page_text = _html_to_text(filter_html_for_language(page.html, language))
            sections = [
                {
                    "anchor": section.anchor,
                    "title": section.title_for_language(language),
                }
                for section in page.sections
            ]
            payload = {
                "adapter_key": self.key,
                "doc_id": doc_id,
                "page_key": page_key,
                "title": page.title_for_language(language),
                "language": language,
                "sections": sections,
                "summary": _doc_summary(page_text),
                "context_summary": {
                    "page_key": page_key,
                    "title": page.title_for_language(language),
                    "section_count": len(sections),
                    "language": language,
                },
            }
        except Exception as exc:
            logger.exception("agent.docs.summarize_page_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.docs.summarize_page_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось кратко описать страницу документации: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "doc_id": doc_id},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Documentation summary: {payload['page_key']}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _open_language_settings(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        resolved = _resolve_settings_tab(self.host_main_window, "settings_tab")
        if not resolved.get("available"):
            logger.error(
                "agent.i18n_docs.language_settings_unavailable reason=%s",
                resolved.get("reason"),
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.i18n_docs.language_settings_unavailable",
                message=str(resolved.get("message") or QCoreApplication.translate(
                    "AgentMessages",
                    "Language settings page недоступна.",
                )),
                details={"adapter_key": self.key, "reason": resolved.get("reason")},
            )
        if status is ActionStatus.APPLIED:
            ok, error = _select_host_page(
                self.host_main_window,
                int(resolved.get("page_index") or 0),
            )
            if not ok:
                logger.error("agent.i18n_docs.language_settings_open_failed error=%s", error)
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.i18n_docs.language_settings_open_failed",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось открыть настройки языка: {error}",
                    ).format(error=error),
                    details={"adapter_key": self.key},
                )
        payload = {
            "adapter_key": self.key,
            "page_index": resolved.get("page_index"),
            "page_name": QCoreApplication.translate("AgentMessages", "Общие настройки"),
            "target_group": "language_group",
            "context_summary": {
                "page": "settings_tab",
                "target_group": "language_group",
                "page_index": resolved.get("page_index"),
                "language_changed": False,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Language settings page: Общие настройки > Настройки языка",
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _open_doc(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        doc_id = str(
            request.input_payload.get("doc_id")
            or request.input_payload.get("page")
            or request.input_payload.get("page_key")
            or ""
        ).strip()
        anchor = str(request.input_payload.get("anchor") or "").strip() or None
        try:
            from gui.docs.data import get_doc_page, normalize_doc_target

            page_key, normalized_anchor = normalize_doc_target(doc_id, anchor)
            page = get_doc_page(page_key)
        except Exception as exc:
            logger.exception("agent.i18n_docs.doc_resolve_failed doc_id=%s", doc_id)
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.i18n_docs.doc_resolve_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось определить страницу документации: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "doc_id": doc_id, "anchor": anchor},
            )
        if status is ActionStatus.APPLIED:
            opened, error = _open_documentation_tab(
                self.host_main_window,
                page_key=page_key,
                anchor=normalized_anchor,
            )
            if not opened:
                logger.error("agent.i18n_docs.open_doc_unavailable error=%s", error)
                return ActionResult.blocked(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.i18n_docs.open_doc_unavailable",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Встроенная документация недоступна: {error}",
                    ).format(error=error),
                    details={"adapter_key": self.key, "doc_id": doc_id},
                )
        language = _read_language(self.settings_manager)
        payload = {
            "adapter_key": self.key,
            "doc_id": doc_id,
            "page_key": page_key,
            "anchor": normalized_anchor or "",
            "title": page.title_for_language(language),
            "language": language,
            "context_summary": {
                "page_key": page_key,
                "anchor": normalized_anchor or "",
                "title": page.title_for_language(language),
                "language": language,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Documentation page: {page_key}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )


def _safe_float(value: object, default: float) -> float:
    try:
        parsed = float(value)
    except Exception:
        return default
    return parsed if parsed > 0 else default


def _optional_path(value: object) -> Path | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _update_manager_state_payload(state: Any) -> dict[str, Any]:
    tool_path = getattr(state, "maintenance_tool_path", None)
    return {
        "version": str(getattr(state, "version", "") or ""),
        "channel": str(getattr(state, "channel", "") or ""),
        "update_repository_url": str(
            getattr(state, "update_repository_url", "") or ""
        ),
        "maintenance_tool_available": tool_path is not None,
        "maintenance_tool_path": os.fspath(tool_path) if tool_path is not None else "",
    }


def _update_check_result_payload(result: Any) -> dict[str, Any]:
    return {
        "current_version": str(getattr(result, "current_version", "") or ""),
        "latest_version": str(getattr(result, "latest_version", "") or ""),
        "update_repository_url": str(
            getattr(result, "update_repository_url", "") or ""
        ),
        "package_name": str(getattr(result, "package_name", "") or ""),
        "package_title": str(getattr(result, "package_title", "") or ""),
        "prompt_token": str(getattr(result, "prompt_token", "") or ""),
        "is_update_available": bool(getattr(result, "is_update_available", False)),
        "error_message": str(getattr(result, "error_message", "") or ""),
        "checked_successfully": bool(getattr(result, "checked_successfully", False)),
        "available_updates": [
            {
                "package_name": str(getattr(update, "package_name", "") or ""),
                "current_version": str(getattr(update, "current_version", "") or ""),
                "available_version": str(
                    getattr(update, "available_version", "") or ""
                ),
                "title": str(getattr(update, "title", "") or ""),
            }
            for update in tuple(getattr(result, "available_updates", ()) or ())
        ],
    }


def _diagnostics_entry_payload(entry: Any) -> dict[str, Any]:
    return {
        "source_path": str(getattr(entry, "source_path", "") or ""),
        "archive_path": str(getattr(entry, "archive_path", "") or ""),
        "size_bytes": int(getattr(entry, "size_bytes", 0) or 0),
    }


def _account_state_payload(host_main_window: Any | None, settings_manager: Any) -> dict[str, Any]:
    account_widget = getattr(host_main_window, "account_widget", None)
    auth_manager = (
        getattr(host_main_window, "auth_manager", None)
        or getattr(account_widget, "auth_manager", None)
    )
    account_data = dict(getattr(account_widget, "_account_data", {}) or {})
    if not account_data and auth_manager is not None:
        getter = getattr(auth_manager, "get_user_info", None)
        if callable(getter):
            try:
                account_data = dict(getter() or {})
            except Exception:
                logger.exception("agent.account.user_info_read_failed")
    logged_in = bool(account_data.get("logged_in", False))
    if auth_manager is not None and callable(getattr(auth_manager, "is_logged_in", None)):
        try:
            logged_in = bool(auth_manager.is_logged_in())
        except Exception:
            logger.exception("agent.account.logged_in_read_failed")
    username = str(account_data.get("username") or "")
    email = str(account_data.get("email") or "")
    status = str(account_data.get("status") or ("logged_in" if logged_in else "unknown"))
    remaining_minutes = _safe_int(account_data.get("remaining_minutes"), 0)
    device_flow_visible = _widget_visible(getattr(account_widget, "device_group", None))
    callback_url = ""
    if auth_manager is not None and callable(getattr(auth_manager, "get_callback_url", None)):
        try:
            callback_url = str(auth_manager.get_callback_url() or "")
        except Exception:
            logger.exception("agent.account.callback_url_read_failed")
    payload = {
        "adapter_key": "crash_support",
        "logged_in": logged_in,
        "username": username,
        "email": email,
        "status": status,
        "remaining_minutes": remaining_minutes,
        "has_auth_manager": auth_manager is not None,
        "has_account_widget": account_widget is not None,
        "device_flow_visible": device_flow_visible,
        "device_flow_code_redacted": device_flow_visible,
        "callback_url": callback_url,
        "context_summary": {
            "logged_in": logged_in,
            "username_present": bool(username),
            "email_present": bool(email),
            "status": status,
            "remaining_minutes": remaining_minutes,
            "device_flow_visible": device_flow_visible,
            "has_auth_manager": auth_manager is not None,
        },
    }
    if not account_widget and not auth_manager:
        payload["warning"] = "account_widget/auth_manager not attached"
    return payload


def _auth_error_payload(host_main_window: Any | None) -> dict[str, Any]:
    account_widget = getattr(host_main_window, "account_widget", None)
    account_data = dict(getattr(account_widget, "_account_data", {}) or {})
    status = str(account_data.get("status") or "")
    labels = {
        "api_status": _label_text(getattr(account_widget, "api_status_label", None)),
        "usage_info": _label_text(getattr(account_widget, "usage_info_label", None)),
        "callback_status": _label_text(
            getattr(account_widget, "callback_status_label", None)
        ),
    }
    has_error = status in {"error", "token_invalid"} or any(
        text for key, text in labels.items() if key != "callback_status" and text
    )
    return {
        "adapter_key": "crash_support",
        "status": status,
        "labels": labels,
        "has_error_status": status in {"error", "token_invalid"},
        "tokens_redacted": True,
        "context_summary": {
            "status": status,
            "has_error": bool(has_error),
            "api_status": labels["api_status"],
            "usage_info": labels["usage_info"],
        },
    }


def _saved_crash_report_payload(report: Any | None) -> dict[str, Any]:
    if report is None:
        return {}
    return {
        "report_dir": os.fspath(getattr(report, "report_dir", "") or ""),
        "session_id": str(getattr(report, "session_id", "") or ""),
        "state": str(getattr(report, "state", "") or ""),
        "updated_at": str(getattr(report, "updated_at", "") or ""),
        "exception_type": str(getattr(report, "exception_type", "") or ""),
        "exception_message": str(getattr(report, "exception_message", "") or ""),
        "has_exception_details": bool(getattr(report, "has_exception_details", False)),
        "has_faulthandler_log": bool(getattr(report, "has_faulthandler_log", False)),
        "is_current_session": bool(getattr(report, "is_current_session", False)),
    }


def _resolve_crash_report_folder(payload: Mapping[str, Any]) -> Path | None:
    from utils import crash_reporting

    explicit_path = str(
        payload.get("report_dir")
        or payload.get("path")
        or payload.get("folder")
        or ""
    ).strip()
    if explicit_path:
        return Path(explicit_path).expanduser().resolve()
    session_id = str(payload.get("session_id") or "").strip()
    if session_id:
        for report in crash_reporting.get_saved_crash_reports(exclude_current=False):
            if str(getattr(report, "session_id", "") or "") == session_id:
                return Path(getattr(report, "report_dir")).expanduser().resolve()
        return None
    report = crash_reporting.get_latest_saved_crash_report()
    if report is not None:
        return Path(getattr(report, "report_dir")).expanduser().resolve()
    latest = crash_reporting.get_latest_crash_report_dir()
    return latest.expanduser().resolve() if latest is not None else None


def _open_local_path(path: Path) -> bool:
    try:
        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(os.fspath(path))))
    except Exception:
        logger.exception("agent.local_path_open_failed path=%s", path)
        return False


def _widget_visible(widget: Any) -> bool:
    if widget is None:
        return False
    visible = getattr(widget, "isVisible", None)
    if callable(visible):
        try:
            return bool(visible())
        except Exception:
            logger.exception("agent.widget_visible_failed")
    return False


def _label_text(widget: Any) -> str:
    getter = getattr(widget, "text", None)
    if not callable(getter):
        return ""
    try:
        return str(getter() or "")
    except Exception:
        logger.exception("agent.label_text_read_failed")
        return ""


def _safe_int(value: object, default: int) -> int:
    try:
        return int(value)
    except Exception:
        try:
            return int(float(value))
        except Exception:
            return default


def _available_languages(manager: Any | None) -> list[dict[str, str]]:
    if manager is None:
        return []
    raw = getattr(manager, "available_languages", None)
    if isinstance(raw, Mapping):
        return [
            {"code": str(code), "label": str(label)}
            for code, label in raw.items()
        ]
    raw = getattr(manager, "supported_languages", None)
    if isinstance(raw, Mapping):
        return [
            {"code": str(code), "label": str(label)}
            for code, label in raw.items()
        ]
    return []


def _search_documentation(query: str, language: str) -> list[dict[str, Any]]:
    from gui.docs.data import filter_html_for_language, load_doc_pages

    needle = query.strip().casefold()
    if not needle:
        return []
    matches: list[dict[str, Any]] = []
    for page in load_doc_pages():
        title = page.title_for_language(language)
        page_html = filter_html_for_language(page.html, language)
        page_text = _html_to_text(page_html)
        score = 0
        if needle in page.key.casefold():
            score += 3
        if needle in title.casefold():
            score += 5
        if needle in page_text.casefold():
            score += 1
        section_match = ""
        section_title = ""
        for section in page.sections:
            candidate_title = section.title_for_language(language)
            if needle in section.anchor.casefold() or needle in candidate_title.casefold():
                score += 4
                section_match = section.anchor
                section_title = candidate_title
                break
        if score <= 0:
            continue
        matches.append(
            {
                "page_key": page.key,
                "anchor": section_match,
                "title": title,
                "section_title": section_title,
                "score": score,
                "snippet": _snippet(page_text, needle),
            }
        )
    matches.sort(key=lambda item: (-int(item["score"]), str(item["page_key"])))
    return matches[:10]


def _html_to_text(value: str) -> str:
    import re

    text = re.sub(r"<[^>]+>", " ", value)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _snippet(text: str, needle: str, *, radius: int = 90) -> str:
    folded = text.casefold()
    index = folded.find(needle)
    if index < 0:
        return text[: radius * 2].strip()
    start = max(0, index - radius)
    end = min(len(text), index + len(needle) + radius)
    return text[start:end].strip()


def _doc_summary(text: str) -> str:
    normalized = " ".join(str(text or "").split())
    if len(normalized) <= 480:
        return normalized
    return normalized[:477].rstrip() + "..."


def _resolve_settings_tab(host_main_window: Any | None, attr_name: str) -> dict[str, Any]:
    if host_main_window is None:
        return {
            "available": False,
            "reason": "missing_host_main_window",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Settings main window не прикреплено к agent runtime.",
            ),
        }
    page_widgets = list(getattr(host_main_window, "_page_widgets", []) or [])
    target = getattr(host_main_window, attr_name, None)
    selector = getattr(host_main_window, "_select_page_index", None)
    if target is None:
        return {
            "available": False,
            "reason": f"missing_{attr_name}",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Settings main window не предоставляет {attr_name}.",
            ).format(attr_name=attr_name),
        }
    if not callable(selector):
        return {
            "available": False,
            "reason": "missing_select_page_index",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Settings main window не предоставляет _select_page_index().",
            ),
        }
    try:
        page_index = page_widgets.index(target)
    except ValueError:
        return {
            "available": False,
            "reason": "target_not_registered",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "{attr_name} не зарегистрирован в settings pages.",
            ).format(attr_name=attr_name),
        }
    return {"available": True, "page_index": page_index}


def _select_account_section(host_main_window, section):
    page = getattr(host_main_window, "account_page", None)
    opener = getattr(page, "open_section", None)
    try:
        if callable(opener) and opener(section):
            return True, ""
    except Exception as exc:
        return False, str(exc)
    return False, "Account section is unavailable: " + section


def _select_host_page(host_main_window: Any | None, page_index: int) -> tuple[bool, str]:
    if host_main_window is None:
        return False, "host_main_window is missing"
    selector = getattr(host_main_window, "_select_page_index", None)
    if not callable(selector):
        return False, "host_main_window has no _select_page_index()"
    try:
        selector(int(page_index))
    except Exception as exc:
        logger.exception("agent.host_page_select_failed")
        return False, str(exc)
    return True, ""


def _open_documentation_tab(
    host_main_window: Any | None,
    *,
    page_key: str,
    anchor: str | None,
) -> tuple[bool, str]:
    if host_main_window is None:
        return False, "host_main_window is missing"
    tab = getattr(host_main_window, "documentation_tab", None)
    if tab is None:
        return False, "host_main_window has no documentation_tab"
    page_widgets = list(getattr(host_main_window, "_page_widgets", []) or [])
    try:
        page_index = page_widgets.index(tab)
    except ValueError:
        return False, "documentation_tab is not registered in pages"
    selected, error = _select_host_page(host_main_window, page_index)
    if not selected:
        return False, error
    opener = getattr(tab, "_open_target", None)
    if not callable(opener):
        return False, "documentation_tab has no _open_target()"
    try:
        opener(page_key, anchor, sync_tree=True)
    except Exception as exc:
        logger.exception("agent.i18n_docs.open_target_failed")
        return False, str(exc)
    return True, ""


def _read_language(settings_manager: Any) -> str:
    getter = getattr(settings_manager, "get_setting", None)
    if not callable(getter):
        logger.error("agent.i18n_docs.settings_getter_missing")
        return "ru_RU"
    try:
        return str(getter("language", "ru_RU", expected_type=str) or "ru_RU")
    except Exception:
        logger.exception("agent.i18n_docs.language_read_failed")
        return "ru_RU"
