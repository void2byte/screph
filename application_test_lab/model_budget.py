"""Run-owned model limits and metadata; never retain prompts or credentials."""

from dataclasses import asdict, dataclass, replace
from threading import Condition, RLock, get_ident
from time import monotonic
from urllib.parse import urlsplit

from llm.core.errors import LLMBudgetExceededError
from .model_token_window import TokenWindow
from .model_token_day import TokenDay


@dataclass(frozen=True)
class ModelLimits:
    enabled: bool = True
    total_tokens: int = 0
    output_tokens: int = 0
    requests: int = 200
    request_seconds: int = 300
    native_request_seconds: int = 1800
    daily_tokens: int = 500_000_000
    window_tokens: int = 0
    window_seconds: int = 900
    audio_seconds: int = 20

    def validated(self):
        if type(self.enabled) is not bool:
            raise ValueError("Invalid model limit: enabled")
        for key in ("total_tokens", "output_tokens", "window_tokens", "daily_tokens"):
            value = getattr(self, key)
            if type(value) is not int or value < 0:
                raise ValueError(f"Invalid model limit: {key}")
        bounds = {"requests": (1, 10_000), "request_seconds": (10, 3600),
                  "native_request_seconds": (10, 7200), "window_seconds": (1, 86_400),
                  "audio_seconds": (3, 60)}
        for key, (minimum, maximum) in bounds.items():
            value = getattr(self, key)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"Invalid model limit: {key}")
        if self.enabled and self.total_tokens and self.output_tokens > self.total_tokens:
            raise ValueError("Output limit exceeds the run token budget")
        return self

    @classmethod
    def from_document(cls, document):
        if not isinstance(document, dict) or set(document).difference(asdict(cls())):
            raise ValueError("Invalid model limits")
        return cls(**document).validated()


def model_channel(profile, model):
    if profile.kind == "chatgpt":
        return "chatgpt"
    host = urlsplit(profile.api_base or "").hostname
    if (profile.id in {"ollama_local", "lmstudio_local"}
            or model.startswith(("ollama/", "ollama_chat/", "lm_studio/", "local/"))
            or host in {"localhost", "127.0.0.1", "::1"}):
        return "local"
    return "api"


