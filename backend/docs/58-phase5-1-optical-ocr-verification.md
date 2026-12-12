# ClientVault Phase 5.1 — Optical OCR Integration Verification

## Engine Evaluation Summary

- **Tesseract OCR (Selected Primary CPU Optical Engine)**: Apache-2.0, CPU-only, low RAM overhead (`< 300 MB`), supports PNG/JPEG/TIFF directly and scanned PDFs via Poppler `pdftoppm`, outputs word/line TSV coordinates & per-word confidences.
- **PaddleOCR (Deferred / Rejected for Core CPU Baseline)**: Heavy deep-learning runtime/model download footprint not justified in a minimal local accounting container without GPU.

## Implementation & Verification ([ocr.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/ocr.py))

- Preserved `DeterministicPdfAndTextOcrProvider` unchanged for digital PDFs, CSV, JSON, plain text, and OOXML `.xlsx` sheets.
- Implemented **`TesseractOcrProvider`** and **`CompositeOcrProvider`**:
  - Digital PDFs containing text streams use `DeterministicPdfAndTextOcrProvider`; image-only PDFs automatically escalate to Poppler `pdftoppm` + `TesseractOcrProvider`.
  - `_preprocess_image_for_ocr()` normalizes EXIF orientation, grayscale conversion, median denoise, contrast enhancement, and resolution upscaling when `Pillow` is present.
  - `parse_tesseract_tsv()` aggregates `tesseract --psm 6 tsv` rows into `OcrPage`, `OcrTextBlock` bounding boxes (`{x, y, w, h}`), and `0..1` confidence.
  - Added TIFF (`image/tiff`) magic-byte signature validation in [storage.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/storage.py) and `ALLOWED_DOCUMENT_MIME_TYPES`.

## Live vs. Shimmed Scope

- **Live Verified**: Poppler `/usr/bin/pdftoppm` (`22.12.0`) successfully rasterized real XREF/trailer PDFs into PNGs (`15,775` bytes); missing `tesseract` binary cleanly produced `0.0000` confidence + explicit warnings without fabricating text.
- **Limitation**: `tesseract` OS package is **NOT INSTALLED** in the host sandbox (`which tesseract` empty); subprocess invocation and TSV bounding-box extraction on TIFF/images were verified via a deterministic POSIX TSV shim script.
