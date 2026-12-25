"""Bounded UTF-8 DAP framing; no process or UI ownership."""
from __future__ import annotations

import json
import re

MAX_FRAME_BYTES = 4 * 1024 * 1024
MAX_HEADER_BYTES = 8192


def encode_message(message: dict) -> bytes:
    body = json.dumps(message, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if len(body) > MAX_FRAME_BYTES:
        raise ValueError('DAP message exceeds its size limit')
    return f'Content-Length: {len(body)}\r\n\r\n'.encode('ascii') + body


class DapDecoder:
    def __init__(self):
        self._pending = bytearray()
        self._length = None

    def feed(self, data: bytes) -> list[dict]:
        self._pending.extend(data)
        messages = []
        while True:
            if self._length is None:
                end = self._pending.find(b'\r\n\r\n')
                if end < 0:
                    if len(self._pending) > MAX_HEADER_BYTES:
                        raise ValueError('DAP header exceeds its size limit')
                    break
                if end > MAX_HEADER_BYTES:
                    raise ValueError('DAP header exceeds its size limit')
                lengths = []
                for line in self._pending[:end].decode('ascii').split('\r\n'):
                    name, separator, value = line.partition(':')
                    if not separator:
                        raise ValueError('Malformed DAP header')
                    if name.casefold() == 'content-length':
                        lengths.append(value.strip())
                if len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,8}', lengths[0]):
                    raise ValueError('DAP requires one bounded Content-Length')
                self._length = int(lengths[0])
                if not 0 < self._length <= MAX_FRAME_BYTES:
                    raise ValueError('DAP body exceeds its size limit')
                del self._pending[:end + 4]
            if len(self._pending) < self._length:
                break
            body = bytes(self._pending[:self._length])
            del self._pending[:self._length]
            self._length = None
            message = json.loads(body.decode('utf-8'))
            if (not isinstance(message, dict) or message.get('type') not in ('request', 'response', 'event')
                    or type(message.get('seq')) is not int or message['seq'] < 0):
                raise ValueError('Malformed DAP message envelope')
            messages.append(message)
        return messages

    def finish(self):
        if self._pending or self._length is not None:
            raise ValueError('DAP stream ended inside a message')
