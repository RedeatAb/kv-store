"""Command-line loop: read commands from STDIN, write replies to STDOUT."""

from __future__ import annotations

import sys
from typing import TextIO

from .engine import Database
from .parser import tokenize


def run(db: Database, stdin: TextIO, stdout: TextIO) -> None:
    """Process commands until EXIT or end of input.

    Output is flushed after every command so a program piping commands in
    one at a time (like Gradebot) sees each reply right away. An open
    transaction is discarded on exit, because it was never committed.
    """
    for line in stdin:
        tokens = tokenize(line.strip())
        if not tokens:
            continue
        if tokens[0].upper() == "EXIT":
            break
        for out in db.execute(tokens):
            stdout.write(out + "\n")
        stdout.flush()
    if db.in_transaction:
        db.rollback()


def main(argv: list[str] | None = None) -> int:
    """Entry point. An optional first argument overrides the data file path."""
    argv = sys.argv[1:] if argv is None else argv
    path = argv[0] if argv else "data.db"
    run(Database(path), sys.stdin, sys.stdout)
    return 0
