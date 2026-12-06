"""The database engine: command handling, in-memory state and persistence.

How a write works
-----------------
A command handler never changes memory directly. It builds a list of *log
operations* (for example ``["SET", "a", "1"]``) and passes them to
``_commit``. Outside a transaction ``_commit`` appends them to ``data.db``
(fsync'd) and then applies them to memory with ``_apply``. Inside a
transaction it only applies them to memory and keeps them in a buffer;
``COMMIT`` writes the whole buffer as one record and ``ABORT`` throws memory
away and rebuilds it from disk.

On startup the same ``_apply`` function replays ``data.db``, so memory after
a restart is exactly what it was before.

Expiration is stored as an absolute time (``PEXPIREAT``, milliseconds since
the Unix epoch), so a key keeps its original deadline across restarts.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable

from .index import SortedIndex
from .storage import AppendLog, Op

STRING = "string"
HASH = "hash"
LIST = "list"

WRONGTYPE = "ERR WRONGTYPE Operation against a key holding the wrong kind of value"
NOT_INTEGER = "ERR value is not an integer or out of range"


def default_ttl_unit_ms() -> int:
    """Milliseconds per EXPIRE/TTL unit.

    EXPIRE and TTL use seconds, as the assignment specifies. Set the
    environment variable ``KV_TTL_UNIT=ms`` to use milliseconds instead.
    """
    unit = os.environ.get("KV_TTL_UNIT", "seconds").strip().lower()
    return 1 if unit in ("ms", "msec", "millisecond", "milliseconds") else 1000


class Entry:
    """One value in the database together with its type and expiry."""

    __slots__ = ("kind", "value", "expire_at")

    def __init__(self, kind: str, value: object, expire_at: int | None = None) -> None:
        self.kind = kind  # STRING, HASH or LIST
        self.value = value  # str, SortedIndex or list[str]
        self.expire_at = expire_at  # absolute ms timestamp, or None


class Database:
    """A persistent key-value store driven by text commands."""

    def __init__(
        self,
        path: str = "data.db",
        clock: Callable[[], float] = time.time,
        ttl_unit_ms: int | None = None,
    ) -> None:
        self.log = AppendLog(path)
        self.clock = clock
        self.ttl_unit_ms = ttl_unit_ms or default_ttl_unit_ms()
        self.index = SortedIndex()
        self.in_transaction = False
        self.pending: list[Op] = []
        self._load()

        # Dispatch table: (command name, handler, minimum argument count).
        # A plain list scanned linearly, since built-in dicts are off limits.
        self.commands: list[tuple[str, Callable[[list[str]], list[str]], int]] = [
            ("SET", self._cmd_set, 2),
            ("GET", self._cmd_get, 1),
            ("DEL", self._cmd_del, 1),
            ("EXISTS", self._cmd_exists, 1),
            ("MSET", self._cmd_mset, 2),
            ("MGET", self._cmd_mget, 1),
            ("EXPIRE", self._cmd_expire, 2),
            ("TTL", self._cmd_ttl, 1),
            ("RANGE", self._cmd_range, 0),
            ("BEGIN", self._cmd_begin, 0),
            ("COMMIT", self._cmd_commit, 0),
            ("ABORT", self._cmd_abort, 0),
            ("HSET", self._cmd_hset, 3),
            ("HGET", self._cmd_hget, 2),
            ("HGETALL", self._cmd_hgetall, 1),
            ("LPUSH", self._cmd_lpush, 2),
            ("RPUSH", self._cmd_rpush, 2),
            ("LPOP", self._cmd_lpop, 1),
            ("RPOP", self._cmd_rpop, 1),
            ("LLEN", self._cmd_llen, 1),
            ("LRANGE", self._cmd_lrange, 3),
            ("INCR", self._cmd_incr, 1),
            ("DECR", self._cmd_decr, 1),
            ("FLUSHDB", self._cmd_flushdb, 0),
        ]

    # ================================================================ plumbing
    def now_ms(self) -> int:
        """Current time in whole milliseconds."""
        return int(self.clock() * 1000)

    def _load(self) -> None:
        """Rebuild the in-memory index by replaying the log."""
        self.index.clear()
        for record in self.log.replay():
            for op in record:
                self._apply(op)

    def _commit(self, ops: list[Op]) -> None:
        """Persist ``ops`` (unless in a transaction) and apply them."""
        if not ops:
            return
        if self.in_transaction:
            self.pending.extend(ops)
        else:
            self.log.append(ops)
        for op in ops:
            self._apply(op)

    def _apply(self, op: Op) -> None:
        """Apply one log operation to memory. Used live and during replay."""
        name = op[0]
        if name == "SET":  # a plain SET replaces the value and clears any TTL
            self.index.set(op[1], Entry(STRING, op[2]))
        elif name == "DEL":
            self.index.delete(op[1])
        elif name == "PEXPIREAT":
            entry = self.index.get(op[1])
            if entry is not None:
                entry.expire_at = int(op[2])
        elif name == "INCRBY":  # keeps the existing TTL, like Redis
            entry = self.index.get(op[1])
            if entry is None:
                self.index.set(op[1], Entry(STRING, str(int(op[2]))))
            else:
                entry.value = str(int(entry.value) + int(op[2]))
        elif name == "HSET":
            entry = self.index.get(op[1])
            if entry is None:
                entry = Entry(HASH, SortedIndex())
                self.index.set(op[1], entry)
            entry.value.set(op[2], op[3])
        elif name in ("LPUSH", "RPUSH"):
            entry = self.index.get(op[1])
            if entry is None:
                entry = Entry(LIST, [])
                self.index.set(op[1], entry)
            if name == "LPUSH":
                entry.value.insert(0, op[2])
            else:
                entry.value.append(op[2])
        elif name in ("LPOP", "RPOP"):
            entry = self.index.get(op[1])
            if entry is not None and entry.value:
                entry.value.pop(0 if name == "LPOP" else -1)
                if not entry.value:  # an emptied list disappears, like Redis
                    self.index.delete(op[1])
        elif name == "FLUSH":
            self.index.clear()

    def _live(self, key: str) -> Entry | None:
        """Return the entry for ``key`` unless it is missing or expired.

        Expired entries are dropped from memory. No log record is needed:
        the PEXPIREAT record already on disk makes replay reach the same
        result.
        """
        entry = self.index.get(key)
        if entry is None:
            return None
        if entry.expire_at is not None and entry.expire_at <= self.now_ms():
            self.index.delete(key)
            return None
        return entry

    def _typed(self, key: str, kind: str) -> Entry | None:
        """Return the live entry for ``key``; raise if it has another type."""
        entry = self._live(key)
        if entry is not None and entry.kind != kind:
            raise CommandError(WRONGTYPE)
        return entry

    # ================================================================ dispatch
    def execute(self, tokens: list[str]) -> list[str]:
        """Run one command and return the lines to print."""
        if not tokens:
            return []
        name = tokens[0].upper()
        args = tokens[1:]
        for cmd_name, handler, min_args in self.commands:
            if cmd_name == name:
                if len(args) < min_args:
                    return [f"ERR wrong number of arguments for '{name}' command"]
                try:
                    return handler(args)
                except CommandError as exc:
                    return [str(exc)]
        return [f"ERR unknown command '{tokens[0]}'"]

    # ================================================================ strings
    def _cmd_set(self, args: list[str]) -> list[str]:
        # Unquoted values with spaces are accepted: SET k hello world
        value = " ".join(args[1:])
        self._commit([["SET", args[0], value]])
        return ["OK"]

    def _cmd_get(self, args: list[str]) -> list[str]:
        if len(args) != 1:
            raise CommandError("ERR wrong number of arguments for 'GET' command")
        entry = self._typed(args[0], STRING)
        return [entry.value if entry else ""]

    def _cmd_del(self, args: list[str]) -> list[str]:
        ops = [["DEL", key] for key in dict_free_unique(args) if self._live(key)]
        self._commit(ops)
        return [str(len(ops))]

    def _cmd_exists(self, args: list[str]) -> list[str]:
        return [str(sum(1 for key in args if self._live(key)))]

    def _cmd_mset(self, args: list[str]) -> list[str]:
        if len(args) % 2:
            raise CommandError("ERR wrong number of arguments for 'MSET' command")
        ops = [["SET", args[i], args[i + 1]] for i in range(0, len(args), 2)]
        self._commit(ops)  # one record, so MSET is all-or-nothing on disk
        return ["OK"]

    def _cmd_mget(self, args: list[str]) -> list[str]:
        lines = []
        for key in args:
            entry = self._live(key)
            lines.append(entry.value if entry and entry.kind == STRING else "")
        return lines

    def _cmd_incr(self, args: list[str]) -> list[str]:
        return self._incr_by(args, 1)

    def _cmd_decr(self, args: list[str]) -> list[str]:
        return self._incr_by(args, -1)

    def _incr_by(self, args: list[str], delta: int) -> list[str]:
        key = args[0]
        entry = self._typed(key, STRING)
        current = 0
        if entry is not None:
            try:
                current = int(entry.value)
            except ValueError as exc:
                raise CommandError(NOT_INTEGER) from exc
        self._commit([["INCRBY", key, delta]])
        return [str(current + delta)]

    # ============================================================ expiration
    def _cmd_expire(self, args: list[str]) -> list[str]:
        key = args[0]
        try:
            amount = int(args[1])
        except ValueError as exc:
            raise CommandError(NOT_INTEGER) from exc
        if self._live(key) is None:
            return ["0"]
        if amount <= 0:
            self._commit([["DEL", key]])  # a non-positive TTL deletes at once
        else:
            deadline = self.now_ms() + amount * self.ttl_unit_ms
            self._commit([["PEXPIREAT", key, deadline]])
        return ["1"]

    def _cmd_ttl(self, args: list[str]) -> list[str]:
        entry = self._live(args[0])
        if entry is None:
            return ["-2"]
        if entry.expire_at is None:
            return ["-1"]
        remaining = entry.expire_at - self.now_ms()
        unit = self.ttl_unit_ms
        return [str(max(0, -(-remaining // unit)))]  # round up

    # ================================================================= range
    def _cmd_range(self, args: list[str]) -> list[str]:
        """List live keys with start <= key <= end, then END.

        An empty or missing bound (``""``, ``*`` or ``-``/``+``) is open.
        """
        start = args[0] if len(args) > 0 else ""
        end = args[1] if len(args) > 1 else ""
        start_b = None if start in ("", "*", "-") else start
        end_b = None if end in ("", "*", "+") else end
        keys = [key for key, _ in self.index.range(start_b, end_b)]
        live = [key for key in keys if self._live(key) is not None]
        return [*live, "END"]

    # =========================================================== transactions
    def _cmd_begin(self, args: list[str]) -> list[str]:
        if self.in_transaction:
            raise CommandError("ERR transaction already in progress")
        self.in_transaction = True
        self.pending = []
        return ["OK"]

    def _cmd_commit(self, args: list[str]) -> list[str]:
        if not self.in_transaction:
            raise CommandError("ERR no transaction in progress")
        if self.pending:
            self.log.append(self.pending)  # the whole block is one record
        self.in_transaction = False
        self.pending = []
        return ["OK"]

    def _cmd_abort(self, args: list[str]) -> list[str]:
        if not self.in_transaction:
            raise CommandError("ERR no transaction in progress")
        self.rollback()
        return ["OK"]

    def rollback(self) -> None:
        """Discard uncommitted changes by rebuilding memory from disk."""
        self.in_transaction = False
        self.pending = []
        self._load()

    # ================================================================= hashes
    def _cmd_hset(self, args: list[str]) -> list[str]:
        if (len(args) - 1) % 2:
            raise CommandError("ERR wrong number of arguments for 'HSET' command")
        name = args[0]
        entry = self._typed(name, HASH)
        added = 0
        ops: list[Op] = []
        for i in range(1, len(args), 2):
            field, value = args[i], args[i + 1]
            is_new = entry is None or not entry.value.contains(field)
            if is_new and not any(op[2] == field for op in ops):
                added += 1
            ops.append(["HSET", name, field, value])
        self._commit(ops)
        return [str(added)]

    def _cmd_hget(self, args: list[str]) -> list[str]:
        entry = self._typed(args[0], HASH)
        if entry is None:
            return [""]
        return [entry.value.get(args[1], "")]

    def _cmd_hgetall(self, args: list[str]) -> list[str]:
        entry = self._typed(args[0], HASH)
        lines = []
        if entry is not None:
            lines = [f"{field} {value}" for field, value in entry.value.items()]
        return [*lines, "END"]

    # ================================================================== lists
    def _cmd_lpush(self, args: list[str]) -> list[str]:
        return self._push("LPUSH", args)

    def _cmd_rpush(self, args: list[str]) -> list[str]:
        return self._push("RPUSH", args)

    def _push(self, op_name: str, args: list[str]) -> list[str]:
        key = args[0]
        entry = self._typed(key, LIST)
        length = len(entry.value) if entry else 0
        ops = [[op_name, key, value] for value in args[1:]]
        self._commit(ops)
        return [str(length + len(ops))]

    def _cmd_lpop(self, args: list[str]) -> list[str]:
        return self._pop("LPOP", args[0])

    def _cmd_rpop(self, args: list[str]) -> list[str]:
        return self._pop("RPOP", args[0])

    def _pop(self, op_name: str, key: str) -> list[str]:
        """Remove and return the first (LPOP) or last (RPOP) element."""
        entry = self._typed(key, LIST)
        if entry is None or not entry.value:
            return [""]
        item = entry.value[0] if op_name == "LPOP" else entry.value[-1]
        self._commit([[op_name, key]])
        return [item]

    def _cmd_llen(self, args: list[str]) -> list[str]:
        entry = self._typed(args[0], LIST)
        return [str(len(entry.value) if entry else 0)]

    def _cmd_lrange(self, args: list[str]) -> list[str]:
        entry = self._typed(args[0], LIST)
        try:
            start, stop = int(args[1]), int(args[2])
        except ValueError as exc:
            raise CommandError(NOT_INTEGER) from exc
        items: list[str] = entry.value if entry else []
        n = len(items)
        # Negative indexes count from the end; stop is inclusive.
        if start < 0:
            start = max(0, n + start)
        if stop < 0:
            stop = n + stop
        stop = min(stop, n - 1)
        selected = items[start : stop + 1] if start <= stop else []
        return [*selected, "END"]

    # ============================================================= management
    def _cmd_flushdb(self, args: list[str]) -> list[str]:
        self._commit([["FLUSH"]])
        return ["OK"]


class CommandError(Exception):
    """Raised by a handler to reply with an error line."""


def dict_free_unique(items: list[str]) -> list[str]:
    """Return ``items`` without duplicates, keeping order (no set/dict)."""
    out: list[str] = []
    for item in items:
        if item not in out:
            out.append(item)
    return out
