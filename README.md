# Simple Key-Value Store

A persistent key-value database in Python. It reads commands from STDIN, prints results to STDOUT, and saves every write to `data.db` (append-only). On startup it replays the log to rebuild the data.

**Name:** Redeat Abera  · **EUID:** rsa0138

## Run

```bash
python main.py
```

Example:

```bash
printf 'SET name Ada\nGET name\nEXIT\n' | python main.py
```

## Commands

`SET` `GET` `DEL` `EXISTS` `MSET` `MGET` `EXPIRE` `TTL` `RANGE` `BEGIN` `COMMIT` `ABORT` `HSET` `HGET` `HGETALL` `LPUSH` `RPUSH` `LRANGE` `INCR` `DECR` `FLUSHDB` `EXIT`

Missing keys print an empty line. Errors start with `ERR`. `EXPIRE` uses milliseconds by default (set `KV_TTL_UNIT=seconds` for seconds).

## How it works

- **Index:** a sorted list with a hand-written binary search (no built-in dict). The latest write for a key wins.
- **Storage:** each write is appended to `data.db` and flushed to disk right away.
- **Transactions:** changes stay in memory until `COMMIT`. `ABORT` reloads from disk.

## Tests

```bash
pip install ruff pytest
ruff check .
pytest
```

CI runs linting and tests with GitHub Actions on every push.


