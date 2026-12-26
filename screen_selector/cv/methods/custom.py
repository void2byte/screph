"""CV registry adapters. Execution services never receive a panel or CVFrame."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
import math
import numpy as np
from PySide6.QtCore import QCoreApplication

from .core.base import BaseCVMethod
from .core.schema import ParamDef
from .core.types import (CVExecutionContext, CVExecutionMode, CVInputPort,
                                  CVOutputPort, CVResult, CVResultStatus)
from ..programmable.contracts import ContractError, default_params, resolve_contract, validate_published_source
from ..programmable.payloads import validate_inputs, validate_outputs


def _limit(params, key, minimum, maximum):
    value = float(params.get(key, minimum))
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ContractError(f"{key} must be between {minimum} and {maximum}.")
    return value


def declared_frame_inputs(frame, params, operation_type, *, single=False):
    """Linear/single runners explicitly bind only the method's declared inputs."""
    contract = resolve_contract(params, operation_type)
    if not contract.inputs:
        raise ContractError("A method without inputs requires a graph.")
    if not contract.supports_linear:
        raise ContractError("List inputs and repeated input or output kinds require a graph. Connect each port by name.")
    if single and not contract.supports_single_image:
        raise ContractError("This method requires graph connections; a single method receives only an image.")
    return {p.key: (getattr(frame, p.kind).value if p.kind == "values" else getattr(frame, p.kind, None)) for p in contract.inputs
            if (not single or p.kind == "image") and getattr(frame, p.kind, None) is not None}


