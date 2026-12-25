"""Bounded image advice for an explicitly started external CV experiment.

GUI composition issues a revocable session. The caller owns its Qt job and
frozen files; the worker session has no live GUI, Agent or CV mutation authority.
"""
from __future__ import annotations

from dataclasses import asdict
import hashlib
from pathlib import Path
import tempfile
import threading
import time
import weakref

from llm.core import LLMInvokeRequest, invoke_llm


class VisionAdviceSession:
    def __init__(self, service, profile, model, root, *, max_calls, timeout_seconds,
                 expires_seconds, invoke):
        self._service, self._profile, self._model = service, profile, model
        self._root, self._invoke = root, invoke
        self._max_calls, self._timeout = max_calls, timeout_seconds
        self._deadline = time.monotonic() + expires_seconds
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._calls = 0

    def close(self):
        self._closed.set()

    def describe(self):
        return {"profile_id": self._profile.id, "model_id": self._model,
                "max_calls": self._max_calls, "calls": self._calls,
                "closed": self._closed.is_set()}

    def advise(self, *, system_prompt, user_prompt, images, cancel_requested=lambda: False):
        """Worker only. images: [{path, sha256}], at most four PNG/JPEG files."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("vision_advice_busy")
        try:
            cancelled = lambda: (self._closed.is_set() or time.monotonic() >= self._deadline
                                 or cancel_requested())
            if cancelled():
                raise RuntimeError("vision_advice_revoked")
            if self._calls >= self._max_calls:
                raise RuntimeError("vision_advice_call_limit")
            if not isinstance(system_prompt, str) or not 1 <= len(system_prompt) <= 16000:
                raise ValueError("vision_advice_system_prompt")
            if not isinstance(user_prompt, str) or not 1 <= len(user_prompt) <= 100000:
                raise ValueError("vision_advice_user_prompt")
            if not isinstance(images, (list, tuple)) or not 1 <= len(images) <= 4:
                raise ValueError("vision_advice_images_required")
            # Dispatch copies the exact verified bytes; source files may be edited later.
            with tempfile.TemporaryDirectory(prefix="screph-vision-advice-") as tmp:
                paths = []
                total = 0
                for index, item in enumerate(images):
                    path = Path(item["path"]).resolve(strict=True)
                    if not path.is_relative_to(self._root) or path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
                        raise ValueError("vision_advice_image_scope")
                    if path.stat().st_size > 16 * 1024 * 1024:
                        raise ValueError("vision_advice_image_budget")
                    with path.open("rb") as stream:
                        raw = stream.read(16 * 1024 * 1024 + 1)
                    total += len(raw)
                    if total > 16 * 1024 * 1024:
                        raise ValueError("vision_advice_image_budget")
                    if hashlib.sha256(raw).hexdigest() != item["sha256"]:
                        raise ValueError("vision_advice_image_changed")
                    target = Path(tmp) / (str(index) + path.suffix.lower())
                    target.write_bytes(raw)
                    paths.append(str(target))
                if cancelled():
                    raise RuntimeError("vision_advice_revoked")
                self._calls += 1  # Attempts count even when transport fails; no hidden retry.
                response = self._invoke(LLMInvokeRequest(
                    profile_id=self._profile.id, model_id=self._model, feature="cv",
                    expected_profile=self._profile, system_prompt=system_prompt,
                    user_prompt=user_prompt, image_paths=tuple(paths),
                    preserve_image_resolution=True, retry_count=0,
                    timeout_seconds=min(self._timeout, max(.1, self._deadline-time.monotonic())),
                    cancel_requested=cancelled, allow_tool_calls_passthrough=False,
                ), profile_service=self._service)
                if cancelled():
                    raise RuntimeError("vision_advice_revoked")
                if response.error_code or not response.image_sent:
                    raise RuntimeError("vision_advice_image_request_failed")
                if len(response.text) > 100000:
                    raise ValueError("vision_advice_response_budget")
                return asdict(response)
        finally:
            self._lock.release()


class PluginVisionAdvicePort:
    """GUI methods must use the active host; returned session is worker-safe."""
    def __init__(self, profile_service, guard, *, invoke=invoke_llm):
        self._service, self._guard, self._invoke = profile_service, guard, invoke
        self._sessions = weakref.WeakSet()
        self._revoked = False

    def selection(self):
        self._guard()
        if self._revoked:
            raise RuntimeError("vision_advice_revoked")
        profile, model = self._service.resolve_profile_and_model(feature="cv")
        return {"profile_id": profile.id, "label": profile.label, "model_id": model}

    def open_session(self, *, expected_selection, image_root, allow_images,
                     max_calls=10, timeout_seconds=120, expires_seconds=3600):
        """Explicit Start consent; never called by install or refresh."""
        selected = self.selection()
        if selected != expected_selection:
            raise RuntimeError("vision_advice_selection_changed")
        if allow_images is not True:
            raise ValueError("vision_advice_image_consent_required")
        if type(max_calls) is not int or not 1 <= max_calls <= 100:
            raise ValueError("vision_advice_call_limit")
        if not 1 <= timeout_seconds <= 180 or not 1 <= expires_seconds <= 86400:
            raise ValueError("vision_advice_time_budget")
        root = Path(image_root).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("vision_advice_image_root")
        profile, model = self._service.resolve_profile_and_model(
            feature="cv", profile_id=selected["profile_id"], model_id=selected["model_id"])
        session = VisionAdviceSession(self._service, profile, model, root,
            max_calls=max_calls, timeout_seconds=float(timeout_seconds),
            expires_seconds=float(expires_seconds), invoke=self._invoke)
        self._sessions.add(session)
        return session

    def revoke(self):
        self._revoked = True
        for session in list(self._sessions):
            session.close()
