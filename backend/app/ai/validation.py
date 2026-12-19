"""Independent deterministic financial validation and 5-axis confidence assessment engine."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core.currencies import (
    currency_minor_units,
    currency_reconciliation_tolerance,
    get_currency_info,
    has_valid_minor_unit_precision,
)

from .extraction import ExtractionOutput
from .ocr import OcrNormalizedDocument


@dataclass(frozen=True)
class ValidationFinding:
    code: str
    severity: str  # error | warning | info
    field_path: str | None
    message: str


@dataclass(frozen=True)
class ValidationAssessment:
    validation_passed: bool
    status: str  # needs_review | validation_failed
    requires_human_review: bool
    ocr_confidence: Decimal
    extraction_confidence: Decimal
    cross_document_consistent: bool
    findings: list[ValidationFinding]
    confidence_breakdown: dict[str, Any]


def _d(val: Any) -> Decimal | None:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def validate_extraction(
    *,
    ocr_doc: OcrNormalizedDocument,
    extraction: ExtractionOutput,
    ocr_review_threshold: float,
    extraction_review_threshold: float,
    duplicate_reference_exists: bool = False,
) -> ValidationAssessment:
    """Validate financial arithmetic, continuity, dates, currencies, and confidence."""
    findings: list[ValidationFinding] = []
    payload = extraction.payload
    cat = extraction.category

    if extraction.injection_signals:
        findings.append(
            ValidationFinding(
                code="prompt_injection_signal_detected",
                severity="warning",
                field_path=None,
                message=f"Untrusted document contained instruction-like markers: {list(extraction.injection_signals)}",
            )
        )

    if ocr_doc.warnings:
        for warn in ocr_doc.warnings:
            findings.append(
                ValidationFinding(
                    code="ocr_warning",
                    severity="warning",
                    field_path=None,
                    message=warn,
                )
            )

    if duplicate_reference_exists:
        findings.append(
            ValidationFinding(
                code="duplicate_document_reference",
                severity="error",
                field_path="invoice_number",
                message="Matching invoice/reference number already exists in prior firm documents or transactions",
            )
        )

    malformed_fields: set[str] = set()
    for fld in extraction.fields:
        if (
            fld.value_type == "decimal"
            and fld.raw_value_text is not None
            and fld.raw_value_text.strip() != ""
            and fld.normalized_value_json is None
        ):
            malformed_fields.add(fld.field_path)
            findings.append(
                ValidationFinding(
                    code="malformed_numeric_value",
                    severity="error",
                    field_path=fld.field_path,
                    message=f"Malformed numeric value in '{fld.field_path}': '{fld.raw_value_text.strip()[:80]}'",
                )
            )

    doc_currency_raw = payload.get("currency")
    doc_currency = str(doc_currency_raw).strip().upper() if doc_currency_raw else None
    tolerance = currency_reconciliation_tolerance(doc_currency)

    if not doc_currency:
        findings.append(
            ValidationFinding(
                code="missing_currency",
                severity="warning",
                field_path="currency",
                message="ISO-4217 currency could not be verified from document text",
            )
        )
    else:
        cinfo = get_currency_info(doc_currency)
        if cinfo is None or cinfo.status != "active":
            findings.append(
                ValidationFinding(
                    code="unsupported_or_deprecated_currency",
                    severity="error",
                    field_path="currency",
                    message=f"Currency '{doc_currency}' is deprecated or unsupported",
                )
            )
        else:
            monetary_checks: list[tuple[str, Any]] = []
            for key in (
                "subtotal",
                "discount_amount",
                "tax_amount",
                "total",
                "outstanding_balance",
                "opening_balance",
                "closing_balance",
                "gross_pay",
                "deductions",
                "taxes",
                "net_pay",
            ):
                if key in payload:
                    monetary_checks.append((key, payload.get(key)))
            for idx, li in enumerate(payload.get("line_items") or []):
                if isinstance(li, dict):
                    monetary_checks.append((f"line_items[{idx}].amount", li.get("amount")))
            for idx, tx in enumerate(payload.get("transactions") or []):
                if isinstance(tx, dict):
                    monetary_checks.append((f"transactions[{idx}].debit", tx.get("debit")))
                    monetary_checks.append((f"transactions[{idx}].credit", tx.get("credit")))
                    monetary_checks.append(
                        (f"transactions[{idx}].running_balance", tx.get("running_balance"))
                    )
            expected_units = currency_minor_units(doc_currency)
            for path_label, raw_num in monetary_checks:
                dec_num = _d(raw_num)
                if dec_num is not None and not has_valid_minor_unit_precision(
                    dec_num, doc_currency
                ):
                    findings.append(
                        ValidationFinding(
                            code="minor_unit_precision_violation",
                            severity="error",
                            field_path=path_label,
                            message=(
                                f"Field '{path_label}' value {dec_num} exceeds {expected_units} "
                                f"minor-unit decimal places allowed for currency '{doc_currency}'"
                            ),
                        )
                    )

    if cat in ("sales_invoice", "purchase_invoice", "credit_note", "debit_note"):
        if not payload.get("invoice_number"):
            findings.append(
                ValidationFinding(
                    code="missing_invoice_number",
                    severity="error",
                    field_path="invoice_number",
                    message="Required field invoice_number was not extracted",
                )
            )
        inv_dt = payload.get("invoice_date")
        due_dt = payload.get("due_date")
        if inv_dt and due_dt and due_dt < inv_dt:
            findings.append(
                ValidationFinding(
                    code="invalid_due_date",
                    severity="error",
                    field_path="due_date",
                    message="due_date precedes invoice_date",
                )
            )
        line_items = payload.get("line_items") or []
        sub = _d(payload.get("subtotal"))
        disc = _d(payload.get("discount_amount"))
        tax = _d(payload.get("tax_amount"))
        tot = _d(payload.get("total"))

        has_nonzero_discount = disc is not None and disc != Decimal("0")
        conv = payload.get("credit_note_sign_convention") if cat == "credit_note" else None
        if cat == "credit_note":
            if conv not in (None, "negative_signed", "positive_magnitude"):
                findings.append(
                    ValidationFinding(
                        code="ambiguous_credit_note_sign_convention",
                        severity="error",
                        field_path="credit_note_sign_convention",
                        message="Credit note sign convention is ambiguous or contradictory; human review required",
                    )
                )
            elif conv is None and has_nonzero_discount:
                findings.append(
                    ValidationFinding(
                        code="missing_credit_note_sign_convention",
                        severity="error",
                        field_path="credit_note_sign_convention",
                        message="Credit note with non-zero discount requires an explicit or unambiguous sign convention",
                    )
                )

        malformed_line_item_amounts = any(
            p.startswith("line_items[") and p.endswith(".amount")
            for p in malformed_fields
        )
        if line_items and sub is not None and "discount_amount" not in malformed_fields:
            li_sum = Decimal("0")
            all_amounts_present = True
            for li in line_items:
                qty = _d(li.get("quantity"))
                up = _d(li.get("unit_price"))
                amt = _d(li.get("amount"))
                if qty is not None and up is not None and amt is not None:
                    if abs((qty * up) - amt) > tolerance:
                        findings.append(
                            ValidationFinding(
                                code="line_item_arithmetic_mismatch",
                                severity="error",
                                field_path="line_items",
                                message="Line item quantity * unit_price != amount",
                            )
                        )
                if amt is not None:
                    li_sum += amt
                else:
                    all_amounts_present = False
            if all_amounts_present and not malformed_line_item_amounts:
                disc_mag = abs(disc) if disc is not None else Decimal("0")
                expected_sub: Decimal | None
                if cat == "credit_note":
                    if conv == "negative_signed":
                        expected_sub = li_sum + disc_mag
                    elif conv == "positive_magnitude":
                        expected_sub = li_sum - disc_mag
                    elif not has_nonzero_discount:
                        expected_sub = li_sum
                    else:
                        expected_sub = None
                else:
                    # Invoices and debit notes reduce gross line items by discount magnitude
                    # whether printed as positive (100.00) or negative (-100.00).
                    expected_sub = li_sum - disc_mag
                if expected_sub is not None and abs(expected_sub - sub) > tolerance:
                    findings.append(
                        ValidationFinding(
                            code="subtotal_mismatch",
                            severity="error",
                            field_path="subtotal",
                            message=f"Line items net of discount ({expected_sub}) != subtotal ({sub})",
                        )
                    )
        if sub is not None and tot is not None:
            expected_tot = sub + (tax or Decimal("0"))
            if abs(expected_tot - tot) > tolerance:
                findings.append(
                    ValidationFinding(
                        code="invoice_total_mismatch",
                        severity="error",
                        field_path="total",
                        message=f"subtotal + tax ({expected_tot}) != total ({tot})",
                    )
                )
        if tot is None and "total" not in malformed_fields:
            findings.append(
                ValidationFinding(
                    code="missing_invoice_total",
                    severity="error",
                    field_path="total",
                    message="Required invoice total could not be extracted",
                )
            )

    elif cat in ("bank_statement", "payment_gateway_statement"):
        ps = payload.get("period_start")
        pe = payload.get("period_end")
        if ps and pe and pe < ps:
            findings.append(
                ValidationFinding(
                    code="invalid_statement_period",
                    severity="error",
                    field_path="period_end",
                    message="period_end precedes period_start",
                )
            )
        opening = _d(payload.get("opening_balance"))
        closing = _d(payload.get("closing_balance"))
        txs = payload.get("transactions") or []
        malformed_tx_rows = any(p.startswith("transactions[") for p in malformed_fields)
        if opening is not None and closing is not None and not malformed_tx_rows:
            running = opening
            for idx, tx in enumerate(txs):
                deb_raw = _d(tx.get("debit"))
                cred_raw = _d(tx.get("credit"))
                if deb_raw is not None and deb_raw < Decimal("0"):
                    findings.append(
                        ValidationFinding(
                            code="negative_bank_statement_amount",
                            severity="error",
                            field_path=f"transactions[{idx}].debit",
                            message=f"Bank statement debit cannot be negative ({deb_raw})",
                        )
                    )
                if cred_raw is not None and cred_raw < Decimal("0"):
                    findings.append(
                        ValidationFinding(
                            code="negative_bank_statement_amount",
                            severity="error",
                            field_path=f"transactions[{idx}].credit",
                            message=f"Bank statement credit cannot be negative ({cred_raw})",
                        )
                    )
                deb = deb_raw or Decimal("0")
                cred = cred_raw or Decimal("0")
                running = running + cred - deb
                stmt_bal = _d(tx.get("running_balance"))
                if stmt_bal is not None and abs(running - stmt_bal) > tolerance:
                    findings.append(
                        ValidationFinding(
                            code="bank_running_balance_mismatch",
                            severity="error",
                            field_path=f"transactions[{idx}].running_balance",
                            message=f"Expected running balance {running}, found {stmt_bal}",
                        )
                    )
            if abs(running - closing) > tolerance:
                findings.append(
                    ValidationFinding(
                        code="bank_closing_balance_mismatch",
                        severity="error",
                        field_path="closing_balance",
                        message=f"Computed closing balance ({running}) != closing_balance ({closing})",
                    )
                )
        elif (
            (opening is None and "opening_balance" not in malformed_fields)
            or (closing is None and "closing_balance" not in malformed_fields)
        ):
            findings.append(
                ValidationFinding(
                    code="missing_statement_balances",
                    severity="error",
                    field_path="closing_balance",
                    message="Opening and closing balances are required for continuity verification",
                )
            )

    elif cat in ("receipt", "expense_statement"):
        sub = _d(payload.get("subtotal"))
        tax = _d(payload.get("tax_amount"))
        tot = _d(payload.get("total"))
        if sub is not None and tax is not None and tot is not None:
            if abs((sub + tax) - tot) > tolerance:
                findings.append(
                    ValidationFinding(
                        code="receipt_total_mismatch",
                        severity="error",
                        field_path="total",
                        message=f"subtotal + tax ({sub + tax}) != total ({tot})",
                    )
                )
        if tot is None and "total" not in malformed_fields:
            findings.append(
                ValidationFinding(
                    code="missing_receipt_total",
                    severity="error",
                    field_path="total",
                    message="Receipt total is missing",
                )
            )

    elif cat == "payroll":
        gross = _d(payload.get("gross_pay"))
        ded = _d(payload.get("deductions")) or Decimal("0")
        tax = _d(payload.get("taxes")) or Decimal("0")
        net = _d(payload.get("net_pay"))
        if gross is not None and net is not None:
            if abs((gross - ded - tax) - net) > tolerance:
                findings.append(
                    ValidationFinding(
                        code="payroll_net_mismatch",
                        severity="error",
                        field_path="net_pay",
                        message=f"gross - deductions - taxes ({gross - ded - tax}) != net_pay ({net})",
                    )
                )
        elif (
            (gross is None and "gross_pay" not in malformed_fields)
            or (net is None and "net_pay" not in malformed_fields)
        ):
            findings.append(
                ValidationFinding(
                    code="missing_payroll_amounts",
                    severity="error",
                    field_path="net_pay",
                    message="Payroll gross_pay and net_pay are required",
                )
            )

    # Calculate deterministic extraction coverage & confidence (distinct from OCR confidence)
    field_confs = [
        f.extraction_confidence
        for f in extraction.fields
        if f.extraction_confidence is not None and f.normalized_value_json is not None
    ]
    total_fields = max(1, len(extraction.fields))
    populated_ratio = Decimal(len(field_confs)) / Decimal(total_fields)
    avg_field_conf = (
        sum(field_confs, Decimal("0")) / Decimal(len(field_confs))
        if field_confs
        else Decimal("0.0000")
    )
    ext_conf = ((avg_field_conf * Decimal("0.7")) + (populated_ratio * Decimal("0.3"))).quantize(
        Decimal("0.0001")
    )

    has_errors = any(f.severity == "error" for f in findings)
    validation_passed = not has_errors
    ocr_ok = ocr_doc.average_confidence >= Decimal(str(ocr_review_threshold))
    ext_ok = ext_conf >= Decimal(str(extraction_review_threshold))

    status = "needs_review" if validation_passed else "validation_failed"
    # Phase 5 invariant: AI output NEVER self-approves into verified accounting data
    requires_review = True

    breakdown = {
        "ocr_confidence": str(ocr_doc.average_confidence),
        "ocr_meets_threshold": ocr_ok,
        "extraction_confidence": str(ext_conf),
        "extraction_meets_threshold": ext_ok,
        "deterministic_validation_status": "passed" if validation_passed else "failed",
        "cross_document_consistency": "conflict" if duplicate_reference_exists else "consistent",
        "human_review_status": status,
        "calibration_note": "Confidence reflects deterministic OCR/coverage signals, not calibrated probability",
    }
    return ValidationAssessment(
        validation_passed=validation_passed,
        status=status,
        requires_human_review=requires_review,
        ocr_confidence=ocr_doc.average_confidence,
        extraction_confidence=ext_conf,
        cross_document_consistent=not duplicate_reference_exists,
        findings=findings,
        confidence_breakdown=breakdown,
    )
