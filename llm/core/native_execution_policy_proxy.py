"""Metadata-only client for an explicitly required native Code budget owner."""

import http.client
import json
import os
import time
from urllib.parse import urlsplit

from .errors import LLMBudgetExceededError

PROXY_ENV = "SCREPH_NATIVE_CODE_BUDGET_PROXY"
MAX_BODY = 16_384


class NativeCodeBudgetProxy:
    def __init__(self, document):
        if not isinstance(document, dict) or set(document) != {"url", "token", "run_id", "scenario_id"}:
            raise LLMBudgetExceededError("Invalid native budget owner")
        parsed = urlsplit(document["url"])
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port
                or parsed.path != "/native-code-budget" or parsed.query or parsed.fragment
                or parsed.username or parsed.password):
            raise LLMBudgetExceededError("Invalid native budget owner endpoint")
        if any(not isinstance(document[key], str) or not 1 <= len(document[key]) <= 256
               or "\0" in document[key] for key in ("token", "run_id", "scenario_id")):
            raise LLMBudgetExceededError("Invalid native budget owner identity")
        self._port, self._document = parsed.port, dict(document)

    def _call(self, op, args):
        body = json.dumps({"run_id": self._document["run_id"], "scenario_id": self._document["scenario_id"],
                           "op": op, "args": args}, separators=(",", ":")).encode()
        if len(body) > MAX_BODY:
            raise LLMBudgetExceededError("Native budget metadata exceeds its bound")
        connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=3)
        try:
            # HTTPConnection uses neither environment proxies nor redirects.
            connection.request("POST", "/native-code-budget", body, {
                "Authorization": "Bearer " + self._document["token"], "Content-Type": "application/json"})
            response = connection.getresponse()
            raw = response.read(MAX_BODY + 1)
            if response.status != 200 or len(raw) > MAX_BODY:
                raise ValueError("owner unavailable")
            value = json.loads(raw)
            if set(value) != {"ok", "value"} or value["ok"] is not True:
                raise ValueError("owner rejected request")
            return value["value"]
        except Exception as exc:
            raise LLMBudgetExceededError("Native Code budget owner rejected or disconnected") from exc
        finally:
            connection.close()

    def require_metered_execution(self, surface):
        raise LLMBudgetExceededError("Native budget proxy supports only ChatGPT Screph Code")

    def admit_codegen(self, *, model, prompt, startup_bytes, has_history, source, native_thread_id=""):
        identity = self._call("admit", {"model": model, "prompt_bytes": len(prompt.encode("utf-8")),
            "startup_bytes": startup_bytes, "has_history": has_history, "source": source,
            "native_thread_id": native_thread_id})
        if not isinstance(identity, str) or len(identity) != 32:
            raise LLMBudgetExceededError("Invalid native admission identity")
        while True:
            status = self._call("admission", {"admission_id": identity})
            if status == "pending":
                time.sleep(.1)
                continue
            if not isinstance(status, dict) or set(status) != {"ticket_id"}:
                raise LLMBudgetExceededError("Native Code admission was rejected")
            return NativeCodeBudgetTicket(self, status["ticket_id"])


class NativeCodeBudgetTicket:
    def __init__(self, policy, identity):
        if not isinstance(identity, str) or len(identity) != 32:
            raise LLMBudgetExceededError("Invalid native budget ticket")
        self._policy, self._identity = policy, identity

    def _call(self, op, **args):
        return self._policy._call(op, dict(args, ticket_id=self._identity))

    def mark_dispatched(self):
        self._call("mark_dispatched")

    def cancelled(self):
        try:
            return self._call("cancelled") is not False
        except LLMBudgetExceededError:
            return True

    def review_requested(self):
        return self._call("review_requested") is True

    def suspend_for_review(self):
        self._call("suspend_for_review")

    def wait_for_review(self, cancel_requested=None):
        self._call("review_start")
        while True:
            if cancel_requested and cancel_requested():
                self._call("abandon")
                return False
            status = self._call("review_status")
            if status != "pending":
                return status is True
            time.sleep(.1)

    def resume_after_review(self):
        self._call("resume_after_review")

    def usage(self, usage):
        self._call("usage", usage=usage)

    def delta(self, text):
        self._call("delta", byte_count=len(text.encode("utf-8")))

    def finish(self, state):
        self._call("finish", state=state)


def proxy_from_environment():
    try:
        raw = os.environ[PROXY_ENV]
        if len(raw) > MAX_BODY:
            raise ValueError("oversized proxy identity")
        return NativeCodeBudgetProxy(json.loads(raw))
    except Exception as exc:
        raise LLMBudgetExceededError("Invalid required native Code budget proxy") from exc
