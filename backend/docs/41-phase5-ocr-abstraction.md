# ClientVault Phase 5 — OCR & Document Understanding Abstraction

Implemented in [ocr.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/ocr.py), cleanly decoupled from semantic extraction models (`models_adapter.py`) and independent validation (`validation.py`).

## Normalized Output Contract (`OcrNormalizedDocument`)

Every `OcrProvider` produces:
- Provider identity (`provider_name`, `provider_version`), `status` (`'completed' | 'failed'`), `page_count`, `average_confidence`, SHA-256 `raw_text_hash`, timing (`processing_ms`), and explicit `warnings`.
- `OcrPage` entries preserving `page_number`, `raw_text`, `OcrTextBlock` items (line text, page number, per-block confidence, bounding box `{x, y, w, h}`), and `OcrTable` structures (`headers`, `rows`).

## Implemented Provider (`DeterministicPdfAndTextOcrProvider`)

- **PDF (`application/pdf`)**: Parses declared page count against `max_document_pages` (default `200`), decompresses FlateDecode / raw content streams via `zlib`, and extracts embedded literal PDF text operators (`Tj`/`TJ`) across pages. Scanned image-only PDFs lacking embedded text streams produce an explicit warning and `0.0000` confidence rather than fabricated text.
- **CSV / Plain Text / JSON / XLSX**: Parses tabular CSV and OOXML XLSX (`xl/sharedStrings.xml` + `xl/worksheets/sheet*.xml`) preserving row/column headers cleanly; supports `\f` page breaks for multi-page text bundles.
- **Raster Images (`image/png`, `image/jpeg`)**: Because optical OCR engines (`tesseract` / `paddleocr`) are absent in the runtime environment (`which tesseract` empty), images record an explicit warning with `0.0000` OCR confidence and pass to human review (`validation_failed`) without fabricating content. (`/usr/bin/pdftoppm` and `/usr/bin/gs` are present for downstream optical OCR worker integration in deployment.)
