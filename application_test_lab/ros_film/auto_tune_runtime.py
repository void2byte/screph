"""Bounded, one-invocation CV transport recording; replay has no network delegate."""
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Event

from llm.core.contracts import LLMInvokeResponse
from llm.core.errors import LLMCancelledError

FORMAT = "screph.ros-film.cv-response.v1"
MAX_JSON = 1_000_000
MAX_JPEG = 8_000_000
MAX_RESPONSE = 65_536


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def read_bounded(path, limit):
    with Path(path).open("rb") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise ValueError("CV recording artifact exceeds its size limit")
    return value


def safe_profile(profile, model):
    return {"id": profile.id, "kind": profile.kind, "model": model,
            "profile_sha256": digest(asdict(profile))}


def request_contract(request, jpeg):
    if request.feature != "cv" or request.image_paths or not request.image_path:
        raise ValueError("Recording accepts one CV image request only")
    return {"feature": request.feature, "profile_id": request.profile_id,
            "expected_profile_sha256": digest(asdict(request.expected_profile)) if request.expected_profile else None,
            "model_id": request.model_id, "system_prompt": request.system_prompt,
            "user_prompt": request.user_prompt, "temperature": request.temperature,
            "max_tokens": request.max_tokens, "response_format": request.response_format,
            "preserve_image_resolution": request.preserve_image_resolution,
            "allow_tool_calls_passthrough": request.allow_tool_calls_passthrough,
            "timeout_seconds": request.timeout_seconds, "retry_count": request.retry_count,
            "jpeg_sha256": sha256(jpeg).hexdigest(), "jpeg_bytes": len(jpeg)}


class CVRecordingRuntime:
    def __init__(self, directory, *, mode, binding, expected_jpeg_sha256,
                 delegate=None, expected_manifest_sha256=None):
        if mode not in {"record", "replay", "recover"}:
            raise ValueError("Unknown CV recording mode")
        self.directory = Path(directory)
        self.mode, self.binding = mode, json.loads(canonical(binding))
        self.expected_jpeg_sha256 = expected_jpeg_sha256
        self.delegate = delegate if mode == "record" else None
        self.calls, self.document, self.finished = 0, None, False
        self.in_flight = False
        self.cancel = Event()
        if mode == "record":
            if delegate is None:
                raise ValueError("Recording requires an explicit real runtime")
            self.directory.mkdir(parents=True, exist_ok=False)
        else:
            if not expected_manifest_sha256 or len(expected_manifest_sha256) != 64:
                raise ValueError("Replay requires a pinned manifest SHA256")
            raw = read_bounded(self.directory / ("response.json" if mode == "recover" else "recording.json"), MAX_JSON)
            if sha256(raw).hexdigest() != expected_manifest_sha256:
                raise ValueError("CV recording manifest integrity mismatch")
            self.document = json.loads(raw)
            if self.document.get("format") != FORMAT or self.document.get("binding") != self.binding:
                raise ValueError("CV recording source, configuration or route mismatch")
            jpeg = read_bounded(self.directory / "request.jpg", MAX_JPEG)
            if sha256(jpeg).hexdigest() != self.document["request"]["jpeg_sha256"]:
                raise ValueError("CV recording image integrity mismatch")
            if len(self.document["origin"]["response_text"].encode("utf-8")) > MAX_RESPONSE:
                raise ValueError("CV recording response exceeds its size limit")

    async def ainvoke(self, request):
        if self.cancel.is_set() or request.cancel_requested and request.cancel_requested():
            raise LLMCancelledError("CV recording request cancelled")
        if self.calls:
            raise ValueError("CV recording admits exactly one invocation; retries are forbidden")
        self.calls += 1
        jpeg = read_bounded(request.image_path, MAX_JPEG)
        contract = request_contract(request, jpeg)
        if contract["jpeg_sha256"] != self.expected_jpeg_sha256:
            raise ValueError("Native CV request pixels changed after recording admission")
        if len(canonical(contract)) > MAX_JSON // 2:
            raise ValueError("CV request text exceeds the recording limit")
        if self.mode != "record":
            if contract != self.document["request"]:
                raise ValueError("Recorded CV request does not match current native request")
            # Original usage, latency and provider identity belong only to origin.
            return LLMInvokeResponse(text=self.document["origin"]["response_text"],
                profile_id=request.profile_id, model=request.model_id, image_sent=False,
                warnings=("Recorded CV model response; no model invocation or new billed usage.",))
        (self.directory / "request.jpg").write_bytes(jpeg)
        original_cancel = request.cancel_requested
        self.in_flight = True
        try:
            response = await self.delegate.ainvoke(replace(request,
                cancel_requested=lambda: self.cancel.is_set() or bool(original_cancel and original_cancel())))
        finally:
            self.in_flight = False
        if len(response.text.encode("utf-8")) > MAX_RESPONSE:
            raise ValueError("CV model response exceeds the recording limit")
        self.document = {"format": FORMAT, "binding": self.binding, "request": contract,
            "origin": {"recorded_at": datetime.now(timezone.utc).isoformat(),
                "response_text": response.text, "model": response.model,
                "profile_id": response.profile_id, "usage": asdict(response.usage),
                "cost_usd": response.cost_usd, "request_id": response.request_id,
                "client_request_id": request.client_request_id, "latency_ms": response.latency_ms,
                "image_sent": response.image_sent, "cancelled": self.cancel.is_set()}}
        # Preserve the single real answer even if parsing/application subsequently fails.
        (self.directory / "response.json").write_bytes(canonical(self.document))
        if self.cancel.is_set():
            raise LLMCancelledError("CV recording request cancelled")
        return response

    def finish(self, *, parsed, receipt):
        if self.calls != 1 or self.document is None or self.finished:
            raise ValueError("Recording has no single completed native response")
        if self.mode == "replay":
            if parsed != self.document["parsed"]:
                raise ValueError("Current native parser differs from the recorded recommendation")
        else:
            if self.mode == "recover" and (self.directory / "recording.json").exists():
                raise ValueError("Captured response was already finalized; use pinned replay")
            self.document.update(parsed=parsed, owner_receipt=receipt)
            raw = canonical(self.document)
            if len(raw) > MAX_JSON:
                raise ValueError("CV recording exceeds its document limit")
            (self.directory / "recording.json").write_bytes(raw)
        self.finished = True
        return {"mode": self.mode, "manifest_sha256": sha256(read_bounded(
            self.directory / "recording.json", MAX_JSON)).hexdigest(),
            "model_invocations": int(self.mode == "record"), "fresh_owner_receipt": receipt}
