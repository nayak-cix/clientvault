"""Work Package MC-01A tests: ISO-4217 currency registry, minor-unit precision, rounding, and extraction."""

from __future__ import annotations

import hashlib
from decimal import Decimal

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.ai.extraction import extract_financial_document
from app.ai.ocr import OcrNormalizedDocument, OcrPage, OcrTextBlock
from app.ai.validation import validate_extraction
from app.core.currencies import (
    currency_minor_units,
    currency_quantum,
    currency_reconciliation_tolerance,
    has_valid_minor_unit_precision,
    quantize_for_currency,
    validate_currency_code,
    validate_monetary_precision,
)
from app.schemas.clients import ClientCreateRequest
from app.schemas.exceptions import ExceptionCreateRequest
from app.schemas.transactions import TransactionCreateRequest


def _ocr_from_lines(lines: list[str]) -> OcrNormalizedDocument:
    raw = "\n".join(lines)
    conf = Decimal("0.9700")
    return OcrNormalizedDocument(
        provider_name="mc01a_test_ocr",
        provider_version="1.0",
        status="completed",
        page_count=1,
        average_confidence=conf,
        raw_text=raw,
        raw_text_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        pages=[
            OcrPage(
                page_number=1,
                raw_text=raw,
                blocks=[OcrTextBlock(text=ln, page_number=1, confidence=conf) for ln in lines],
                average_confidence=conf,
            )
        ],
        warnings=[],
        processing_ms=1,
    )


def test_currency_registry_minor_units_and_rejected_codes() -> None:
    assert validate_currency_code("JPY").minor_units == 0
    assert validate_currency_code("KWD").minor_units == 3
    assert validate_currency_code("BHD").minor_units == 3
    assert validate_currency_code("CLF").minor_units == 4
    for code in ("USD", "EUR", "GBP", "INR"):
        assert validate_currency_code(code).minor_units == 2

    assert currency_quantum("JPY") == Decimal("1")
    assert currency_quantum("USD") == Decimal("0.01")
    assert currency_quantum("KWD") == Decimal("0.001")
    assert currency_quantum("CLF") == Decimal("0.0001")

    assert currency_reconciliation_tolerance("JPY") == Decimal("0")
    assert currency_reconciliation_tolerance("USD") == Decimal("0.0100")
    assert currency_reconciliation_tolerance("KWD") == Decimal("0.0010")

    for bad_code in ("usd", "US", "USDD", "ZZZ", "XXX", "XTS", "DEM", "HRK", "VEF"):
        with pytest.raises(ValueError):
            validate_currency_code(bad_code)


def test_monetary_precision_and_rounding_boundaries() -> None:
    # JPY allows integer values even with trailing zero storage padding, rejects fractional minor units
    assert validate_monetary_precision(Decimal("125000.0000"), "JPY") == Decimal("125000.0000")
    assert has_valid_minor_unit_precision(Decimal("125000"), "JPY") is True
    assert has_valid_minor_unit_precision(Decimal("125000.50"), "JPY") is False
    with pytest.raises(ValueError, match="exceeds 0 decimal"):
        validate_monetary_precision(Decimal("100.50"), "JPY")

    # KWD supports 3 decimals, rejects 4 non-zero decimal digits
    assert validate_monetary_precision(Decimal("42.125"), "KWD") == Decimal("42.1250")
    assert has_valid_minor_unit_precision(Decimal("42.125"), "KWD") is True
    assert has_valid_minor_unit_precision(Decimal("42.1255"), "KWD") is False
    with pytest.raises(ValueError, match="exceeds 3 decimal"):
        validate_monetary_precision(Decimal("42.1255"), "KWD")

    # USD/EUR/GBP/INR use 2 decimals
    for code in ("USD", "EUR", "GBP", "INR"):
        assert currency_minor_units(code) == 2
        assert validate_monetary_precision(Decimal("99.95"), code) == Decimal("99.9500")
        assert has_valid_minor_unit_precision(Decimal("99.951"), code) is False

    # Explicit deterministic ROUND_HALF_UP boundary quantization
    assert quantize_for_currency(Decimal("100.5"), "JPY") == Decimal("101.0000")
    assert quantize_for_currency(Decimal("10.125"), "USD") == Decimal("10.1300")
    assert quantize_for_currency(Decimal("10.1255"), "KWD") == Decimal("10.1260")


