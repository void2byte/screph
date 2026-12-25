"""Usage and bounded Test Lab review for one logical native-agent request."""

from dataclasses import dataclass
import queue
import threading
import time

from llm.core.execution_policy import execution_policy_for_dispatch
from runtime.agent_hosts.codex.usage import NativeTurnUsage


_CONTINUATION_PROMPT = (
    "Continue the unfinished task from the preceding interrupted turn. "
    "Keep the same objective and inspect the existing state before taking further action."
)


@dataclass(frozen=True)
class NativeReviewResult:
    continue_required: bool
    terminal_status: str
    events: tuple


class NativeAgentExecution:
    def __init__(self, should_stop, usage_callback=None, *, feature="agent", ticket=None):
        if feature not in {"agent", "codegen"}:
            raise ValueError("Unknown native agent usage owner")
        self.feature = feature
        self.policy = execution_policy_for_dispatch()
        self.should_stop = should_stop
        self.ticket = ticket
        self.thread_id = self.turn_id = ""
        self.latest_usage = {}
        self.usage_callback = usage_callback
        self.usage = NativeTurnUsage()
        self._dispatched = False
        self._early_usage = []
        self._completed_turn_ids = set()
        self._completed_usage = {}
        self._committed_usage = {"prompt_tokens": 0, "completion_tokens": 0,
                                 "total_tokens": 0, "cache_read_tokens": 0}
        self._current_usage = {}
        self.paused_seconds = 0.0
        self._state_lock = threading.RLock()

    def admit(self, *, model, prompt, startup_bytes, has_history, source, native_thread_id=""):
        self.usage.has_history = has_history
        if self.policy is None:
            return
        admit = getattr(self.policy, "admit_" + self.feature, None)
        if admit is None:
            self.policy.require_metered_execution(self.feature + ".codex")
            raise RuntimeError("The execution policy did not admit the native agent")
        self.ticket = admit(model=model, prompt=prompt, startup_bytes=startup_bytes,
                            has_history=has_history, source=source, native_thread_id=native_thread_id)

    def cancelled(self):
        return bool((self.should_stop and self.should_stop()) or
                    (self.ticket and self.ticket.cancelled()))

    def dispatch(self):
        self._dispatched = True
        if self.ticket:
            self.ticket.mark_dispatched()

    def bind_turn(self, turn_id):
        with self._state_lock:
            self.turn_id = turn_id
            pending, self._early_usage = self._early_usage, []
            for payload in pending:
                if payload.get("turnId") == turn_id:
                    self.observe("thread/tokenUsage/updated", payload)

    def review_requested(self):
        return bool(self.ticket and self.ticket.review_requested())

    def _commit_current_turn_usage(self):
        with self._state_lock:
            if self._current_usage.get("usage_complete"):
                for key in self._committed_usage:
                    value = self._current_usage.get(key)
                    if type(value) is int:
                        self._committed_usage[key] += value
            if self.turn_id:
                self._completed_turn_ids.add(self.turn_id)
                self._completed_usage[self.turn_id] = (self.usage, dict(self._current_usage))
            self.turn_id = ""
            self.latest_usage = {
                **self._committed_usage,
                "native_session_total_tokens": None,
                "source": "codex", "scope": "turn", "cost_usd": None,
                "usage_complete": False,
            }
            self.usage = NativeTurnUsage()
            self.usage.has_history = True
            self._current_usage = {}
            self._early_usage = []

    def _aggregate_usage(self, current, *, native_session_total=None):
        result = dict(current)
        for key, prior in self._committed_usage.items():
            value = current.get(key)
            result[key] = prior + value if type(value) is int else (prior or None)
        result.update(native_session_total_tokens=native_session_total,
                      source="codex", scope="turn", cost_usd=None,
                      usage_complete=bool(current.get("usage_complete")))
        return result

    def _publish_usage(self):
        if self.usage_callback:
            self.usage_callback(dict(self.latest_usage))
        if self.ticket and self.latest_usage.get("usage_complete"):
            self.ticket.usage({"inputTokens": self.latest_usage["prompt_tokens"],
                               "outputTokens": self.latest_usage["completion_tokens"],
                               "totalTokens": self.latest_usage["total_tokens"]})

    def _observe_completed_usage(self, turn_id, payload):
        with self._state_lock:
            tracker, previous = self._completed_usage[turn_id]
            updated = tracker.observe(payload.get("tokenUsage"))
            if not updated.get("usage_complete"):
                return
            for key in self._committed_usage:
                before, after = previous.get(key), updated.get(key)
                if type(after) is int:
                    baseline = before if type(before) is int else 0
                    if after >= baseline:
                        self._committed_usage[key] += after - baseline
            self._completed_usage[turn_id] = (tracker, dict(updated))
            current = self._current_usage if self._current_usage.get("usage_complete") else {
                "prompt_tokens": 0, "completion_tokens": 0,
                "total_tokens": 0, "cache_read_tokens": None,
                "usage_complete": True,
            }
            self.latest_usage = self._aggregate_usage(
                current, native_session_total=updated.get("native_session_total_tokens"))
            self._publish_usage()

    def pause_for_review(self, client, events, *, cancel_requested=None, stop_timeout=10.0,
                         suspend_tools=None, resume_tools=None):
        """Interrupt the exact turn, then make the ticket quiescent and await a decision.

        The execution worker remains the sole consumer of ``events``.  Events
        drained while confirming the interrupt are returned to its collector so
        late output and usage are not silently discarded.
        """
        from runtime.agent_hosts.codex.errors import CodexError

        if not self.review_requested():
            raise RuntimeError("Native review was not requested")
        with self._state_lock:
            interrupted_turn = self.turn_id
        if not interrupted_turn:
            raise CodexError("Native review has no active turn", code="protocol_error")
        interrupt_error = None
        try:
            client.request("turn/interrupt", {
                "threadId": self.thread_id, "turnId": interrupted_turn,
            }, cancelled=self.cancelled)
        except CodexError as exc:
            # The turn may have completed naturally between the usage update
            # and the interrupt RPC. Its already-routed exact terminal event is
            # still authoritative; no different turn may satisfy this wait.
            interrupt_error = exc
        deadline = time.monotonic() + max(0.1, float(stop_timeout))
        drained = []
        terminal_status = ""
        while not terminal_status:
            if cancel_requested and cancel_requested():
                raise CodexError("Native review cancelled", code="cancelled")
            if not client.running:
                raise CodexError("Codex disconnected while stopping for review",
                                 code="runtime_disconnected")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if interrupt_error is not None:
                    raise interrupt_error
                raise CodexError("Codex did not confirm the review interrupt",
                                 code="stop_unconfirmed")
            try:
                method, payload = events.get(timeout=min(0.1, remaining))
            except queue.Empty:
                continue
            if len(drained) >= 2048:
                raise CodexError("Codex review event buffer overflowed",
                                 code="subscriber_overflow")
            drained.append((method, payload))
            if method in {"screph/overflow", "screph/disconnected", "account/updated"}:
                raise CodexError("Codex event delivery changed while stopping for review",
                                 code="runtime_disconnected")
            if (method == "model/rerouted" and payload.get("threadId") == self.thread_id
                    and payload.get("turnId") in (None, interrupted_turn)):
                raise CodexError("Codex changed the selected model", code="model_rerouted")
            turn = payload.get("turn") or {}
            if (method == "turn/completed" and payload.get("threadId") == self.thread_id
                    and turn.get("id") == interrupted_turn):
                terminal_status = str(turn.get("status") or "")

        if suspend_tools is not None and not suspend_tools(stop_timeout):
            raise CodexError("Native tools did not become quiescent for review",
                             code="stop_unconfirmed")
        self.ticket.suspend_for_review()
        paused_at = time.monotonic()
        proceed = self.ticket.wait_for_review(cancel_requested=cancel_requested)
        self.paused_seconds += max(0.0, time.monotonic() - paused_at)
        if not proceed:
            code = "cancelled" if cancel_requested and cancel_requested() else "budget_exceeded"
            raise CodexError("Native execution stopped during budget review", code=code)
        if terminal_status == "interrupted" and resume_tools is not None:
            resume_tools()
        self.ticket.resume_after_review()
        return NativeReviewResult(
            continue_required=terminal_status == "interrupted",
            terminal_status=terminal_status,
            events=tuple(drained),
        )

    def start_continuation(self, client, *, model, extra_params=None):
        """Start a fresh physical turn on the already-owned native thread."""
        self._commit_current_turn_usage()
        params = {
            "threadId": self.thread_id,
            "input": [{"type": "text", "text": _CONTINUATION_PROMPT}],
            "model": model,
        }
        params.update(dict(extra_params or {}))
        turn = client.request("turn/start", params, cancelled=self.cancelled)
        turn_id = str((turn.get("turn") or {}).get("id") or "")
        if not turn_id:
            raise RuntimeError("Codex continuation did not return a turn identity")
        self.bind_turn(turn_id)
        return turn_id

    def observe(self, method, payload):
        # Observe independently of the proposal collector. Usage unavailable
        # when the lease closes remains a reservation, never zero spend.
        with self._state_lock:
            if not self.thread_id or payload.get("threadId") != self.thread_id:
                return
            payload_turn = payload.get("turnId")
            if (method == "thread/tokenUsage/updated"
                    and payload_turn in self._completed_usage):
                self._observe_completed_usage(payload_turn, payload)
                return
            if not self.turn_id:
                # Notifications can beat turn/start's response. Retaining the first
                # and latest usage is sufficient to recover all intermediate cost.
                if (self._dispatched and method == "thread/tokenUsage/updated" and payload.get("turnId")
                        and payload.get("turnId") not in self._completed_turn_ids):
                    if len(self._early_usage) < 2:
                        self._early_usage.append(payload)
                    else:
                        self._early_usage[-1] = payload
                return
            if payload.get("turnId") not in (None, self.turn_id) and self.turn_id:
                return
            if method == "thread/tokenUsage/updated":
                current = self.usage.observe(payload.get("tokenUsage"))
                self._current_usage = dict(current)
                self.latest_usage = self._aggregate_usage(
                    current, native_session_total=current.get("native_session_total_tokens"))
                self._publish_usage()
            elif self.ticket and method == "item/agentMessage/delta":
                self.ticket.delta(str(payload.get("delta") or ""))

    def finish(self, result, tool_count):
        if self.ticket:
            with self._state_lock:
                thread_id, turn_id = self.thread_id, self.turn_id
            self.ticket.finish({"status": result["status"], "thread_id": thread_id,
                "turn_id": turn_id, "tool_count": tool_count,
                "error_code": result["diagnostics"].get("code", "")})
