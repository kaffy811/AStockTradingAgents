"""Validate and atomically restore locally registered report PDF bytes."""
from __future__ import annotations

import hashlib
import hmac
import io
import os
import re
import stat
import tempfile
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError


def report_pdf_roots() -> tuple[Path, Path]:
    return (
        Path(os.getenv("REPORT_PDF_DIR", "/tmp/report_pdfs")).resolve(),
        Path(os.getenv("COMPANY_V2_REPORT_PDF_DIR", "/tmp/company_v2_report_pdfs")).resolve(),
    )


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
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".report-", suffix=".tmp", delete=False) as temporary:
        tmp = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return path, digest, page_count
