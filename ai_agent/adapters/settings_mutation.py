"""Agent receipt projection; persistence and CAS belong to Settings owner."""

from collections.abc import Mapping
from os import PathLike

from ai_agent.contracts import ActionResult, ActionStatus
from PySide6.QtCore import QCoreApplication
from settings_modules.agent_settings import AgentSettingError
from settings_modules.application_settings import ApplicationSettingsService
from settings_modules.settings_projections import settings_projection_registry


def settings_action(adapter, request, spec, *, apply=False):
    """Attribute the owner's one durable write; chat history is only a reference."""
    if (not apply or spec.kind in {"settings.list_values", "settings.read_value"}
            or not isinstance(getattr(adapter.settings_manager, "settings_path", None), (str, PathLike))):
        return _settings_action(adapter, request, spec, apply=apply)
    from settings_modules.change_history import (
        current_settings_change, get_settings_history, settings_change,
    )
    history = get_settings_history(adapter.settings_manager)
    current = current_settings_change()
    with settings_change(actor="agent", label=spec.title, history=history,
            action_id=request.request_id,
            session_id=getattr(current, "session_id", "") or getattr(request.context, "session_id", ""),
            task_id=getattr(current, "task_id", ""),
            turn_id=getattr(current, "turn_id", ""),
            model=getattr(current, "model", ""), backend=getattr(current, "backend", "")) as change:
        result = _settings_action(adapter, request, spec, apply=True)
        if change.row_ids:
            from dataclasses import replace
            data = dict(result.output_payload)
            data["settings_history_id"] = change.operation_id
            try:
                history.set_application(change.operation_id, data.get("applied", "not_verified"),
                                        details={"error_code": result.error_code})
            except Exception:
                data["history_receipt_error"] = "settings.history.application_receipt_unavailable"
                return ActionResult.failed(kind=spec.kind, competence=spec.competence,
                    code="agent.settings.history_receipt_unavailable",
                    message=QCoreApplication.translate('SettingsDependenciesAgentAdapter', "Результат применения не удалось записать в историю настроек."), details=data)
            result = replace(result, output_payload=data)
        return result


