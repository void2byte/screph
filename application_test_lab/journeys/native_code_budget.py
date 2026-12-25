"""Scope detached Code admission to one disposable, managed Lab scenario."""

import json
import os

from llm.core.adapters.codegen import get_codegen_status
from llm.core.execution_policy import current_execution_policy
from llm.core.native_execution_policy_proxy import PROXY_ENV

from ..native_code_budget import NativeCodeBudgetServer
from .base import PrerequisiteUnavailable
from .explorer_items_runtime import require_disposable_settings


def register_native_code_budget(ex):
    """Register before Code cleanup, so its process stops before this owner."""
    require_disposable_settings(ex)
    budget = ex.context.model_budget
    if (current_execution_policy() is not budget
            or os.environ.get("SCREPH_MODEL_EXECUTION_POLICY_REQUIRED") != "1"
            or PROXY_ENV in os.environ):
        raise RuntimeError("Detached Code requires the current managed Lab budget owner")
    status = get_codegen_status(settings_manager=ex.selector.settings_manager, discover_models=False)
    if not (status.get("available") and status.get("backend") == "codex"
            and status.get("kind") == "chatgpt" and status.get("model")):
        raise PrerequisiteUnavailable("Detached Code qualification requires a selected native ChatGPT Code model")
    owner = NativeCodeBudgetServer(budget, scenario_id=ex.scenario_id, expected_model=status["model"])
    environment = owner.environment
    evidence = {"status": "registered", "run_id": owner.run_id, "scenario_id": ex.scenario_id,
                "model": status["model"], "shared_parent_budget": True,
                "transport": "authenticated_loopback_metadata_only"}
    environment_attached = True

    def release_environment():
        nonlocal environment_attached
        if not environment_attached:
            return
        if os.environ.get(PROXY_ENV) != environment[PROXY_ENV]:
            raise RuntimeError("Detached Code admission environment changed during the scenario")
        os.environ.pop(PROXY_ENV)
        environment_attached = False
        evidence["launch_environment_released"] = True

    def close():
        try:
            owner.close()
            release_environment()
            evidence["status"] = "closed"
        except Exception:
            evidence["status"] = "failed"
            raise
        finally:
            if os.environ.get(PROXY_ENV) == environment[PROXY_ENV]:
                os.environ.pop(PROXY_ENV, None)
            # No endpoint or bearer value is written to diagnostics or evidence.
            path = ex.output / "native-code-budget.json"
            path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
            evidence["receipt_path"] = str(path)

    ex.defer(close)
    os.environ.update(environment)
    ex.final_evidence["native_code_budget"] = evidence
    # Detached Code retains its captured environment. Remove the parent's copy
    # before launching any generated program through Run and inspect.
    return release_environment
