"""Configuration for the local workflow and the mock service."""

import ipaddress
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from sentinel.local_auth import require_private_directory, require_private_file

MOCK_LEDGER_HEADER = "X-Sentinel-Ledger-ID"


@dataclass(frozen=True)
class Settings:
    mock_service_url: str = "http://127.0.0.1:8080"


def load_settings() -> Settings:
    return Settings(
        mock_service_url=os.getenv("SENTINEL_MOCK_SERVICE_URL", "http://127.0.0.1:8080")
    )


def checkpoint_database(path: str) -> Path:
    """Resolve an explicitly selected local checkpoint file."""
    if not path.strip() or path == ":memory:":
        raise ValueError("A checkpoint database file path is required")
    supplied = Path(path).expanduser().absolute()
    require_private_directory(supplied.parent)
    database = supplied.parent.resolve() / supplied.name
    for name in (
        database.name,
        database.name + "-wal",
        database.name + "-shm",
        database.name + "-journal",
        database.name + ".lock.sqlite3",
        database.name + ".lock.sqlite3-journal",
    ):
        candidate = database.with_name(name)
        try:
            info = candidate.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or (
                    getattr(info, "st_file_attributes", 0)
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                )
                or (os.name != "nt" and info.st_uid != os.geteuid())
            ):
                raise ValueError(
                    "Checkpoint database requires account-owned local files"
                )
            if os.name == "nt":
                require_private_file(candidate)
        except FileNotFoundError:
            # Another SQLite process can close and remove a sidecar during inspection.
            continue
    return database


def validate_mock_service_origin(address: str) -> str:
    """Accept only an HTTP origin at a literal loopback IP and explicit port."""
    if not isinstance(address, str):
        raise ValueError("base_url must be a loopback HTTP origin")
    try:
        parsed = urlsplit(address)
        loopback = ipaddress.ip_address(parsed.hostname or "").is_loopback
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise ValueError("base_url must be a loopback HTTP origin") from exc
    if (
        parsed.scheme != "http"
        or not loopback
        or port is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("base_url must be a loopback HTTP origin")
    return address
