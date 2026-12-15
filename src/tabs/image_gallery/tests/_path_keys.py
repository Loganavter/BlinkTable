"""Platform-true path keys for rank/cache assertions.

The gallery's rankers and cache keys report ``str(item.path)``. A hardcoded
POSIX literal such as ``"/gallery/a.png"`` only equals that on a POSIX host;
on Windows the same ``Path`` renders as ``"\\gallery\\a.png"``. Build the
expectation through ``str(Path(...))`` so the assertion states the contract
("the key for this path") instead of the host's separator.
"""

from __future__ import annotations

from pathlib import Path


def path_key(value) -> str:
    """The ``str(Path)`` form used as a rank / cache key."""
    return str(Path(value))
