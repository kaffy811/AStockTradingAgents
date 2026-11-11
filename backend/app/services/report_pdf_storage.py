"""Validate and atomically restore locally registered report PDF bytes."""
from __future__ import annotations

import hashlib
import hmac
import io
import os
import re
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from pypdf import PdfReader
from pypdf.errors import PyPdfError

MAX_VERIFIED_PDF_BYTES = 80 * 1024 * 1024
_EVIDENCE_DIRECTORY = ".report-evidence"


def report_pdf_roots() -> tuple[Path, Path]:
    return (
        Path(os.getenv("REPORT_PDF_DIR", "/tmp/report_pdfs")).resolve(),
        Path(os.getenv("COMPANY_V2_REPORT_PDF_DIR", "/tmp/company_v2_report_pdfs")).resolve(),
    )


@contextmanager
def open_registered_report_pdf(path: str, size_limit: int) -> Iterator[BinaryIO]:
    resolved = Path(path).resolve(strict=True)
    if resolved.suffix.lower() != ".pdf" or not any(resolved.is_relative_to(root) for root in report_pdf_roots()):
        raise ValueError("report file is outside registered PDF storage")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not 5 <= info.st_size <= size_limit:
            raise ValueError("invalid report file type or size")
        yield source


def registered_report_pdf_readable(path: str) -> bool:
    """Check original availability without reading or hashing the whole file."""
    try:
        with open_registered_report_pdf(path, MAX_VERIFIED_PDF_BYTES) as source:
            return source.read(5) == b"%PDF-"
    except (OSError, RuntimeError, ValueError):
        return False


def read_verified_pdf(path: str, sha256: str) -> bytes | None:
    """Return the exact bytes checked against the recorded digest."""
    try:
        with open_registered_report_pdf(path, MAX_VERIFIED_PDF_BYTES) as source:
            content = source.read(MAX_VERIFIED_PDF_BYTES + 1)
    except (OSError, RuntimeError, ValueError):
        return None
    if (
        len(content) > MAX_VERIFIED_PDF_BYTES or not content.startswith(b"%PDF-")
        or not hmac.compare_digest(hashlib.sha256(content).hexdigest(), sha256)
    ):
        return None
    return content


def archive_verified_pdf(path: str, report_id: int, sha256: str, content: bytes) -> None:
    """Keep a separate immutable copy on the same persistent report volume."""
    original = Path(path).resolve()
    root = next(root for root in report_pdf_roots() if original.is_relative_to(root))
    directory = root / _EVIDENCE_DIRECTORY / str(report_id)
    if directory.resolve() != directory:
        raise ValueError("report archive directory must not be redirected")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{sha256}.pdf"
    try:
        with open_registered_report_pdf(str(target), MAX_VERIFIED_PDF_BYTES) as archived:
            if hmac.compare_digest(hashlib.file_digest(archived, "sha256").hexdigest(), sha256):
                return
    except (OSError, RuntimeError, ValueError):
        pass
    _atomic_write_pdf(target, content)


def read_report_evidence_pdf(report_id: int, sha256: str, *, registered_path: str | None) -> bytes | None:
    roots = report_pdf_roots()
    candidates = []
    for root in roots:
        directory = root / _EVIDENCE_DIRECTORY / str(report_id)
        try:
            if directory.resolve() == directory:
                candidates.append(directory / f"{sha256}.pdf")
        except (OSError, RuntimeError):
            continue
    if registered_path:
        candidates.append(Path(registered_path))
    # Legacy downloaders kept each version under a digest-prefixed filename.
    for root in roots:
        for prefix in ("report", "company_v2_report"):
            candidates.append(root / f"{prefix}_{report_id}_{sha256[:16]}.pdf")
    for candidate in candidates:
        if (content := read_verified_pdf(str(candidate), sha256)) is not None:
            return content
    return None


def registered_pdf_page_count(
    path: str | None, sha256: str | None, size_limit: int, download_dir: Path,
) -> int | None:
    if not path or not sha256 or not re.fullmatch(r"[0-9a-f]{64}", sha256):
        return None
    try:
        source = Path(path)
        resolved = source.resolve(strict=True)
        if not any(resolved.is_relative_to(root) for root in (*report_pdf_roots(), download_dir.resolve())):
            return None
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > size_limit:
                return None
            signature = stream.read(5)
            if signature != b"%PDF-":
                return None
            digest = hashlib.sha256(signature)
            remaining = size_limit - len(signature)
            while remaining >= 0 and (chunk := stream.read(min(256 * 1024, remaining + 1))):
                remaining -= len(chunk)
                digest.update(chunk)
            if remaining < 0 or not hmac.compare_digest(digest.hexdigest(), sha256):
                return None
            stream.seek(0)
            return _page_count(PdfReader(stream))
    except (OSError, PyPdfError, RuntimeError, ValueError):
        return None


def _page_count(reader: PdfReader) -> int:
    if reader.is_encrypted or not (page_count := len(reader.pages)):
        raise ValueError("PDF is encrypted or has no pages")
    return page_count


def store_report_pdf(
    directory: Path, filename_prefix: str, content: bytes, expected_hash: str | None,
) -> tuple[Path, str, int]:
    """Validate bytes before writing and publish the complete file in a single rename."""
    digest = hashlib.sha256(content).hexdigest()
    if expected_hash and not hmac.compare_digest(digest, expected_hash):
        raise ValueError("downloaded PDF differs from the registered revision")
    if not content.startswith(b"%PDF-"):
        raise ValueError("response is not a PDF")
    page_count = _page_count(PdfReader(io.BytesIO(content)))
    path = directory / f"{filename_prefix}_{digest[:16]}.pdf"
    _atomic_write_pdf(path, content)
    return path, digest, page_count


def _atomic_write_pdf(path: Path, content: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".report-", suffix=".tmp", delete=False) as temporary:
        tmp = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
