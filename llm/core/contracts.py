from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class LLMTextRequest:
    system_prompt: str
    user_prompt: str
    temperature: Optional[float] = None


@dataclass(frozen=True)
class LLMTextResponse:
    text: str
    provider: str
    model: str


@dataclass(frozen=True)
class LLMInvokeRequest:
    provider: str
    model: str
    system_prompt: str
    user_prompt: str
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    temperature: Optional[float] = None
    image_path: Optional[str] = None
    allow_tool_calls_passthrough: bool = False


@dataclass(frozen=True)
class LLMInvokeResponse:
    text: str
    provider: str
    model: str
    image_sent: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CodegenRequest:
    system_prompt: str
    user_prompt: str
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None


@dataclass(frozen=True)
class CodegenResponse:
    text: str
    provider: str
    model: str
