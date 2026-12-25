"""Explicit Industrial producer context without altering the shared CV base."""
from ...methods.core.nodes import TypedCVMethod
from ...methods.core.types import CVExecutionContext, CVResult, CVResultStatus, is_problem_status
from ..measurement_values import PRODUCER_CONTEXT_KEY


class IndustrialValueContext:
    def run_node_result(self, frame, params, *, context=None):
        ctx = context or CVExecutionContext()
        bound = frame.clone()
        bound.data = dict(bound.data or {})
        bound.data[PRODUCER_CONTEXT_KEY] = {"step_id": str(ctx.step_id or ""), "step_type": self.step_type}
        try:
            result = super().run_node_result(bound, params, context=ctx)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            return CVResult.failure(str(exc), status=CVResultStatus.USER_CONFIG_ERROR,
                                    code="invalid_industrial_values", source=self.step_type)
        if is_problem_status(result.normalized_status()):
            result.values = None
        return result


class IndustrialMeasurementMethod(IndustrialValueContext, TypedCVMethod):
    pass
