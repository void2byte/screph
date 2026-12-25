from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional


@dataclass(frozen=True)
class LLMUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True)
class LLMProfile:
    id: str
    label: str
    kind: Literal["proxy", "direct", "chatgpt"]
    model: str
    api_base: Optional[str] = None
    timeout_seconds: float = 60.0
    retry_count: int = 2
    enabled: bool = True


@dataclass(frozen=True)
class LLMInvokeRequest:
    profile_id: str
    feature: str
    system_prompt: str
    user_prompt: str
    model_id: str = ""
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    image_path: Optional[str] = None
    image_paths: tuple[str, ...] = ()
    preserve_image_resolution: bool = False
    allow_tool_calls_passthrough: bool = False
    response_format: Optional[dict[str, Any]] = None
    timeout_seconds: Optional[float] = None
    retry_count: Optional[int] = None
    stream: bool = False
    on_stream_delta: Optional[Callable[[str], None]] = None
    on_usage: Optional[Callable[[LLMUsage], None]] = None
    cancel_requested: Optional[Callable[[], bool]] = None
    client_request_id: Optional[str] = None
    expected_profile: Optional[LLMProfile] = None


@dataclass(frozen=True)
class LLMInvokeResponse:
    text: str
    profile_id: str
    model: str
    usage: LLMUsage = field(default_factory=LLMUsage)
    cost_usd: Optional[float] = None
    image_sent: bool = False
    latency_ms: int = 0
    request_id: Optional[str] = None
    warnings: tuple[str, ...] = ()
    error_code: Optional[str] = None


@dataclass(frozen=True)
class LLMRoleSelection:
    role: str
    profile_id: str
    model_id: str = ""


@dataclass(frozen=True)
class CodegenRequest:
    system_prompt: str
    user_prompt: str
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None


@dataclass(frozen=True)
class CodegenResponse:
    text: str
    profile_id: str
    model: str
    usage: LLMUsage = field(default_factory=LLMUsage)
    cost_usd: Optional[float] = None
