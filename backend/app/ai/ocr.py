"""Provider-independent OCR & document layout normalization subsystem."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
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
        elif mime_type in ("image/png", "image/jpeg", "image/tiff"):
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


def _preprocess_image_for_ocr(image_path: Path) -> Path:
    """Normalize image contrast, grayscale, and resolution when Pillow is available."""
    try:
        from PIL import Image, ImageEnhance, ImageFilter, ImageOps  # type: ignore[import-not-found]
    except ImportError:
        return image_path

    try:
        with Image.open(image_path) as img:
            gray = ImageOps.exif_transpose(img).convert("L")
            # Normalize low-resolution scans upward cleanly for optical line recognition
            if gray.width < 1200:
                scale = min(3.0, 1200.0 / max(1, gray.width))
                gray = gray.resize((int(gray.width * scale), int(gray.height * scale)))
            gray = gray.filter(ImageFilter.MedianFilter(size=3))
            enhanced = ImageEnhance.Contrast(gray).enhance(1.5)
            out_path = image_path.with_suffix(".pre.png")
            enhanced.save(out_path, format="PNG")
            return out_path
    except Exception:
        return image_path


def parse_tesseract_tsv(tsv_text: str, *, page_number: int) -> OcrPage:
    """Parse Tesseract `--psm 6 tsv` output into normalized OcrPage, OcrTextBlock, and confidence."""
    lines_by_num: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
    reader = csv.DictReader(io.StringIO(tsv_text), delimiter="\t")
    for row in reader:
        word = (row.get("text") or "").strip()
        if not word:
            continue
        try:
            block_num = int(row.get("block_num") or 0)
            par_num = int(row.get("par_num") or 0)
            line_num = int(row.get("line_num") or 0)
            left = int(float(row.get("left") or 0))
            top = int(float(row.get("top") or 0))
            width = int(float(row.get("width") or 0))
            height = int(float(row.get("height") or 0))
            conf_raw = float(row.get("conf") or -1.0)
        except ValueError:
            continue
        conf = max(0.0, min(1.0, conf_raw / 100.0)) if conf_raw >= 0 else 0.0
        key = (block_num, par_num, line_num)
        lines_by_num.setdefault(key, []).append(
            {
                "word": word,
                "left": left,
                "top": top,
                "right": left + width,
                "bottom": top + height,
                "conf": conf,
            }
        )

    blocks: list[OcrTextBlock] = []
    line_texts: list[str] = []
    for key in sorted(lines_by_num):
        items = lines_by_num[key]
        text = " ".join(it["word"] for it in items)
        line_texts.append(text)
        x0 = min(it["left"] for it in items)
        y0 = min(it["top"] for it in items)
        x1 = max(it["right"] for it in items)
        y1 = max(it["bottom"] for it in items)
        mean_c = sum(it["conf"] for it in items) / len(items)
        blocks.append(
            OcrTextBlock(
                text=text,
                page_number=page_number,
                confidence=Decimal(f"{mean_c:.4f}"),
                bounding_box={"x": x0, "y": y0, "w": max(1, x1 - x0), "h": max(1, y1 - y0)},
            )
        )

    raw_text = "\n".join(line_texts)
    page_conf = (
        (sum((b.confidence for b in blocks), Decimal("0")) / Decimal(len(blocks))).quantize(
            Decimal("0.0001")
        )
        if blocks
        else Decimal("0.0000")
    )
    return OcrPage(
        page_number=page_number,
        raw_text=raw_text,
        blocks=blocks,
        tables=[],
        average_confidence=page_conf,
    )


class TesseractOcrProvider:
    """Local CPU optical OCR adapter (`tesseract` + `pdftoppm`) supporting scanned images and PDFs.

    Never fabricates text when `tesseract` is missing, times out, or fails; returns explicit
    warnings and zero/low confidence so affected documents route cleanly to human review.
    """

    provider_name = "tesseract_ocr"
    provider_version = "1.0.0"

    def __init__(
        self,
        *,
        tesseract_binary: str | None = None,
        pdftoppm_binary: str | None = None,
        timeout_seconds: float = 30.0,
        dpi: int = 200,
        language: str = "eng",
        max_image_bytes: int = 52_428_800,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_+]+", language):
            raise ValidationError("Invalid OCR language specifier")
        self._tesseract = tesseract_binary if tesseract_binary is not None else shutil.which("tesseract")
        self._pdftoppm = pdftoppm_binary if pdftoppm_binary is not None else shutil.which("pdftoppm")
        self._timeout_seconds = timeout_seconds
        self._dpi = dpi
        self._language = language
        self._max_image_bytes = max_image_bytes

    def health_check(self) -> dict[str, Any]:
        """Return sanitized availability of Tesseract OCR and Poppler pdftoppm."""
        tess_ok = bool(self._tesseract and Path(self._tesseract).exists())
        poppler_ok = bool(self._pdftoppm and Path(self._pdftoppm).exists())
        tess_version = None
        langs: list[str] = []
        if tess_ok and self._tesseract:
            try:
                v = subprocess.run(
                    [self._tesseract, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    check=False,
                )
                first_line = (v.stdout or v.stderr or "").splitlines()
                tess_version = first_line[0].strip() if first_line else None
                lg = subprocess.run(
                    [self._tesseract, "--list-langs"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    check=False,
                )
                langs = [
                    ln.strip()
                    for ln in (lg.stdout or "").splitlines()[1:]
                    if ln.strip()
                ]
            except (subprocess.SubprocessError, OSError):
                tess_ok = False
        return {
            "tesseract_available": tess_ok,
            "tesseract_version": tess_version,
            "poppler_available": poppler_ok,
            "configured_language": self._language,
            "language_installed": self._language in langs if langs else False,
            "dpi": self._dpi,
        }

    def extract_document(
        self,
        *,
        content: bytes,
        mime_type: str,
        filename: str,
        max_pages: int = 200,
    ) -> OcrNormalizedDocument:
        if len(content) > self._max_image_bytes:
            raise ValidationError(
                f"Document size ({len(content)} bytes) exceeds OCR processing limit ({self._max_image_bytes} bytes)"
            )
        start = time.perf_counter()
        warnings: list[str] = []
        pages: list[OcrPage] = []

        with tempfile.TemporaryDirectory(prefix="cv_ocr_") as tmpdir:
            tmp = Path(tmpdir)
            os.chmod(tmp, 0o700)
            image_paths: list[Path] = []
            try:
                if mime_type == "application/pdf":
                    if not self._pdftoppm or not Path(self._pdftoppm).exists():
                        warnings.append("pdftoppm binary not installed; cannot rasterize PDF pages for optical OCR")
                    else:
                        try:
                            subprocess.run(
                                [
                                    self._pdftoppm,
                                    "-png",
                                    "-r",
                                    str(self._dpi),
                                    "-l",
                                    str(max_pages),
                                    "-",
                                    str(tmp / "page"),
                                ],
                                input=content,
                                capture_output=True,
                                timeout=self._timeout_seconds,
                                check=True,
                            )
                            image_paths = sorted(tmp.glob("page-*.png"))
                        except (subprocess.SubprocessError, OSError) as exc:
                            warnings.append(f"PDF rasterization failed ({type(exc).__name__})")
                elif mime_type in ("image/png", "image/jpeg", "image/tiff"):
                    ext = ".tiff" if mime_type == "image/tiff" else (".png" if mime_type == "image/png" else ".jpg")
                    img_path = tmp / f"input{ext}"
                    img_path.write_bytes(content)
                    os.chmod(img_path, 0o600)
                    image_paths = [img_path]
                else:
                    raise ValidationError(f"Unsupported MIME type for Tesseract OCR: '{mime_type}'")

                if not image_paths:
                    pages.append(
                        OcrPage(
                            page_number=1,
                            raw_text="",
                            blocks=[],
                            tables=[],
                            average_confidence=Decimal("0.0000"),
                        )
                    )
                elif not self._tesseract or not Path(self._tesseract).exists():
                    warnings.append(
                        f"Tesseract binary is not installed; {len(image_paths)} page(s) preserved with 0.0000 confidence without fabricated text"
                    )
                    for idx, _ in enumerate(image_paths, start=1):
                        pages.append(
                            OcrPage(
                                page_number=idx,
                                raw_text="",
                                blocks=[],
                                tables=[],
                                average_confidence=Decimal("0.0000"),
                            )
                        )
                else:
                    deadline = start + self._timeout_seconds
                    for idx, raw_img in enumerate(image_paths, start=1):
                        remaining = deadline - time.perf_counter()
                        if remaining <= 0:
                            warnings.append(f"Tesseract OCR document deadline exceeded before page {idx}")
                            pages.append(
                                OcrPage(
                                    page_number=idx,
                                    raw_text="",
                                    blocks=[],
                                    tables=[],
                                    average_confidence=Decimal("0.0000"),
                                )
                            )
                            continue
                        pre_img = _preprocess_image_for_ocr(raw_img)
                        try:
                            proc = subprocess.run(
                                [
                                    self._tesseract,
                                    str(pre_img),
                                    "stdout",
                                    "-l",
                                    self._language,
                                    "--psm",
                                    "6",
                                    "tsv",
                                ],
                                capture_output=True,
                                text=True,
                                timeout=remaining,
                                check=True,
                            )
                            parsed_page = parse_tesseract_tsv(proc.stdout, page_number=idx)
                            if not parsed_page.raw_text.strip():
                                warnings.append(f"Tesseract extracted no readable text on page {idx}")
                            pages.append(parsed_page)
                        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
                            warnings.append(f"Tesseract OCR failed on page {idx} ({type(exc).__name__})")
                            pages.append(
                                OcrPage(
                                    page_number=idx,
                                    raw_text="",
                                    blocks=[],
                                    tables=[],
                                    average_confidence=Decimal("0.0000"),
                                )
                            )
            finally:
                for artifact in tmp.iterdir():
                    if artifact.is_file():
                        try:
                            sz = artifact.stat().st_size
                            if sz > 0:
                                with artifact.open("r+b") as h:
                                    h.write(b"\x00" * sz)
                                    h.flush()
                        except OSError:
                            pass
                        artifact.unlink(missing_ok=True)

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


class CompositeOcrProvider:
    """Routes digital documents deterministically and delegates images/scanned PDFs to optical OCR."""

    provider_version = "1.0.0"

    def __init__(
        self,
        *,
        deterministic: DeterministicPdfAndTextOcrProvider | None = None,
        optical: OcrProvider | None = None,
    ) -> None:
        self._deterministic = deterministic or DeterministicPdfAndTextOcrProvider()
        self._optical = optical or TesseractOcrProvider()

    @property
    def provider_name(self) -> str:
        tess_path = getattr(self._optical, "_tesseract", None)
        if tess_path and Path(tess_path).exists():
            return "composite_local_ocr"
        return self._deterministic.provider_name

    def health_check(self) -> dict[str, Any]:
        fn = getattr(self._optical, "health_check", None)
        if callable(fn):
            return fn()
        return {"tesseract_available": False, "poppler_available": False}

    def extract_document(
        self,
        *,
        content: bytes,
        mime_type: str,
        filename: str,
        max_pages: int = 200,
    ) -> OcrNormalizedDocument:
        if mime_type in ("image/png", "image/jpeg", "image/tiff"):
            return self._optical.extract_document(
                content=content,
                mime_type=mime_type,
                filename=filename,
                max_pages=max_pages,
            )

        det = self._deterministic.extract_document(
            content=content,
            mime_type=mime_type,
            filename=filename,
            max_pages=max_pages,
        )
        # If digital PDF has zero embedded text streams, automatically escalate to optical OCR
        if mime_type == "application/pdf" and not det.raw_text.strip():
            opt = self._optical.extract_document(
                content=content,
                mime_type=mime_type,
                filename=filename,
                max_pages=max_pages,
            )
            if opt.raw_text.strip():
                return opt
            # Merge warnings from both deterministic and optical passes honestly
            return OcrNormalizedDocument(
                provider_name=opt.provider_name,
                provider_version=opt.provider_version,
                status=opt.status,
                page_count=max(det.page_count, opt.page_count),
                average_confidence=opt.average_confidence,
                raw_text=opt.raw_text,
                raw_text_hash=opt.raw_text_hash,
                pages=opt.pages,
                warnings=[*det.warnings, *opt.warnings],
                processing_ms=det.processing_ms + opt.processing_ms,
            )
        return det