class ModelBudget:
    def __init__(self, *, daily_usage=None):
        self.lock = RLock()
        self.condition = Condition(self.lock)
        self.window = TokenWindow()
        self.day = daily_usage if daily_usage is not None else TokenDay()
        self.interactive_review = False
        self.review_owner_thread = None
        self.pending_review = None
        self.review_history = []
        self.ceilings_removed = False
        self._review_serial = 0
        self.limits = ModelLimits()
        self.active = False
        self.stopped = ""
        self.records = []
        self._tickets = set()
        self.run_id = ""
        self.account_limits = []

    def begin(self, run_id, limits):
        with self.lock:
            if self._tickets:
                raise RuntimeError("Previous model requests have not stopped")
            self.run_id = run_id
            self.limits = limits.validated()
            self.records = []
            self.account_limits = []
            self.stopped = ""
            self.pending_review = None
            self.review_history = []
            self.ceilings_removed = False
            self.active = True

    def end(self):
        with self.lock:
            self.active = False
            self.condition.notify_all()

    def cancel(self):
        with self.lock:
            self.active = False
            self.condition.notify_all()

    def configure_review(self, enabled, *, owner_thread=None):
        with self.lock:
            self.interactive_review = bool(enabled)
            self.review_owner_thread = owner_thread

    def _rolling(self):
        return dict(self.window.snapshot(monotonic(), self.limits.window_seconds),
                    seconds=self.limits.window_seconds, limit_tokens=self.limits.window_tokens,
                    ceilings_removed=self.ceilings_removed, enabled=self.limits.enabled)

    def _daily(self):
        return dict(self.day.snapshot(), limit_tokens=self.limits.daily_tokens,
                    ceilings_removed=self.ceilings_removed, enabled=self.limits.enabled)

    @property
    def ceilings_active(self):
        return self.limits.enabled and not self.ceilings_removed

    def _limit_hit(self, reason, kind, *, model="", reservation=0):
        if not self.ceilings_active:
            return
        if not self.interactive_review:
            self.stopped = self.stopped or reason
            return
        if self.pending_review is None:
            self._review_serial += 1
            self.pending_review = dict(review_id=f"{self.run_id}:{self._review_serial}", reason=reason,
                                       kind=kind, model=model, pending_reservation=reservation)
            self.condition.notify_all()

    def _wait_for_review(self, cancel_requested=None):
        # Condition.wait releases the RLock so Qt can resolve/cancel the review.
        if self.pending_review and self.review_owner_thread == get_ident():
            self._reject("Model limit review cannot wait on the GUI thread")
        while self.pending_review is not None and self.active and not self.stopped:
            if cancel_requested and cancel_requested():
                return False
            self.condition.wait(timeout=0.1)
        return bool(self.active and not self.stopped)

    def resolve_review(self, review_id, *, proceed, limits=None, remove_ceilings=False, origin="operator"):
        with self.lock:
            review = self.pending_review
            if not self.active or review is None or review["review_id"] != review_id:
                raise ValueError("This limit review is no longer active")
            if proceed:
                updated = (limits or self.limits).validated()
                if updated.enabled and not remove_ceilings:
                    reserve = review["pending_reservation"]
                    if (updated.total_tokens and self._charged() + reserve > updated.total_tokens
                            or updated.daily_tokens and self.day.snapshot()["tokens"] >= updated.daily_tokens
                            or updated.window_tokens and self.window.snapshot(monotonic(), updated.window_seconds)["tokens"] + reserve > updated.window_tokens
                            or updated.output_tokens and any(r["completion_tokens"] > updated.output_tokens for r in self.records)
                            or updated.output_tokens and any(getattr(t, "output_bytes", 0) >= updated.output_tokens * 4 for t in self._tickets)
                            or review["kind"] == "requests" and len(self.records) >= updated.requests):
                        raise ValueError("The new limit is still below the current usage or the required reserve.")
                self.limits = updated
                self.ceilings_removed = bool(remove_ceilings)
            else:
                self.stopped = review["reason"]
            self.review_history.append(dict(review, action="continue" if proceed else "stop",
                                            origin=origin, ceilings_removed=self.ceilings_removed, limits=asdict(self.limits)))
            self.pending_review = None
            self.condition.notify_all()

    def _admission_available(self, reserve, model, cancel_requested=None):
        if self.pending_review is not None:
            if not self._wait_for_review(cancel_requested):
                self._reject(self.stopped or "Model limit review was cancelled")
            return False  # Recompute reservations with the amended limits.
        self._check_admission()
        if not self.ceilings_active:
            return True
        if len(self.records) >= self.limits.requests:
            reason, kind = "Test run model request limit reached", "requests"
        elif self.limits.daily_tokens and self._daily()["tokens"] >= self.limits.daily_tokens:
            reason, kind = "Daily reported token budget reached", "daily_tokens"
        elif self.limits.total_tokens and self._charged() + reserve > self.limits.total_tokens:
            reason, kind = "Test run token reservation would exceed its budget", "total_tokens"
        elif self.limits.window_tokens and self._rolling()["tokens"] + reserve > self.limits.window_tokens:
            reason, kind = "Token reservation would exceed the sliding window budget", "window_tokens"
        else:
            return True
        self._limit_hit(reason, kind, model=model, reservation=reserve)
        if self.stopped:
            self._reject(reason)
        return False

    def _observe_limits(self, row):
        if not self.ceilings_active or self.stopped:
            return
        if self.limits.total_tokens and self._charged() > self.limits.total_tokens:
            self._limit_hit("Reported model usage exceeded the test budget", "total_tokens", model=row["model"])
        elif self.limits.daily_tokens and self._daily()["tokens"] >= self.limits.daily_tokens:
            self._limit_hit("Reported model usage reached the daily token budget", "daily_tokens", model=row["model"])
        elif self.limits.output_tokens and row["completion_tokens"] > self.limits.output_tokens:
            self._limit_hit("Reported model output exceeded the test limit", "output_tokens", model=row["model"])
        elif self.limits.window_tokens and self._rolling()["tokens"] > self.limits.window_tokens:
            self._limit_hit("Reported model usage exceeded the sliding window budget", "window_tokens", model=row["model"])

    def _reject(self, reason):
        if self.active:
            self.stopped = reason
        raise LLMBudgetExceededError(reason)

    def _check_admission(self):
        if not self.active:
            self._reject("Model requests are disabled outside an active test plan")
        if self.stopped:
            self._reject(self.stopped)

    def _charged(self):
        return sum(row["charged_tokens"] for row in self.records)

    def admit(self, request, profile, model):
        if request.max_tokens is not None and (type(request.max_tokens) is not int or request.max_tokens <= 0):
            raise ValueError("A model response limit must be a positive integer")
        # Bytes are a conservative text estimate, not a provider tokenizer.
        estimate = len((request.system_prompt + request.user_prompt).encode("utf-8")) + 512
        image_count = len(request.image_paths) + int(bool(request.image_path))
        estimate += 8192 * image_count  # Image tokenization is provider-dependent.
        with self.lock:
            while True:
                local_cap = self.limits.output_tokens if self.ceilings_active else 0
                cap = (min(request.max_tokens, local_cap) if request.max_tokens and local_cap
                       else (request.max_tokens or local_cap or None))
                reserve = estimate + (cap or 0)
                if self._admission_available(reserve, model, request.cancel_requested):
                    break
            row = self._new_record(model_channel(profile, model), profile.id, model, request.feature)
            row.update(charged_tokens=reserve, reserved_tokens=reserve, estimated_input_tokens=estimate)
            self.window.reserve(row, monotonic())
            ticket = ModelTicket(self, row, request, cap)
            self._tickets.add(ticket)
            return ticket

    def admit_audio(self, provider):
        with self.lock:
            while not self._admission_available(0, "speech"):
                pass
            row = self._new_record("local" if provider == "vosk" else ("chatgpt" if provider == "chatgpt" else "api"),
                                   provider, "speech", "voice")
            row.update(audio_seconds_limit=self.limits.audio_seconds, usage_status="audio-unavailable")
            ticket = AudioTicket(self, row)
            self._tickets.add(ticket)
            return ticket

    def admit_coding(self, *, model, prompt, startup_bytes):
        return self._admit_native(model=model, prompt=prompt, startup_bytes=startup_bytes,
                                  feature="code_agent")

    def admit_agent(self, *, model, prompt, startup_bytes, has_history, source, native_thread_id=""):
        if source != "chatgpt":
            self.require_metered_execution("agent.codex." + source)
        if has_history:
            self._require_agent_history(model, source, native_thread_id)
        return self._admit_native(model=model, prompt=prompt, startup_bytes=startup_bytes,
                                  feature="agent", source=source)

    def admit_codegen(self, *, model, prompt, startup_bytes, has_history, source, native_thread_id=""):
        return self.admit_codegen_metadata(model=model, prompt_bytes=len(prompt.encode("utf-8")),
            startup_bytes=startup_bytes, has_history=has_history, source=source, native_thread_id=native_thread_id)

    def admit_codegen_metadata(self, *, model, prompt_bytes, startup_bytes, has_history, source,
                               native_thread_id="", cancel_requested=None):
        if source != "chatgpt":
            self.require_metered_execution("codegen.codex." + source)
        if has_history:
            self._require_agent_history(model, source, native_thread_id, feature="codegen")
        return self._admit_native(model=model, prompt_bytes=prompt_bytes, startup_bytes=startup_bytes,
                                  feature="codegen", source=source, cancel_requested=cancel_requested)

    def _require_agent_history(self, model, source, native_thread_id, *, feature="agent"):
        if not native_thread_id:
            raise LLMBudgetExceededError("Native agent history has no run-owned thread record")
        with self.lock:
            for row in reversed(self.records):
                if (row.get("feature") == feature and row.get("status") in {"completed", "awaiting_confirmation"}
                        and row.get("usage_status") == "reported" and row.get("thread_id") == native_thread_id
                        and row.get("model") == model and row.get("native_source") == source):
                    return
        raise LLMBudgetExceededError("Native agent history has no successful run-owned usage record")

    def _admit_native(self, *, model, startup_bytes, feature, source="chatgpt", prompt=None,
                      prompt_bytes=None, cancel_requested=None):
        # Account transports have no server-side total-token cap. Reserve a
        # conservative initial context; observe every usage event and stop on
        # tokens, response bytes or elapsed time. Missing usage stays reserved.
        if type(startup_bytes) is not int or startup_bytes < 0:
            raise ValueError("Native coding startup bytes must be a non-negative integer")
        if prompt_bytes is None:
            prompt_bytes = len(prompt.encode("utf-8"))
        if type(prompt_bytes) is not int or prompt_bytes < 0:
            raise ValueError("Native coding prompt bytes must be a non-negative integer")
        estimate = prompt_bytes + startup_bytes + 8192
        with self.lock:
            while True:
                if cancel_requested and cancel_requested():
                    raise LLMBudgetExceededError("Native admission was cancelled")
                reserve = estimate + (self.limits.output_tokens if self.ceilings_active else 0)
                if self._admission_available(reserve, model, cancel_requested):
                    break
            row = self._new_record("chatgpt", "native_codex", model, feature)
            row.update(charged_tokens=reserve, reserved_tokens=reserve, estimated_input_tokens=estimate,
                       limit_precision="observed_best_effort", model_steps="not_separately_admitted",
                       native_source=source)
            self.window.reserve(row, monotonic())
            ticket = NativeAgentTicket(self, row)
            self._tickets.add(ticket)
            return ticket

    def _new_record(self, channel, profile_id, model, feature):
        row = dict(index=len(self.records)+1, channel=channel, profile_id=profile_id,
                   model=model, feature=feature, status="running", usage_status="estimated",
                   prompt_tokens=0, completion_tokens=0, total_tokens=0,
                   charged_tokens=0, reserved_tokens=0, cost_usd=None)
        self.records.append(row)
        return row

    def require_metered_execution(self, surface):
        # Handoff receipts may be tested separately, but an uninstrumented SDK
        # agent must not silently spend beyond the run-owned request budget.
        raise LLMBudgetExceededError(f"Test budget cannot meter {surface}; use the bounded model adapter")

    def snapshot(self):
        with self.lock:
            review = (dict(self.pending_review, rolling=self._rolling(), daily=self._daily(),
                           ready=all(getattr(t, "quiescent", False) for t in self._tickets))
                      if self.pending_review is not None else None)
            return dict(run_id=self.run_id, limits=asdict(self.limits), active=self.active,
                        stopped=self.stopped, requests=len(self.records), pending=len(self._tickets),
                        charged_tokens=self._charged(),
                        actual_tokens=sum(row["total_tokens"] for row in self.records),
                        chatgpt_limits=list(self.account_limits),
                        rolling=self._rolling(), daily=self._daily(), review_pending=review,
                        reviews=[dict(item) for item in self.review_history],
                        records=[dict(row) for row in self.records])

    def observe_account(self, state):
        with self.lock:
            self.account_limits = [dict(name=item.name, used_percent=item.used_percent,
                                        window_minutes=item.window_minutes, resets_at=item.resets_at)
                                   for item in state.limits]