class CustomCVMethod(BaseCVMethod):
    category = "custom"
    supports_headless = True
    settings_dependency_keys = ()
    has_instance_ports = True
    replace_derived_payloads = True

    def get_default_params(self, panel):
        return default_params(self.step_type)

    def get_params_schema(self, panel):
        defaults = self.get_default_params(panel)
        return tuple(ParamDef(key, key, "json" if isinstance(value, dict) else
                             "bool" if isinstance(value, bool) else "int" if isinstance(value, int)
                             else "float" if isinstance(value, float) else "str", value)
                     for key, value in defaults.items())

    def get_input_ports(self):
        return tuple(CVInputPort(p.key, p.kind, p.key, p.optional)
                     for p in resolve_contract({}, self.step_type).inputs)

    def get_output_ports(self):
        return tuple(CVOutputPort(p.key, p.kind, p.key, p.optional)
                     for p in resolve_contract({}, self.step_type).outputs)

    def resolve_descriptor(self, params):
        contract = resolve_contract(params, self.step_type)
        return replace(self.get_descriptor(),
                       inputs=tuple(CVInputPort(p.key, p.kind, p.key, p.optional, multi_input=p.multi_input)
                                    for p in contract.inputs),
                       outputs=tuple(CVOutputPort(p.key, p.kind, p.key, p.optional) for p in contract.outputs),
                       supports_ui=contract.supports_single_image)

    def run_node_result(self, frame, params, *, context=None):
        ctx = context or CVExecutionContext()
        try:
            contract = resolve_contract(params, self.step_type)
            if not ctx.allow_custom_execution and not (
                self.step_type == "python_code" and ctx.allow_python_code_preview
            ):
                raise ContractError("Programmable operations require an explicit Run/Apply action or an authorized Python code preview.")
            values = ctx.connected_inputs
            if values is None:
                values = declared_frame_inputs(frame, params, self.step_type,
                                               single=ctx.mode != CVExecutionMode.PIPELINE)
            from ..programmable.values import CVValuePayload
            inputs = validate_inputs(contract, values)
            def cancelled():
                if ctx.checkpoint is not None:
                    ctx.checkpoint()
                return False
            cancelled()
            if self.step_type == "python_code":
                if params.get("trusted_code") is not True:
                    raise ContractError("Review the source and enable trusted local code execution first.")
                from ..programmable.code_process import execute_code
                source = validate_published_source(params)
                outputs = execute_code(source, inputs,
                    timeout_seconds=_limit(params, "timeout_seconds", 0.1, 300),
                    memory_limit_mb=int(_limit(params, "memory_limit_mb", 128, 8192)),
                    cancel_requested=cancelled,
                    python_executable=ctx.python_executable)
                metrics = {"custom_method_revision": int(params.get("revision", 0)),
                           "custom_method_source_digest": params.get("source_digest", "")}
            else:
                if not inputs:
                    raise ContractError("A VLM request requires at least one connected input.")
                from ..programmable.llm_execution import execute_ai_request
                from ..programmable.model_route import prepare_route
                if not str(params.get("instruction", "")).strip():
                    raise ContractError("Enter an instruction for the model before running the VLM request.")
                if any(p.kind in {"image", "mask"} and p.key in inputs for p in contract.inputs) and params.get("allow_image_upload") is not True:
                    raise ContractError("Enable sending connected images to the selected model first.")
                settings = getattr(getattr(ctx.panel, "mw", None), "settings_manager", None)
                if settings is None:
                    raise ContractError("The selected model settings are unavailable.")
                route = prepare_route(params, settings_manager=settings, role="agent")
                outcome = execute_ai_request(str(params.get("instruction", "")), inputs, contract,
                    route=route, timeout_seconds=_limit(params, "timeout_seconds", 1, 300),
                    cancel_requested=cancelled)
                outputs, metrics = outcome.outputs, outcome.metrics
            cancelled()
            outputs = validate_outputs(contract, outputs, inputs,
                                       spatial_shape=getattr(frame.working_image, "shape", None))
            # Only unambiguous kinds can also be represented on a CVFrame.
            counts = Counter(port.kind for port in contract.outputs)
            for port in contract.outputs:
                if port.kind == "values":
                    outputs[port.key] = CVValuePayload(outputs[port.key])
            payload = {port.kind: outputs[port.key] for port in contract.outputs if counts[port.kind] == 1}
            from ..utils.geometry_preview import build_geometry_preview
            # The overview shows the first output of each kind. The trace
            # and downstream edges retain every named output independently.
            overview = {}
            for port in contract.outputs:
                overview.setdefault(port.kind, outputs[port.key])
            preview = build_geometry_preview(
                image=overview.get("image"), mask=overview.get("mask"),
                contours=overview.get("contours"), detections=overview.get("detections"),
                elements=overview.get("elements"), reference_image=frame.working_image,
            )
            empty = all(not np.any(outputs[p.key]) if p.kind == "mask"
                        else False if p.kind in {"image", "values"} else not outputs[p.key]
                        for p in contract.outputs)
            return CVResult(**payload, metrics={**metrics, "custom_method_contract_digest": contract.digest},
                            port_outputs=outputs,
                            preview_qimg=preview, data={"declared_result_kinds": list(payload)},
                            status=CVResultStatus.OK_EMPTY if empty else CVResultStatus.OK,
                            replace_derived_payloads=True)
        except ContractError as exc:
            return CVResult.failure(str(exc), status=CVResultStatus.USER_CONFIG_ERROR,
                                    code="custom_method_contract", source=self.step_type)
        except Exception as exc:
            from runtime.job_interruption import JobCancelled
            if isinstance(exc, JobCancelled):
                raise
            code = str(getattr(exc, "code", "") or getattr(exc, "error_code", "") or "custom_method_execution")
            from ..programmable.code_process import CodeExecutionError
            details = {"code_failure": exc.diagnostics} if isinstance(exc, CodeExecutionError) and exc.diagnostics else {}
            return CVResult.failure(str(exc), code=code, source=self.step_type,
                                    details=details,
                                    metrics={"custom_method_error_code": code})


class PythonCodeCVMethod(CustomCVMethod):
    name = "PythonCode"
    step_type = "python_code"

    @property
    def display_name(self):
        return QCoreApplication.translate("CustomCVMethod", "Код Python")


class AIRequestCVMethod(CustomCVMethod):
    name = "AIRequest"
    step_type = "ai_request"
    settings_dependency_keys = ("llm",)

    @property
    def display_name(self):
        return QCoreApplication.translate("CustomCVMethod", "Запрос к модели VLM")
