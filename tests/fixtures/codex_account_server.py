"""Offline child process for the account transport's lifecycle contract tests."""

import json
import os
import sys

mode = os.environ.get("SCREPH_CODEX_TEST_MODE", "ready")
signed_in = mode != "login"
requests = []
login_number = 0


def send(payload):
    print(json.dumps(payload), flush=True)


def event(method, params):
    send({"method": method, "params": params})


for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if not method:
        continue
    if "id" not in message:
        continue
    params = message.get("params") or {}
    requests.append({"method": method, "params": params})
    result = {}
    after = []
    if method == "initialize":
        result = {"userAgent": "codex-cli/0.159.2"}
    elif method == "account/read":
        if mode == "invalid_error":
            send({"id": message["id"], "error": {"code": "sensitive provider text"}})
            continue
        result = {"account": {"type": "chatgpt", "email": "fixture@example.test", "planType": "plus"}
                  if signed_in else None, "requiresOpenaiAuth": True}
    elif method == "account/login/start":
        login_number += 1
        device = params["type"] == "chatgptDeviceCode"
        result = {"type": params["type"], "loginId": f"login-{login_number}"}
        result.update({"verificationUrl": "https://auth.openai.com/codex/device", "userCode": "TEST-CODE"}
                      if device else {"authUrl": "https://auth.openai.com/authorize?state=fixture"})
        if mode == "bad_url":
            result["authUrl"] = "https://example.test/stolen"
        if mode == "early_login":
            event("account/login/completed", {"loginId": result["loginId"], "success": True})
    elif method == "test/loginComplete":
        signed_in = True
        after = [("account/login/completed", {"loginId": f"login-{login_number}", "success": True}),
                 ("account/updated", {"authMode": "chatgpt", "planType": "plus"})]
    elif method == "account/login/cancel":
        after = [("account/login/completed", {"loginId": params["loginId"], "success": False})]
    elif method == "account/logout":
        signed_in = False
        after = [("account/updated", {"authMode": None})]
    elif method == "model/list":
        result = {"data": [
            {"id": "catalog-vision", "model": "account-vision", "displayName": "Account Vision",
             "inputModalities": ["text", "image"], "hidden": False, "isDefault": True,
             "supportedReasoningEfforts": [{"reasoningEffort": "low", "description": "Fast"},
                                           {"reasoningEffort": "xhigh", "description": "Deep"}],
             "defaultReasoningEffort": "low"},
            {"id": "catalog-text", "model": "account-text", "displayName": "Account Text",
             "inputModalities": ["text"], "hidden": False, "isDefault": False},
        ], "nextCursor": None}
    elif method == "account/rateLimits/read":
        result = {"ordinaryUsageAllowed": True, "rateLimitsByLimitId": {"codex": {"limitId": "codex", "primary": {
            "usedPercent": 25, "windowDurationMins": 300, "resetsAt": 1788630000,
        }, "secondary": {"usedPercent": 40, "windowDurationMins": 10080, "resetsAt": 1789230000}}}}
    elif method == "thread/start":
        assert params["ephemeral"] is True
        assert params["environments"] == [] and params["dynamicTools"] == []
        assert params["sandbox"] == "read-only" and params["approvalPolicy"] == "never"
        result = {"thread": {"id": "thread-1"}, "model": params["model"]}
    elif method == "turn/start":
        result = {"turn": {"id": "turn-1", "status": "inProgress"}}
        scope = {"threadId": "thread-1", "turnId": "turn-1"}
        if mode == "crash":
            sys.exit(3)
        if mode == "tool":
            after = [("item/tool/call", {**scope, "callId": "call-1", "tool": "forbidden"})]
        elif mode == "limit":
            after = [("turn/completed", {"threadId": "thread-1", "turn": {
                "id": "turn-1", "status": "failed", "error": {
                    "codexErrorInfo": "usageLimitExceeded", "message": "sensitive provider text",
                }}})]
        elif mode != "wait":
            after = [
                ("item/completed", {**scope, "item": {"id": "comment", "type": "agentMessage",
                                                        "phase": "commentary", "text": "Working..."}}),
                ("item/agentMessage/delta", {**scope, "itemId": "final", "delta": '{"answer":"ok"}'}),
                ("item/completed", {**scope, "item": {"id": "final", "type": "agentMessage",
                                                        "phase": "final_answer", "text": '{"answer":"ok"}'}}),
                ("thread/tokenUsage/updated", {**scope, "tokenUsage": {"total": {
                    "inputTokens": 20, "outputTokens": 10, "totalTokens": 30, "cachedInputTokens": 5,
                }}}),
                ("turn/completed", {"threadId": "thread-1", "turn": {"id": "turn-1", "status": "completed"}}),
            ]
    elif method == "turn/interrupt":
        after = [("turn/completed", {"threadId": "thread-1", "turn": {"id": "turn-1", "status": "interrupted"}})]
    elif method == "thread/backgroundTerminals/list":
        result = {"data": [], "nextCursor": None}
    elif method == "test/requests":
        result = {"requests": requests}
    send({"id": message["id"], "result": result})
    for name, payload in after:
        if name == "item/tool/call":
            send({"id": "server-request", "method": name, "params": payload})
        else:
            event(name, payload)
