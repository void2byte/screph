"""One OpenHands model configuration for API, proxy and local connections."""


def openhands_provider_identity(llm) -> tuple[str, str]:
    """Use the same provider resolver as the SDK, without persisting credentials."""
    from litellm import get_llm_provider

    try:
        _, provider, _, base = get_llm_provider(model=llm.model, api_base=llm.base_url)
    except Exception:
        # Unknown manual routes cannot establish that two models share a provider.
        return llm.model, llm.base_url or ""
    return provider, base or llm.base_url or ""


def build_openhands_llm(llm_type, status, *, api_key, usage_id, canonical_name=""):
    from pydantic import SecretStr
    from llm.core.execution_policy import execution_policy_for_dispatch

    kind = str(status.get("kind") or "").lower()
    model = str(status.get("model") or "").strip()
    if kind == "chatgpt" or not model:
        raise ValueError("OpenHands requires an API or local model selection")
    if kind == "proxy" and not model.startswith("litellm_proxy/"):
        model = f"litellm_proxy/{model}"
    configured_timeout = float(status.get("timeout_seconds") or 300)
    policy = execution_policy_for_dispatch()
    policy_timeout = None
    policy_output_tokens = None
    if policy is not None:
        # Importing the native adapter only after a policy was selected keeps
        # ordinary LLM configuration independent of the optional SDK runtime.
        from runtime.agent_hosts.openhands.governed_llm import policy_openhands_limits
        policy_timeout, policy_output_tokens = policy_openhands_limits(policy, configured_timeout)
    kwargs = {
        "model": model, "usage_id": usage_id, "stream": True,
        "timeout": policy_timeout if policy_timeout is not None else configured_timeout,
        "num_retries": 0 if policy is not None else int(status.get("retry_count", 2)),
    }
    if policy is not None:
        # Never allow the SDK to retry or route to another model while the
        # Test Lab owns a request ticket.
        kwargs["fallback_strategy"] = None
        if policy_output_tokens is not None:
            kwargs["max_output_tokens"] = policy_output_tokens
    if api_key:
        kwargs["api_key"] = SecretStr(api_key)
    base = str(status.get("api_base") or status.get("base_url") or "").strip()
    if base:
        kwargs["base_url"] = base
    canonical_name = canonical_name or str(status.get("model_canonical_name") or "")
    if canonical_name and canonical_name != model:
        kwargs["model_canonical_name"] = canonical_name
    if policy is None:
        return llm_type(**kwargs)
    from llm.core.contracts import LLMProfile
    from runtime.agent_hosts.openhands.governed_llm import (
        governed_openhands_llm_type,
        install_openhands_governor,
    )

    profile_id = str(status.get("profile_id") or status.get("id") or "openhands")
    profile = LLMProfile(
        id=profile_id,
        label=str(status.get("profile_label") or status.get("provider") or profile_id),
        kind="proxy" if kind == "proxy" else "direct",
        model=model,
        api_base=base or None,
        timeout_seconds=float(policy_timeout),
        retry_count=0,
    )
    # Build the runtime subclass from the resolved kwargs exactly once.  SDK
    # model_dump() always redacts SecretStr fields, so remarshal would discard
    # the API credential before its first provider request.
    governed_llm = governed_openhands_llm_type(llm_type)(**kwargs)
    return install_openhands_governor(
        governed_llm,
        policy=policy,
        profile=profile,
        model=model,
        timeout_seconds=float(policy_timeout),
        max_output_tokens=policy_output_tokens,
    )


def record_openhands_usage(route, usage, *, latency_ms, status, error_code=""):
    """Reuse the normal usage journal without prompts, keys or native state."""
    import time
    from llm.core.usage import LLMUsageEvent, LLMUsageStore

    if not route or usage.get("total_tokens") is None:
        return
    LLMUsageStore().append(LLMUsageEvent(
        timestamp=time.time(), feature=route["feature"], profile_id=route["profile_id"], model=route["model_id"],
        prompt_tokens=usage.get("prompt_tokens", 0), completion_tokens=usage.get("completion_tokens", 0),
        total_tokens=usage["total_tokens"], cost_usd=usage.get("cost_usd"),
        latency_ms=latency_ms, status=status, error_code=error_code,
    ))
