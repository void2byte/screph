"""OpenHands LLM adapter that admits every SDK model call to the active policy.

The OpenHands SDK is optional at import time.  ``governed_openhands_llm_type``
therefore builds a real subclass only after its caller has loaded the pinned SDK.
The subclass deliberately does not serialize its governor: restoring an SDK
object through ``model_dump`` must fail closed instead of restoring an ambient,
unmetered transport.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import isfinite
from typing import Any, Callable

from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse, LLMProfile, LLMUsage
from llm.core.errors import LLMBudgetExceededError
from llm.core.execution_policy import execution_policy_for_dispatch


class OpenHandsGovernanceError(LLMBudgetExceededError):
    """A native SDK route cannot prove that its model call is governed."""


@dataclass(frozen=True)
class _MetricTotals:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float | None = None


@dataclass(frozen=True)
class _Governor:
    policy: Any
    profile: LLMProfile
    model: str
    timeout_seconds: float
    max_output_tokens: int | None
    feature: str = "codegen"

    def assert_compatible(self, llm: Any) -> None:
        if str(getattr(llm, "model", "")) != self.model:
            raise OpenHandsGovernanceError("OpenHands model changed outside the admitted route")
        if int(getattr(llm, "num_retries", 0) or 0) != 0:
            raise OpenHandsGovernanceError("OpenHands retries are disabled while a test policy is active")
        if getattr(llm, "fallback_strategy", None) is not None:
            raise OpenHandsGovernanceError("OpenHands fallback is disabled while a test policy is active")
        timeout = getattr(llm, "timeout", None)
        if timeout is None or float(timeout) > self.timeout_seconds:
            raise OpenHandsGovernanceError("OpenHands request timeout exceeds the active test policy")
        if self.max_output_tokens is not None:
            output = getattr(llm, "max_output_tokens", None)
            if output is None or int(output) > self.max_output_tokens:
                raise OpenHandsGovernanceError("OpenHands output cap exceeds the active test policy")

    def request(self, messages: list[Any], tools: Any, stream: bool) -> LLMInvokeRequest:
        # The policy needs an upper-bound byte estimate, never the actual prompt.
        # Preserve the exact input size using inert characters so the budget does
        # not retain native conversation content.
        message_bytes = _serialized_size(messages)
        tool_bytes = _serialized_size(tools)
        return LLMInvokeRequest(
            profile_id=self.profile.id,
            feature=self.feature,
            system_prompt="\0" * message_bytes,
            user_prompt="\0" * tool_bytes,
            model_id=self.model,
            max_tokens=self.max_output_tokens,
            timeout_seconds=self.timeout_seconds,
            retry_count=0,
            stream=stream,
        )

    def admit(self, messages: list[Any], tools: Any, stream: bool) -> Any:
        ticket = self.policy.admit(self.request(messages, tools, stream), self.profile, self.model)
        required = ("request", "cancelled", "usage", "complete", "close")
        if any(not callable(getattr(ticket, name, None)) for name in required[1:]) or not hasattr(ticket, "request"):
            try:
                ticket.close()
            except Exception:
                pass
            raise OpenHandsGovernanceError("Execution policy returned an unsupported OpenHands budget ticket")
        return ticket


def policy_openhands_limits(policy: Any, configured_timeout: float) -> tuple[float, int | None]:
    """Read only the capability declared by a policy; fail closed if it has none."""
    limits = getattr(policy, "limits", None)
    request_seconds = getattr(limits, "request_seconds", None)
    if type(request_seconds) is not int or request_seconds <= 0:
        raise OpenHandsGovernanceError("Execution policy has no bounded OpenHands request timeout")
    timeout = min(float(configured_timeout), float(request_seconds))
    output_tokens = getattr(limits, "output_tokens", None)
    if type(output_tokens) is not int or output_tokens < 0:
        raise OpenHandsGovernanceError("Execution policy has no valid OpenHands output limit")
    return timeout, output_tokens or None


def governed_openhands_llm_type(llm_type: type) -> type:
    """Return the cached real SDK subclass for ``llm_type`` without SDK imports."""
    return _governed_type(llm_type)


@lru_cache(maxsize=None)
def _governed_type(llm_type: type) -> type:
    # This is intentionally a subclass, rather than a patched SDK method.  The
    # SDK holds the model instance across its agent/condenser lifecycle.
    class GovernedOpenHandsLLM(llm_type):
        def _screph_governor_or_raise(self) -> _Governor:
            governor = getattr(self, "_screph_governor", None)
            if not isinstance(governor, _Governor):
                raise OpenHandsGovernanceError(
                    "Restored or copied OpenHands LLM has no active budget governor"
                )
            governor.assert_compatible(self)
            return governor

        def model_copy(self, *, update=None, deep=False):
            # Pydantic deep-copies private state, including policy locks.  No SDK
            # path needs a deep LLM clone; refusing it avoids a second untracked
            # governor while shallow condenser copies keep the same owner.
            if deep:
                raise OpenHandsGovernanceError("Deep OpenHands LLM copies are unsupported under a test policy")
            governor = self._screph_governor_or_raise()
            update = dict(update or {})
            prohibited = {
                "model", "base_url", "api_key", "api_version",
                "provider_connection_id", "auth_type", "subscription_vendor",
                "fallback_strategy", "num_retries", "litellm_extra_body",
                "extra_headers", "aws_access_key_id", "aws_secret_access_key",
                "aws_session_token", "aws_region_name", "aws_profile_name",
                "aws_role_name", "aws_session_name", "aws_bedrock_runtime_endpoint",
            }
            if prohibited.intersection(update):
                raise OpenHandsGovernanceError("OpenHands copy changes its admitted route")
            copied = super().model_copy(update=update, deep=False)
            object.__setattr__(copied, "_screph_governor", governor)
            governor.assert_compatible(copied)
            return copied

        def completion(self, messages, tools=None, add_security_risk_prediction=False, on_token=None, call_context=None, **kwargs):
            return self._screph_invoke(
                messages, tools, on_token, kwargs,
                lambda bounded, token, safe_kwargs: llm_type.completion(
                    bounded, messages, tools,
                    add_security_risk_prediction=add_security_risk_prediction,
                    on_token=token, call_context=call_context, **safe_kwargs,
                ),
            )

        def responses(self, messages, tools=None, include=None, store=None, add_security_risk_prediction=False, on_token=None, call_context=None, **kwargs):
            return self._screph_invoke(
                messages, tools, on_token, kwargs,
                lambda bounded, token, safe_kwargs: llm_type.responses(
                    bounded, messages, tools, include=include, store=store,
                    add_security_risk_prediction=add_security_risk_prediction,
                    on_token=token, call_context=call_context, **safe_kwargs,
                ),
            )

        async def acompletion(self, *args, **kwargs):
            raise OpenHandsGovernanceError("Async OpenHands completion is unsupported by the synchronous budget adapter")

        async def aresponses(self, *args, **kwargs):
            raise OpenHandsGovernanceError("Async OpenHands responses are unsupported by the synchronous budget adapter")

        def _screph_invoke(self, messages: list[Any], tools: Any, on_token: Callable[[Any], None] | None, kwargs: dict[str, Any], invoke: Callable[[Any, Callable[[Any], None] | None, dict[str, Any]], Any]):
            governor = self._screph_governor_or_raise()
            ticket = governor.admit(messages, tools, bool(getattr(self, "stream", False)))
            usage_before = _metric_totals(self)
            try:
                request = ticket.request
                if int(getattr(request, "retry_count", 0) or 0) != 0:
                    raise OpenHandsGovernanceError("Execution policy did not disable OpenHands retries")
                if getattr(request, "timeout_seconds", None) is None:
                    raise OpenHandsGovernanceError("Execution policy did not bound the OpenHands request")
                if ticket.cancelled():
                    raise OpenHandsGovernanceError("OpenHands request cancelled before dispatch")
                safe_kwargs = _bounded_call_kwargs(
                    kwargs,
                    ticket.request,
                )
                bounded = self.model_copy(update={
                    "timeout": min(float(self.timeout), float(request.timeout_seconds)),
                    "max_output_tokens": getattr(request, "max_tokens", None),
                })
                # ``model_copy`` refuses route-affecting updates.  The timeout
                # and output cap can only become stricter under the ticket.
                governor.assert_compatible(bounded)

                def guarded_token(chunk: Any) -> None:
                    if ticket.cancelled():
                        raise OpenHandsGovernanceError("OpenHands request cancelled while streaming")
                    delta = _chunk_text(chunk)
                    if delta:
                        ticket.request.on_stream_delta and ticket.request.on_stream_delta(delta)
                    if on_token is not None:
                        on_token(chunk)

                response = invoke(
                    bounded,
                    guarded_token if on_token is not None or getattr(self, "stream", False) else None,
                    safe_kwargs,
                )
                usage, cost = _usage_delta(usage_before, _metric_totals(bounded, response))
                ticket.complete(LLMInvokeResponse(
                    text="", profile_id=governor.profile.id, model=governor.model,
                    usage=usage, cost_usd=cost,
                ))
                return response
            except Exception:
                # A failed/cancelled provider call can still have consumed tokens.
                # Report known deltas, then retain the reservation for the unknown
                # remainder when the ticket closes as interrupted.
                usage, _ = _usage_delta(usage_before, _metric_totals(self))
                if usage.total_tokens:
                    ticket.usage(usage)
                raise
            finally:
                ticket.close()

    GovernedOpenHandsLLM.__name__ = f"Governed{llm_type.__name__}"
    GovernedOpenHandsLLM.__qualname__ = GovernedOpenHandsLLM.__name__
    GovernedOpenHandsLLM.__module__ = __name__
    # Pydantic/SDK persistence resolves classes through the module name.  The
    # governor itself deliberately remains private and is therefore absent on
    # a deserialize; the next pre-dispatch check fails closed.
    globals()[GovernedOpenHandsLLM.__name__] = GovernedOpenHandsLLM
    return GovernedOpenHandsLLM


def install_openhands_governor(llm: Any, *, policy: Any, profile: LLMProfile, model: str, timeout_seconds: float, max_output_tokens: int | None) -> Any:
    """Bind the policy owner to an already-created governed SDK instance."""
    checker = getattr(llm, "_screph_governor_or_raise", None)
    if not callable(checker):
        raise OpenHandsGovernanceError("OpenHands governor requires the runtime SDK subclass")
    object.__setattr__(llm, "_screph_governor", _Governor(
        policy=policy, profile=profile, model=model,
        timeout_seconds=timeout_seconds, max_output_tokens=max_output_tokens,
    ))
    checker()
    return llm


def require_governed_openhands_llm(llm: Any) -> None:
    """Fail before ``conversation.run`` if policy-governed state was lost."""
    if execution_policy_for_dispatch() is None:
        return
    checker = getattr(llm, "_screph_governor_or_raise", None)
    if not callable(checker):
        raise OpenHandsGovernanceError("OpenHands LLM is not instrumented for the active test policy")
    checker()


def require_governed_openhands_agent(agent: Any) -> None:
    """Check the primary and condenser LLMs that can dispatch during a turn."""
    require_governed_openhands_llm(getattr(agent, "llm", None))
    condenser = getattr(agent, "condenser", None)
    condenser_llm = getattr(condenser, "llm", None)
    if condenser_llm is not None:
        require_governed_openhands_llm(condenser_llm)


def _serialized_size(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, (str, bytes, bytearray)):
        return len(value.encode("utf-8") if isinstance(value, str) else value)
    if isinstance(value, dict):
        return sum(_serialized_size(key) + _serialized_size(item) for key, item in value.items())
    if isinstance(value, (list, tuple, set)):
        return sum(_serialized_size(item) for item in value)
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return _serialized_size(dump(mode="json"))
        except Exception:
            pass
    return len(str(value).encode("utf-8", errors="replace"))


_ROUTE_OR_RETRY_KWARGS = frozenset({
    "model", "api_base", "base_url", "api_key", "api_version",
    "custom_llm_provider", "provider", "deployment", "deployment_id",
    "num_retries", "max_retries", "retry_multiplier", "retry_min_wait",
    "retry_max_wait", "fallback_strategy",
    "azure_endpoint", "azure_ad_token", "azure_ad_token_provider",
    "aws_access_key_id", "aws_secret_access_key", "aws_session_token",
    "aws_region_name", "aws_profile_name", "aws_role_name", "aws_session_name",
    "aws_bedrock_runtime_endpoint", "vertex_project", "vertex_location",
    "vertex_credentials",
})
_TRANSPORT_OVERRIDE_KWARGS = frozenset({
    "request_timeout", "extra_body", "extra_headers", "litellm_extra_body",
    "stream_options", "client", "http_client", "transport",
})
_OUTPUT_KWARGS = frozenset({"max_tokens", "max_completion_tokens", "max_output_tokens"})
# These are ordinary generation controls.  Pinned SDK agent callsites do not
# supply any arbitrary kwargs (make_llm_completion passes only named API
# arguments), but retaining this finite set supports direct condenser/title
# calls without granting a LiteLLM transport escape hatch.
_GENERATION_KWARGS = frozenset({
    "temperature", "top_p", "top_k", "seed", "stop",
    "frequency_penalty", "presence_penalty", "logit_bias", "response_format",
    "tool_choice", "parallel_tool_calls", "reasoning_effort", "reasoning",
    "prompt_cache_key", "stream",
})


def _bounded_call_kwargs(kwargs: dict[str, Any], request: LLMInvokeRequest) -> dict[str, Any]:
    """Permit finite generation controls and only stricter ticket limits."""
    supplied = dict(kwargs)
    prohibited = (_ROUTE_OR_RETRY_KWARGS | _TRANSPORT_OVERRIDE_KWARGS).intersection(supplied)
    if prohibited:
        names = ", ".join(sorted(prohibited))
        raise OpenHandsGovernanceError(f"OpenHands call overrides its admitted route or retry policy: {names}")

    if "timeout" in supplied:
        timeout = supplied["timeout"]
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not isfinite(timeout) or timeout <= 0):
            raise OpenHandsGovernanceError("OpenHands call timeout must be a positive numeric value")
        if request.timeout_seconds is None or float(timeout) > float(request.timeout_seconds):
            raise OpenHandsGovernanceError("OpenHands call timeout exceeds its admitted ticket")

    # SDK selects one spelling by provider, but any of these keys can still be
    # forwarded by LiteLLM. Validate all spellings regardless of entrypoint.
    for key in _OUTPUT_KWARGS.intersection(supplied):
        value = supplied[key]
        if isinstance(value, bool) or type(value) is not int or value <= 0:
            raise OpenHandsGovernanceError(f"OpenHands {key} must be a positive integer")
        if request.max_tokens is not None and value > request.max_tokens:
            raise OpenHandsGovernanceError(f"OpenHands {key} exceeds its admitted output cap")
    allowed = _GENERATION_KWARGS | _OUTPUT_KWARGS | {"timeout"}
    unknown = set(supplied).difference(allowed)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise OpenHandsGovernanceError(f"OpenHands call has unsupported policy-governed kwargs: {names}")
    return supplied


def _chunk_text(chunk: Any) -> str:
    if isinstance(chunk, str):
        return chunk
    if isinstance(chunk, dict):
        return str(chunk.get("text") or chunk.get("content") or "")
    return str(getattr(chunk, "text", "") or getattr(chunk, "content", "") or "")


def _metric_totals(llm: Any, response: Any = None) -> _MetricTotals:
    metrics = getattr(response, "metrics", None) or getattr(llm, "metrics", None)
    if metrics is None:
        return _MetricTotals()
    usage = getattr(metrics, "accumulated_token_usage", None)
    return _MetricTotals(
        prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
        completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
        cache_read_tokens=int(getattr(usage, "cache_read_tokens", 0) or 0),
        cache_write_tokens=int(getattr(usage, "cache_write_tokens", 0) or 0),
        # SDK snapshots initialize this field to 0.0 even when the provider did
        # not report a price.  Preserve that unknown state for the ticket.
        cost_usd=(
            float(getattr(metrics, "accumulated_cost", 0.0))
            if float(getattr(metrics, "accumulated_cost", 0.0) or 0.0) > 0.0
            else None
        ),
    )


def _usage_delta(before: _MetricTotals, after: _MetricTotals) -> tuple[LLMUsage, float | None]:
    prompt = max(0, after.prompt_tokens - before.prompt_tokens)
    completion = max(0, after.completion_tokens - before.completion_tokens)
    cache_read = max(0, after.cache_read_tokens - before.cache_read_tokens)
    cache_write = max(0, after.cache_write_tokens - before.cache_write_tokens)
    cost = None if after.cost_usd is None else max(0.0, after.cost_usd - (before.cost_usd or 0.0))
    return LLMUsage(
        prompt_tokens=prompt, completion_tokens=completion,
        total_tokens=prompt + completion, cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
    ), cost
