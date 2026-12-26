"""Database connection settings shared by the API and the worker (XC-FND-08).

``connect_timeout_s`` is how long a service waits to open a Postgres connection. It is 2 seconds
by default, which suits a database next to the service (IDR-07: the container host is in the
same region as the Supabase project). A connection through the Supabase pooler needs several
network round trips (TLS and the password exchange), so from a distant machine, for example a
developer's computer reaching the project's region, it takes about 3 seconds and the default is
too short. ``JUDE_DB_CONNECT_TIMEOUT_S`` sets it for that case; a value that is not a whole number
from 1 to 60 is refused at once, so a typo cannot silently disable the limit.
"""

from collections.abc import Mapping
import os
from typing import Final

DEFAULT_CONNECT_TIMEOUT_S: Final = 2
MAX_CONNECT_TIMEOUT_S: Final = 60
ENV_VAR: Final = "JUDE_DB_CONNECT_TIMEOUT_S"


def connect_timeout_s(env: Mapping[str, str] = os.environ) -> int:
    raw = env.get(ENV_VAR)
    if raw is None or raw == "":
        return DEFAULT_CONNECT_TIMEOUT_S
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= MAX_CONNECT_TIMEOUT_S:
        raise ValueError(f"{ENV_VAR} must be a whole number of seconds from 1 to 60")
    return int(raw)
