"""Small contracts of OCR bound to one application; no application state, input or frame authority."""
from __future__ import annotations

from dataclasses import dataclass, asdict
import hashlib
import json
import math
from pathlib import Path

SCHEMA = 'screph.game-ocr.v1'
MAX_PIXELS = 64_000_000
MAX_REPORT = 16_000_000
# Optional transport capabilities a host advertises in its /attach reply.
# A client uses them only when advertised; an older host keeps sleep polling.
PROTOCOL_FEATURES = ('keep_alive', 'long_poll')
# One host-side wait is short so a client re-checks its STOP between waits.
MAX_WAIT_MS = 1000


def budget(value, *, preparation=False):
    # Machine settings are bases (600/300), scaled once by a finite factor <=6.
    maximum = 3600 if preparation else 1800
    if type(value) not in (int, float) or not math.isfinite(value) or not 1 <= value <= maximum:
        raise ValueError(f'OCR budget must be finite within 1..{maximum} seconds')
    return float(value)


def wait_seconds(value):
    """A bounded host-side wait; it is not a deadline and never extends one."""
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= MAX_WAIT_MS / 1000:
        raise ValueError(f'OCR wait must be finite within 0..{MAX_WAIT_MS} ms')
    return float(value)


def wait_field(container):
    """Read the optional integer ``wait_ms`` request field as seconds."""
    value = container.get('wait_ms', 0)
    if type(value) is not int or not 0 <= value <= MAX_WAIT_MS:
        raise ValueError(f'OCR wait_ms must be an integer within 0..{MAX_WAIT_MS}')
    return value / 1000


@dataclass(frozen=True)
class GameIdentity:
    hwnd: int
    pid: int
    created_at: int

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in (self.hwnd, self.pid, self.created_at)):
            raise ValueError('Exact HWND, PID and process creation FILETIME required')

    @classmethod
    def from_dict(cls, value):
        if type(value) is not dict or set(value) != {'hwnd', 'pid', 'created_at'}:
            raise ValueError('Exact game identity fields required')
        return cls(**value)


@dataclass(frozen=True)
class ServiceIdentity:
    project_root: str
    game: GameIdentity
    runtime: str
    backend: str

    def __post_init__(self):
        root = Path(self.project_root)
        if not root.is_absolute() or str(root.resolve()) != self.project_root:
            raise ValueError('Canonical absolute project root required')
        if len(self.runtime) != 64 or any(c not in '0123456789abcdef' for c in self.runtime):
            raise ValueError('Exact runtime digest required')
        if not self.backend.startswith('rapidocr_') or len(self.backend) > 100:
            raise ValueError('Managed OCR backend required')

    def to_dict(self):
        return dict(schema=SCHEMA, project_root=self.project_root, game=asdict(self.game),
                    runtime=self.runtime, backend=self.backend)

    @classmethod
    def from_dict(cls, value):
        if (type(value) is not dict or set(value) != {'schema', 'project_root', 'game', 'runtime', 'backend'}
                or value['schema'] != SCHEMA):
            raise ValueError('Invalid OCR service binding')
        return cls(value['project_root'], GameIdentity.from_dict(value['game']), value['runtime'], value['backend'])

    @property
    def key(self):
        # One model owner per project/application, even when a consumer changes runtime.
        # A changed runtime must fail against the occupied owner, never fork it.
        value = [self.project_root.casefold(), asdict(self.game)]
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class OCRServiceError(RuntimeError):
    def __init__(self, message, *, details=None):
        super().__init__(message)
        self.details = details or {}


class OCRServiceCancelled(OCRServiceError):
    pass
