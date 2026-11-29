"""Private content-addressed source archive. No network and no caller paths.

A separate server-side HMAC key authenticates request receipts and bundles.
It does not prove that the supplier itself supplied correct or complete data.
"""
from __future__ import annotations

import hashlib
import fcntl
import threading
import hmac
import json
import os
from pathlib import Path
import re
import stat
from typing import Any
from uuid import uuid4

MAX_BYTES = 8 * 1024 * 1024
REF = re.compile(r"^[a-f0-9]{64}$")


class ArchiveError(ValueError):
    """Stable errors only; never include file contents, credentials or paths."""


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def decode_json(raw: bytes) -> Any:
    def invalid_constant(value: str) -> None:
        raise ValueError("NONFINITE_JSON_NUMBER")

    try:
        return json.loads(raw, object_pairs_hook=_unique_pairs,
                          parse_constant=invalid_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ArchiveError("SOURCE_JSON_INVALID") from exc


class PrivateSourceArchive:
    """Operator-only dependency; never expose the writer or key to an API.

    All access is relative to a pinned directory descriptor. Symlinks, public
    permissions, non-owned files, oversized reads and overwrite are rejected.
    """

    def __init__(self, root: Path, signing_key: bytes) -> None:
        if not isinstance(signing_key, bytes) or not 32 <= len(signing_key) <= 256:
            raise ArchiveError("ARCHIVE_KEY_REQUIRED")
        root = Path(root).absolute()
        if any(path.is_symlink() for path in (root, *root.parents)):
            raise ArchiveError("ARCHIVE_SYMLINK_FORBIDDEN")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise ArchiveError("ARCHIVE_PRIVATE_DIRECTORY_REQUIRED")
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        self._key = signing_key
        self._write_lock = threading.Lock()

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def __enter__(self) -> PrivateSourceArchive:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @staticmethod
    def _name(kind: str, ref: str) -> str:
        if kind not in ("raw", "receipt", "bundle") or not REF.fullmatch(ref):
            raise ArchiveError("ARCHIVE_REFERENCE_INVALID")
        return f"{kind}-{ref}"

    def _read(self, kind: str, ref: str) -> bytes:
        try:
            fd = os.open(self._name(kind, ref), os.O_RDONLY | os.O_NOFOLLOW,
                         dir_fd=self._fd)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or stat.S_IMODE(info.st_mode) & 0o077 or info.st_nlink != 1
                        or info.st_size > MAX_BYTES):
                    raise ArchiveError("ARCHIVE_PRIVATE_FILE_REQUIRED")
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    raw = stream.read(MAX_BYTES + 1)
            finally:
                os.close(fd)
        except OSError as exc:
            raise ArchiveError("ARCHIVE_READ_FAILED") from exc
        if len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != ref:
            raise ArchiveError("ARCHIVE_DIGEST_MISMATCH")
        return raw

    def _write(self, kind: str, raw: bytes) -> str:
        # Thread lock + advisory directory lock serialize content publication
        # across instances/processes; readers never receive a temporary link.
        with self._write_lock:
            fcntl.flock(self._fd, fcntl.LOCK_EX)
            try:
                return self._write_locked(kind, raw)
            finally:
                fcntl.flock(self._fd, fcntl.LOCK_UN)

    def _write_locked(self, kind: str, raw: bytes) -> str:
        if len(raw) > MAX_BYTES:
            raise ArchiveError("ARCHIVE_SIZE_EXCEEDED")
        ref = hashlib.sha256(raw).hexdigest()
        name = self._name(kind, ref)
        temporary = f".tmp-{uuid4().hex}"
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=self._fd)
            try:
                with os.fdopen(fd, "wb", closefd=False) as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(fd)
            finally:
                os.close(fd)
            try:
                os.link(temporary, name, src_dir_fd=self._fd,
                        dst_dir_fd=self._fd, follow_symlinks=False)
            except FileExistsError:
                if self._read(kind, ref) != raw:
                    raise ArchiveError("ARCHIVE_CONTENT_CONFLICT")
            # Remove the temporary hard link before readers require nlink == 1.
            os.unlink(temporary, dir_fd=self._fd)
            os.fsync(self._fd)
            return ref
        except OSError as exc:
            raise ArchiveError("ARCHIVE_WRITE_FAILED") from exc
        finally:
            try:
                os.unlink(temporary, dir_fd=self._fd)
            except FileNotFoundError:
                pass

    def write_signed(self, kind: str, payload: dict[str, Any]) -> str:
        if kind not in ("receipt", "bundle"):
            raise ArchiveError("ARCHIVE_KIND_INVALID")
        signature = hmac.new(self._key, kind.encode() + b"\0" + canonical(payload),
                             hashlib.sha256).hexdigest()
        return self._write(kind, canonical({"version": 1, "payload": payload,
                                            "hmac_sha256": signature}))

    def read_signed(self, kind: str, ref: str) -> dict[str, Any]:
        envelope = decode_json(self._read(kind, ref))
        if (not isinstance(envelope, dict) or set(envelope) != {"version", "payload", "hmac_sha256"}
                or type(envelope["version"]) is not int or envelope["version"] != 1
                or not isinstance(envelope["payload"], dict)
                or not isinstance(envelope["hmac_sha256"], str)
                or not REF.fullmatch(envelope["hmac_sha256"])):
            raise ArchiveError("ARCHIVE_ENVELOPE_INVALID")
        expected = hmac.new(self._key, kind.encode() + b"\0" + canonical(envelope["payload"]),
                            hashlib.sha256).hexdigest()
        if not hmac.compare_digest(envelope["hmac_sha256"], expected):
            raise ArchiveError("ARCHIVE_SIGNATURE_INVALID")
        return envelope["payload"]

    def write_raw(self, raw: bytes) -> str:
        return self._write("raw", raw)

    def read_raw(self, ref: str) -> bytes:
        return self._read("raw", ref)
