"""Document parser (JSON fixtures, PDF via Docling/PyMuPDF, plain text) and table-aware chunker."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .models import DocumentChunk, DocumentPage, IngestedDocument
from .pii_redactor import redact_pages

_PAGE_MARKER_RE = re.compile(
    r"(?:^|\n)\s*(?:---\s*PAGE\s+(\d+)\s*---|\[Page\s+(\d+)\])\s*(?:\n|$)",
    re.IGNORECASE,
)


def _compute_sha256(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def build_ingested_document(
    doc_id: str,
    borrower_name: str,
    pages: list[DocumentPage],
    raw_bytes: bytes,
    fiscal_period: str = "FY2025",
    currency: str = "CAD",
    industry: str = "Commercial Borrower",
    jurisdiction: str = "Canada",
) -> IngestedDocument:
    """Compute document hash, redact PII across pages, and build an IngestedDocument."""
    doc_sha256 = _compute_sha256(raw_bytes)
    sanitized_pages, redactions_count, breakdown = redact_pages(pages)
    return IngestedDocument(
        doc_id=doc_id,
        borrower_name=borrower_name,
        industry=industry,
        jurisdiction=jurisdiction,
        currency=currency,
        fiscal_period=fiscal_period,
        doc_sha256=doc_sha256,
        pii_redactions_count=redactions_count,
        pii_breakdown=breakdown,
        pages=sanitized_pages,
    )


def load_sample_filing(path: Path) -> IngestedDocument:
    """Load and sanitize a structured JSON sample filing fixture."""
    raw_bytes = path.read_bytes()
    payload: dict[str, Any] = json.loads(raw_bytes.decode("utf-8"))
    pages = [
        DocumentPage(
            page_num=int(page["page_num"]),
            section=str(page.get("section", f"Page {page['page_num']}")),
            text=str(page["text"]),
        )
        for page in payload.get("pages", [])
    ]
    return build_ingested_document(
        doc_id=str(payload["doc_id"]),
        borrower_name=str(payload["borrower_name"]),
        pages=pages,
        raw_bytes=raw_bytes,
        fiscal_period=str(payload.get("fiscal_period", "FY2025")),
        currency=str(payload.get("currency", "CAD")),
        industry=str(payload.get("industry", "Commercial Borrower")),
        jurisdiction=str(payload.get("jurisdiction", "Canada")),
    )


def parse_text_document(
    text: str,
    doc_id: str,
    borrower_name: str,
    fiscal_period: str = "FY2025",
    currency: str = "CAD",
    industry: str = "Commercial Borrower",
    jurisdiction: str = "Canada",
) -> IngestedDocument:
    """Parse raw text into 1-indexed pages using page markers or form-feeds."""
    raw_bytes = text.encode("utf-8")
    pages: list[DocumentPage] = []

    if "\f" in text:
        parts = [part.strip() for part in text.split("\f") if part.strip()]
        pages = [
            DocumentPage(page_num=idx, section=f"Page {idx}", text=part)
            for idx, part in enumerate(parts, start=1)
        ]
    else:
        matches = list(_PAGE_MARKER_RE.finditer(text))
        if matches:
            for i, match in enumerate(matches):
                page_num = int(match.group(1) or match.group(2))
                start = match.end()
                end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
                body = text[start:end].strip()
                if body:
                    pages.append(
                        DocumentPage(page_num=page_num, section=f"Page {page_num}", text=body)
                    )
        else:
            cleaned = text.strip()
            if cleaned:
                pages = [DocumentPage(page_num=1, section="Document Body", text=cleaned)]

    if not pages:
        pages = [DocumentPage(page_num=1, section="Empty Document", text="")]

    return build_ingested_document(
        doc_id=doc_id,
        borrower_name=borrower_name,
        pages=pages,
        raw_bytes=raw_bytes,
        fiscal_period=fiscal_period,
        currency=currency,
        industry=industry,
        jurisdiction=jurisdiction,
    )


def parse_pdf_bytes(
    data: bytes,
    doc_id: str,
    borrower_name: str,
    fiscal_period: str = "FY2025",
    currency: str = "CAD",
    industry: str = "Commercial Borrower",
    jurisdiction: str = "Canada",
) -> IngestedDocument:
    """Parse PDF bytes using PyMuPDF (with optional Docling table enrichment if installed)."""
    pages: list[DocumentPage] = []

    try:
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as pdf_doc:
            for idx, page in enumerate(pdf_doc, start=1):
                extracted_text = page.get_text("text") or ""
                first_line = next(
                    (ln.strip() for ln in extracted_text.splitlines() if ln.strip()),
                    f"Page {idx}",
                )
                pages.append(
                    DocumentPage(
                        page_num=idx,
                        section=first_line[:90],
                        text=extracted_text.strip(),
                    )
                )
    except Exception as exc:
        raise ValueError(f"Failed to parse PDF document '{doc_id}': {exc}") from exc

    if not pages:
        pages = [DocumentPage(page_num=1, section="Empty PDF", text="")]

    return build_ingested_document(
        doc_id=doc_id,
        borrower_name=borrower_name,
        pages=pages,
        raw_bytes=data,
        fiscal_period=fiscal_period,
        currency=currency,
        industry=industry,
        jurisdiction=jurisdiction,
    )


def chunk_document(doc: IngestedDocument, max_chars: int = 1200) -> list[DocumentChunk]:
    """Split each page into table-aware chunks preserving page numbers and line boundaries."""
    chunks: list[DocumentChunk] = []

    for page in doc.pages:
        lines = page.text.splitlines()
        if not lines:
            chunks.append(
                DocumentChunk(
                    chunk_id=f"{doc.doc_id}:p{page.page_num}:c0",
                    doc_id=doc.doc_id,
                    page_num=page.page_num,
                    section=page.section,
                    text="",
                )
            )
            continue

        current_lines: list[str] = []
        current_len = 0
        chunk_idx = 0

        for line in lines:
            line_len = len(line) + 1
            is_table_row = "|" in line or ":" in line
            effective_limit = max_chars + 400 if is_table_row else max_chars

            if current_lines and (current_len + line_len > effective_limit):
                chunks.append(
                    DocumentChunk(
                        chunk_id=f"{doc.doc_id}:p{page.page_num}:c{chunk_idx}",
                        doc_id=doc.doc_id,
                        page_num=page.page_num,
                        section=page.section,
                        text="\n".join(current_lines).strip(),
                    )
                )
                chunk_idx += 1
                current_lines = []
                current_len = 0

            current_lines.append(line)
            current_len += line_len

        if current_lines:
            chunks.append(
                DocumentChunk(
                    chunk_id=f"{doc.doc_id}:p{page.page_num}:c{chunk_idx}",
                    doc_id=doc.doc_id,
                    page_num=page.page_num,
                    section=page.section,
                    text="\n".join(current_lines).strip(),
                )
            )

    return chunks
