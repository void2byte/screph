"""Finite no-device source for the Capture lifecycle lab. Never opens a camera/URL."""
from __future__ import annotations

import time
from threading import Event

from screen_selector.capture.application.live_worker import serve


class SyntheticLiveDevice:
    def open(self, request):
        self.mode = int(request.target)
        self.sequence = 0
        if self.mode not in range(11):
            raise ValueError("Unknown controlled live-source preset")
        if self.mode == 1:
            time.sleep(0.3)
        if self.mode == 4:
            Event().wait()
        if self.mode == 7:
            raise OSError("synthetic open failure")

    def read(self):
        self.sequence += 1
        if self.mode in {2, 10}:
            time.sleep(0.3 if self.mode == 2 else 1.0)
        if self.mode == 5:
            Event().wait()
        if self.mode == 8 and self.sequence > 1:
            raise OSError("synthetic read failure")
        return 32, 24, 3, bytes((self.mode, self.sequence % 256, 180)) * (32 * 24)

    def release(self):
        if self.mode == 3:
            time.sleep(0.3)
        if self.mode == 6:
            Event().wait()
        if self.mode == 9:
            raise OSError("synthetic release failure")


if __name__ == "__main__":
    raise SystemExit(serve(SyntheticLiveDevice))
