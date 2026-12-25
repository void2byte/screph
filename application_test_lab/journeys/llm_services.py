"""Real model requests through production adapters, under the run budget."""

import ast
import hashlib
from concurrent.futures import ThreadPoolExecutor

from llm.core.contracts import CodegenRequest, LLMInvokeRequest
from llm.core.errors import LLMNotConfiguredError, LLMAuthError, LLMRateLimitError, LLMModelNotAllowedError
from llm.core.profiles import LLMProfileService
from llm.core.router import LLMRuntimeRouter

from ..model_budget import model_channel
from .base import PrerequisiteUnavailable


def worker(ex, callback, *, operation="llm.request"):
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-model-test")
    # Requests have an independent cancellation/deadline policy. Never leave a
    # worker using the fixture while its GUI/project is being restored.
    ex.defer(pool.shutdown, wait=True, cancel_futures=True)
    with ex.performance.measure(operation):
        future = pool.submit(callback)
        yield ex.wait(future.done, "Configured model operation completed", ex.context.model_budget.limits.request_seconds+15)
        try:
            return future.result()
        except (LLMAuthError, LLMRateLimitError) as error:
            raise PrerequisiteUnavailable(f"Provider unavailable: {error.code}") from error


def selected(ex, role="test", channel=None):
    service = LLMProfileService(ex.selector.settings_manager)
    try:
        return _selected(ex, service, role, channel)
    except (LLMNotConfiguredError, LLMModelNotAllowedError) as error:
        raise PrerequisiteUnavailable(str(error)) from error


def _selected(ex, service, role, channel):
    identity = str(ex.parameters.get("profile_id") or "").strip()
    selection = service.get_role_selection(role)
    # Role assignment rejects ChatGPT codegen with ValueError before invoke.
    # Classify this known product boundary without swallowing unrelated errors.
    if role == "codegen":
        selected_id = identity or service.get_role_selection(role).profile_id
        if selected_id and service.get_profile(selected_id).kind == "chatgpt":
            raise PrerequisiteUnavailable("ChatGPT does not support Screph Code/OpenHands codegen; no model request was sent")
    if identity:
        # An explicit profile must not discard the saved model assigned to this
        # same role. A different explicit profile intentionally uses its own
        # configured model instead of borrowing a role-model from another one.
        profile, model = service.resolve_profile_and_model(
            profile_id=identity, feature=role,
            model_id=selection.model_id if identity == selection.profile_id else "",
        )
    else:
        try:
            profile, model = service.resolve_profile_and_model(feature=role)
        except LLMNotConfiguredError:
            profile = None
        if channel and (profile is None or model_channel(profile, model) != channel):
            candidates = [p for p in service.list_profiles() if p.enabled and model_channel(p, p.model) == channel]
            if len(candidates) != 1:
                raise PrerequisiteUnavailable(f"Select an explicit {channel} profile; available configured profiles: {len(candidates)}")
            profile, model = service.resolve_profile_and_model(profile_id=candidates[0].id, feature=role)
        elif profile is None:
            raise PrerequisiteUnavailable(f"No configured model is assigned to {role}")
    if channel and model_channel(profile, model) != channel:
        raise PrerequisiteUnavailable(f"Selected profile does not use {channel}")
    if profile.kind != "chatgpt":
        from llm.core.lite_runtime import _validate_profile
        try:
            _validate_profile(profile, service.get_api_key(profile.id))
        except LLMNotConfiguredError as error:
            raise PrerequisiteUnavailable(str(error)) from error
    ex.final_evidence["connection"] = {"profile_id": profile.id, "model": model,
                                        "channel": model_channel(profile, model)}
    return service, profile, model


def account_ready(ex, service, profile, model, *, image=False):
    if profile.kind != "chatgpt":
        return
    from llm.core.chatgpt import get_chatgpt_service
    account = get_chatgpt_service(service.settings_manager)
    state = yield from worker(ex, lambda: account.refresh(cancelled=lambda: ex.cancel_requested), operation="llm.account_refresh")
    ex.context.model_budget.observe_account(state)
    ex.final_evidence["account_admission"] = {
        "authenticated": state.authenticated, "revision": state.revision,
        "ordinary_usage_allowed": state.ordinary_usage_allowed,
        "credit_usage_available": state.credit_usage_available, "usage_source": state.usage_source,
        "spend_control_reached": state.credit_usage.spend_control_reached,
        "limit_reached_type": state.credit_usage.limit_reached_type,
    }
    if not state.authenticated:
        raise PrerequisiteUnavailable(f"ChatGPT account is unavailable: {state.error_code or state.status}")
    if not state.usage_available:
        raise PrerequisiteUnavailable("ChatGPT included usage and credit usage are denied or unavailable; no inference was sent")
    match = next((item for item in state.models if item.id == model), None)
    if match is None or (image and "image" not in match.modalities):
        raise PrerequisiteUnavailable("Selected ChatGPT model lacks the required input capability")


