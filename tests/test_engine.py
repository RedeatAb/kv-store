"""Tests for the Database engine, including persistence across restarts."""

import os
import tempfile
import unittest

from kvstore.engine import Database
from kvstore.parser import tokenize


class FakeClock:
    """A controllable clock, so expiration tests do not sleep."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class EngineTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "data.db")
        self.clock = FakeClock()
        self.db = self.open()

    def tearDown(self):
        self.tmp.cleanup()

    def open(self, ttl_unit_ms: int = 1000) -> Database:
        return Database(self.path, clock=self.clock, ttl_unit_ms=ttl_unit_ms)

    def run_cmd(self, line: str, db: Database | None = None) -> list[str]:
        return (db or self.db).execute(tokenize(line))


class BasicTest(EngineTestCase):
    def test_set_get(self):
        self.assertEqual(self.run_cmd("SET a 1"), ["OK"])
        self.assertEqual(self.run_cmd("GET a"), ["1"])

    def test_missing_get_is_empty(self):
        self.assertEqual(self.run_cmd("GET nope"), [""])

    def test_last_write_wins(self):
        self.run_cmd("SET a 1")
        self.run_cmd("SET a 2")
        self.assertEqual(self.run_cmd("GET a"), ["2"])

    def test_values_with_spaces(self):
        self.run_cmd('SET g "hello world"')
        self.assertEqual(self.run_cmd("GET g"), ["hello world"])
        self.run_cmd("SET h hi there")
        self.assertEqual(self.run_cmd("GET h"), ["hi there"])

    def test_unknown_command(self):
        self.assertTrue(self.run_cmd("FOO")[0].startswith("ERR"))

    def test_wrong_arity(self):
        self.assertTrue(self.run_cmd("GET")[0].startswith("ERR"))

    def test_case_insensitive_command(self):
        self.run_cmd("set a 1")
        self.assertEqual(self.run_cmd("get a"), ["1"])


class DeleteExistsTest(EngineTestCase):
    def test_del_and_exists(self):
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("EXISTS a"), ["1"])
        self.assertEqual(self.run_cmd("DEL a"), ["1"])
        self.assertEqual(self.run_cmd("DEL a"), ["0"])
        self.assertEqual(self.run_cmd("EXISTS a"), ["0"])
        self.assertEqual(self.run_cmd("GET a"), [""])


class MultiTest(EngineTestCase):
    def test_mset_mget(self):
        self.assertEqual(self.run_cmd("MSET a 1 b 2"), ["OK"])
        self.assertEqual(self.run_cmd("MGET a missing b"), ["1", "", "2"])

    def test_mset_odd_args(self):
        self.assertTrue(self.run_cmd("MSET a 1 b")[0].startswith("ERR"))


class ExpireTest(EngineTestCase):
    def test_expire_and_ttl(self):
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("TTL a"), ["-1"])
        self.assertEqual(self.run_cmd("EXPIRE a 10"), ["1"])
        self.assertEqual(self.run_cmd("TTL a"), ["10"])
        self.clock.advance(4)
        self.assertEqual(self.run_cmd("TTL a"), ["6"])
        self.clock.advance(6)
        self.assertEqual(self.run_cmd("GET a"), [""])
        self.assertEqual(self.run_cmd("TTL a"), ["-2"])

    def test_expire_missing(self):
        self.assertEqual(self.run_cmd("EXPIRE nope 10"), ["0"])

    def test_set_clears_ttl(self):
        self.run_cmd("SET a 1")
        self.run_cmd("EXPIRE a 10")
        self.run_cmd("SET a 2")
        self.assertEqual(self.run_cmd("TTL a"), ["-1"])

    def test_deadline_survives_restart(self):
        self.run_cmd("SET a 1")
        self.run_cmd("EXPIRE a 10")
        self.clock.advance(5)
        db2 = self.open()
        self.assertEqual(self.run_cmd("TTL a", db2), ["5"])
        self.clock.advance(5)
        self.assertEqual(self.run_cmd("GET a", db2), [""])

    def test_millisecond_unit(self):
        db = self.open(ttl_unit_ms=1)
        self.run_cmd("SET a 1", db)
        self.run_cmd("EXPIRE a 100", db)
        self.clock.advance(0.05)
        self.assertEqual(self.run_cmd("GET a", db), ["1"])
        self.clock.advance(0.06)
        self.assertEqual(self.run_cmd("GET a", db), [""])


class RangeTest(EngineTestCase):
    def test_range(self):
        self.run_cmd("MSET apple 1 banana 2 cherry 3 date 4")
        self.assertEqual(self.run_cmd("RANGE b d"), ["banana", "cherry", "END"])
        self.assertEqual(self.run_cmd('RANGE "" ""'), ["apple", "banana", "cherry", "date", "END"])

    def test_range_skips_expired(self):
        self.run_cmd("MSET a 1 b 2")
        self.run_cmd("EXPIRE a 1")
        self.clock.advance(2)
        self.assertEqual(self.run_cmd("RANGE a z"), ["b", "END"])


class TransactionTest(EngineTestCase):
    def test_commit_persists(self):
        self.run_cmd("BEGIN")
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("GET a"), ["1"])  # visible inside block
        self.assertEqual(self.run_cmd("COMMIT"), ["OK"])
        self.assertEqual(self.run_cmd("GET a", self.open()), ["1"])

    def test_abort_rolls_back(self):
        self.run_cmd("SET a 1")
        self.run_cmd("BEGIN")
        self.run_cmd("SET a 2")
        self.run_cmd("SET b 3")
        self.assertEqual(self.run_cmd("ABORT"), ["OK"])
        self.assertEqual(self.run_cmd("GET a"), ["1"])
        self.assertEqual(self.run_cmd("GET b"), [""])
        self.assertEqual(self.run_cmd("GET b", self.open()), [""])

    def test_uncommitted_not_on_disk(self):
        self.run_cmd("BEGIN")
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("GET a", self.open()), [""])

    def test_errors(self):
        self.assertTrue(self.run_cmd("COMMIT")[0].startswith("ERR"))
        self.assertTrue(self.run_cmd("ABORT")[0].startswith("ERR"))
        self.run_cmd("BEGIN")
        self.assertTrue(self.run_cmd("BEGIN")[0].startswith("ERR"))


class HashTest(EngineTestCase):
    def test_hash_ops(self):
        self.assertEqual(self.run_cmd("HSET user name ada"), ["1"])
        self.assertEqual(self.run_cmd("HSET user name grace"), ["0"])
        self.run_cmd("HSET user age 36")
        self.assertEqual(self.run_cmd("HGET user name"), ["grace"])
        self.assertEqual(self.run_cmd("HGET user missing"), [""])
        self.assertEqual(self.run_cmd("HGETALL user"), ["age 36", "name grace", "END"])
        self.assertEqual(self.run_cmd("HGETALL nobody"), ["END"])

    def test_wrong_type(self):
        self.run_cmd("SET s 1")
        self.assertIn("WRONGTYPE", self.run_cmd("HGET s f")[0])


class ListTest(EngineTestCase):
    def test_push_and_range(self):
        self.assertEqual(self.run_cmd("RPUSH l b"), ["1"])
        self.assertEqual(self.run_cmd("RPUSH l c"), ["2"])
        self.assertEqual(self.run_cmd("LPUSH l a"), ["3"])
        self.assertEqual(self.run_cmd("LRANGE l 0 -1"), ["a", "b", "c", "END"])
        self.assertEqual(self.run_cmd("LRANGE l 1 1"), ["b", "END"])
        self.assertEqual(self.run_cmd("LRANGE l -2 10"), ["b", "c", "END"])
        self.assertEqual(self.run_cmd("LRANGE l 5 9"), ["END"])
        self.assertEqual(self.run_cmd("LRANGE none 0 -1"), ["END"])


class CounterTest(EngineTestCase):
    def test_incr_decr(self):
        self.assertEqual(self.run_cmd("INCR c"), ["1"])
        self.assertEqual(self.run_cmd("INCR c"), ["2"])
        self.assertEqual(self.run_cmd("DECR c"), ["1"])
        self.assertEqual(self.run_cmd("DECR d"), ["-1"])

    def test_incr_non_integer(self):
        self.run_cmd("SET s abc")
        self.assertTrue(self.run_cmd("INCR s")[0].startswith("ERR"))

    def test_incr_keeps_ttl(self):
        self.run_cmd("SET c 5")
        self.run_cmd("EXPIRE c 10")
        self.run_cmd("INCR c")
        self.assertEqual(self.run_cmd("TTL c"), ["10"])


class PersistenceTest(EngineTestCase):
    def test_everything_survives_restart(self):
        for line in [
            "SET a 1",
            "SET a 2",
            "MSET b 2 c 3",
            "DEL c",
            "HSET h f v",
            "RPUSH l x",
            "LPUSH l w",
            "INCR n",
            "INCR n",
        ]:
            self.run_cmd(line)
        db2 = self.open()
        self.assertEqual(self.run_cmd("MGET a b c", db2), ["2", "2", ""])
        self.assertEqual(self.run_cmd("HGET h f", db2), ["v"])
        self.assertEqual(self.run_cmd("LRANGE l 0 -1", db2), ["w", "x", "END"])
        self.assertEqual(self.run_cmd("GET n", db2), ["2"])

    def test_flushdb(self):
        self.run_cmd("MSET a 1 b 2")
        self.assertEqual(self.run_cmd("FLUSHDB"), ["OK"])
        self.assertEqual(self.run_cmd("RANGE a z"), ["END"])
        self.assertEqual(self.run_cmd("EXISTS a", self.open()), ["0"])

    def test_torn_last_line_is_ignored(self):
        self.run_cmd("SET a 1")
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write('[["SET","b","2"]')  # crash mid-write: no newline
        db2 = self.open()
        self.assertEqual(self.run_cmd("GET a", db2), ["1"])
        self.assertEqual(self.run_cmd("GET b", db2), [""])
        self.run_cmd("SET c 3", db2)  # file is still appendable afterwards
        self.assertEqual(self.run_cmd("GET c", self.open()), ["3"])

    def test_log_is_append_only(self):
        self.run_cmd("SET a 1")
        size1 = os.path.getsize(self.path)
        self.run_cmd("SET a 2")
        with open(self.path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertGreater(os.path.getsize(self.path), size1)
        self.assertEqual(len(lines), 2)


if __name__ == "__main__":
    unittest.main()
