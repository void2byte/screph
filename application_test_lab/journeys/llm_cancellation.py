"""Interrupt an actual streamed request and reuse its provider connection."""

from threading import Event

from llm.core.contracts import LLMInvokeRequest
from llm.core.errors import LLMCancelledError
from llm.core.router import LLMRuntimeRouter

from .llm_services import account_ready, selected, worker


def cancellation(ex):
    service, profile, model = selected(ex)
    yield from account_ready(ex, service, profile, model)
    runtime = LLMRuntimeRouter(service)
    received = Event()

    def interrupt():
        try:
            runtime.invoke(LLMInvokeRequest(profile_id=profile.id, model_id=model, feature="test",
                system_prompt="Follow the instruction directly.", user_prompt="Count from 1 to 1000, one number per line.",
                stream=True, on_stream_delta=lambda _delta: received.set(),
                cancel_requested=lambda: ex.cancel_requested or received.is_set()))
        except LLMCancelledError:
            return True
        return False

    interrupted = yield from worker(ex, interrupt, operation="llm.cancel_after_first_delta")
    ex.check("Streaming cancellation closes an actual provider turn", True, interrupted,
             matches=interrupted and received.is_set())
    ex.check("Cancelled request releases its budget ticket", 0, ex.context.model_budget.snapshot()["pending"],
             matches=ex.context.model_budget.snapshot()["pending"] == 0)
    response = yield from worker(ex, lambda: runtime.invoke(LLMInvokeRequest(
        profile_id=profile.id, model_id=model, feature="test", system_prompt="Follow the instruction directly.",
        user_prompt="Return exactly SCREPH_RECOVERED.", cancel_requested=lambda: ex.cancel_requested)))
    ex.check("Same model connection works after cancellation", "SCREPH_RECOVERED", response.text.strip(),
             matches=response.text.strip() == "SCREPH_RECOVERED")
    ex.final_evidence.update(model=response.model, recovery_request_id=response.request_id)
