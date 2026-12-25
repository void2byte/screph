"""Opaque references to windows observed by a live native provider.

Serialization is a description, not authority to adopt a native identifier.
Only the original provider epoch can resolve its token. A saved project or a
different process must bind a selection explicitly; it cannot recreate a
claim by constructing this value or by matching a title/PID/native ID.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Mapping


_TOKEN = re.compile(r"[0-9a-f]{32}\Z")


@dataclass(frozen=True, slots=True)
class WindowHint:
    """Saved display hints for an explicit future choice, never a live claim."""

    provider: str
    title: str
    class_name: str

    def __post_init__(self):
        if not isinstance(self.provider, str) or self.provider not in {"win32", "x11"}:
            raise ValueError("Unsupported window hint provider")
        for value in (self.title, self.class_name):
            if (not isinstance(value, str) or "\x00" in value
                    or len(value.encode("utf-8")) > 512):
                raise ValueError("Invalid window hint label")

    def to_dict(self) -> dict:
        return {"provider": self.provider, "title": self.title, "class_name": self.class_name}

    @classmethod
    def from_dict(cls, value: Mapping) -> WindowHint:
        if not isinstance(value, Mapping) or set(value) != {"provider", "title", "class_name"}:
            raise ValueError("Invalid window hint fields")
        return cls(**value)


@dataclass(frozen=True, slots=True)
class WindowReference:
    provider: str
    authority: str
    token: str
    native_id: int

    def __post_init__(self):
        if not isinstance(self.provider, str) or self.provider not in {"win32", "x11"}:
            raise ValueError("Unsupported window provider")
        if any(not isinstance(value, str) or _TOKEN.fullmatch(value) is None
               for value in (self.authority, self.token)):
            raise ValueError("Invalid window provider epoch or claim token")
        limit = 2**32 if self.provider == "x11" else 2**64
        if type(self.native_id) is not int or not 0 < self.native_id < limit:
            raise ValueError("Invalid native window identifier")

    @property
    def source_id(self) -> str:
        return f"window:{self.provider}:{self.authority}:{self.token}:{self.native_id}"

    def to_dict(self) -> dict:
        return {"provider": self.provider, "authority": self.authority,
                "token": self.token, "native_id": self.native_id}

    @classmethod
    def from_dict(cls, value: Mapping) -> WindowReference:
        if not isinstance(value, Mapping) or set(value) != {"provider", "authority", "token", "native_id"}:
            raise ValueError("Invalid window reference fields")
        return cls(**value)
