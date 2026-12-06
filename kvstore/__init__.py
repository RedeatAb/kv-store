"""A simple persistent key-value store with an append-only log."""

from .engine import Database
from .index import SortedIndex

__all__ = ["Database", "SortedIndex"]
