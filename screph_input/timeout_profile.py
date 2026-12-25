"""Explicit process-local machine waits; persistent device settings stay bases.

This module opens no device and changes no input cadence, path, or safety latch.
The complete effective snapshot is pinned by the existing action owner.
"""
from dataclasses import dataclass
import math


def _finite(value, low, high, name):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{name} must be finite in [{low}, {high}]')
    return float(value)


def effective_multiplier(value):
    """A base <=6 times one machine scale <=6; never a pacing multiplier."""
    return _finite(value, 1, 36, 'Effective input timeout multiplier')


@dataclass(frozen=True)
class InputTimeoutProfile:
    scale: float = 1.0
    replay_base: float | None = None


_profile = InputTimeoutProfile()


def configure_timeout_profile(*, timeout_scale=1.0, replay_base=None):
    """Compose from caller's frozen settings, before input; no persistent writes."""
    global _profile
    scale = _finite(timeout_scale, 1, 6, 'Input machine timeout scale')
    if replay_base is not None:
        replay_base = _finite(replay_base, 1, 6, 'Input replay timeout base')
    _profile = InputTimeoutProfile(scale, replay_base)
    return _profile


def effective_settings(settings):
    """Scale a fresh persistent snapshot once. Reject an already scaled snapshot."""
    if '_machine_timeout_profile' in settings:
        raise ValueError('Input timeout snapshot has already been scaled')
    profile = _profile
    result = dict(settings)
    replay = (settings.get('replay_timeout_multiplier', 1) if profile.replay_base is None
              else profile.replay_base)
    bases = dict(replay_timeout_multiplier=_finite(replay, 1, 6, 'Replay timeout base'),
        ack_timeout_multiplier=_finite(settings.get('ack_timeout_multiplier', 1), 1, 6, 'ACK timeout base'),
        safety_startup_timeout_s=_finite(settings.get('safety_startup_timeout_s', 5), 5, 600, 'Safety startup base'))
    result.update(replay_timeout_multiplier=effective_multiplier(bases['replay_timeout_multiplier']*profile.scale),
        ack_timeout_multiplier=effective_multiplier(bases['ack_timeout_multiplier']*profile.scale),
        safety_startup_timeout_s=min(600., bases['safety_startup_timeout_s']*profile.scale))
    result['_machine_timeout_profile'] = dict(scale=profile.scale, bases=bases,
        safety_startup_hard_cap_s=600.)
    return result
