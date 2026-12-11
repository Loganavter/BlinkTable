"""Capability probes for the devtools suite (the platform, never the product).

Several devtools suites drive mechanisms that are not merely "the test assumed
POSIX": the platform genuinely has no such primitive.

* ``AF_UNIX`` — the control channel (``core.control``) and the MCP client are a
  unix-socket transport. Windows has no ``socket.AF_UNIX`` at all, so a test
  that binds one cannot be made portable by a path change; the product needs a
  different transport (TCP loopback or a named pipe) before the behaviour even
  exists there.
* ``POSIX_PROCESS_GROUP`` — ``devtools.live_lease`` binds a spawned app by
  process group (``os.getpgid``) and execs a shebang CLI script; Windows has
  neither ``os.getpgid`` nor direct execution of a shebang script.

A skip must name the capability and what would restore it, so a reader does not
mistake it for "this test is flaky on Windows".
"""

from __future__ import annotations

import os
import socket

import pytest

#: A unix-domain socket exists on this platform.
AF_UNIX = hasattr(socket, "AF_UNIX")

#: POSIX process groups (``os.getpgid``) — live-lease binds the app by pgid.
POSIX_PROCESS_GROUP = hasattr(os, "getpgid")


def requires(capability: bool, *, what: str, restore: str):
    """A module/function ``skipif`` marker naming the missing capability."""
    return pytest.mark.skipif(
        not capability,
        reason=f"{what} is unavailable on this platform; restore it with {restore}",
    )


requires_af_unix = requires(
    AF_UNIX,
    what="AF_UNIX sockets",
    restore="a TCP-loopback or named-pipe control transport (the app side) plus "
    "the matching MCP client",
)
