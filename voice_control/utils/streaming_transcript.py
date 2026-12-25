from typing import List, Optional


class StreamingTranscriptAccumulator:
    """Accumulator of final stream fragments for forming the full text.

    Excludes consecutive duplicates and provides the full text for display in the widget.
    """

    def __init__(self) -> None:
        self._parts: List[str] = []

    def clear(self) -> None:
        self._parts.clear()

    def update_and_get(self, texts: List[str]) -> Optional[str]:
        if not texts:
            return None
        try:
            part = texts[0].strip() if isinstance(texts[0], str) else ""
            if not part:
                return None
            if self._parts and self._parts[-1] == part:
                self._parts[-1] = part
            else:
                self._parts.append(part)
            return " ".join(self._parts).strip()
        except Exception:
            return None