class ModelTicket:
    def __init__(self, budget, row, request, cap):
        self.budget, self.row, self.cap = budget, row, cap
        self.started = monotonic()
        self.seconds = min(request.timeout_seconds or budget.limits.request_seconds, budget.limits.request_seconds)
        self.closed = False
        self.quiescent = False
        self.output_bytes = 0
        self.original_cancel = request.cancel_requested
        self.original_delta = request.on_stream_delta
        self.original_usage = request.on_usage
        self.request = replace(request, max_tokens=cap, retry_count=0,
                               timeout_seconds=self.seconds, stream=request.stream or row["channel"] == "chatgpt",
                               cancel_requested=self.cancelled, on_stream_delta=self.delta,
                               on_usage=self.usage)

    def cancelled(self):
        with self.budget.lock:
            if not self.budget.active or self.budget.stopped:
                return True
            if monotonic() - self.started >= self.seconds:
                self.budget.stopped = "Test model request deadline reached"
                return True
        return bool(self.original_cancel and self.original_cancel())

    def delta(self, text):
        self.output_bytes += len(text.encode("utf-8"))
        # A bound for transports with no max_tokens (ChatGPT). Actual token
        # notifications take precedence; the byte bound also limits a missing
        # or delayed usage stream without retaining model output.
        if (self.budget.ceilings_active and self.row["channel"] == "chatgpt" and self.budget.limits.output_tokens
                and self.output_bytes >= self.budget.limits.output_tokens * 4):
            with self.budget.lock:
                self.budget._limit_hit("ChatGPT test output safety bound reached", "output_tokens", model=self.row["model"])
        if self.original_delta:
            self.original_delta(text)

    def usage(self, usage):
        with self.budget.lock:
            previous = self.row["total_tokens"]
            total = max(int(usage.total_tokens or 0), int(usage.prompt_tokens or 0)+int(usage.completion_tokens or 0))
            if total > 0:
                total = max(previous, total)
                # Persist before advancing the row baseline: a failed write can
                # be retried with the same usage without losing its delta.
                self.budget.day.observe({"total_tokens": total}, previous)
                self.row.update(prompt_tokens=max(self.row["prompt_tokens"], usage.prompt_tokens),
                                completion_tokens=max(self.row["completion_tokens"], usage.completion_tokens),
                                total_tokens=total, usage_status="reported", charged_tokens=max(self.row["reserved_tokens"], total))
                self.budget.window.observe(self.row, previous, monotonic())
            self.budget._observe_limits(self.row)
        if self.original_usage:
            self.original_usage(usage)

    def complete(self, response):
        self.usage(response.usage)
        with self.budget.lock:
            self.row.update(status="completed", cost_usd=response.cost_usd)
            if self.row["usage_status"] == "reported":
                self.row["charged_tokens"] = self.row["total_tokens"]
            self.budget.window.release(self.row, monotonic())
            self.quiescent = True
            if self.budget.pending_review and not self.budget._wait_for_review(self.original_cancel):
                raise LLMBudgetExceededError(self.budget.stopped or "Model limit review was cancelled")

    def close(self):
        with self.budget.lock:
            if self.closed:
                return
            self.closed = True
            self.row["duration_ms"] = round((monotonic()-self.started)*1000)
            if self.row["status"] == "running":
                self.row["status"] = "interrupted"  # Keep unknown spend reserved.
            self.budget.window.release(self.row, monotonic())
            self.budget._tickets.discard(self)
            self.budget.condition.notify_all()


