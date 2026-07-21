from __future__ import annotations

import io
import threading


class PreviewOutput(io.BufferedIOBase):
    def __init__(self) -> None:
        super().__init__()
        self._condition = threading.Condition()
        self._frame: bytes | None = None
        self._sequence = 0

    def write(self, frame: bytes) -> int:
        data = bytes(frame)
        with self._condition:
            self._frame = data
            self._sequence += 1
            self._condition.notify_all()
        return len(data)

    def flush(self) -> None:
        return None

    def writable(self) -> bool:
        return True

    def clear(self) -> None:
        with self._condition:
            self._frame = None
            self._sequence += 1
            self._condition.notify_all()

    def wait_for_frame(self, sequence: int, timeout: float = 2.0) -> tuple[int, bytes | None]:
        with self._condition:
            self._condition.wait_for(lambda: self._sequence != sequence, timeout=timeout)
            return self._sequence, self._frame
