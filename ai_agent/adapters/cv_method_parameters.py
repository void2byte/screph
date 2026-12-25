"""Read, freeze, apply and verify method parameters through the CV editor owner.

The editor owns settings and signals. This component owns only identities and
immutable approval evidence; it neither runs a CV method nor edits markup.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import secrets
from typing import Any, Mapping

from jsonschema import Draft202012Validator, ValidationError
from PySide6.QtCore import QCoreApplication

from ..contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from .cv_parameter_schema import method_parameter_contract, normalized_parameters
from .cv_payloads import canonical_json
from .cv_transactions import CVPreviewTransactions

logger = logging.getLogger(__name__)
SOURCE = "cv.method_parameters"


@dataclass(frozen=True)
class MethodParameterSnapshot:
    editor: object
    mode: str
    raw_params: dict[str, Any]
    params: dict[str, Any]
    patch_schema: dict[str, Any]
    revision: str


class CVMethodParameterActions:
    def __init__(self, panel: object, previews: CVPreviewTransactions):
        self.panel = panel
        self.previews = previews
        self._editor = None
        self._source_identity = ""

    def describe(self, spec: ActionSpec) -> tuple[dict | None, ActionResult | None]:
        try:
            state = self._snapshot()
            return {
                "source": SOURCE,
                "revision": state.revision,
                "mode": state.mode,
                "params": state.params,
                "editable_patch_schema": state.patch_schema,
                "read_only_parameters": sorted(
                    set(state.params) - set(state.patch_schema["properties"])
                ),
            }, None
        except Exception as exc:
            return None, _unavailable(spec, exc)

    def dispatch(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
        allow_cross_mode: bool = False,
    ) -> ActionResult:
        try:
            current = self._snapshot()
        except Exception as exc:
            return _unavailable(spec, exc)
        payload, error, token = self.previews.resolve(
            request,
            spec,
            status,
            lambda: self._prepare(
                request, spec, current, allow_cross_mode=allow_cross_mode
            ),
            owner=current.editor,
        )
        if error is not None:
            return error
        assert payload is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentCVParameters",
                    "Будут изменены параметры CV: {keys}. Подтвердите действие.",
                ).format(keys=", ".join(payload["changed_keys"])),
                preview_payload=payload,
                preview_token=token,
                requires_confirmation=True,
            )
        if current.revision != payload["before_revision"]:
            return _blocked(
                spec,
                "agent.cv.param_patch_stale",
                QCoreApplication.translate(
                    "AgentCVParameters",
                    "Операция или её параметры изменились. Повторите чтение и подготовьте действие заново.",
                ),
            )
        return self._apply(spec, current, payload)

    def _snapshot(self) -> MethodParameterSnapshot:
        editor = getattr(self.panel, "method_params_editor", None)
        if editor is None or not all(
            callable(getattr(editor, name, None)) for name in ("get_mode", "get_params")
        ):
            raise ValueError("agent.cv.method_params_api_unavailable")
        if editor is not self._editor:
            self._editor = editor
            self._source_identity = secrets.token_hex(16)
        mode = str(editor.get_mode() or "").strip()
        catalog_mode, definitions, defaults, patch_schema = method_parameter_contract(
            self.panel, mode
        )
        raw_params = dict(editor.get_params())
        raw_json = canonical_json(raw_params)
        if len(raw_json.encode("utf-8")) > 65536:
            raise ValueError("agent.cv.method_parameters_too_large")
        raw_params = json.loads(raw_json)
        params = normalized_parameters(definitions, defaults, raw_params)
        identity = canonical_json(
            {
                "owner": self._source_identity,
                "catalog_mode": catalog_mode,
                "mode": mode,
                "raw_params": raw_params,
                "params": params,
                "patch_schema": patch_schema,
            }
        )
        return MethodParameterSnapshot(
            editor,
            mode,
            raw_params,
            params,
            patch_schema,
            hashlib.sha256(identity.encode("utf-8")).hexdigest(),
        )

    def _prepare(self, request, spec, current, *, allow_cross_mode):
        editor = current.editor
        if not all(
            callable(getattr(editor, name, None))
            for name in ("apply_external_params", "reset_to_defaults", "set_mode")
        ):
            return None, _blocked(
                spec,
                "agent.cv.method_params_mutation_unavailable",
                QCoreApplication.translate(
                    "AgentCVParameters",
                    "Редактор CV не поддерживает изменение и восстановление параметров.",
                ),
            )
        inputs = dict(request.input_payload)
        expected = inputs.get("expected_revision")
        if expected is not None and expected != current.revision:
            return None, _blocked(
                spec,
                "agent.cv.param_patch_stale",
                QCoreApplication.translate(
                    "AgentCVParameters",
                    "Операция или её параметры изменились. Повторите чтение и подготовьте действие заново.",
                ),
            )
        mode = str(inputs.get("mode") or current.mode).strip()
        if mode != current.mode and not allow_cross_mode:
            return None, _blocked(
                spec,
                "agent.cv.cross_mode_patch_not_supported",
                QCoreApplication.translate(
                    "AgentCVParameters",
                    "Это действие изменяет только текущую операцию.",
                ),
            )
        try:
            _, definitions, defaults, patch_schema = method_parameter_contract(
                self.panel, mode
            )
            patch = dict(inputs["patch"])
            canonical_json(patch)
            Draft202012Validator(patch_schema).validate(patch)
            if "rules" in patch:
                from vision.cv_algorithms.layout_regions import validate_layout_rules
                # Only the operation-specific patch schema can admit this key.
                validate_layout_rules(patch["rules"])
            before_target = current.params if mode == current.mode else {}
            after_params = normalized_parameters(
                definitions, defaults, {**before_target, **patch}
            )
            if any(after_params.get(key) != value for key, value in patch.items()):
                raise ValueError("parameter_value_requires_normalization")
        except (ValueError, TypeError, KeyError, ValidationError) as exc:
            return None, ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.invalid_param_patch",
                message=QCoreApplication.translate(
                    "AgentCVParameters",
                    "Параметры не соответствуют схеме параметров операции. Прочитайте допустимые значения и повторите запрос.",
                ),
                details={"reason": str(exc)},
            )
        changed = sorted(
            key for key in after_params if before_target.get(key) != after_params[key]
        )
        if not changed:
            return None, _blocked(
                spec,
                "agent.cv.param_patch_noop",
                QCoreApplication.translate(
                    "AgentCVParameters", "Параметры уже имеют указанные значения."
                ),
            )
        return {
            "adapter_key": "cv",
            "source": SOURCE,
            "mode_before": current.mode,
            "mode_after": mode,
            "before_revision": current.revision,
            "before_params": current.params,
            "before_raw_params": current.raw_params,
            "after_params": after_params,
            "normalized_patch": patch,
            "changed_keys": changed,
            "context_summary": {
                "mode": mode,
                "changed_keys": changed,
                "changed_count": len(changed),
            },
        }, None

    def _apply(self, spec, before, payload):
        editor = before.editor
        try:
            from screen_selector.cv.panel.params import explicit_parameter_edit

            # This owner authorizes a parameter edit only. Its changed signals
            # must not schedule an automatic CV/markup publication after the
            # task has recorded the verified receipt and project revision.
            with explicit_parameter_edit(self.panel):
                if payload["mode_after"] != before.mode:
                    editor.set_mode(payload["mode_after"])
                    editor.reset_to_defaults()
                editor.apply_external_params(dict(payload["normalized_patch"]))
            after = self._snapshot()
            if (
                after.editor is not editor
                or after.mode != payload["mode_after"]
                or after.params != payload["after_params"]
            ):
                raise ValueError("parameter_postcondition_failed")
        except Exception as exc:
            logger.exception("agent.cv.param_patch_apply_failed")
            return self._mutation_failed(spec, before, exc)
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentCVParameters", "Параметры CV изменены и проверены: {keys}."
            ).format(keys=", ".join(payload["changed_keys"])),
            output_payload={
                **payload,
                "applied_after_params": after.params,
                "verification": {
                    "status": "verified",
                    "source": SOURCE,
                    "before_revision": before.revision,
                    "after_revision": after.revision,
                    "changed_keys": payload["changed_keys"],
                    "observed_at": datetime.now(timezone.utc).isoformat(
                        timespec="seconds"
                    ),
                },
                "revert_token": {
                    "kind": spec.kind,
                    "adapter_key": "cv",
                    "competence": spec.competence,
                    "mode": before.mode,
                    "params": before.raw_params,
                    "expected_revision": after.revision,
                },
            },
        )

    def _mutation_failed(self, spec, before, exc):
        restored = self._restore(before)
        message = (
            QCoreApplication.translate(
                "AgentCVParameters",
                "Изменение CV не прошло проверку. Исходные параметры восстановлены.",
            )
            if restored
            else QCoreApplication.translate(
                "AgentCVParameters",
                "Изменение CV завершилось ошибкой; восстановление не подтверждено. Проверьте параметры в редакторе.",
            )
        )
        return ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.param_patch_apply_failed",
            message=message,
            details={
                "source": SOURCE,
                "reason": str(exc),
                "verification": {
                    "status": "failed",
                    "source": SOURCE,
                    "rollback_verified": restored,
                },
            },
        )

    def _restore(self, before: MethodParameterSnapshot) -> bool:
        if getattr(self.panel, "method_params_editor", None) is not before.editor:
            return False
        try:
            editor = before.editor
            from screen_selector.cv.panel.params import explicit_parameter_edit

            with explicit_parameter_edit(self.panel):
                editor.set_mode(before.mode)
                editor.reset_to_defaults()
                editor.apply_external_params(dict(before.raw_params))
            restored = self._snapshot()
            return (
                restored.editor is editor
                and restored.mode == before.mode
                and restored.params == before.params
            )
        except Exception:
            logger.exception("agent.cv.param_patch_restore_failed")
            return False

    def revert(self, token: Mapping[str, Any]) -> ActionResult:
        spec = ActionSpec(
            kind=str(token.get("kind") or "cv.apply_param_patch"),
            competence="cv",
            title="Restore CV method parameters",
        )
        try:
            current = self._snapshot()
            if current.revision != token.get("expected_revision"):
                return _blocked(
                    spec,
                    "agent.cv.param_patch_stale",
                    QCoreApplication.translate(
                        "AgentCVParameters",
                        "Операция или её параметры изменились. Повторите чтение и подготовьте действие заново.",
                    ),
                )
            mode, params = str(token["mode"]), dict(token["params"])
            _, definitions, defaults, _ = method_parameter_contract(self.panel, mode)
            target = MethodParameterSnapshot(
                current.editor,
                mode,
                params,
                normalized_parameters(definitions, defaults, params),
                {},
                "",
            )
        except Exception as exc:
            return _unavailable(spec, exc)
        if not self._restore(target):
            return self._mutation_failed(
                spec, current, ValueError("revert_postcondition_failed")
            )
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentCVParameters",
                "Исходные параметры CV восстановлены и проверены.",
            ),
            output_payload={
                "adapter_key": "cv",
                "reverted_params": target.params,
                "context_summary": {"mode": mode, "reverted": True},
            },
        )


def _blocked(spec, code, message):
    return ActionResult.blocked(
        kind=spec.kind, competence=spec.competence, code=code, message=message
    )


def _unavailable(spec, exc):
    logger.warning(
        "agent.cv.method_parameters_unavailable kind=%s reason=%s",
        spec.kind,
        type(exc).__name__,
    )
    return ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code="agent.cv.method_parameters_unavailable",
        message=QCoreApplication.translate(
            "AgentCVParameters",
            "Не удалось прочитать параметры текущей операции.",
        ),
        details={"reason": str(exc)},
    )
