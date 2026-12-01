"""Connection settings, read from the environment and an optional .env file."""
from __future__ import annotations

import os
from pathlib import Path

from .errors import MtaError

# A session zone away from UTC, so that tests meet the SYSDATE / session-time difference.
DEFAULT_SESSION_TZ = "Australia/Sydney"


def load_env(path: Path = Path(".env")) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    values.update(os.environ)
    return values


def require(env: dict[str, str], key: str) -> str:
    if not env.get(key):
        raise MtaError(f"{key} is not set. Copy .env.example to .env first.")
    return env[key]
