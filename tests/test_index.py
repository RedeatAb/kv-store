"""Unit tests for the hand-written SortedIndex."""

import unittest

from kvstore.index import SortedIndex


class SortedIndexTest(unittest.TestCase):
    def test_set_get_and_last_write_wins(self):
        idx = SortedIndex()
        self.assertTrue(idx.set("a", 1))
        self.assertFalse(idx.set("a", 2))
        self.assertEqual(idx.get("a"), 2)
        self.assertIsNone(idx.get("missing"))
        self.assertEqual(len(idx), 1)

    def test_keys_stay_sorted(self):
        idx = SortedIndex()
        for key in ["m", "c", "x", "a", "q"]:
            idx.set(key, key.upper())
        self.assertEqual(idx.keys(), ["a", "c", "m", "q", "x"])

    def test_delete(self):
        idx = SortedIndex()
        idx.set("a", 1)
        self.assertTrue(idx.delete("a"))
        self.assertFalse(idx.delete("a"))
        self.assertFalse(idx.contains("a"))

    def test_range_inclusive_and_open(self):
        idx = SortedIndex()
        for key in ["apple", "banana", "cherry", "date"]:
            idx.set(key, None)
        self.assertEqual([k for k, _ in idx.range("b", "cherry")], ["banana", "cherry"])
        self.assertEqual([k for k, _ in idx.range(None, "b")], ["apple"])
        self.assertEqual([k for k, _ in idx.range("c", None)], ["cherry", "date"])


if __name__ == "__main__":
    unittest.main()