def _settings_action(adapter, request, spec, *, apply=False):
    from .settings_dependencies import _settings_registry

    service = ApplicationSettingsService(
        adapter.settings_manager, _settings_registry(adapter.settings_manager)
    )
    kind = spec.kind
    preview_token = ""
    try:
        if kind == "settings.list_values":
            data = service.catalog(**dict(request.input_payload))
        elif kind == "settings.read_value":
            data = service.read(str(request.input_payload.get("key") or ""))
        else:
            key = str(request.input_payload.get("key") or "")
            if kind == "settings.patch_values":
                patch = request.input_payload.get("patch")
                revisions = request.input_payload.get("expected_revisions")
            else:
                setting = service._spec(key)
                if kind == "settings.reset_value_to_default":
                    if not setting.has_default:
                        raise AgentSettingError("default_unavailable")
                    value = setting.default_value()
                else:
                    if "value" not in request.input_payload:
                        raise AgentSettingError("value_missing")
                    value = request.input_payload["value"]
                patch = {key: value}
                revisions = {key: request.input_payload.get("expected_revision")}
            before, after = service.prepare(patch, revisions)
            settings_projection_registry.prepare(adapter.settings_manager, after)
            preflight = getattr(
                adapter.host_main_window, "prepare_agent_settings_commit", None
            )
            if callable(preflight):
                preflight(after)
            data = {"before": before, "after": after, "expected_revisions": revisions}
            if key:
                data.update(key=key, before=before[key], after=after[key])
            if apply:
                if not request.confirmed:
                    return ActionResult.blocked(
                        kind=kind,
                        competence=spec.competence,
                        code="agent.settings.confirmation_required",
                        message=QCoreApplication.translate('SettingsDependenciesAgentAdapter', "Изменение настройки не подтверждено."),
                        requires_confirmation=True,
                    )
                try:
                    adapter._previews.consume(request)
                except ValueError:
                    raise AgentSettingError("preview_stale")
                if isinstance(getattr(adapter.settings_manager, "settings_path", None), (str, PathLike)):
                    from settings_modules.application_history import ApplicationSettingsHistory
                    from settings_modules.change_history import current_settings_change
                    change = current_settings_change()
                    task_id = getattr(change, "task_id", "") or request.request_id
                    checkpoint = ApplicationSettingsHistory(adapter.settings_manager).create_checkpoint(
                        QCoreApplication.translate('SettingsDependenciesAgentAdapter', "До изменения настроек агентом"),
                        task_id=(getattr(change, "session_id", "") + ":" + task_id).strip(":"),
                        skip_unavailable=True,
                    )
                    data["settings_checkpoint_id"] = checkpoint["id"]
                receipt = service.apply(patch, revisions)
                data.update(receipt)
                if key:
                    data.update(
                        key=key,
                        before=receipt["before"][key],
                        after=receipt["after"][key],
                    )
                data["applied"] = "not_verified"
                if receipt["persisted"]:
                    try:
                        data["owner_projections"] = settings_projection_registry.notify(
                            adapter.settings_manager, receipt["after"]
                        )
                        if any(
                            isinstance(projection, Mapping)
                            and projection.get("applied") == "failed"
                            for projection in data["owner_projections"]
                        ):
                            data["owner_projection_error"] = (
                                "agent.settings.owner_notification_failed"
                            )
                    except Exception:
                        data["owner_projection_error"] = (
                            "agent.settings.owner_notification_failed"
                        )
                        data["applied"] = "failed"
                notifier = getattr(
                    adapter.host_main_window, "notify_agent_settings_committed", None
                )
                if receipt["persisted"] and callable(notifier):
                    try:
                        data["application"] = notifier(receipt["after"])
                        data["applied"] = data["application"].get(
                            "applied", "not_verified"
                        )
                    except Exception:
                        data["application"] = {
                            "applied": "failed",
                            "error_code": "agent.settings.owner_notification_failed",
                        }
                        data["applied"] = "failed"
                if "owner_projection_error" in data:
                    data["applied"] = "failed"
                if key:
                    try:
                        data["current"] = {"current": service.read(key)["value"]}
                    except Exception:
                        data["current_read_error"] = (
                            "agent.settings.current_read_failed"
                        )
                if not receipt["persisted"]:
                    return ActionResult.failed(
                        kind=kind,
                        competence=spec.competence,
                        code="agent.settings.value_write_rejected",
                        message=QCoreApplication.translate('SettingsDependenciesAgentAdapter',
                            "Изменения действуют в сессии; сохранение не подтверждено."
                        ),
                        details=data,
                    )
                if data["applied"] == "failed":
                    data["adapter_key"] = adapter.key
                    return ActionResult.failed(
                        kind=kind,
                        competence=spec.competence,
                        code="agent.settings.owner_notification_failed",
                        message=QCoreApplication.translate('SettingsDependenciesAgentAdapter',
                            "Настройки сохранены, но их применение завершилось ошибкой."
                        ),
                        details=data,
                    )
            else:
                preview_token = adapter._previews.prepare(request)
        data["adapter_key"] = adapter.key
        return ActionResult(
            status=ActionStatus.APPLIED if apply else ActionStatus.PREVIEW,
            kind=kind,
            competence=spec.competence,
            message=(
                QCoreApplication.translate('SettingsDependenciesAgentAdapter', "Настройки применены.") if apply else QCoreApplication.translate('SettingsDependenciesAgentAdapter', "Настройки прочитаны.")
            ),
            preview_payload={} if apply else data,
            output_payload=data if apply else {},
            preview_token=preview_token,
            requires_confirmation=not apply
            and kind not in {"settings.list_values", "settings.read_value"},
        )
    except AgentSettingError as exc:
        return ActionResult.blocked(
            kind=kind,
            competence=spec.competence,
            code=exc.code,
            message=QCoreApplication.translate('SettingsDependenciesAgentAdapter', "Настройка недоступна или её версия изменилась."),
        )
    except Exception:
        return ActionResult.failed(
            kind=kind,
            competence=spec.competence,
            code="agent.settings.owner_access_failed",
            message=QCoreApplication.translate('SettingsDependenciesAgentAdapter', "Не удалось обратиться к владельцу настроек."),
        )
