"""Document ingestion for .txt, .pdf, and .docx essay uploads."""

from __future__ import annotations

import io
import os
import re


class IngestError(ValueError):
    """Raised when an uploaded essay file cannot be parsed or is empty."""


def clean_text(raw: str) -> str:
    """Normalize line endings and collapse excessive blank lines."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _read_txt(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise IngestError("Unable to decode text file as UTF-8 or Latin-1.")


def _read_pdf(content: bytes) -> str:
    try:
        import pdfplumber
    except ImportError as exc:
        raise IngestError("pdfplumber is not installed on the server.") from exc

    pages: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            for page in pdf.pages:
                extracted = page.extract_text() or ""
                if extracted.strip():
                    pages.append(extracted)
    except Exception as exc:
        raise IngestError(f"Failed to read PDF file: {exc}") from exc
    return "\n\n".join(pages)


def _read_docx(content: bytes) -> str:
    try:
        import docx
    except ImportError as exc:
        raise IngestError("python-docx is not installed on the server.") from exc

    try:
        document = docx.Document(io.BytesIO(content))
        paragraphs = [p.text for p in document.paragraphs if p.text and p.text.strip()]
    except Exception as exc:
        raise IngestError(f"Failed to read DOCX file: {exc}") from exc
    return "\n\n".join(paragraphs)


def extract_text(filename: str, content: bytes) -> str:
    """Extract clean essay text from .txt, .pdf, or .docx bytes."""
    if not content:
        raise IngestError(f"File '{filename}' is empty.")

    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".txt":
        raw = _read_txt(content)
    elif ext == ".pdf":
        raw = _read_pdf(content)
    elif ext == ".docx":
        raw = _read_docx(content)
    else:
        raise IngestError(f"Unsupported file type '{ext or 'unknown'}'. Use .txt, .pdf, or .docx.")

    cleaned = clean_text(raw)
    if not cleaned:
        raise IngestError(f"No readable text was found in '{filename}'.")
    return cleaned
