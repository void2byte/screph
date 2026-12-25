"""Physical set-1 keys for the input library's existing key-code contract.

The target layout is resolved before this mapping. No OS layout switch,
VkKeyScan, Unicode injection or input fallback is involved.
"""

from dataclasses import dataclass

from .driver_transport import BackendError


@dataclass(frozen=True, slots=True)
class ScanKey:
    scan: int
    extended: bool = False
    shift: bool = False

    @property
    def physical_keys(self) -> frozenset[tuple[int, bool]]:
        keys = {(self.scan, self.extended)}
        if self.shift:
            keys.add((0x2A, False))
        return frozenset(keys)


_LETTERS = dict(zip("abcdefghijklmnopqrstuvwxyz", (
    0x1E, 0x30, 0x2E, 0x20, 0x12, 0x21, 0x22, 0x23, 0x17,
    0x24, 0x25, 0x26, 0x32, 0x31, 0x18, 0x19, 0x10, 0x13,
    0x1F, 0x14, 0x16, 0x2F, 0x11, 0x2D, 0x15, 0x2C,
), strict=True))
_PLAIN = dict(zip("1234567890-=[];'/`\\,.", (
    0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B,
    0x0C, 0x0D, 0x1A, 0x1B, 0x27, 0x28, 0x35, 0x29, 0x2B, 0x33, 0x34,
), strict=True))
_SHIFTED = dict(zip('!@#$%^&*()_+{}:"?~|<>', _PLAIN.values(), strict=True))
_SPECIAL = {
    32: ScanKey(0x39), 128: ScanKey(0x1D), 129: ScanKey(0x2A),
    130: ScanKey(0x38), 131: ScanKey(0x5B, True),
    176: ScanKey(0x1C), 177: ScanKey(0x01), 178: ScanKey(0x0E),
    179: ScanKey(0x0F), 193: ScanKey(0x3A),
    **{194 + index: ScanKey(0x3B + index) for index in range(10)},
    204: ScanKey(0x57), 205: ScanKey(0x58),
    **{code: ScanKey(scan, True) for code, scan in (
        (209, 0x52), (210, 0x47), (211, 0x49), (212, 0x53), (213, 0x4F),
        (214, 0x51), (215, 0x4D), (216, 0x4B), (217, 0x50), (218, 0x48),
    )},
}
MODIFIER_SCANS = frozenset({(0x1D, False), (0x2A, False), (0x38, False), (0x5B, True)})


def physical_scan_key(code: int) -> ScanKey:
    if isinstance(code, bool) or not isinstance(code, int):
        raise BackendError("Physical input key code must be an integer")
    if code in _SPECIAL:
        return _SPECIAL[code]
    char = chr(code) if 0 <= code <= 255 else ""
    if char.lower() in _LETTERS:
        return ScanKey(_LETTERS[char.lower()], shift=char.isupper())
    if char in _PLAIN:
        return ScanKey(_PLAIN[char])
    if char in _SHIFTED:
        return ScanKey(_SHIFTED[char], shift=True)
    raise BackendError(f"Unsupported physical input key code: {code}")
