"""OS ownership and credential provisioning for a single-account installation."""

import argparse
import os
import re
import secrets
import stat
from pathlib import Path

_TOKEN = re.compile(r"[a-f0-9]{64}")
_TOKEN_ENV = "SENTINEL_WORKFLOW_TOKEN_FILE"


def operator_identity() -> str:
    if os.name != "nt":
        return f"uid:{os.geteuid()}"

    import win32api
    import win32security

    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
    )
    try:
        sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    finally:
        token.Close()
    return win32security.ConvertSidToStringSid(sid)


def _private(path: Path, *, directory: bool) -> None:
    info = path.lstat()
    test_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not test_type(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("Sentinel state requires a regular local file or directory")
    if os.name != "nt":
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Sentinel state must be private to the current OS account")
        return

    import pywintypes
    import win32security

    owner = operator_identity()
    allowed = {owner, "S-1-5-18", "S-1-5-32-544"}  # Local System and Administrators.
    try:
        descriptor = win32security.GetNamedSecurityInfo(
            str(path),
            win32security.SE_FILE_OBJECT,
            win32security.OWNER_SECURITY_INFORMATION
            | win32security.DACL_SECURITY_INFORMATION,
        )
    except pywintypes.error as exc:
        if exc.winerror in (2, 3):
            raise FileNotFoundError from exc
        raise ValueError(
            "Unable to verify Windows permissions on Sentinel state"
        ) from exc
    dacl = descriptor.GetSecurityDescriptorDacl()
    actual_owner = win32security.ConvertSidToStringSid(
        descriptor.GetSecurityDescriptorOwner()
    )
    if actual_owner not in {owner, "S-1-5-32-544"} or dacl is None:
        raise ValueError("Sentinel state must be private to the current OS account")
    for index in range(dacl.GetAceCount()):
        ace = dacl.GetAce(index)
        if win32security.ConvertSidToStringSid(ace[-1]) not in allowed:
            raise ValueError("Sentinel state grants access to another OS account")
    if directory and not any(
        dacl.GetAce(index)[0][1] & 3 == 3
        and win32security.ConvertSidToStringSid(dacl.GetAce(index)[-1]) == owner
        for index in range(dacl.GetAceCount())
    ):
        raise ValueError("Sentinel state requires permissions inherited by its files")


def require_private_directory(path: Path) -> None:
    _private(path, directory=True)


def require_private_file(path: Path) -> None:
    _private(path, directory=False)


def _create_private_directory(path: Path) -> None:
    if os.name != "nt":
        path.mkdir(mode=0o700)
        return

    import pywintypes
    import win32file
    import win32security

    owner = operator_identity()
    security = pywintypes.SECURITY_ATTRIBUTES()
    security.SECURITY_DESCRIPTOR = (
        win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"O:{owner}D:P(A;OICI;FA;;;{owner})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", 1
        )
    )
    win32file.CreateDirectory(str(path), security)


def initialize_state(directory: Path) -> Path:
    """Create an account-only state directory and provision one random credential."""
    if not directory.exists():
        _create_private_directory(directory)
    require_private_directory(directory)
    path = directory / "workflow.token"
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        _read_token(path)
    else:
        with os.fdopen(descriptor, "w", encoding="ascii") as output:
            output.write(secrets.token_hex(32) + "\n")
    return path


def _read_token(path: Path) -> str:
    require_private_directory(path.parent)
    require_private_file(path)
    try:
        with path.open(encoding="ascii") as credential:
            content = credential.read(67)
    except UnicodeError as exc:
        raise ValueError("Invalid workflow credential file") from exc
    token = content.strip()
    if len(content) > 66 or not _TOKEN.fullmatch(token):
        raise ValueError("Invalid workflow credential file")
    return token


def workflow_token() -> str:
    filename = os.getenv(_TOKEN_ENV)
    if not filename:
        raise ValueError(f"Set {_TOKEN_ENV} to the private workflow credential file")
    try:
        return _read_token(Path(filename).expanduser().absolute())
    except OSError as exc:
        raise ValueError("Workflow credential file is unavailable") from exc


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Provision private local Sentinel state"
    )
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        credential = initialize_state(args.directory.expanduser().absolute())
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(credential)


if __name__ == "__main__":
    main()
