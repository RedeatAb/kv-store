"""A hand-written ordered index.

The assignment forbids the language's built-in dictionary/map types for the
key-value index, so this module keeps keys in a sorted Python list and finds
them with a binary search that we write ourselves (no ``dict``, no ``bisect``).

Keeping the keys sorted also makes ``RANGE`` queries cheap: we binary-search
the start bound and walk forward until we pass the end bound.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


class SortedIndex:
    """An ordered mapping from string keys to arbitrary values.

    Keys live in ``_keys`` (always sorted) and values in ``_values`` at the
    same position. Setting an existing key replaces its value, which gives
    "last write wins" semantics.
    """

    def __init__(self) -> None:
        self._keys: list[str] = []
        self._values: list[Any] = []

    # ------------------------------------------------------------------ search
    def _lower_bound(self, key: str) -> int:
        """Return the first position whose key is >= ``key``."""
        lo, hi = 0, len(self._keys)
        while lo < hi:
            mid = (lo + hi) // 2
            if self._keys[mid] < key:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def _find(self, key: str) -> tuple[int, bool]:
        """Return ``(position, found)`` for ``key``."""
        pos = self._lower_bound(key)
        found = pos < len(self._keys) and self._keys[pos] == key
        return pos, found

    # -------------------------------------------------------------- operations
    def get(self, key: str, default: Any = None) -> Any:
        """Return the value stored under ``key``, or ``default``."""
        pos, found = self._find(key)
        return self._values[pos] if found else default

    def contains(self, key: str) -> bool:
        """Return True when ``key`` is present."""
        return self._find(key)[1]

    def set(self, key: str, value: Any) -> bool:
        """Store ``value`` under ``key``. Return True if the key was new."""
        pos, found = self._find(key)
        if found:
            self._values[pos] = value
            return False
        self._keys.insert(pos, key)
        self._values.insert(pos, value)
        return True

    def delete(self, key: str) -> bool:
        """Remove ``key``. Return True if it was present."""
        pos, found = self._find(key)
        if not found:
            return False
        del self._keys[pos]
        del self._values[pos]
        return True

    def clear(self) -> None:
        """Remove every key."""
        self._keys.clear()
        self._values.clear()

    def range(self, start: str | None, end: str | None) -> Iterator[tuple[str, Any]]:
        """Yield ``(key, value)`` pairs with ``start <= key <= end``.

        ``None`` for a bound means "unbounded" on that side.
        """
        pos = 0 if start is None else self._lower_bound(start)
        while pos < len(self._keys):
            key = self._keys[pos]
            if end is not None and key > end:
                break
            yield key, self._values[pos]
            pos += 1

    def items(self) -> Iterator[tuple[str, Any]]:
        """Yield every ``(key, value)`` pair in key order."""
        return self.range(None, None)

    def keys(self) -> list[str]:
        """Return a copy of all keys in order."""
        return list(self._keys)

    def __len__(self) -> int:
        return len(self._keys)