class AudioTicket:
    def __init__(self, budget, row):
        self.budget, self.row = budget, row
        self.started = monotonic()
        self.closed = False

    @property
    def audio_seconds(self):
        return self.budget.limits.audio_seconds

    def cancelled(self):
        with self.budget.lock:
            if not self.budget.active or self.budget.stopped:
                return True
            if monotonic() - self.started > self.budget.limits.request_seconds:
                self.budget.stopped = "Test speech request deadline reached"
                return True
            return False

    def close(self):
        with self.budget.lock:
            if self.closed:
                return
            self.closed = True
            self.row.update(status="finished", duration_ms=round((monotonic()-self.started)*1000))
            self.budget._tickets.discard(self)


    def watch(self, handle):
        from threading import Thread

        def monitor():
            try:
                while handle.wait_terminal(timeout=0.1) is None:
                    if self.cancelled():
                        handle.cancel()
                        if handle.wait_terminal(timeout=5) is None:
                            with self.budget.lock:
                                self.budget.stopped = "Speech request did not acknowledge cancellation"
                            # Retain ownership until the actual terminal event.
                            # The runner will require a process restart if this
                            # provider cannot stop; another plan cannot reset it.
                            while handle.wait_terminal(timeout=0.5) is None:
                                pass
                        break
            finally:
                self.close()
        Thread(target=monitor, name="test-speech-budget", daemon=True).start()


