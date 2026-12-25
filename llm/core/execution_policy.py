"""Optional process execution policy, supplied by an embedding application.

Normal Screph execution has no policy. The standalone test host installs one;
provider code depends only on this small port, never on the testing package.
"""

from contextlib import contextmanager
import os
from threading import RLock

_lock = RLock()
_policy = None


def install_execution_policy(policy):
    global _policy
    with _lock:
        if _policy is not None and _policy is not policy:
            raise RuntimeError("An execution policy is already installed")
        _policy = policy


def remove_execution_policy(policy):
    global _policy
    with _lock:
        if _policy is policy:
            _policy = None


def current_execution_policy():
    with _lock:
        return _policy


def execution_policy_for_dispatch():
    policy = current_execution_policy()
    if policy is None and os.environ.get("SCREPH_MODEL_EXECUTION_POLICY_REQUIRED") == "1":
        from .native_execution_policy_proxy import PROXY_ENV, proxy_from_environment
        if PROXY_ENV in os.environ:
            return proxy_from_environment()
        from .errors import LLMBudgetExceededError
        raise LLMBudgetExceededError("This child process has no model budget owner; inference is disabled")
    return policy


@contextmanager
def governed_request(request, profile, model):
    policy = execution_policy_for_dispatch()
    if policy is None:
        yield request, None
        return
    ticket = policy.admit(request, profile, model)
    try:
        yield ticket.request, ticket
    finally:
        ticket.close()


def require_metered_execution(surface):
    """Fail before dispatch when a host cannot bound an external agent loop."""
    policy = execution_policy_for_dispatch()
    if policy is not None:
        policy.require_metered_execution(surface)
