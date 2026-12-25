"""The host names the desk, the station and the status page answer to.

A page on another site can point its own name at 127.0.0.1 and then read a server on this
computer as if it were its own (DNS rebinding). The browser still sends that name in the Host
header, so a request that names any other host is refused.

This computer's own names always work. A desk behind a web server that passes its public name on
needs that name in ``CIVICCAST_DESK_HOSTS`` ("desk.example.org", or several with commas).
"""

from __future__ import annotations

import os
from typing import Final

DESK_HOSTS_ENV: Final = "CIVICCAST_DESK_HOSTS"
LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "localhost", "::1"})
REFUSAL: Final = (
    "This page answers only to 127.0.0.1, localhost and the names in the setting "
    f"{DESK_HOSTS_ENV}.\n"
)


def host_allowed(header: str) -> bool:
    """Whether a Host header (a name, with or without a port) is one to answer."""
    if header.startswith("["):
        name = header[1:].partition("]")[0]
    else:
        name = header.rsplit(":", 1)[0]
    added = (part.strip().lower() for part in os.environ.get(DESK_HOSTS_ENV, "").split(","))
    return bool(name) and name.lower() in LOOPBACK_HOSTS.union(added)