def connection(ex):
    channel = ex.scenario_id.split(".")[1]
    service, profile, model = selected(ex, channel=channel)
    yield from account_ready(ex, service, profile, model)
    response = yield from worker(ex, lambda: LLMRuntimeRouter(service).invoke(LLMInvokeRequest(
        profile_id=profile.id, model_id=model, feature="test", system_prompt="Follow the short test instruction.",
        user_prompt="Return exactly SCREPH_LIVE_OK and nothing else.", max_tokens=1024,
        cancel_requested=lambda: ex.cancel_requested)))
    ex.check("Configured model answered the real request", "SCREPH_LIVE_OK", response.text.strip(),
             matches=response.text.strip() == "SCREPH_LIVE_OK")
    ex.final_evidence.update(request_id=response.request_id, latency_ms=response.latency_ms)
    ex.performance.observe("llm.provider_latency", response.latency_ms)
    yield from account_ready(ex, service, profile, model)


def vision(ex):
    from . import cv
    from llm.core.adapters.cv import CVLiteLLMClient
    from screen_selector.cv.auto_tune.ui import prepare_tuning_images
    from vision.auto_tune.base import ImageAnalyzer
    from vision.auto_tune.config import LLMSettings
    import numpy as np
    service, profile, model = selected(ex, role="cv")
    yield from account_ready(ex, service, profile, model, image=True)
    for key, value in (("profile_id", profile.id), ("model_id", model)):
        ex.preserve_setting(f"llm.roles.cv.{key}", value)
    yield from cv.configure(ex)
    cv.source(ex)
    subject = ex.scene.add("ordinary", (10, 10, 620, 340), name="VLM test object")
    ex.scene.click(300, 170)
    yield ex.settle()
    roi, request_image, _ = prepare_tuning_images(ex.panel)
    pixels = np.array(request_image if request_image is not None else roi, copy=True)
    ex.check("CV supplied real image pixels", "nonempty image", list(pixels.shape), matches=bool(pixels.size))
    client = CVLiteLLMClient(LLMSettings(cache_results=False), settings_manager=service.settings_manager)
    analysis = ImageAnalyzer(settings_manager=service.settings_manager).analyze(roi)
    result = yield from worker(ex, lambda: client.suggest_params_sync(
        pixels, "Edges", analysis, user_goal="Выдели чёткий контур основного объекта.",
        cancel_requested=lambda: ex.cancel_requested))
    ex.panel.method_params_editor.apply_external_params(result.params)
    yield ex.settle()
    yield from cv.apply(ex, subject)
    ex.check("VLM parameters execute in the actual processing panel", "nonempty Canny mask",
             int(np.count_nonzero(ex.panel.last_mask)), matches=bool(np.count_nonzero(ex.panel.last_mask)))
    ex.final_evidence.update(params=result.params, image_sha256=hashlib.sha256(pixels.tobytes()).hexdigest(),
                             cv_run_ids=sorted(cv.run_ids(ex, subject)))


def code_generation(ex):
    from llm.core.adapters.codegen import generate_codegen_text
    service, profile, model = selected(ex, role="codegen")
    # The production Codegen contract currently accepts API/local profiles;
    # ChatGPT's inference-only adapter cannot execute an OpenHands tool loop.
    response = yield from worker(ex, lambda: generate_codegen_text(
        status={"profile_id": profile.id, "model_id": model},
        request=CodegenRequest(system_prompt="Return only Python source, no markdown, imports or explanation.",
                              user_prompt="Write def rectangle_area(width, height): returning width times height.",
                              max_tokens=512), settings_manager=service.settings_manager))
    source = response.text.strip()
    tree = ast.parse(source)
    # This bounded smoke test never executes arbitrary model output. Qualify
    # the generated function against a tiny expression grammar before running
    # its exact source; project/Runtime delivery has separate live journeys.
    allowed = (ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.BinOp, ast.Mult, ast.Name, ast.Load)
    valid = (len(tree.body) == 1 and isinstance(tree.body[0], ast.FunctionDef)
             and tree.body[0].name == "rectangle_area" and all(isinstance(node, allowed) for node in ast.walk(tree)))
    ex.check("Screph Code model produced a bounded executable function", "rectangle_area", valid, matches=valid)
    namespace = {"__builtins__": {}}
    exec(compile(tree, "generated_rectangle_area.py", "exec"), namespace)
    actual = [namespace["rectangle_area"](*pair) for pair in ((3, 7), (0, 9), (12, 4))]
    ex.check("Generated function passes independent examples", [21, 0, 48], actual, matches=actual == [21, 0, 48])
    path = ex.output / "generated_rectangle_area.py"
    path.write_text(source+"\n", encoding="utf-8")
    ex.final_evidence.update(script_path=str(path), script_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                             coverage="production Screph Code model adapter; agent tool loops have a separate contract")