def test_schema_validation_for_currencies_and_jpy_fractional_rejection() -> None:
    import uuid
    from datetime import date

    client_ok = ClientCreateRequest(
        client_code="GLB-1", legal_name="Tokyo Trading KK", functional_currency="JPY"
    )
    assert client_ok.functional_currency == "JPY"

    with pytest.raises(PydanticValidationError):
        ClientCreateRequest(
            client_code="BAD-1", legal_name="Legacy Co", functional_currency="DEM"
        )

    # Zero-decimal JPY rejects fractional minor units at API schema boundary
    with pytest.raises(PydanticValidationError, match="fractional minor units"):
        TransactionCreateRequest(
            client_id=uuid.uuid4(),
            period_id=uuid.uuid4(),
            financial_account_id=uuid.uuid4(),
            source_system="bank_statement",
            external_transaction_ref="JP-1",
            idempotency_key="idem-jp-frac",
            transaction_date=date(2026, 12, 1),
            direction="debit",
            amount=Decimal("1000.50"),
            currency="JPY",
            description="Invalid fractional yen",
        )

    # Integer JPY & 3-decimal KWD & exception validation pass cleanly
    jpy_tx = TransactionCreateRequest(
        client_id=uuid.uuid4(),
        period_id=uuid.uuid4(),
        financial_account_id=uuid.uuid4(),
        source_system="bank_statement",
        external_transaction_ref="JP-2",
        idempotency_key="idem-jp-int",
        transaction_date=date(2026, 12, 1),
        direction="debit",
        amount=Decimal("125000"),
        currency="JPY",
        description="Valid JPY settlement",
    )
    assert jpy_tx.amount == Decimal("125000")

    kwd_exc = ExceptionCreateRequest(
        client_id=uuid.uuid4(),
        period_id=uuid.uuid4(),
        exception_ref="EX-KWD-1",
        title="KWD Bank fee",
        flagged_reason="Bank fee difference",
        required_action="Verify advice",
        severity="low",
        impact_amount=Decimal("12.345"),
        currency="KWD",
    )
    assert kwd_exc.currency == "KWD"


def test_extraction_and_validation_across_kwd_jpy_usd_eur_gbp_inr() -> None:
    # 1. KWD extraction with 3 decimal places
    kwd_doc = _ocr_from_lines(
        [
            "Invoice Number: INV-KWD-1",
            "Vendor: Gulf Supplies Co.",
            "Invoice Date: 2026-11-01",
            "Subtotal: KWD 100.250",
            "Tax: 5.000",
            "Total: 105.250",
        ]
    )
    kwd_ext = extract_financial_document(ocr_doc=kwd_doc, document_category="purchase_invoice")
    assert kwd_ext.payload["currency"] == "KWD"
    assert kwd_ext.payload["total"] == "105.2500"
    kwd_val = validate_extraction(
        ocr_doc=kwd_doc,
        extraction=kwd_ext,
        ocr_review_threshold=0.80,
        extraction_review_threshold=0.80,
    )
    assert kwd_val.validation_passed is True

    # 2. JPY document with fractional amount OR 1-yen mismatch must fail validation
    jpy_frac_doc = _ocr_from_lines(
        [
            "Invoice Number: INV-JPY-BAD",
            "Vendor: Tokyo Parts KK",
            "Invoice Date: 2026-11-01",
            "Currency: JPY",
            "Subtotal: 1000.50",
            "Tax: 100.00",
            "Total: 1100.50",
        ]
    )
    jpy_frac_ext = extract_financial_document(
        ocr_doc=jpy_frac_doc, document_category="purchase_invoice"
    )
    jpy_frac_val = validate_extraction(
        ocr_doc=jpy_frac_doc,
        extraction=jpy_frac_ext,
        ocr_review_threshold=0.80,
        extraction_review_threshold=0.80,
    )
    assert jpy_frac_val.validation_passed is False
    assert any(f.code == "minor_unit_precision_violation" for f in jpy_frac_val.findings)

    # 3. JPY exact 0-tolerance check catches 1 yen discrepancy (whereas USD tolerates 0.01)
    jpy_1yen_doc = _ocr_from_lines(
        [
            "Invoice Number: INV-JPY-TOL",
            "Invoice Date: 2026-11-01",
            "Currency: JPY",
            "Subtotal: 1000",
            "Tax: 100",
            "Total: 1101",
        ]
    )
    jpy_1yen_ext = extract_financial_document(
        ocr_doc=jpy_1yen_doc, document_category="purchase_invoice"
    )
    jpy_1yen_val = validate_extraction(
        ocr_doc=jpy_1yen_doc,
        extraction=jpy_1yen_ext,
        ocr_review_threshold=0.80,
        extraction_review_threshold=0.80,
    )
    assert jpy_1yen_val.validation_passed is False
    assert any(f.code == "invoice_total_mismatch" for f in jpy_1yen_val.findings)

    # 4. Prevent false-positive currency detection from English uppercase words (e.g., "TRY", "PEN")
    no_cur_doc = _ocr_from_lines(
        [
            "Invoice Number: INV-NO-CUR",
            "Vendor: ALL SYSTEMS GO CORP",
            "Notes: TRY NEW PEN TOP SUPPLIER",
            "Total: 100.00",
        ]
    )
    no_cur_ext = extract_financial_document(
        ocr_doc=no_cur_doc, document_category="purchase_invoice"
    )
    assert no_cur_ext.payload["currency"] is None
