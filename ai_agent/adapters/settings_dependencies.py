"""Agent adapter for settings discovery and owner-authorized mutations."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Mapping, TYPE_CHECKING

if TYPE_CHECKING:
    from settings_core import SettingSpec

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from PySide6.QtCore import QCoreApplication

SETTINGS_EXPLAIN_REGISTRY_ACTION = "settings.explain_registry"
SETTINGS_EXPLAIN_KEY_ACTION = "settings.explain_key"
SETTINGS_EXPLAIN_ISSUE_ACTION = "settings.explain_issue"
SETTINGS_SEARCH_PAGES_ACTION = "settings.search_pages"
SETTINGS_OPEN_PAGE_ACTION = "settings.open_page"
SETTINGS_SET_NON_SECRET_VALUE_ACTION = "settings.set_non_secret_value"
SETTINGS_RESET_VALUE_TO_DEFAULT_ACTION = "settings.reset_value_to_default"
GUI_EXPLAIN_CURRENT_PAGE_ACTION = "gui.explain_current_page"

logger = logging.getLogger(__name__)


class SettingsDependenciesAgentAdapter:
    key = "settings_dependencies"
    competence = "settings_dependencies"

    def __init__(self, *, settings_manager: Any, host_main_window: Any | None = None) -> None:
        self.settings_manager = settings_manager
        self.host_main_window = host_main_window
        from .action_previews import ActionPreviews
        self._previews = ActionPreviews()

    def attach_host_main_window(self, host_main_window: Any | None) -> None:
        self.host_main_window = host_main_window

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == "settings.list_pages":
            return self._list_pages(spec, ActionStatus.PREVIEW)
        if spec.kind in {"settings.list_values", "settings.read_value", "settings.patch_values"}:
            from .settings_mutation import settings_action
            return settings_action(self, request, spec, apply=False)
        if spec.kind == GUI_EXPLAIN_CURRENT_PAGE_ACTION:
            return self._explain_current_page(spec, status=ActionStatus.PREVIEW)
        if spec.kind == SETTINGS_EXPLAIN_REGISTRY_ACTION:
            return self._explain_registry(spec, status=ActionStatus.PREVIEW)
        if spec.kind == SETTINGS_EXPLAIN_KEY_ACTION:
            return self._explain_key(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == SETTINGS_EXPLAIN_ISSUE_ACTION:
            return self._explain_issue(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == SETTINGS_SEARCH_PAGES_ACTION:
            return self._search_pages(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == SETTINGS_OPEN_PAGE_ACTION:
            result = self._open_page(request, spec, status=ActionStatus.PREVIEW)
            if result.status is ActionStatus.PREVIEW:
                return replace(result, preview_token=self._previews.prepare(request))
            return result
        if spec.kind in {
            SETTINGS_SET_NON_SECRET_VALUE_ACTION,
            SETTINGS_RESET_VALUE_TO_DEFAULT_ACTION,
        }:
            return self._preview_setting_mutation(request, spec)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == "settings.list_pages":
            return self._list_pages(spec, ActionStatus.APPLIED)
        if spec.kind in {"settings.list_values", "settings.read_value", "settings.patch_values"}:
            from .settings_mutation import settings_action
            return settings_action(self, request, spec, apply=True)
        if spec.kind == GUI_EXPLAIN_CURRENT_PAGE_ACTION:
            return self._explain_current_page(spec, status=ActionStatus.APPLIED)
        if spec.kind == SETTINGS_EXPLAIN_REGISTRY_ACTION:
            return self._explain_registry(spec, status=ActionStatus.APPLIED)
        if spec.kind == SETTINGS_EXPLAIN_KEY_ACTION:
            return self._explain_key(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == SETTINGS_EXPLAIN_ISSUE_ACTION:
            return self._explain_issue(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == SETTINGS_SEARCH_PAGES_ACTION:
            return self._search_pages(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == SETTINGS_OPEN_PAGE_ACTION:
            try:
                self._previews.consume(request)
            except ValueError:
                return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                    code="agent.settings.preview_stale", message=QCoreApplication.translate(
                        "AgentMessages",
                        "Нужен актуальный просмотр действия.",
                    ))
            return self._open_page(request, spec, status=ActionStatus.APPLIED)
        if spec.kind in {
            SETTINGS_SET_NON_SECRET_VALUE_ACTION,
            SETTINGS_RESET_VALUE_TO_DEFAULT_ACTION,
        }:
            return self._apply_setting_mutation(request, spec)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _preview_setting_mutation(self, request, spec):
        from .settings_mutation import settings_action
        return settings_action(self, request, spec)

    def _list_pages(self, spec, status):
        from gui.agent_settings_navigation import registered_pages
        pages = registered_pages(self.host_main_window)
        payload = {"pages": [{key: value for key, value in page.items() if key != "nav_row"}
                             for page in pages], "available": bool(pages)}
        return ActionResult(kind=spec.kind, competence=spec.competence, status=status,
            message=QCoreApplication.translate("AgentSettings", "Страницы программы прочитаны."),
            output_payload=payload if status is ActionStatus.APPLIED else {},
            preview_payload=payload if status is ActionStatus.PREVIEW else {})

    def _apply_setting_mutation(self, request, spec):
        from .settings_mutation import settings_action
        return settings_action(self, request, spec, apply=True)

    def presentation_steps(self, request, result):
        from .settings_presentation import presentation_steps
        return presentation_steps(self, request, result)

    def discard_preview_token(self, token):
        self._previews.discard(token)

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        del context
        kind = str(revert_token.get("kind") or "settings.revert")
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _explain_registry(self, spec: ActionSpec, *, status: ActionStatus) -> ActionResult:
        try:
            registry = _settings_registry(self.settings_manager)
        except Exception as exc:
            logger.exception("agent.settings.registry_build_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.settings.registry_build_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось построить settings registry: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        specs = registry.specs()
        providers = registry.providers()
        owner_counts: dict[str, int] = {}
        scope_counts: dict[str, int] = {}
        fallback_counts: dict[str, int] = {}
        redacted_count = 0
        for item in specs:
            owner = str(item.owner or "unknown")
            scope = str(item.scope or "unknown")
            fallback_policy = str(item.fallback_policy or "unknown")
            owner_counts[owner] = owner_counts.get(owner, 0) + 1
            scope_counts[scope] = scope_counts.get(scope, 0) + 1
            fallback_counts[fallback_policy] = fallback_counts.get(fallback_policy, 0) + 1
            if bool(item.redact):
                redacted_count += 1
        issues = _settings_issues()
        payload = {
            "adapter_key": self.key,
            "registry": {
                "provider_count": len(providers),
                "spec_count": len(specs),
                "owners": owner_counts,
                "scopes": scope_counts,
                "fallback_policies": fallback_counts,
                "redacted_spec_count": redacted_count,
                "providers": [
                    {
                        "owner": str(provider.owner or ""),
                        "spec_count": len(provider.specs),
                        "migration_count": len(provider.migrations),
                    }
                    for provider in providers
                ],
            },
            "issues": issues,
            "context_summary": {
                "provider_count": len(providers),
                "spec_count": len(specs),
                "issue_count": len(issues),
                "redacted_spec_count": redacted_count,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Settings registry: "
                f"providers={len(providers)} | specs={len(specs)} | "
                f"issues={len(issues)}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_current_page(
        self,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        resolved = _resolve_current_settings_page(self.host_main_window)
        if not resolved.get("available"):
            logger.error(
                "agent.gui.current_page_unavailable reason=%s",
                resolved.get("reason"),
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.gui.current_page_unavailable",
                message=str(
                    resolved.get("message") or QCoreApplication.translate(
                        "AgentMessages",
                        "Текущая settings page недоступна.",
                    )
                ),
                details={
                    "adapter_key": self.key,
                    "reason": resolved.get("reason"),
                },
            )
        payload = {
            "adapter_key": self.key,
            "page_index": resolved.get("page_index"),
            "page_name": resolved.get("page_name"),
            "display_page": resolved.get("display_page"),
            "nav_label": resolved.get("nav_label"),
            "widget_class": resolved.get("widget_class"),
            "widget_object_name": resolved.get("widget_object_name"),
            "search_hits": resolved.get("search_hits"),
            "context_summary": {
                "page_index": resolved.get("page_index"),
                "display_page": resolved.get("display_page") or "",
                "nav_label": resolved.get("nav_label") or "",
                "widget_class": resolved.get("widget_class") or "",
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Current settings page: "
                f"{resolved.get('display_page') or resolved.get('page_name') or resolved.get('page_index')}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _search_pages(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        query = str(
            request.input_payload.get("query")
            or request.input_payload.get("text")
            or ""
        ).strip()
        if not query:
            logger.error("agent.settings.search_query_missing")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.settings.search_query_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Для поиска по настройкам нужен query.",
                ),
                details={"adapter_key": self.key},
            )
        try:
            from gui.search.index import SettingsSearchIndex
        except Exception as exc:
            logger.exception("agent.settings.search_index_import_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.settings.search_index_import_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось импортировать индекс поиска настроек: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "query": query},
            )
        try:
            index = SettingsSearchIndex()
            results = index.search(query, max_results=_int_payload(request, "limit", 12))
        except Exception as exc:
            logger.exception("agent.settings.search_failed query=%s", query)
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.settings.search_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось выполнить поиск по настройкам: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "query": query},
            )
        from gui.search.data import PAGE_ATTRS
        indices = getattr(self.host_main_window, "_page_attr_to_index", {})
        matches = [
            {
                "text": item.entry.source_text,
                "translation": item.entry.translation,
                "page_id": PAGE_ATTRS.get(item.entry.page_index, ""),
                "page_index": indices.get(PAGE_ATTRS.get(item.entry.page_index), item.entry.page_index),
                "page_name": item.entry.page_name,
                "display_page": item.entry.display_page,
                "score": item.score,
                "is_label": bool(item.entry.is_label),
            }
            for item in results
        ]
        payload = {
            "adapter_key": self.key,
            "query": query,
            "match_count": len(matches),
            "matches": matches,
            "context_summary": {
                "query": query,
                "match_count": len(matches),
                "top_page_index": matches[0]["page_index"] if matches else None,
                "top_display_page": matches[0]["display_page"] if matches else "",
                "top_score": matches[0]["score"] if matches else 0,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Settings search: query={query} | matches={len(matches)}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _open_page(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        page_ref = str(request.input_payload.get("page", request.input_payload.get(
            "page_id", request.input_payload.get("target", "")))).strip()
        query = str(request.input_payload.get("query") or "").strip()
        component_id = str(request.input_payload.get("component_id") or "").strip()
        try:
            resolved = _resolve_settings_page(
                self.host_main_window,
                page_ref=page_ref,
                query=query,
                component_id=component_id,
            )
        except Exception as exc:
            logger.exception("agent.settings.open_page_resolve_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.settings.open_page_resolve_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось определить страницу настроек: {exc}",
                ).format(exc=exc),
                details={
                    "adapter_key": self.key,
                    "page": page_ref,
                    "query": query,
                    "component_id": component_id,
                },
            )
        if not resolved.get("available"):
            logger.error(
                "agent.settings.open_page_unavailable page=%s query=%s reason=%s",
                page_ref,
                query,
                resolved.get("reason"),
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.settings.open_page_unavailable",
                message=str(resolved.get("message") or QCoreApplication.translate(
                    "AgentMessages",
                    "Окно настроек не подключено.",
                )),
                details={
                    "adapter_key": self.key,
                    "page": page_ref,
                    "query": query,
                    "component_id": component_id,
                    "reason": resolved.get("reason"),
                },
            )
        if status is ActionStatus.APPLIED:
            ok, error = _apply_settings_page_open(
                self.host_main_window,
                page_index=resolved.get("page_index"),
                method_name=str(resolved.get("method_name") or ""),
                component_id=component_id,
                page_id=resolved.get("page_id", ""),
            )
            if not ok:
                logger.error(
                    "agent.settings.open_page_failed page=%s method=%s error=%s",
                    page_ref,
                    resolved.get("method_name"),
                    error,
                )
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.settings.open_page_failed",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось открыть страницу настроек: {error}",
                    ).format(error=error),
                    details={
                        "adapter_key": self.key,
                        "page": page_ref,
                        "query": query,
                        "component_id": component_id,
                    },
                )
        payload = {
            "adapter_key": self.key,
            "page": page_ref,
            "query": query,
            "component_id": component_id,
            "page_index": resolved.get("page_index"),
            "page_name": resolved.get("page_name"),
            "display_page": resolved.get("display_page"),
            "method_name": resolved.get("method_name"),
            "context_summary": {
                "page": page_ref,
                "query": query,
                "component_id": component_id,
                "page_index": resolved.get("page_index"),
                "display_page": resolved.get("display_page") or "",
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Settings page: "
                f"{resolved.get('display_page') or resolved.get('page_name') or page_ref}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_issue(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        key = str(
            request.input_payload.get("key")
            or request.input_payload.get("setting_key")
            or ""
        ).strip()
        owner = str(request.input_payload.get("owner") or "").strip()
        severity = str(request.input_payload.get("severity") or "").strip().lower()
        issues = _filter_settings_issues(
            _settings_issues(),
            key=key,
            owner=owner,
            severity=severity,
        )
        severity_counts: dict[str, int] = {}
        owner_counts: dict[str, int] = {}
        for issue in issues:
            issue_severity = str(issue.get("severity") or "unknown").strip() or "unknown"
            issue_owner = str(issue.get("owner") or "unknown").strip() or "unknown"
            severity_counts[issue_severity] = severity_counts.get(issue_severity, 0) + 1
            owner_counts[issue_owner] = owner_counts.get(issue_owner, 0) + 1
        latest = issues[-1] if issues else {}
        payload = {
            "adapter_key": self.key,
            "filters": {
                "key": key,
                "owner": owner,
                "severity": severity,
            },
            "issue_count": len(issues),
            "severity_counts": severity_counts,
            "owner_counts": owner_counts,
            "latest_issue": latest,
            "issues": issues[-20:],
            "context_summary": {
                "key": key,
                "owner": owner,
                "severity": severity,
                "issue_count": len(issues),
                "latest_issue_key": str(latest.get("key") or ""),
                "latest_issue_severity": str(latest.get("severity") or ""),
                "latest_issue_reason": str(latest.get("reason") or ""),
            },
        }
        message = (
            "Settings issues: "
            f"count={len(issues)}"
            + (f" | key={key}" if key else "")
            + (f" | owner={owner}" if owner else "")
            + (f" | severity={severity}" if severity else "")
        )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_key(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        key = str(
            request.input_payload.get("key")
            or request.input_payload.get("setting_key")
            or ""
        ).strip()
        try:
            registry = _settings_registry(self.settings_manager)
        except Exception as exc:
            logger.exception("agent.settings.registry_build_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.settings.registry_build_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось построить settings registry: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "key": key},
            )
        setting_spec = registry.get(key)
        if setting_spec is None:
            logger.error("agent.settings.key_unknown key=%s", key)
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.settings.key_unknown",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Настройка не объявлена в settings registry: {key}",
                ).format(key=key),
                details={"adapter_key": self.key, "key": key},
            )
        value_payload = _read_setting_value(self.settings_manager, setting_spec)
        issues = [
            issue
            for issue in _settings_issues()
            if str(issue.get("key") or "") == setting_spec.key
        ]
        payload = {
            "adapter_key": self.key,
            "setting": _setting_spec_payload(setting_spec, registry=registry),
            "value": value_payload,
            "issues": issues,
            "context_summary": {
                "key": setting_spec.key,
                "owner": setting_spec.owner,
                "scope": str(setting_spec.scope),
                "is_redacted": _is_secret_setting(setting_spec, registry=registry),
                "validation_status": str(value_payload.get("validation_status") or ""),
                "issue_count": len(issues),
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Settings key: "
                f"{setting_spec.key} | owner={setting_spec.owner or 'unknown'} | "
                f"status={value_payload.get('validation_status') or 'unknown'}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )


def _settings_registry(settings_manager: Any):
    registry = getattr(settings_manager, "_settings_registry", None)
    if registry is not None and hasattr(registry, "specs"):
        return registry
    from settings_modules.settings_registry import build_settings_registry

    return build_settings_registry()


def _resolve_settings_page(
    host_main_window: Any | None,
    *,
    page_ref: str,
    query: str,
    component_id: str,
) -> dict[str, Any]:
    if host_main_window is None:
        return {
            "available": False,
            "reason": "missing_host_main_window",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Окно настроек не прикреплено к agent runtime.",
            ),
        }
    from gui.agent_settings_navigation import registered_pages
    pages = registered_pages(host_main_window)
    matched = next((page for page in pages if page["page_id"] == page_ref), None)
    if matched is None and page_ref.isdecimal():
        matched = next((page for page in pages if page["page_index"] == int(page_ref)), None)
    if matched is not None:
        return {"available": True, "method_name": "agent_registered_page",
                "page_id": matched["page_id"], "page_index": matched["page_index"],
                "page_name": matched["page_id"], "display_page": matched["title"]}
    if pages and page_ref.isdecimal():
        return {"available": False, "reason": "page_not_resolved",
                "message": QCoreApplication.translate("AgentSettings", "Страница больше недоступна.")}
    special = page_ref.strip().lower().replace("-", "_")
    if special in {"llm", "llm_settings", "settings_llm"}:
        if not callable(getattr(host_main_window, "open_llm_settings", None)):
            return {
                "available": False,
                "reason": "missing_open_llm_settings",
                "message": QCoreApplication.translate(
                    "AgentMessages",
                    "Host window не предоставляет open_llm_settings().",
                ),
            }
        return {
            "available": True,
            "method_name": "open_llm_settings",
            "page_name": QCoreApplication.translate("AgentMessages", "Подключения к моделям"),
            "display_page": QCoreApplication.translate("AgentMessages", "Подключения к моделям"),
        }
    if special in {"runtime_dependencies", "dependencies", "runtime"} or component_id:
        if not callable(
            getattr(host_main_window, "open_runtime_dependencies_settings", None)
        ):
            return {
                "available": False,
                "reason": "missing_open_runtime_dependencies_settings",
                "message": (
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Host window не предоставляет open_runtime_dependencies_settings().",
                    )
                ),
            }
        return {
            "available": True,
            "method_name": "open_runtime_dependencies_settings",
            "page_name": QCoreApplication.translate("AgentMessages", "Зависимости"),
            "display_page": QCoreApplication.translate("AgentMessages", "Зависимости"),
        }
    page_index = _parse_page_index(page_ref)
    selector_name = "_select_page_index"
    if page_index is None and query:
        selector_name = "_select_search_page"
        search = _search_first_settings_page(query)
        if search:
            if pages and search.get("page_id"):
                if not any(page["page_id"] == search["page_id"] for page in pages):
                    return {"available": False, "reason": "page_not_resolved",
                            "message": QCoreApplication.translate("AgentSettings", "Страница больше недоступна.")}
                # The search ID also identifies an inner section (for example
                # Agent > Skills); resolving only its owner would lose it.
            page_index = int(search["page_index"])
            page_name = str(search.get("page_name") or "")
            display_page = str(search.get("display_page") or page_name)
        else:
            return {
                "available": False,
                "reason": "query_not_found",
                "message": QCoreApplication.translate(
                    "AgentMessages",
                    "По запросу не найдена страница настроек: {query}",
                ).format(query=query),
            }
    else:
        page_name = _page_name(host_main_window, page_index)
        display_page = page_name
    if page_index is None:
        return {
            "available": False,
            "reason": "page_not_resolved",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Нужно указать page/page_id или query для открытия страницы.",
            ),
        }
    if not callable(getattr(host_main_window, selector_name, None)):
        return {
            "available": False,
            "reason": f"missing{selector_name}",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Host window не предоставляет {selector_name}().",
            ).format(selector_name=selector_name),
        }
    return {
        "available": True,
        "method_name": selector_name if selector_name == "_select_search_page" else None,
        "page_index": page_index,
        "page_name": page_name,
        "display_page": display_page,
    }


def _resolve_current_settings_page(host_main_window: Any | None) -> dict[str, Any]:
    if host_main_window is None:
        return {
            "available": False,
            "reason": "missing_host_main_window",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Окно настроек не прикреплено к agent runtime.",
            ),
        }
    pages = getattr(host_main_window, "pages", None)
    current_index_getter = getattr(pages, "currentIndex", None)
    if not callable(current_index_getter):
        return {
            "available": False,
            "reason": "missing_pages_current_index",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Host window не предоставляет pages.currentIndex().",
            ),
        }
    try:
        page_index = int(current_index_getter())
    except Exception:
        return {
            "available": False,
            "reason": "invalid_pages_current_index",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Не удалось прочитать текущий индекс settings page.",
            ),
        }
    page_widgets = getattr(host_main_window, "_page_widgets", None)
    if not isinstance(page_widgets, (list, tuple)) or not (
        0 <= page_index < len(page_widgets)
    ):
        return {
            "available": False,
            "reason": "page_index_out_of_range",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Текущая settings page не зарегистрирована в _page_widgets.",
            ),
        }
    widget = page_widgets[page_index]
    page_name = _page_name(host_main_window, page_index)
    nav_label = _current_nav_label(host_main_window)
    search_hits = _search_hits_for_page(page_index)
    display_page = (
        nav_label
        or (search_hits[0]["display_page"] if search_hits else "")
        or page_name
        or f"page {page_index}"
    )
    return {
        "available": True,
        "page_index": page_index,
        "page_name": page_name,
        "display_page": display_page,
        "nav_label": nav_label,
        "widget_class": widget.__class__.__name__ if widget is not None else "",
        "widget_object_name": str(
            getattr(widget, "objectName", lambda: "")() or ""
        ).strip(),
        "search_hits": search_hits,
    }


def _apply_settings_page_open(
    host_main_window: Any | None,
    *,
    page_index: Any,
    method_name: str,
    component_id: str,
    page_id: str = "",
) -> tuple[bool, str]:
    if host_main_window is None:
        return False, "host_main_window is missing"
    try:
        if method_name == "agent_registered_page":
            from gui.agent_settings_navigation import open_registered_page
            open_registered_page(host_main_window, page_id)
            return True, ""
        if method_name:
            method = getattr(host_main_window, method_name, None)
            if not callable(method):
                return False, f"host_main_window has no {method_name}()"
            if method_name == "open_runtime_dependencies_settings":
                method(component_id)
            elif method_name == "_select_search_page":
                method(int(page_index))
            else:
                method()
            return True, ""
        selector = getattr(host_main_window, "_select_page_index", None)
        if not callable(selector):
            return False, "host_main_window has no _select_page_index()"
        selector(int(page_index))
        return True, ""
    except Exception as exc:
        logger.exception("agent.settings.open_page_apply_exception")
        return False, str(exc)


def _search_first_settings_page(query: str) -> dict[str, Any]:
    from gui.search.index import SettingsSearchIndex
    from gui.search.data import PAGE_ATTRS

    results = SettingsSearchIndex().search(query, max_results=1)
    if not results:
        return {}
    entry = results[0].entry
    return {
        "page_id": PAGE_ATTRS.get(entry.page_index, ""),
        "page_index": entry.page_index,
        "page_name": entry.page_name,
        "display_page": entry.display_page,
    }


def _parse_page_index(value: str) -> int | None:
    if value == "":
        return None
    try:
        return int(value)
    except Exception:
        return None


def _page_name(host_main_window: Any | None, page_index: int | None) -> str:
    if host_main_window is None or page_index is None:
        return ""
    page_widgets = getattr(host_main_window, "_page_widgets", None)
    if isinstance(page_widgets, (list, tuple)) and 0 <= page_index < len(page_widgets):
        widget = page_widgets[page_index]
        object_name = str(getattr(widget, "objectName", lambda: "")() or "").strip()
        class_name = widget.__class__.__name__ if widget is not None else ""
        return object_name or class_name
    return ""


def _current_nav_label(host_main_window: Any | None) -> str:
    if host_main_window is None:
        return ""
    nav_list = getattr(host_main_window, "nav_list", None)
    current_item = getattr(nav_list, "currentItem", None)
    if not callable(current_item):
        return ""
    item = current_item()
    if item is None:
        return ""
    text = getattr(item, "text", None)
    if callable(text):
        return str(text() or "").strip()
    return ""


def _search_hits_for_page(page_index: int) -> list[dict[str, Any]]:
    try:
        from gui.search.index import SettingsSearchIndex
    except Exception:
        logger.exception("agent.gui.current_page_search_index_import_failed")
        return []
    try:
        index = SettingsSearchIndex()
    except Exception:
        logger.exception("agent.gui.current_page_search_index_build_failed")
        return []
    hits: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in getattr(index, "_entries", ()):
        if int(getattr(entry, "page_index", -1)) != int(page_index):
            continue
        display_page = str(getattr(entry, "display_page", "") or "").strip()
        source_text = str(getattr(entry, "source_text", "") or "").strip()
        key = f"{display_page}|{source_text}"
        if key in seen:
            continue
        seen.add(key)
        hits.append(
            {
                "display_page": display_page,
                "page_name": str(getattr(entry, "page_name", "") or "").strip(),
                "source_text": source_text,
                "translation": str(getattr(entry, "translation", "") or "").strip(),
                "is_label": bool(getattr(entry, "is_label", False)),
            }
        )
        if len(hits) >= 8:
            break
    return hits


def _int_payload(request: ActionRequest, key: str, default: int) -> int:
    try:
        return max(1, min(50, int(request.input_payload.get(key, default))))
    except Exception:
        return int(default)


def _settings_issues() -> list[dict[str, Any]]:
    try:
        from settings_core.issues import get_settings_issue_reporter

        return [
            issue.as_dict(redact_fallback=True)
            for issue in get_settings_issue_reporter().issues()
        ]
    except Exception:
        logger.exception("agent.settings.issues_read_failed")
        return []


def _filter_settings_issues(
    issues: list[dict[str, Any]],
    *,
    key: str = "",
    owner: str = "",
    severity: str = "",
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for issue in issues:
        if key and str(issue.get("key") or "") != key:
            continue
        if owner and str(issue.get("owner") or "") != owner:
            continue
        if severity and str(issue.get("severity") or "").lower() != severity:
            continue
        result.append(dict(issue))
    return result


def _setting_spec_payload(spec: SettingSpec, *, registry=None) -> dict[str, Any]:
    return {
        "key": spec.key,
        "owner": spec.owner,
        "scope": str(spec.scope),
        "value_type": _type_name(spec.value_type),
        "has_default": bool(spec.has_default),
        "default": "***" if _is_secret_setting(spec, registry=registry) else (_safe_setting_value(spec.default_value()) if spec.has_default else None),
        "choices": [] if _is_secret_setting(spec, registry=registry) else [_safe_setting_value(item) for item in spec.choices or ()],
        "fallback_policy": str(spec.fallback_policy),
        "redact": _is_secret_setting(spec, registry=registry),
        "description": spec.description,
    }


def _is_secret_setting(spec, *, registry=None):
    from settings_modules.agent_settings import is_sensitive
    return is_sensitive(spec, registry)


def _read_setting_value(settings_manager: Any, spec: SettingSpec) -> dict[str, Any]:
    if _is_secret_setting(spec, registry=_settings_registry(settings_manager)):
        return {"available": True, "is_redacted": True, "current": "***",
                "validation_status": "redacted", "value_type": "secret"}
    getter = getattr(settings_manager, "get_setting", None)
    if not callable(getter):
        logger.error("agent.settings.get_setting_unavailable")
        return {
            "available": False,
            "error_code": "agent.settings.get_setting_unavailable",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Settings manager не предоставляет get_setting().",
            ),
            "is_redacted": bool(spec.redact),
            "validation_status": "unavailable",
        }
    try:
        value = getter(spec.key, spec.default_value() if spec.has_default else None)
    except Exception as exc:
        logger.exception("agent.settings.value_read_failed key=%s", spec.key)
        return {
            "available": False,
            "error_code": "agent.settings.value_read_failed",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Не удалось прочитать настройку {key}: {exc}",
            ).format(key=spec.key, exc=exc),
            "is_redacted": bool(spec.redact),
            "validation_status": "read_failed",
        }
    try:
        spec.validate(value)
        validation_status = "valid"
        validation_error = ""
    except Exception as exc:
        validation_status = "invalid"
        validation_error = str(exc)
    return {
        "available": True,
        "is_redacted": bool(spec.redact),
        "current": "***" if spec.redact else _safe_setting_value(value),
        "validation_status": validation_status,
        "validation_error": validation_error,
        "value_type": type(value).__name__,
    }


def _safe_setting_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, tuple):
        return [_safe_setting_value(item) for item in value]
    if isinstance(value, list):
        return [_safe_setting_value(item) for item in value[:50]]
    if isinstance(value, dict):
        return {
            str(key): _safe_setting_value(item)
            for key, item in list(value.items())[:50]
        }
    text = repr(value)
    return text if len(text) <= 500 else text[:497] + "..."


def _type_name(value_type: Any) -> str:
    if isinstance(value_type, tuple):
        return " | ".join(_type_name(item) for item in value_type)
    return str(getattr(value_type, "__name__", value_type))
