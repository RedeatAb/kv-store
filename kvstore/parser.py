"""Turn a line of user input into a list of tokens."""

from __future__ import annotations

import shlex


def tokenize(line: str) -> list[str]:
    """Split ``line`` into tokens.

    Double or single quotes group words, so ``SET greeting "hello world"``
    gives three tokens. If the quoting is unbalanced we fall back to a plain
    whitespace split rather than rejecting the line.
    """
    try:
        return shlex.split(line, posix=True)
    except ValueError:
        return line.split()
