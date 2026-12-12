"""Deterministic synthetic benchmark dataset and accuracy measurement harness."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .extraction import extract_financial_document
from .ocr import DeterministicPdfAndTextOcrProvider
from .validation import validate_extraction


@dataclass(frozen=True)
class EvaluationSample:
    sample_id: str
    document_category: str
    mime_type: str
    content: bytes
    expected_fields: dict[str, Any]
    expected_validation_passed: bool


@dataclass(frozen=True)
class EvaluationReport:
    sample_count: int
    evaluated_fields: int
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1: float
    validation_accuracy: float


SYNTHETIC_EVAL_DATASET: tuple[EvaluationSample, ...] = (
    EvaluationSample(
        sample_id="eval-inv-valid-01",
        document_category="purchase_invoice",
        mime_type="text/plain",
        content=(
            b"Invoice Number: INV-2026-101\n"
            b"Invoice Date: 2026-04-01\n"
            b"Due Date: 2026-04-30\n"
            b"Supplier: Northstar Cloud Ltd\n"
            b"Currency: USD\n"
            b"ITEM: Cloud hosting | qty=2 | unit_price=500.00 | amount=1000.00\n"
            b"Subtotal: 1000.00\n"
            b"Tax: 100.00\n"
            b"Total: 1100.00\n"
        ),
        expected_fields={
            "invoice_number": "INV-2026-101",
            "invoice_date": "2026-04-01",
            "due_date": "2026-04-30",
            "currency": "USD",
            "subtotal": "1000.0000",
            "tax_amount": "100.0000",
            "total": "1100.0000",
        },
        expected_validation_passed=True,
    ),
    EvaluationSample(
        sample_id="eval-inv-badmath-02",
        document_category="sales_invoice",
        mime_type="text/plain",
        content=(
            b"Invoice Number: INV-2026-102\n"
            b"Invoice Date: 2026-04-02\n"
            b"Currency: EUR\n"
            b"Subtotal: 200.00\n"
            b"Tax: 20.00\n"
            b"Total: 250.00\n"
        ),
        expected_fields={
            "invoice_number": "INV-2026-102",
            "invoice_date": "2026-04-02",
            "currency": "EUR",
            "subtotal": "200.0000",
            "tax_amount": "20.0000",
            "total": "250.0000",
        },
        expected_validation_passed=False,
    ),
    EvaluationSample(
        sample_id="eval-bank-valid-03",
        document_category="bank_statement",
        mime_type="text/plain",
        content=(
            b"Bank: First Merchant Bank\n"
            b"Account Mask: ****4410\n"
            b"Currency: USD\n"
            b"Period Start: 2026-04-01\n"
            b"Period End: 2026-04-30\n"
            b"Opening Balance: 1000.00\n"
            b"TX: 2026-04-05 | ref=DEP-1 | desc=Customer wire | debit=0.00 | credit=500.00 | balance=1500.00\n"
            b"Closing Balance: 1500.00\n"
        ),
        expected_fields={
            "currency": "USD",
            "opening_balance": "1000.0000",
            "closing_balance": "1500.0000",
        },
        expected_validation_passed=True,
    ),
    EvaluationSample(
        sample_id="eval-receipt-valid-04",
        document_category="receipt",
        mime_type="text/plain",
        content=(
            b"Merchant: Metro Office Supplies\n"
            b"Date: 2026-04-12\n"
            b"Currency: GBP\n"
            b"Subtotal: 50.00\n"
            b"Tax: 10.00\n"
            b"Total: 60.00\n"
        ),
        expected_fields={
            "merchant": "Metro Office Supplies",
            "currency": "GBP",
            "total": "60.0000",
        },
        expected_validation_passed=True,
    ),
    EvaluationSample(
        sample_id="eval-payroll-valid-05",
        document_category="payroll",
        mime_type="text/plain",
        content=(
            b"Employee Ref: EMP-0091\n"
            b"Currency: USD\n"
            b"Gross Pay: 5000.00\n"
            b"Deductions: 250.00\n"
            b"Taxes: 1000.00\n"
            b"Net Pay: 3750.00\n"
        ),
        expected_fields={
            "employee_reference": "EMP-0091",
            "gross_pay": "5000.0000",
            "net_pay": "3750.0000",
        },
        expected_validation_passed=True,
    ),
)


def run_synthetic_evaluation() -> EvaluationReport:
    """Measure deterministic extraction precision, recall, F1, and validation accuracy."""
    ocr = DeterministicPdfAndTextOcrProvider()
    tp = fp = fn = 0
    val_correct = 0

    for sample in SYNTHETIC_EVAL_DATASET:
        ocr_doc = ocr.extract_document(
            content=sample.content,
            mime_type=sample.mime_type,
            filename=f"{sample.sample_id}.txt",
        )
        extraction = extract_financial_document(
            ocr_doc=ocr_doc,
            document_category=sample.document_category,
        )
        assessment = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=extraction,
            ocr_review_threshold=0.80,
            extraction_review_threshold=0.70,
        )
        if assessment.validation_passed == sample.expected_validation_passed:
            val_correct += 1

        for key, expected_val in sample.expected_fields.items():
            actual_val = extraction.payload.get(key)
            if actual_val is None:
                fn += 1
            elif str(actual_val) == str(expected_val):
                tp += 1
            else:
                fp += 1
                fn += 1

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    val_acc = val_correct / len(SYNTHETIC_EVAL_DATASET)

    return EvaluationReport(
        sample_count=len(SYNTHETIC_EVAL_DATASET),
        evaluated_fields=tp + fn,
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        validation_accuracy=round(val_acc, 4),
    )