class NativeAgentTicket:
    def __init__(self, budget, row):
        self.budget, self.row = budget, row
        self.started = monotonic()
        self.closed = False
        self.output_bytes = 0
        self.dispatched = False
        self.quiescent = False

    def review_requested(self):
        with self.budget.lock:
            return bool(self.budget.pending_review and self.budget.active and not self.budget.stopped)

    def suspend_for_review(self):
        with self.budget.lock:
            self.quiescent = True
            self.budget.condition.notify_all()

    def wait_for_review(self, cancel_requested=None):
        with self.budget.lock:
            started = monotonic()
            try:
                return self.budget._wait_for_review(cancel_requested)
            finally:
                self.started += monotonic() - started

    def resume_after_review(self):
        with self.budget.lock:
            self.quiescent = False

    def mark_dispatched(self):
        with self.budget.lock:
            self.dispatched = True

    def cancelled(self):
        with self.budget.lock:
            if not self.budget.active or self.budget.stopped:
                return True
            if monotonic() - self.started >= self.budget.limits.native_request_seconds:
                self.budget.stopped = "Native agent deadline reached"
                return True
            return False

    def usage(self, usage):
        with self.budget.lock:
            if not isinstance(usage, dict) or any(type(usage.get(k)) is not int or usage[k] < 0
                                                  for k in ("inputTokens", "outputTokens", "totalTokens")):
                self.budget.stopped = "Invalid native agent usage"
                return
            observed = {
                "input": usage["inputTokens"], "output": usage["outputTokens"],
                "total": max(usage["totalTokens"], usage["inputTokens"] + usage["outputTokens"]),
            }
            previous = self.row["total_tokens"]
            total = max(observed["total"], previous)
            self.budget.day.observe({"total_tokens": total}, previous)
            self.row.update(prompt_tokens=max(observed["input"], self.row["prompt_tokens"]),
                            completion_tokens=max(observed["output"], self.row["completion_tokens"]),
                            total_tokens=total, usage_status="reported",
                            charged_tokens=max(self.row["reserved_tokens"], total))
            self.budget.window.observe(self.row, previous, monotonic())
            self.budget._observe_limits(self.row)

    def delta(self, text):
        self.delta_bytes(len(text.encode("utf-8")))

    def delta_bytes(self, byte_count):
        if type(byte_count) is not int or byte_count < 0:
            raise ValueError("Native output bytes must be a non-negative integer")
        with self.budget.lock:
            self.output_bytes += byte_count
        if (self.budget.ceilings_active and self.budget.limits.output_tokens
                and self.output_bytes >= self.budget.limits.output_tokens * 4):
            with self.budget.lock:
                self.budget._limit_hit("Native agent output safety bound reached", "output_tokens", model=self.row["model"])

    def abandon(self):
        self.finish({"status": "interrupted", "error_code": "budget_proxy_abandoned"}, preserve_reservation=True)

    def finish(self, state, *, preserve_reservation=False):
        with self.budget.lock:
            if self.closed:
                return
            self.closed = True
            self.row.update(status=state["status"], duration_ms=round((monotonic()-self.started)*1000),
                            thread_id=state.get("thread_id", ""), turn_id=state.get("turn_id", ""),
                            tool_count=state.get("tool_count", 0), error_code=state.get("error_code", ""))
            if preserve_reservation:
                self.row["charged_tokens"] = max(self.row["charged_tokens"], self.row["reserved_tokens"])
            elif self.row["usage_status"] == "reported":
                self.row["charged_tokens"] = self.row["total_tokens"]
            elif not self.dispatched:
                self.row.update(charged_tokens=0, usage_status="not_dispatched")
            self.budget.window.release(self.row, monotonic())
            self.budget._tickets.discard(self)
            self.budget.condition.notify_all()



def install_test_model_budget():
    from llm.core.execution_policy import current_execution_policy, install_execution_policy
    policy = current_execution_policy()
    if policy is None:
        from .model_access import default_model_config_root
        policy = ModelBudget(daily_usage=TokenDay(
            default_model_config_root() / "local_state/application_test_lab_daily_tokens.sqlite3"))
        install_execution_policy(policy)
    if not isinstance(policy, ModelBudget):
        raise RuntimeError("The test session requires its own execution policy")
    return policy
