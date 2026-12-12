"""Provider-independent OCR & document layout normalization subsystem."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from xml.etree import ElementTree as ET
import zlib

from app.core.exceptions import ValidationError


@dataclass(frozen=True)
class OcrTextBlock:
    """Normalized text line or block with page coordinate provenance."""

    text: str
    page_number: int
    confidence: Decimal
    bounding_box: dict[str, int] | None = None


@dataclass(frozen=True)
class OcrTable:
    """Normalized table extracted from tabular financial documents."""

    page_number: int
    headers: list[str]
    rows: list[list[str]]


@dataclass(frozen=True)
class OcrPage:
    """Normalized page representation."""

    page_number: int
    raw_text: str
    blocks: list[OcrTextBlock] = field(default_factory=list)
    tables: list[OcrTable] = field(default_factory=list)
    average_confidence: Decimal = Decimal("1.0000")


@dataclass(frozen=True)
class OcrNormalizedDocument:
    """Normalized multi-page output from any OCR provider."""

    provider_name: str
    provider_version: str
    status: str  # completed | failed
    page_count: int
    average_confidence: Decimal
    raw_text: str
    raw_text_hash: str
    pages: list[OcrPage]
    warnings: list[str]
    processing_ms: int


class OcrProvider(Protocol):
    """Abstract OCR / layout extraction boundary (kept separate from LLM semantic extraction)."""

    provider_name: str
    provider_version: str

    def extract_document(
        self,
        *,
        content: bytes,
        mime_type: str,
        filename: str,
        max_pages: int = 200,
    ) -> OcrNormalizedDocument: ...


def _extract_pdf_text_pages(content: bytes, *, max_pages: int) -> tuple[list[str], list[str]]:
    """Lightweight deterministic PDF text-stream parser supporting uncompressed & FlateDecode streams."""
    warnings: list[str] = []
    # Locate explicit /Type /Page declarations (not /Pages)
    page_count_matches = re.findall(rb"/Type\s*/Page(?![sA-Za-z])", content)
    declared_pages = max(1, len(page_count_matches))
    if declared_pages > max_pages:
        raise ValidationError(f"PDF page count ({declared_pages}) exceeds maximum limit ({max_pages})")

    streams: list[bytes] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", content, flags=re.DOTALL):
        raw_stream = match.group(1)
        try:
            streams.append(zlib.decompress(raw_stream))
        except zlib.error:
            streams.append(raw_stream)

    extracted_segments: list[str] = []
    for stream in streams:
        try:
            decoded = stream.decode("latin-1", errors="ignore")
        except Exception:
            continue
        # Extract literal strings from Tj / TJ operators inside BT..ET blocks
        tokens: list[str] = []
        for lit in re.findall(r"\((?:\\.|[^\\)])*\)", decoded):
            inner = lit[1:-1]
            inner = (
                inner.replace(r"\(", "(")
                .replace(r"\)", ")")
                .replace(r"\\", "\\")
                .replace(r"\n", "\n")
                .replace(r"\r", "")
            )
            if inner.strip():
                tokens.append(inner)
        if tokens:
            extracted_segments.append("\n".join(tokens))

    full_text = "\n".join(extracted_segments).strip()
    if not full_text:
        warnings.append(
            "PDF contains no extractable embedded text objects (likely scanned image PDF; optical OCR engine required)"
        )
        return ["" for _ in range(declared_pages)], warnings

    # Distribute segments across declared pages or keep single-page text cleanly aligned
    if declared_pages == 1 or len(extracted_segments) < declared_pages:
        pages = [full_text] + ["" for _ in range(max(0, declared_pages - 1))]
    else:
        per_page = max(1, len(extracted_segments) // declared_pages)
        pages = [
            "\n".join(extracted_segments[i * per_page : (i + 1) * per_page])
            for i in range(declared_pages - 1)
        ]
        pages.append("\n".join(extracted_segments[(declared_pages - 1) * per_page :]))
    return pages, warnings


def _extract_xlsx_text_and_tables(content: bytes) -> tuple[str, list[OcrTable], list[str]]:
    """Extract sheet rows cleanly from OOXML XLSX archives using stdlib zipfile + XML."""
    tables: list[OcrTable] = []
    lines: list[str] = []
    warnings: list[str] = []
    shared_strings: list[str] = []

    with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [el.text or "" for el in si.iter() if (el.tag.endswith("}t") or el.tag == "t")]
                    shared_strings.append("".join(parts))

        sheet_names = sorted(
            n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        for page_idx, sheet_name in enumerate(sheet_names, start=1):
            root = ET.fromstring(zf.read(sheet_name))
            sheet_rows: list[list[str]] = []
            for row_el in root.iter():
                if row_el.tag.endswith("}row") or row_el.tag == "row":
                    row_vals: list[str] = []
                    for c_el in row_el:
                        cell_type = c_el.attrib.get("t", "")
                        val = ""
                        for child in c_el:
                            if child.tag.endswith("}v") or child.tag == "v":
                                raw_v = child.text or ""
                                if cell_type == "s" and raw_v.isdigit():
                                    idx = int(raw_v)
                                    val = shared_strings[idx] if idx < len(shared_strings) else raw_v
                                else:
                                    val = raw_v
                        row_vals.append(val)
                    if any(v.strip() for v in row_vals):
                        sheet_rows.append(row_vals)
                        lines.append(" | ".join(row_vals))
            if sheet_rows:
                tables.append(
                    OcrTable(
                        page_number=page_idx,
                        headers=sheet_rows[0],
                        rows=sheet_rows[1:],
                    )
                )
    if not lines:
        warnings.append("XLSX workbook contained no non-empty cells")
    return "\n".join(lines), tables, warnings


class DeterministicPdfAndTextOcrProvider:
    """Local deterministic document reader supporting text, CSV, JSON, text-PDFs, and XLSX.

    Reports explicit low confidence and warnings for scanned PDFs/images when an
    external optical OCR binary (e.g., Tesseract) is not installed.
    """

    provider_name = "deterministic_local_ocr"
    provider_version = "1.0.0"

    def extract_document(
        self,
        *,
        content: bytes,
        mime_type: str,
        filename: str,
        max_pages: int = 200,
    ) -> OcrNormalizedDocument:
        start = time.perf_counter()
        warnings: list[str] = []
        pages: list[OcrPage] = []

        if mime_type == "application/pdf":
            page_texts, pdf_warnings = _extract_pdf_text_pages(content, max_pages=max_pages)
            warnings.extend(pdf_warnings)
            for idx, page_txt in enumerate(page_texts, start=1):
                lines = [ln.strip() for ln in page_txt.splitlines() if ln.strip()]
                conf = Decimal("0.9800") if lines else Decimal("0.0000")
                blocks = [
                    OcrTextBlock(
                        text=ln,
                        page_number=idx,
                        confidence=conf,
                        bounding_box={"x": 0, "y": line_idx * 16, "w": 600, "h": 14},
                    )
                    for line_idx, ln in enumerate(lines)
                ]
                pages.append(
                    OcrPage(
                        page_number=idx,
                        raw_text=page_txt,
                        blocks=blocks,
                        tables=[],
                        average_confidence=conf,
                    )
                )
        elif mime_type in ("text/plain", "text/csv", "application/json"):
            decoded = content.decode("utf-8", errors="replace")
            if "\ufffd" in decoded:
                warnings.append("Non-UTF-8 byte sequences were replaced during decoding")
            # Support explicit form-feed pagination (\f) for multi-page synthetic text docs
            raw_pages = decoded.split("\f") if "\f" in decoded else [decoded]
            if len(raw_pages) > max_pages:
                raise ValidationError(f"Document page count ({len(raw_pages)}) exceeds limit ({max_pages})")
            for idx, page_txt in enumerate(raw_pages, start=1):
                tables: list[OcrTable] = []
                if mime_type == "text/csv":
                    reader = list(csv.reader(io.StringIO(page_txt)))
                    if reader:
                        tables.append(OcrTable(page_number=idx, headers=reader[0], rows=reader[1:]))
                elif mime_type == "application/json":
                    try:
                        parsed = json.loads(page_txt)
                        page_txt = json.dumps(parsed, indent=2)
                    except json.JSONDecodeError:
                        warnings.append("JSON document is malformed; preserving raw text")
                lines = [ln.strip() for ln in page_txt.splitlines() if ln.strip()]
                conf = Decimal("0.9900") if lines else Decimal("0.0000")
                blocks = [
                    OcrTextBlock(
                        text=ln,
                        page_number=idx,
                        confidence=conf,
                        bounding_box={"x": 0, "y": line_idx * 16, "w": 600, "h": 14},
                    )
                    for line_idx, ln in enumerate(lines)
                ]
                pages.append(
                    OcrPage(
                        page_number=idx,
                        raw_text=page_txt,
                        blocks=blocks,
                        tables=tables,
                        average_confidence=conf,
                    )
                )
        elif mime_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
            txt, tables, xlsx_warnings = _extract_xlsx_text_and_tables(content)
            warnings.extend(xlsx_warnings)
            conf = Decimal("0.9900") if txt.strip() else Decimal("0.0000")
            pages.append(
                OcrPage(
                    page_number=1,
                    raw_text=txt,
                    blocks=[
                        OcrTextBlock(text=ln, page_number=1, confidence=conf)
                        for ln in txt.splitlines()
                        if ln.strip()
                    ],
                    tables=tables,
                    average_confidence=conf,
                )
            )
        elif mime_type in ("image/png", "image/jpeg"):
            warnings.append(
                f"Raster image '{filename}' requires an optical OCR engine (tesseract/paddleocr not installed); image preserved without fabricated text"
            )
            pages.append(
                OcrPage(
                    page_number=1,
                    raw_text="",
                    blocks=[],
                    tables=[],
                    average_confidence=Decimal("0.0000"),
                )
            )
        else:
            raise ValidationError(f"Unsupported MIME type for OCR extraction: '{mime_type}'")

        combined_text = "\n\n".join(p.raw_text for p in pages if p.raw_text).strip()
        avg_conf = (
            sum((p.average_confidence for p in pages), Decimal("0")) / Decimal(len(pages))
            if pages
            else Decimal("0.0000")
        ).quantize(Decimal("0.0001"))

        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return OcrNormalizedDocument(
            provider_name=self.provider_name,
            provider_version=self.provider_version,
            status="completed",
            page_count=max(1, len(pages)),
            average_confidence=avg_conf,
            raw_text=combined_text,
            raw_text_hash=hashlib.sha256(combined_text.encode("utf-8")).hexdigest(),
            pages=pages,
            warnings=warnings,
            processing_ms=elapsed_ms,
        )
