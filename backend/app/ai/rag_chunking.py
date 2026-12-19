"""Financial text normalization, page-aware chunking, provenance metadata, and injection fencing."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from .security import sanitize_untrusted_text

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_PAGE_MARKER_RE = re.compile(r"\[Page\s+(\d+)\]", re.IGNORECASE)
_WORD_RE = re.compile(r"\S+")


@dataclass(frozen=True)
class TextChunk:
    """Single normalized chunk preserving source page, character span, and provenance metadata."""

    chunk_index: int
    content_text: str
    content_hash: str
    token_count: int
    metadata: dict[str, Any] = field(default_factory=dict)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_financial_text(raw_text: str) -> str:
    """Normalize whitespace and strip dangerous control characters while preserving financial tokens."""
    if not raw_text:
        return ""
    cleaned = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _CTRL_RE.sub("", cleaned)
    lines = [_MULTI_SPACE_RE.sub(" ", ln).strip() for ln in cleaned.split("\n")]
    joined = "\n".join(lines)
    return _MULTI_NEWLINE_RE.sub("\n\n", joined).strip()


def _split_pages(normalized: str) -> list[tuple[int | None, str]]:
    """Split text by form-feed or [Page N] markers when present."""
    if "\f" in normalized:
        pages: list[tuple[int | None, str]] = []
        for idx, part in enumerate(normalized.split("\f"), start=1):
            stripped = part.strip()
            if stripped:
                pages.append((idx, stripped))
        return pages or [(1, normalized)]

    matches = list(_PAGE_MARKER_RE.finditer(normalized))
    if not matches:
        return [(None, normalized)]

    pages = []
    for idx, match in enumerate(matches):
        page_num = int(match.group(1))
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(normalized)
        body = normalized[start:end].strip()
        if body:
            pages.append((page_num, body))
    return pages or [(None, normalized)]


def _split_segment(segment: str, *, chunk_size: int, overlap: int) -> list[tuple[int, int, str]]:
    """Split a single page/section segment into overlapping boundary-respecting spans."""
    if len(segment) <= chunk_size:
        return [(0, len(segment), segment)]

    spans: list[tuple[int, int, str]] = []
    step_back = min(overlap, max(0, chunk_size // 3))
    start = 0
    total_len = len(segment)
    while start < total_len:
        end = min(total_len, start + chunk_size)
        if end < total_len:
            # Prefer breaking on newline, then sentence boundary, then whitespace
            nl = segment.rfind("\n", start + chunk_size // 2, end)
            dot = segment.rfind(". ", start + chunk_size // 2, end)
            sp = segment.rfind(" ", start + chunk_size // 2, end)
            if nl > start:
                end = nl + 1
            elif dot > start:
                end = dot + 1
            elif sp > start:
                end = sp + 1
        chunk_body = segment[start:end].strip()
        if chunk_body:
            spans.append((start, end, chunk_body))
        if end >= total_len:
            break
        next_start = max(start + 1, end - step_back)
        start = next_start
    return spans


def chunk_text_with_provenance(
    raw_text: str,
    *,
    chunk_size_chars: int = 1200,
    overlap_chars: int = 200,
    base_metadata: dict[str, Any] | None = None,
) -> list[TextChunk]:
    """Normalize and chunk financial text while preserving page and span provenance."""
    normalized = normalize_financial_text(raw_text)
    if not normalized:
        return []

    base_meta = dict(base_metadata or {})
    chunks: list[TextChunk] = []
    chunk_idx = 0
    for page_num, page_text in _split_pages(normalized):
        for span_start, span_end, chunk_body in _split_segment(
            page_text, chunk_size=chunk_size_chars, overlap=overlap_chars
        ):
            meta = dict(base_meta)
            if page_num is not None:
                meta["page_number"] = page_num
            meta["char_start"] = span_start
            meta["char_end"] = span_end
            chunks.append(
                TextChunk(
                    chunk_index=chunk_idx,
                    content_text=chunk_body,
                    content_hash=sha256_text(chunk_body),
                    token_count=len(_WORD_RE.findall(chunk_body)),
                    metadata=meta,
                )
            )
            chunk_idx += 1
    return chunks


def format_isolated_citation_block(
    *,
    citation_id: str,
    source_type: str,
    source_id: str,
    title: str,
    chunk_index: int,
    content_text: str,
    page_number: int | None = None,
) -> tuple[str, list[str]]:
    """Fence retrieved text against indirect prompt injection for LLM context assembly."""
    sec = sanitize_untrusted_text(content_text, max_chars=4000)
    page_attr = f" page={page_number}" if page_number is not None else ""
    block = (
        f"[Citation {citation_id} | source_type={source_type} | source_id={source_id} | "
        f"chunk={chunk_index}{page_attr} | title={title}]\n"
        f"{sec.fenced_prompt_input}"
    )
    return block, sec.injection_signals
