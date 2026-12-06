"""Append-only log file (``data.db``).

Every change to the database is written as one line of JSON. A line holds a
list of operations that belong together (a single command, an ``MSET``, or a
whole transaction), so a line is the unit of atomicity: on startup a torn last
line, left by a crash in the middle of a write, is ignored and cut off.

Each write is flushed and ``fsync``'d before the caller gets a reply, so an
acknowledged write survives a crash.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator

Op = list  # an operation is a JSON array such as ["SET", "key", "value"]


class AppendLog:
    """Reads and appends records to an append-only log file."""

    def __init__(self, path: str) -> None:
        self.path = path
        # Create the file if it does not exist yet.
        with open(self.path, "a", encoding="utf-8"):
            pass

    def replay(self) -> Iterator[list[Op]]:
        """Yield each committed record (a list of operations) in order.

        If the final line is incomplete or corrupt it is dropped and the file
        is truncated back to the last good record.
        """
        good_end = 0
        with open(self.path, "rb") as fh:
            for raw in fh:
                if not raw.endswith(b"\n"):
                    break  # torn write: no newline means it never finished
                try:
                    record = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    break
                if not isinstance(record, list):
                    break
                good_end += len(raw)
                yield record
        if good_end != os.path.getsize(self.path):
            with open(self.path, "r+b") as fh:
                fh.truncate(good_end)

    def append(self, ops: list[Op]) -> None:
        """Durably append one record made of ``ops``."""
        line = json.dumps(ops, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())
