"""Bounded capture window shared by synthetic dispatch and TAP callbacks."""

import time
from collections import deque
from threading import Lock


class CaptureWindow:
    def __init__(self, limit: int):
        self._records: deque[tuple[float, bytes]] = deque(maxlen=limit)
        self._lock = Lock()
        self._dropped = 0

    def append(self, frame: bytes) -> None:
        with self._lock:
            if len(self._records) == self._records.maxlen:
                self._dropped += 1
            self._records.append((time.time(), frame))

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            self._dropped = 0

    def snapshot(self) -> tuple[int, list[tuple[float, bytes]]]:
        with self._lock:
            return self._dropped, list(self._records)

    def __len__(self):
        return len(self._records)

    def __getitem__(self, index: int) -> bytes:
        return self._records[index][1]

    def __iter__(self):
        return (frame for _, frame in self.snapshot()[1])
