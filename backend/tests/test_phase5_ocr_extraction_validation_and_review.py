"""Phase 5 tests: OCR, financial extraction, validation, provenance, evaluation, and human review."""

from __future__ import annotations

import base64
import uuid
import zlib
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.ai.evaluation import run_synthetic_evaluation
from app.ai.extraction import _parse_decimal, extract_financial_document
from app.ai.ocr import DeterministicPdfAndTextOcrProvider
from app.ai.storage import AntivirusScanResult, LocalFilesystemStorageAdapter
from app.ai.validation import validate_extraction
from app.core.config import AppSettings
from app.db.session import tenant_session
from app.main import create_app
from tests.test_phase3_auth_and_sessions import _create_verified_user

ROLE_PARTNER = uuid.UUID("10000000-0000-4000-8000-000000000002")
ROLE_SENIOR = uuid.UUID("10000000-0000-4000-8000-000000000003")
ROLE_PREPARER = uuid.UUID("10000000-0000-4000-8000-000000000004")


class _CleanAvScanner:
    def scan_file(self, path: Path, *, timeout_seconds: float = 15.0) -> AntivirusScanResult:
        return AntivirusScanResult(status="clean", detail="Clean", engine_name="stub")


def _build_minimal_pdf(text_lines: list[str]) -> bytes:
    """Construct a valid minimal Flate-compressed text PDF for real PDF stream OCR tests."""
    content_ops = "BT /F1 12 Tf 72 720 Td\n" + "\n".join(
        f"({ln.replace('(', '').replace(')', '')}) Tj 0 -16 Td" for ln in text_lines
    ) + "\nET"
    compressed = zlib.compress(content_ops.encode("latin-1"))
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n",
        (
            f"4 0 obj << /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
            + compressed
            + b"\nendstream endobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    for obj in objs:
        out.extend(obj)
    out.extend(b"%%EOF\n")
    return bytes(out)


def _make_app(app_engine, tmp_path: Path):
    mfa_key = base64.urlsafe_b64encode(b"phase5-mfa-test-key-32-bytes-000").decode("ascii")
    settings = AppSettings(
        env="test",
        database_url=SecretStr(app_engine.url.render_as_string(hide_password=False)),
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
        session_cookie_secure=False,
        mfa_encryption_key=SecretStr(mfa_key),
        evidence_base_path=str(tmp_path / "evidence"),
    )
    return create_app(
        settings,
        engine_override=app_engine,
        storage_override=LocalFilesystemStorageAdapter(tmp_path / "evidence"),
        av_scanner_override=_CleanAvScanner(),
    )


def _login(cli: TestClient, *, email: str, password: str, firm_id: uuid.UUID) -> dict[str, str]:
    r = cli.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    csrf = r.json()["data"]["csrf_token"]
    c = cli.post(
        "/api/v1/auth/firm-context",
        headers={"X-CSRF-Token": csrf},
        json={"firm_id": str(firm_id)},
    )
    assert c.status_code == 200, c.text
    return {"X-CSRF-Token": c.json()["data"]["csrf_token"]}


def test_pdf_invoice_extraction_provenance_immutability_and_human_review_sod(
    app_engine, app_session_factory, migrator_engine, seeded_tenants, tmp_path
):
    app = _make_app(app_engine, tmp_path)
    prep_email = f"p5-rev-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    partner_email = f"p5-rev-part-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongPhase5Pass!123"

    _create_verified_user(
        app_session_factory,
        email=prep_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
    )
    _create_verified_user(
        app_session_factory,
        email=partner_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PARTNER,
    )

    inv_num = f"INV-PDF-{uuid.uuid4().hex[:6]}"
    pdf_bytes = _build_minimal_pdf(
        [
            f"Invoice Number: {inv_num}",
            "Invoice Date: 2026-04-05",
            "Due Date: 2026-05-05",
            "Supplier: Meridian Legal LLP",
            "Currency: USD",
            "ITEM: Advisory Retainer | qty=2 | unit_price=1250.00 | amount=2500.00",
            "Discount: 0.00",
            "Subtotal: 2500.00",
            "Tax: 250.00",
            "Total: 2750.00",
        ]
    )

    with TestClient(app) as prep_cli, TestClient(app) as partner_cli:
        prep_hdrs = _login(
            prep_cli, email=prep_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        partner_hdrs = _login(
            partner_cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )

        # 1. Preparer uploads real PDF and runs OCR + extraction job
        up = prep_cli.post(
            "/api/v1/documents/upload",
            params={
                "client_id": str(seeded_tenants.client_a_id),
                "period_id": str(seeded_tenants.period_a_id),
                "document_category": "purchase_invoice",
            },
            headers={**prep_hdrs, "X-Filename": "meridian.pdf", "Content-Type": "application/pdf"},
            content=pdf_bytes,
        )
        assert up.status_code == 201, up.text
        doc_id = up.json()["data"]["id"]

        proc = prep_cli.post(
            f"/api/v1/ai/documents/{doc_id}/process",
            headers=prep_hdrs,
            json={"execute_synchronously": True},
        )
        assert proc.status_code == 202, proc.text
        run_id = proc.json()["data"]["extraction_run_id"]
        assert run_id is not None

        # Verify OCR & extraction results + never auto-approved
        ocr_resp = prep_cli.get(f"/api/v1/ai/documents/{doc_id}/ocr")
        assert ocr_resp.status_code == 200
        assert ocr_resp.json()["data"]["page_count"] == 1

        run_resp = prep_cli.get(f"/api/v1/ai/extractions/{run_id}")
        assert run_resp.status_code == 200
        run_data = run_resp.json()["data"]
        assert run_data["status"] == "needs_review"
        assert run_data["validation_passed"] is True
        assert run_data["requires_human_review"] is True
        assert run_data["extracted_payload"]["total"] == "2750.0000"
        assert run_data["extracted_payload"]["discount_amount"] == "0.0000"
        assert run_data["extracted_payload"]["outstanding_balance"] is None  # missing != 0

        # Provenance comparison lists source snippets & page numbers
        cmp_resp = prep_cli.get(f"/api/v1/ai/extractions/{run_id}/compare")
        assert cmp_resp.status_code == 200
        fields = cmp_resp.json()["data"]["fields"]
        total_fld = next(f for f in fields if f["field_path"] == "total")
        assert total_fld["page_number"] == 1
        assert "2750.00" in (total_fld["source_snippet"] or "")

        # Preparer appends a human correction -> original_extracted_payload stays untouched
        v1 = run_data["version"]
        corr = prep_cli.post(
            f"/api/v1/ai/extractions/{run_id}/corrections",
            headers=prep_hdrs,
            json={
                "version": v1,
                "corrections": [
                    {
                        "field_path": "tax_identifier",
                        "corrected_value": "US-EIN-99-1234567",
                        "correction_reason": "Verified vendor EIN from W-9 master file",
                    }
                ],
            },
        )
        assert corr.status_code == 200, corr.text
        cmp_after = corr.json()["data"]
        assert cmp_after["original_extracted_payload"]["tax_identifier"] is None
        assert cmp_after["effective_payload"]["tax_identifier"] == "US-EIN-99-1234567"
        assert len(cmp_after["corrections"]) == 1

        v2 = prep_cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]["version"]

        # Preparer lacks close:signoff / adjustments:approve -> 403
        assert (
            prep_cli.post(
                f"/api/v1/ai/extractions/{run_id}/review",
                headers=prep_hdrs,
                json={"decision": "approved", "version": v2},
            ).status_code
            == 403
        )

        # Partner triggers own extraction and tries to self-approve -> SoD 403
        self_up = partner_cli.post(
            "/api/v1/documents/upload",
            params={
                "client_id": str(seeded_tenants.client_a_id),
                "document_category": "receipt",
            },
            headers={**partner_hdrs, "X-Filename": "self-rec.txt", "Content-Type": "text/plain"},
            content=f"Merchant: Self Test\nCurrency: USD\nTotal: 25.00\nRef: {uuid.uuid4()}".encode(),
        )
        assert self_up.status_code == 201
        self_proc = partner_cli.post(
            f"/api/v1/ai/documents/{self_up.json()['data']['id']}/process",
            headers=partner_hdrs,
            json={"execute_synchronously": True},
        )
        self_run_id = self_proc.json()["data"]["extraction_run_id"]
        assert (
            partner_cli.post(
                f"/api/v1/ai/extractions/{self_run_id}/review",
                headers=partner_hdrs,
                json={"decision": "approved", "version": 1},
            ).status_code
            == 403
        )

        # Different reviewer (Partner) approves Preparer's extraction cleanly -> approved & locked
        approved = partner_cli.post(
            f"/api/v1/ai/extractions/{run_id}/review",
            headers=partner_hdrs,
            json={
                "decision": "approved",
                "version": v2,
                "review_notes": "Amounts and W-9 EIN confirmed",
            },
        )
        assert approved.status_code == 200
        assert approved.json()["data"]["status"] == "approved"
        v3 = approved.json()["data"]["version"]

        assert (
            prep_cli.post(
                f"/api/v1/ai/extractions/{run_id}/corrections",
                headers=prep_hdrs,
                json={
                    "version": v3,
                    "corrections": [
                        {
                            "field_path": "total",
                            "corrected_value": "1.0000",
                            "correction_reason": "Post-approval tamper attempt",
                        }
                    ],
                },
            ).status_code
            == 409
        )

    # DB triggers enforce immutability of frozen snapshot and provenance tables, plus FORCE RLS on all 5 Phase 5 tables
    with migrator_engine.connect() as conn:
        for tbl in (
            "document_ocr_results",
            "extraction_runs",
            "extracted_fields",
            "extraction_corrections",
            "ai_analysis_results",
        ):
            rls = conn.execute(
                text(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relname = :t AND relnamespace = 'public'::regnamespace"
                ),
                {"t": tbl},
            ).one()
            assert tuple(rls) == (True, True), f"RLS missing on {tbl}"

    with pytest.raises(DBAPIError, match="immutable"):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
            ts.execute(
                text(
                    "UPDATE extraction_runs SET extracted_payload = '{\"total\":\"0\"}'::jsonb WHERE id = :rid"
                ),
                {"rid": run_id},
            )


def test_multipage_bank_continuity_validation_failures_and_evaluation_metrics(
    app_engine, app_session_factory, seeded_tenants, tmp_path
):
    app = _make_app(app_engine, tmp_path)
    prep_email = f"p5-val-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongPhase5Pass!123"
    _create_verified_user(
        app_session_factory,
        email=prep_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
    )

    # Bad closing balance (1000 + 250 = 1250 != 1400) across 2 form-feed pages
    bad_stmt = (
        b"Bank: Apex Trust Bank\nAccount Mask: ****9012\nCurrency: USD\n"
        b"Period Start: 2026-04-01\nPeriod End: 2026-04-30\n"
        b"Opening Balance: 1000.00\n"
        b"\f"
        b"TX: 2026-04-10 | ref=TX-1 | desc=Deposit | debit=0.00 | credit=250.00 | balance=1250.00\n"
        b"Closing Balance: 1400.00\n"
    )
    # PNG with no optical OCR installed -> completed with 0.0000 confidence + warning (never fabricated)
    minimal_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00" + uuid.uuid4().bytes

    with TestClient(app) as cli:
        hdrs = _login(cli, email=prep_email, password=pw, firm_id=seeded_tenants.firm_a_id)

        up_bank = cli.post(
            "/api/v1/documents/upload",
            params={
                "client_id": str(seeded_tenants.client_a_id),
                "document_category": "bank_statement",
            },
            headers={**hdrs, "X-Filename": "bad-bank.txt", "Content-Type": "text/plain"},
            content=bad_stmt,
        )
        assert up_bank.status_code == 201
        bank_doc = up_bank.json()["data"]["id"]
        proc_bank = cli.post(
            f"/api/v1/ai/documents/{bank_doc}/process",
            headers=hdrs,
            json={"execute_synchronously": True},
        )
        run_bank = cli.get(
            f"/api/v1/ai/extractions/{proc_bank.json()['data']['extraction_run_id']}"
        ).json()["data"]
        assert run_bank["status"] == "validation_failed"
        assert run_bank["validation_passed"] is False
        codes = {f["code"] for f in run_bank["validation_summary"]["findings"]}
        assert "bank_closing_balance_mismatch" in codes

        ocr_bank = cli.get(f"/api/v1/ai/documents/{bank_doc}/ocr").json()["data"]
        assert ocr_bank["page_count"] == 2

        up_png = cli.post(
            "/api/v1/documents/upload",
            params={
                "client_id": str(seeded_tenants.client_a_id),
                "document_category": "receipt",
            },
            headers={**hdrs, "X-Filename": "scan.png", "Content-Type": "image/png"},
            content=minimal_png,
        )
        assert up_png.status_code == 201
        png_doc = up_png.json()["data"]["id"]
        proc_png = cli.post(
            f"/api/v1/ai/documents/{png_doc}/process",
            headers=hdrs,
            json={"execute_synchronously": True},
        )
        run_png = cli.get(
            f"/api/v1/ai/extractions/{proc_png.json()['data']['extraction_run_id']}"
        ).json()["data"]
        assert run_png["status"] == "validation_failed"
        assert run_png["ocr_confidence"] == "0.0000"

    # Synthetic benchmark evaluation dataset yields exact measured deterministic precision/recall
    report = run_synthetic_evaluation()
    assert report.sample_count == 5
    assert report.precision == 1.0
    assert report.recall == 1.0
    assert report.f1 == 1.0
    assert report.validation_accuracy == 1.0


def test_monetary_parsing_signs_parentheses_rounding_and_malformed_rejection():
    # Negative signs and accounting parentheses must preserve sign accurately
    assert _parse_decimal("-500.00") == Decimal("-500.0000")
    assert _parse_decimal("-$1,234.50") == Decimal("-1234.5000")
    assert _parse_decimal("$-1,234.50") == Decimal("-1234.5000")
    assert _parse_decimal("USD -50.25") == Decimal("-50.2500")
    assert _parse_decimal("-USD 50.25") == Decimal("-50.2500")
    assert _parse_decimal("(500.00)") == Decimal("-500.0000")
    assert _parse_decimal("($500.00)") == Decimal("-500.0000")
    assert _parse_decimal("(USD 500.00)") == Decimal("-500.0000")

    # Positive monetary values and explicit zeros
    assert _parse_decimal("500.00") == Decimal("500.0000")
    assert _parse_decimal("$1,234.50") == Decimal("1234.5000")
    assert _parse_decimal("USD 250.25") == Decimal("250.2500")
    assert _parse_decimal("+42.10") == Decimal("42.1000")
    assert _parse_decimal("0.00") == Decimal("0.0000")
    assert _parse_decimal("-0.00") == Decimal("0.0000")

    # Explicit ROUND_HALF_UP rounding at 4 decimal places (no silent truncation)
    assert _parse_decimal("12.34565") == Decimal("12.3457")
    assert _parse_decimal("12.34564") == Decimal("12.3456")
    assert _parse_decimal("-12.34565") == Decimal("-12.3457")
    assert _parse_decimal("$1,234.56789") == Decimal("1234.5679")

    # Malformed numeric strings must return None (never partial-match or coerce to 0)
    for bad in ("1.2.3", "..", ".", "-", "()", "(-500.00)", "--500.00", "1,23", "N/A", "", None):
        assert _parse_decimal(bad) is None


def test_negative_bank_balances_credit_notes_discounts_and_malformed_validation(
    app_engine, app_session_factory, seeded_tenants, tmp_path
):
    ocr = DeterministicPdfAndTextOcrProvider()

    # 1. Negative opening/running/closing bank balances pass continuity cleanly
    neg_bank = (
        b"Bank: Overdraft Clearing Bank\n"
        b"Account Mask: ****7701\n"
        b"Currency: USD\n"
        b"Period Start: 2026-04-01\n"
        b"Period End: 2026-04-30\n"
        b"Opening Balance: -$250.00\n"
        b"TX: 2026-04-03 | ref=FEE-1 | desc=Account fee | debit=$50.00 | credit=0.00 | balance=($300.00)\n"
        b"TX: 2026-04-06 | ref=DEP-2 | desc=Client wire | debit=0.00 | credit=USD 150.00 | balance=-150.00\n"
        b"Closing Balance: (150.00)\n"
    )
    bank_ocr = ocr.extract_document(
        content=neg_bank, mime_type="text/plain", filename="neg-bank.txt"
    )
    bank_ext = extract_financial_document(
        ocr_doc=bank_ocr, document_category="bank_statement"
    )
    assert bank_ext.payload["opening_balance"] == "-250.0000"
    assert bank_ext.payload["closing_balance"] == "-150.0000"
    assert bank_ext.payload["transactions"][0]["running_balance"] == "-300.0000"
    assert bank_ext.payload["transactions"][1]["running_balance"] == "-150.0000"
    bank_val = validate_extraction(
        ocr_doc=bank_ocr,
        extraction=bank_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert bank_val.validation_passed is True
    assert bank_val.status == "needs_review"

    # 2. Credit note with explicit negative_signed declaration, negative line items, and accounting-parentheses discount
    credit_note = (
        b"Invoice Number: CN-2026-004\n"
        b"Invoice Date: 2026-04-10\n"
        b"Supplier: Northstar Cloud Ltd\n"
        b"Currency: USD\n"
        b"Sign Convention: negative_signed\n"
        b"ITEM: License reversal | qty=1 | unit_price=-$1,000.00 | amount=-$1,000.00\n"
        b"Discount: (100.00)\n"
        b"Subtotal: -$900.00\n"
        b"Tax: -$90.00\n"
        b"Total: ($990.00)\n"
    )
    cn_ocr = ocr.extract_document(
        content=credit_note, mime_type="text/plain", filename="credit-note.txt"
    )
    cn_ext = extract_financial_document(ocr_doc=cn_ocr, document_category="credit_note")
    assert cn_ext.payload["line_items"][0]["unit_price"] == "-1000.0000"
    assert cn_ext.payload["line_items"][0]["amount"] == "-1000.0000"
    assert cn_ext.payload["discount_amount"] == "-100.0000"
    assert cn_ext.payload["subtotal"] == "-900.0000"
    assert cn_ext.payload["tax_amount"] == "-90.0000"
    assert cn_ext.payload["total"] == "-990.0000"
    cn_val = validate_extraction(
        ocr_doc=cn_ocr,
        extraction=cn_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert cn_val.validation_passed is True

    # 3. Positive invoice with both negative credit-adjustment line item and negative-styled discount
    inv_adj = (
        b"Invoice Number: INV-ADJ-009\n"
        b"Invoice Date: 2026-04-11\n"
        b"Supplier: Meridian Legal LLP\n"
        b"Currency: USD\n"
        b"ITEM: Core retainer | qty=1 | unit_price=1000.00 | amount=1000.00\n"
        b"ITEM: SLA credit adjustment | qty=1 | unit_price=-150.00 | amount=-150.00\n"
        b"Discount: -50.00\n"
        b"Subtotal: 800.00\n"
        b"Tax: 80.00\n"
        b"Total: 880.00\n"
    )
    adj_ocr = ocr.extract_document(
        content=inv_adj, mime_type="text/plain", filename="inv-adj.txt"
    )
    adj_ext = extract_financial_document(
        ocr_doc=adj_ocr, document_category="purchase_invoice"
    )
    assert adj_ext.payload["line_items"][1]["amount"] == "-150.0000"
    assert adj_ext.payload["discount_amount"] == "-50.0000"
    adj_val = validate_extraction(
        ocr_doc=adj_ocr,
        extraction=adj_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert adj_val.validation_passed is True

    # 4. Malformed decimals (1.2.3, ..) across API upload+process must never raise InvalidOperation / 500
    app = _make_app(app_engine, tmp_path)
    prep_email = f"p5-mal-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongPhase5Pass!123"
    _create_verified_user(
        app_session_factory,
        email=prep_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
    )
    malformed_inv = (
        b"Invoice Number: INV-MAL-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"ITEM: Broken qty | qty=1.2.3 | unit_price=10.00 | amount=..\n"
        b"Subtotal: 1.2.3\n"
        b"Tax: 0.00\n"
        b"Total: ..\n"
    )
    with TestClient(app) as cli:
        hdrs = _login(cli, email=prep_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        up = cli.post(
            "/api/v1/documents/upload",
            params={
                "client_id": str(seeded_tenants.client_a_id),
                "document_category": "purchase_invoice",
            },
            headers={**hdrs, "X-Filename": "malformed.txt", "Content-Type": "text/plain"},
            content=malformed_inv,
        )
        assert up.status_code == 201, up.text
        doc_id = up.json()["data"]["id"]
        proc = cli.post(
            f"/api/v1/ai/documents/{doc_id}/process",
            headers=hdrs,
            json={"execute_synchronously": True},
        )
        assert proc.status_code == 202, proc.text
        run_id = proc.json()["data"]["extraction_run_id"]
        run_data = cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
        assert run_data["status"] == "validation_failed"
        assert run_data["validation_passed"] is False
        # Malformed numbers stay None rather than silently becoming 0
        assert run_data["extracted_payload"]["subtotal"] is None
        assert run_data["extracted_payload"]["total"] is None
        assert run_data["extracted_payload"]["line_items"][0]["quantity"] is None
        assert run_data["extracted_payload"]["line_items"][0]["amount"] is None

        findings = run_data["validation_summary"]["findings"]
        malformed_paths = {
            f["field_path"] for f in findings if f["code"] == "malformed_numeric_value"
        }
        assert "subtotal" in malformed_paths
        assert "total" in malformed_paths
        assert "line_items[0].quantity" in malformed_paths
        assert "line_items[0].amount" in malformed_paths
        # Malformed total must not be misclassified as missing_invoice_total
        assert all(f["code"] != "missing_invoice_total" for f in findings)

        cmp_fields = cli.get(f"/api/v1/ai/extractions/{run_id}/compare").json()["data"]["fields"]
        sub_fld = next(f for f in cmp_fields if f["field_path"] == "subtotal")
        assert sub_fld["validation_status"] == "failed"


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("1,234.50", Decimal("1234.5000")),
        ("$1,234.50", Decimal("1234.5000")),
        ("-$1,234.50", Decimal("-1234.5000")),
        ("(1,234.50)", Decimal("-1234.5000")),
        ("12,345.67", Decimal("12345.6700")),
        ("123,456,789.00", Decimal("123456789.0000")),
        ("1,000", Decimal("1000.0000")),
        ("10000.00", Decimal("10000.0000")),
        ("1,23,456", None),
        ("1234,567", None),
        ("12,34.50", None),
        ("1,23", None),
        ("1,234,56", None),
        (",123.45", None),
        ("123,.45", None),
        ("1,,234.50", None),
        ("1,234.567,89", None),
        ("$1,23,456.78", None),
        ("(1234,567)", None),
    ],
)
def test_thousands_separator_strict_conventional_grouping(raw_value: str, expected: Decimal | None):
    assert _parse_decimal(raw_value) == expected


def test_line_item_amount_provenance_valid_omitted_and_malformed():
    ocr = DeterministicPdfAndTextOcrProvider()

    # 1. Valid line-item amount preserves raw token, full source snippet, and exact field path
    valid_inv = (
        b"Invoice Number: INV-LI-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"ITEM: Retainer | qty=2 | unit_price=1,250.00 | amount=2,500.00\n"
        b"Subtotal: 2,500.00\n"
        b"Total: 2,500.00\n"
    )
    v_ocr = ocr.extract_document(content=valid_inv, mime_type="text/plain", filename="li-valid.txt")
    v_ext = extract_financial_document(ocr_doc=v_ocr, document_category="purchase_invoice")
    v_fld = next(f for f in v_ext.fields if f.field_path == "line_items[0].amount")
    assert v_fld.raw_value_text == "2,500.00"
    assert v_fld.normalized_value_json == "2500.0000"
    assert "ITEM: Retainer" in (v_fld.source_snippet or "")
    v_val = validate_extraction(
        ocr_doc=v_ocr,
        extraction=v_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert v_val.validation_passed is True
    assert all(f.code != "malformed_numeric_value" for f in v_val.findings)

    # 2. Legitimately omitted or blank line-item amounts produce no false errors
    omitted_inv = (
        b"Invoice Number: INV-LI-02\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"ITEM: Advisory | qty=2 | unit_price=100.00\n"
        b"ITEM: Expenses | qty=1 | unit_price=50.00 | amount= | tax_rate=10%\n"
        b"Subtotal: 250.00\n"
        b"Tax: 5.00\n"
        b"Total: 255.00\n"
    )
    o_ocr = ocr.extract_document(content=omitted_inv, mime_type="text/plain", filename="li-omit.txt")
    o_ext = extract_financial_document(ocr_doc=o_ocr, document_category="purchase_invoice")
    assert len(o_ext.payload["line_items"]) == 2
    assert o_ext.payload["line_items"][0]["amount"] is None
    assert o_ext.payload["line_items"][1]["amount"] is None
    assert o_ext.payload["line_items"][1]["tax_rate_pct"] == "10.0000"
    o_fld0 = next(f for f in o_ext.fields if f.field_path == "line_items[0].amount")
    o_fld1 = next(f for f in o_ext.fields if f.field_path == "line_items[1].amount")
    assert o_fld0.raw_value_text is None
    assert "ITEM: Advisory" in (o_fld0.source_snippet or "")
    assert o_fld1.raw_value_text is None
    assert "ITEM: Expenses" in (o_fld1.source_snippet or "")
    o_val = validate_extraction(
        ocr_doc=o_ocr,
        extraction=o_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert o_val.validation_passed is True
    assert o_val.findings == []

    # 3. Malformed line-item amount preserves raw token + OCR snippet and fails with malformed_numeric_value
    bad_amt_inv = (
        b"Invoice Number: INV-LI-03\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"ITEM: Retainer | qty=1 | unit_price=100.00 | amount=1,23,456\n"
        b"Subtotal: 100.00\n"
        b"Total: 100.00\n"
    )
    b_ocr = ocr.extract_document(content=bad_amt_inv, mime_type="text/plain", filename="li-bad.txt")
    b_ext = extract_financial_document(ocr_doc=b_ocr, document_category="purchase_invoice")
    assert b_ext.payload["line_items"][0]["amount"] is None
    b_fld = next(f for f in b_ext.fields if f.field_path == "line_items[0].amount")
    assert b_fld.raw_value_text == "1,23,456"
    assert "ITEM: Retainer" in (b_fld.source_snippet or "")
    b_val = validate_extraction(
        ocr_doc=b_ocr,
        extraction=b_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert b_val.validation_passed is False
    codes_by_path = {(f.code, f.field_path) for f in b_val.findings}
    assert ("malformed_numeric_value", "line_items[0].amount") in codes_by_path
    assert all(f.code != "subtotal_mismatch" for f in b_val.findings)


@pytest.mark.parametrize(
    ("category", "items", "discount_line", "subtotal_line", "tax_line", "total_line", "expected_passed", "expected_codes"),
    [
        # Positive invoice with positive discount representation
        (
            "sales_invoice",
            [b"ITEM: Core | qty=1 | unit_price=1000.00 | amount=1000.00"],
            b"Discount: 100.00\n",
            b"Subtotal: 900.00\n",
            b"Tax: 90.00\n",
            b"Total: 990.00\n",
            True,
            set(),
        ),
        # Positive invoice with negative discount representation
        (
            "sales_invoice",
            [b"ITEM: Core | qty=1 | unit_price=1000.00 | amount=1000.00"],
            b"Discount: -100.00\n",
            b"Subtotal: 900.00\n",
            b"Tax: 90.00\n",
            b"Total: 990.00\n",
            True,
            set(),
        ),
        # Positive invoice with mixed-sign credit adjustment and positive discount
        (
            "purchase_invoice",
            [
                b"ITEM: Core | qty=1 | unit_price=1000.00 | amount=1000.00",
                b"ITEM: SLA credit adjustment | qty=1 | unit_price=-150.00 | amount=-150.00",
            ],
            b"Discount: 50.00\n",
            b"Subtotal: 800.00\n",
            b"Tax: 80.00\n",
            b"Total: 880.00\n",
            True,
            set(),
        ),
        # Positive invoice with mixed-sign credit adjustment and negative discount
        (
            "purchase_invoice",
            [
                b"ITEM: Core | qty=1 | unit_price=1000.00 | amount=1000.00",
                b"ITEM: SLA credit adjustment | qty=1 | unit_price=-150.00 | amount=-150.00",
            ],
            b"Discount: (50.00)\n",
            b"Subtotal: 800.00\n",
            b"Tax: 80.00\n",
            b"Total: 880.00\n",
            True,
            set(),
        ),
        # Purchase invoice with net-negative line items: discount still reduces charges (100 - 20 - 300 = -220)
        (
            "purchase_invoice",
            [
                b"ITEM: Charge | qty=1 | unit_price=100.00 | amount=100.00",
                b"ITEM: Large credit adjustment | qty=1 | unit_price=-300.00 | amount=-300.00",
            ],
            b"Discount: 20.00\n",
            b"Subtotal: -220.00\n",
            b"Tax: 0.00\n",
            b"Total: -220.00\n",
            True,
            set(),
        ),
        # Purchase invoice must not silently reinterpret credit-note discount direction (-180 != -220)
        (
            "purchase_invoice",
            [
                b"ITEM: Charge | qty=1 | unit_price=100.00 | amount=100.00",
                b"ITEM: Large credit adjustment | qty=1 | unit_price=-300.00 | amount=-300.00",
            ],
            b"Discount: 20.00\n",
            b"Subtotal: -180.00\n",
            b"Tax: 0.00\n",
            b"Total: -180.00\n",
            False,
            {"subtotal_mismatch"},
        ),
        # Credit note with explicit negative_signed declaration and positive-magnitude discount
        (
            "credit_note",
            [
                b"Sign Convention: negative_signed",
                b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00",
            ],
            b"Discount: 100.00\n",
            b"Subtotal: -900.00\n",
            b"Tax: -90.00\n",
            b"Total: -990.00\n",
            True,
            set(),
        ),
        # Credit note with explicit negative_signed declaration and negative-styled discount
        (
            "credit_note",
            [
                b"Sign Convention: negative_signed",
                b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00",
            ],
            b"Discount: -100.00\n",
            b"Subtotal: -900.00\n",
            b"Tax: -90.00\n",
            b"Total: -990.00\n",
            True,
            set(),
        ),
        # Credit note with explicit positive_magnitude declaration
        (
            "credit_note",
            [
                b"Sign Convention: positive_magnitude",
                b"ITEM: Reversal | qty=1 | unit_price=1000.00 | amount=1000.00",
            ],
            b"Discount: 100.00\n",
            b"Subtotal: 900.00\n",
            b"Tax: 90.00\n",
            b"Total: 990.00\n",
            True,
            set(),
        ),
        # Reject wrong discount direction / surcharge disguised as negative discount on invoice
        (
            "sales_invoice",
            [b"ITEM: Core | qty=1 | unit_price=1000.00 | amount=1000.00"],
            b"Discount: -100.00\n",
            b"Subtotal: 1100.00\n",
            b"Tax: 110.00\n",
            b"Total: 1210.00\n",
            False,
            {"subtotal_mismatch"},
        ),
        # Reject credit note where discount increased negative subtotal or tax sign conflicted
        (
            "credit_note",
            [
                b"Sign Convention: negative_signed",
                b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00",
            ],
            b"Discount: 100.00\n",
            b"Subtotal: -1100.00\n",
            b"Tax: -110.00\n",
            b"Total: -1210.00\n",
            False,
            {"subtotal_mismatch"},
        ),
        (
            "credit_note",
            [
                b"Sign Convention: negative_signed",
                b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00",
            ],
            b"Discount: -100.00\n",
            b"Subtotal: -900.00\n",
            b"Tax: 90.00\n",
            b"Total: -990.00\n",
            False,
            {"invoice_total_mismatch"},
        ),
    ],
)
def test_discount_and_credit_adjustment_validation_across_categories(
    category: str,
    items: list[bytes],
    discount_line: bytes,
    subtotal_line: bytes,
    tax_line: bytes,
    total_line: bytes,
    expected_passed: bool,
    expected_codes: set[str],
):
    ocr = DeterministicPdfAndTextOcrProvider()
    doc_bytes = (
        b"Invoice Number: INV-DISC-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        + b"\n".join(items)
        + b"\n"
        + discount_line
        + subtotal_line
        + tax_line
        + total_line
    )
    ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename="disc.txt")
    ext = extract_financial_document(ocr_doc=ocr_doc, document_category=category)
    val = validate_extraction(
        ocr_doc=ocr_doc,
        extraction=ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert val.validation_passed is expected_passed
    if expected_codes:
        assert expected_codes.issubset({f.code for f in val.findings})


def test_four_decimal_intermediate_precision_compatibility():
    ocr = DeterministicPdfAndTextOcrProvider()
    doc_bytes = (
        b"Invoice Number: INV-PREC-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"ITEM: Usage units | qty=1.5000 | unit_price=3.3333 | amount=5.0000\n"
        b"Subtotal: 5.0000\n"
        b"Total: 5.0000\n"
    )
    ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename="prec.txt")
    ext = extract_financial_document(ocr_doc=ocr_doc, document_category="purchase_invoice")
    assert ext.payload["line_items"][0]["quantity"] == "1.5000"
    assert ext.payload["line_items"][0]["unit_price"] == "3.3333"
    assert ext.payload["line_items"][0]["amount"] == "5.0000"
    val = validate_extraction(
        ocr_doc=ocr_doc,
        extraction=ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert val.validation_passed is True


def test_decimal_quantization_exception_safety_and_precision_bounds():
    # 1. Numeric tokens exceeding active Decimal context precision (28 digits) return None safely
    assert _parse_decimal("9" * 25 + ".00") is None
    assert _parse_decimal("9" * 35 + ".12345") is None
    assert _parse_decimal("-" + ("9" * 30) + ".50") is None
    assert _parse_decimal("(" + ("9" * 30) + ".50)") is None

    # 2. Monetary values exceeding supported database Numeric(18, 4) precision return None
    assert _parse_decimal("100000000000000.00") is None
    assert _parse_decimal("100,000,000,000,000.00") is None
    assert _parse_decimal("-100,000,000,000,000.00") is None
    assert _parse_decimal("(100,000,000,000,000.00)") is None
    # Half-up rounding pushes 99999999999999.99995 to 100000000000000.0000 (15 integer digits)
    assert _parse_decimal("99,999,999,999,999.99995") is None

    # 3. Valid large monetary values within Numeric(18, 4) precision are preserved accurately
    assert _parse_decimal("99,999,999,999,999.9999") == Decimal("99999999999999.9999")
    assert _parse_decimal("99,999,999,999,999.99994") == Decimal("99999999999999.9999")
    assert _parse_decimal("$12,345,678,901,234.56") == Decimal("12345678901234.5600")

    # 4. Negative and parenthesized versions of valid large values
    assert _parse_decimal("-$99,999,999,999,999.9999") == Decimal("-99999999999999.9999")
    assert _parse_decimal("-99,999,999,999,999.99") == Decimal("-99999999999999.9900")
    assert _parse_decimal("(99,999,999,999,999.9999)") == Decimal("-99999999999999.9999")
    assert _parse_decimal("($12,345,678,901,234.56)") == Decimal("-12345678901234.5600")

    # 5. Oversized / context-exceeding OCR values produce malformed_numeric_value provenance
    ocr = DeterministicPdfAndTextOcrProvider()
    oversized_inv = (
        b"Invoice Number: INV-BIG-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"ITEM: Overflow line | qty=1 | unit_price=10.00 | amount=100,000,000,000,000.00\n"
        b"Subtotal: 999999999999999999999999999999.00\n"
        b"Total: 999999999999999999999999999999.00\n"
    )
    ocr_doc = ocr.extract_document(content=oversized_inv, mime_type="text/plain", filename="big.txt")
    ext = extract_financial_document(ocr_doc=ocr_doc, document_category="purchase_invoice")
    assert ext.payload["line_items"][0]["amount"] is None
    assert ext.payload["subtotal"] is None
    assert ext.payload["total"] is None
    val = validate_extraction(
        ocr_doc=ocr_doc,
        extraction=ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert val.validation_passed is False
    malformed_paths = {f.field_path for f in val.findings if f.code == "malformed_numeric_value"}
    assert {"line_items[0].amount", "subtotal", "total"}.issubset(malformed_paths)
    assert all(f.code != "missing_invoice_total" for f in val.findings)


@pytest.mark.parametrize(
    (
        "convention_line",
        "expected_convention",
        "items",
        "expected_li_sum",
        "discount_line",
        "expected_discount",
        "subtotal_line",
        "document_subtotal",
        "expected_net_subtotal",
        "tax_line",
        "total_line",
        "expected_passed",
    ),
    [
        # Positive aggregate li_sum (+1000.00 + -200.00 = +800.00), discount 50.00 -> net 750.00
        (
            b"Sign Convention: positive_magnitude\n",
            "positive_magnitude",
            [
                b"ITEM: License credit | qty=1 | unit_price=1000.00 | amount=1000.00",
                b"ITEM: Restocking fee | qty=1 | unit_price=-200.00 | amount=-200.00",
            ],
            Decimal("800.0000"),
            b"Discount: 50.00\n",
            Decimal("50.0000"),
            b"Subtotal: 750.00\n",
            Decimal("750.0000"),
            Decimal("750.0000"),
            b"Tax: 75.00\n",
            b"Total: 825.00\n",
            True,
        ),
        (
            b"Sign Convention: positive_magnitude\n",
            "positive_magnitude",
            [
                b"ITEM: License credit | qty=1 | unit_price=1000.00 | amount=1000.00",
                b"ITEM: Restocking fee | qty=1 | unit_price=-200.00 | amount=-200.00",
            ],
            Decimal("800.0000"),
            b"Discount: -50.00\n",
            Decimal("-50.0000"),
            b"Subtotal: 750.00\n",
            Decimal("750.0000"),
            Decimal("750.0000"),
            b"Tax: 75.00\n",
            b"Total: 825.00\n",
            True,
        ),
        # Positive aggregate li_sum (+800.00) with wrong discount direction (+800 + 50 = 850 != 750) -> subtotal_mismatch
        (
            b"Sign Convention: positive_magnitude\n",
            "positive_magnitude",
            [
                b"ITEM: License credit | qty=1 | unit_price=1000.00 | amount=1000.00",
                b"ITEM: Restocking fee | qty=1 | unit_price=-200.00 | amount=-200.00",
            ],
            Decimal("800.0000"),
            b"Discount: 50.00\n",
            Decimal("50.0000"),
            b"Subtotal: 850.00\n",
            Decimal("850.0000"),
            Decimal("750.0000"),
            b"Tax: 85.00\n",
            b"Total: 935.00\n",
            False,
        ),
        (
            b"Sign Convention: positive_magnitude\n",
            "positive_magnitude",
            [
                b"ITEM: License credit | qty=1 | unit_price=1000.00 | amount=1000.00",
                b"ITEM: Restocking fee | qty=1 | unit_price=-200.00 | amount=-200.00",
            ],
            Decimal("800.0000"),
            b"Discount: -50.00\n",
            Decimal("-50.0000"),
            b"Subtotal: 850.00\n",
            Decimal("850.0000"),
            Decimal("750.0000"),
            b"Tax: 85.00\n",
            b"Total: 935.00\n",
            False,
        ),
        # Negative aggregate li_sum (-1000.00 + +200.00 = -800.00), discount 50.00 -> net -750.00
        (
            b"Sign Convention: negative_signed\n",
            "negative_signed",
            [
                b"ITEM: License reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00",
                b"ITEM: Restocking charge | qty=1 | unit_price=200.00 | amount=200.00",
            ],
            Decimal("-800.0000"),
            b"Discount: 50.00\n",
            Decimal("50.0000"),
            b"Subtotal: -750.00\n",
            Decimal("-750.0000"),
            Decimal("-750.0000"),
            b"Tax: -75.00\n",
            b"Total: -825.00\n",
            True,
        ),
        (
            b"Sign Convention: negative_signed\n",
            "negative_signed",
            [
                b"ITEM: License reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00",
                b"ITEM: Restocking charge | qty=1 | unit_price=200.00 | amount=200.00",
            ],
            Decimal("-800.0000"),
            b"Discount: (50.00)\n",
            Decimal("-50.0000"),
            b"Subtotal: -750.00\n",
            Decimal("-750.0000"),
            Decimal("-750.0000"),
            b"Tax: -75.00\n",
            b"Total: -825.00\n",
            True,
        ),
        # Negative aggregate li_sum (-800.00) with wrong discount direction (-800 - 50 = -850 != -750) -> subtotal_mismatch
        (
            b"Sign Convention: negative_signed\n",
            "negative_signed",
            [
                b"ITEM: License reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00",
                b"ITEM: Restocking charge | qty=1 | unit_price=200.00 | amount=200.00",
            ],
            Decimal("-800.0000"),
            b"Discount: 50.00\n",
            Decimal("50.0000"),
            b"Subtotal: -850.00\n",
            Decimal("-850.0000"),
            Decimal("-750.0000"),
            b"Tax: -85.00\n",
            b"Total: -935.00\n",
            False,
        ),
        (
            b"Sign Convention: negative_signed\n",
            "negative_signed",
            [
                b"ITEM: License reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00",
                b"ITEM: Restocking charge | qty=1 | unit_price=200.00 | amount=200.00",
            ],
            Decimal("-800.0000"),
            b"Discount: -50.00\n",
            Decimal("-50.0000"),
            b"Subtotal: -850.00\n",
            Decimal("-850.0000"),
            Decimal("-750.0000"),
            b"Tax: -85.00\n",
            b"Total: -935.00\n",
            False,
        ),
        # Declared negative_signed mixed-sign credit note where positive fee outweighs reversal (+100 + 25 = +125)
        (
            b"Sign Convention: negative_signed\n",
            "negative_signed",
            [
                b"ITEM: Partial reversal | qty=1 | unit_price=-500.00 | amount=-500.00",
                b"ITEM: Restocking charge | qty=1 | unit_price=600.00 | amount=600.00",
            ],
            Decimal("100.0000"),
            b"Discount: 25.00\n",
            Decimal("25.0000"),
            b"Subtotal: 125.00\n",
            Decimal("125.0000"),
            Decimal("125.0000"),
            b"Tax: 12.50\n",
            b"Total: 137.50\n",
            True,
        ),
    ],
)
def test_credit_note_mixed_sign_line_items_and_discount_direction(
    convention_line: bytes,
    expected_convention: str,
    items: list[bytes],
    expected_li_sum: Decimal,
    discount_line: bytes,
    expected_discount: Decimal,
    subtotal_line: bytes,
    document_subtotal: Decimal,
    expected_net_subtotal: Decimal,
    tax_line: bytes,
    total_line: bytes,
    expected_passed: bool,
):
    ocr = DeterministicPdfAndTextOcrProvider()
    doc_bytes = (
        b"Invoice Number: CN-MIXED-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        + convention_line
        + b"\n".join(items)
        + b"\n"
        + discount_line
        + subtotal_line
        + tax_line
        + total_line
    )
    ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename="cn-mixed.txt")
    ext = extract_financial_document(ocr_doc=ocr_doc, document_category="credit_note")

    assert ext.payload["credit_note_sign_convention"] == expected_convention
    extracted_li_sum = sum(
        (Decimal(li["amount"]) for li in ext.payload["line_items"]),
        Decimal("0.0000"),
    )
    assert extracted_li_sum == expected_li_sum
    assert Decimal(ext.payload["discount_amount"]) == expected_discount
    assert Decimal(ext.payload["subtotal"]) == document_subtotal

    val = validate_extraction(
        ocr_doc=ocr_doc,
        extraction=ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert val.validation_passed is expected_passed
    if expected_passed:
        assert Decimal(ext.payload["subtotal"]) == expected_net_subtotal
        assert val.findings == []
    else:
        assert Decimal(ext.payload["subtotal"]) != expected_net_subtotal
        assert "subtotal_mismatch" in {f.code for f in val.findings}


def test_credit_note_convention_ambiguity_missing_contradictions_and_independence():
    ocr = DeterministicPdfAndTextOcrProvider()

    # 1. Explicit declarations without line items work for both conventions and preserve provenance
    for conv_str, disc_str, sub_str, tax_str, tot_str in (
        ("negative_signed", "50.00", "-750.00", "-75.00", "-825.00"),
        ("positive_magnitude", "50.00", "750.00", "75.00", "825.00"),
    ):
        doc_bytes = (
            f"Invoice Number: CN-EXP-{conv_str}\n"
            f"Invoice Date: 2026-04-12\n"
            f"Currency: USD\n"
            f"Sign Convention: {conv_str}\n"
            f"Discount: {disc_str}\n"
            f"Subtotal: {sub_str}\n"
            f"Tax: {tax_str}\n"
            f"Total: {tot_str}\n"
        ).encode()
        ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename="exp.txt")
        ext = extract_financial_document(ocr_doc=ocr_doc, document_category="credit_note")
        assert ext.payload["credit_note_sign_convention"] == conv_str
        conv_fld = next(f for f in ext.fields if f.field_path == "credit_note_sign_convention")
        assert conv_fld.normalized_value_json == conv_str
        assert conv_str in (conv_fld.raw_value_text or "")
        val = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert val.validation_passed is True
        assert val.requires_human_review is True

    # 2. Missing convention without a discount (omitted or 0.00) passes without inferring from subtotal/tax/total
    for disc_line in (b"", b"Discount: 0.00\n"):
        no_disc_cn = (
            b"Invoice Number: CN-NODISC-01\n"
            b"Invoice Date: 2026-04-12\n"
            b"Currency: USD\n"
            + disc_line
            + b"Subtotal: -750.00\nTax: -75.00\nTotal: -825.00\n"
        )
        nd_ocr = ocr.extract_document(content=no_disc_cn, mime_type="text/plain", filename="nd.txt")
        nd_ext = extract_financial_document(ocr_doc=nd_ocr, document_category="credit_note")
        assert nd_ext.payload["credit_note_sign_convention"] is None
        nd_val = validate_extraction(
            ocr_doc=nd_ocr,
            extraction=nd_ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert nd_val.validation_passed is True
        assert nd_val.requires_human_review is True

    # 3. Missing convention with a non-zero discount fails validation (never inferred from subtotal/tax/total)
    missing_with_disc = (
        b"Invoice Number: CN-MISS-DISC-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"Discount: 50.00\n"
        b"Subtotal: -750.00\n"
        b"Tax: -75.00\n"
        b"Total: -825.00\n"
    )
    md_ocr = ocr.extract_document(content=missing_with_disc, mime_type="text/plain", filename="md.txt")
    md_ext = extract_financial_document(ocr_doc=md_ocr, document_category="credit_note")
    assert md_ext.payload["credit_note_sign_convention"] is None
    disc_fld = next(f for f in md_ext.fields if f.field_path == "discount_amount")
    assert disc_fld.raw_value_text == "50.00"
    assert disc_fld.normalized_value_json == "50.0000"
    md_val = validate_extraction(
        ocr_doc=md_ocr,
        extraction=md_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert md_val.validation_passed is False
    assert md_val.requires_human_review is True
    assert {f.code for f in md_val.findings} == {"missing_credit_note_sign_convention"}

    # 4. Undeclared mixed-sign line items, explicitly ambiguous convention, contradictory signs, and conflicting declarations
    ambiguous_docs = [
        # Undeclared mixed-sign credit note (must NOT infer from li_sum)
        (
            b"Invoice Number: CN-AMB-1\nInvoice Date: 2026-04-12\nCurrency: USD\n"
            b"ITEM: Credit | qty=1 | unit_price=1000.00 | amount=1000.00\n"
            b"ITEM: Fee | qty=1 | unit_price=-200.00 | amount=-200.00\n"
            b"Discount: 50.00\nSubtotal: 750.00\nTax: 75.00\nTotal: 825.00\n"
        ),
        # Explicitly ambiguous declaration
        (
            b"Invoice Number: CN-AMB-2\nInvoice Date: 2026-04-12\nCurrency: USD\n"
            b"Sign Convention: ambiguous\n"
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
            b"Discount: 50.00\nSubtotal: -950.00\nTax: -95.00\nTotal: -1045.00\n"
        ),
        # Contradictory line-item and header signs
        (
            b"Invoice Number: CN-AMB-3\nInvoice Date: 2026-04-12\nCurrency: USD\n"
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
            b"Discount: 50.00\nSubtotal: 950.00\nTax: 95.00\nTotal: 1045.00\n"
        ),
        # Explicit declaration contradicting all document signs
        (
            b"Invoice Number: CN-AMB-4\nInvoice Date: 2026-04-12\nCurrency: USD\n"
            b"Sign Convention: negative_signed\n"
            b"ITEM: Reversal | qty=1 | unit_price=1000.00 | amount=1000.00\n"
            b"Discount: 50.00\nSubtotal: 950.00\nTax: 95.00\nTotal: 1045.00\n"
        ),
        # Conflicting explicit convention declarations
        (
            b"Invoice Number: CN-AMB-5\nInvoice Date: 2026-04-12\nCurrency: USD\n"
            b"Sign Convention: negative_signed\n"
            b"Credit Note Convention: positive_magnitude\n"
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
            b"Discount: 50.00\nSubtotal: -950.00\nTax: -95.00\nTotal: -1045.00\n"
        ),
    ]
    for idx, doc_bytes in enumerate(ambiguous_docs):
        a_ocr = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"amb-{idx}.txt")
        a_ext = extract_financial_document(ocr_doc=a_ocr, document_category="credit_note")
        assert a_ext.payload["credit_note_sign_convention"] == "ambiguous"
        a_val = validate_extraction(
            ocr_doc=a_ocr,
            extraction=a_ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert a_val.validation_passed is False
        assert a_val.requires_human_review is True
        assert "ambiguous_credit_note_sign_convention" in {f.code for f in a_val.findings}

    # 5. Independent subtotal/tax/total validation still fires when convention is missing/ambiguous
    indep_bad_total = (
        b"Invoice Number: CN-INDEP-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"Discount: 50.00\n"
        b"Subtotal: -750.00\n"
        b"Tax: -75.00\n"
        b"Total: -900.00\n"
    )
    i_ocr = ocr.extract_document(content=indep_bad_total, mime_type="text/plain", filename="indep.txt")
    i_ext = extract_financial_document(ocr_doc=i_ocr, document_category="credit_note")
    i_val = validate_extraction(
        ocr_doc=i_ocr,
        extraction=i_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert i_val.validation_passed is False
    assert {"missing_credit_note_sign_convention", "invoice_total_mismatch"}.issubset(
        {f.code for f in i_val.findings}
    )

    # 6. Debit note discount contract regression (li_sum - abs(discount))
    dn_bytes = (
        b"Invoice Number: DN-2026-01\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"ITEM: Freight surcharge | qty=1 | unit_price=500.00 | amount=500.00\n"
        b"Discount: -50.00\n"
        b"Subtotal: 450.00\n"
        b"Tax: 45.00\n"
        b"Total: 495.00\n"
    )
    dn_ocr = ocr.extract_document(content=dn_bytes, mime_type="text/plain", filename="dn.txt")
    dn_ext = extract_financial_document(ocr_doc=dn_ocr, document_category="debit_note")
    assert dn_ext.payload["credit_note_sign_convention"] is None
    dn_val = validate_extraction(
        ocr_doc=dn_ocr,
        extraction=dn_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert dn_val.validation_passed is True


def test_human_correction_credit_note_convention_revalidates_without_mutating_snapshot(
    app_engine, app_session_factory, seeded_tenants, tmp_path
):
    app = _make_app(app_engine, tmp_path)
    prep_email = f"p5-cn-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    part_email = f"p5-cn-part-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongPhase5Pass!123"
    _create_verified_user(
        app_session_factory,
        email=prep_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
    )
    _create_verified_user(
        app_session_factory,
        email=part_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PARTNER,
    )

    # Undeclared mixed-sign credit note with discount -> initial extraction flags ambiguous convention
    cn_bytes = (
        f"Invoice Number: CN-CORR-{uuid.uuid4().hex[:6]}\n"
        "Invoice Date: 2026-04-12\n"
        "Currency: USD\n"
        "ITEM: License reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
        "ITEM: Restocking fee | qty=1 | unit_price=200.00 | amount=200.00\n"
        "Discount: (50.00)\n"
        "Subtotal: -750.00\n"
        "Tax: -75.00\n"
        "Total: -825.00\n"
    ).encode()

    with TestClient(app) as prep_cli, TestClient(app) as part_cli:
        prep_hdrs = _login(prep_cli, email=prep_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        part_hdrs = _login(part_cli, email=part_email, password=pw, firm_id=seeded_tenants.firm_a_id)

        up = prep_cli.post(
            "/api/v1/documents/upload",
            params={
                "client_id": str(seeded_tenants.client_a_id),
                "document_category": "credit_note",
            },
            headers={**prep_hdrs, "X-Filename": "cn-corr.txt", "Content-Type": "text/plain"},
            content=cn_bytes,
        )
        assert up.status_code == 201, up.text
        doc_id = up.json()["data"]["id"]

        proc = prep_cli.post(
            f"/api/v1/ai/documents/{doc_id}/process",
            headers=prep_hdrs,
            json={"execute_synchronously": True},
        )
        assert proc.status_code == 202, proc.text
        run_id = proc.json()["data"]["extraction_run_id"]

        run1 = prep_cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
        assert run1["status"] == "validation_failed"
        assert run1["validation_passed"] is False
        assert run1["extracted_payload"]["credit_note_sign_convention"] == "ambiguous"
        assert "ambiguous_credit_note_sign_convention" in {
            f["code"] for f in run1["validation_summary"]["findings"]
        }

        # Wrong convention correction must NOT bypass validation checks
        bad_corr = prep_cli.post(
            f"/api/v1/ai/extractions/{run_id}/corrections",
            headers=prep_hdrs,
            json={
                "version": run1["version"],
                "corrections": [
                    {
                        "field_path": "credit_note_sign_convention",
                        "corrected_value": "positive_magnitude",
                        "correction_reason": "Testing wrong sign convention rejection",
                    }
                ],
            },
        )
        assert bad_corr.status_code == 200, bad_corr.text
        run2 = prep_cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
        assert run2["status"] == "validation_failed"
        assert run2["validation_passed"] is False
        assert "subtotal_mismatch" in {f["code"] for f in run2["validation_summary"]["findings"]}
        assert run2["extracted_payload"]["credit_note_sign_convention"] == "ambiguous"

        # Valid correction to negative_signed passes revalidation while preserving immutable snapshot & provenance
        good_corr = prep_cli.post(
            f"/api/v1/ai/extractions/{run_id}/corrections",
            headers=prep_hdrs,
            json={
                "version": run2["version"],
                "corrections": [
                    {
                        "field_path": "credit_note_sign_convention",
                        "corrected_value": "negative_signed",
                        "correction_reason": "Confirmed negative-signed credit note with restocking fee",
                    }
                ],
            },
        )
        assert good_corr.status_code == 200, good_corr.text
        cmp_data = good_corr.json()["data"]
        assert cmp_data["original_extracted_payload"]["credit_note_sign_convention"] == "ambiguous"
        assert cmp_data["effective_payload"]["credit_note_sign_convention"] == "negative_signed"
        disc_fld = next(f for f in cmp_data["fields"] if f["field_path"] == "discount_amount")
        assert disc_fld["raw_value_text"] == "(50.00)"
        assert disc_fld["normalized_value_json"] == "-50.0000"
        conv_fld = next(
            f for f in cmp_data["fields"] if f["field_path"] == "credit_note_sign_convention"
        )
        assert conv_fld["normalized_value_json"] == "ambiguous"

        run3 = prep_cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
        assert run3["status"] == "needs_review"
        assert run3["validation_passed"] is True
        assert run3["requires_human_review"] is True
        assert run3["validation_summary"]["findings"] == []

        approved = part_cli.post(
            f"/api/v1/ai/extractions/{run_id}/review",
            headers=part_hdrs,
            json={"decision": "approved", "version": run3["version"], "review_notes": "Verified"},
        )
        assert approved.status_code == 200
        assert approved.json()["data"]["status"] == "approved"


def test_undeclared_uniform_line_items_never_infer_credit_note_convention():
    ocr = DeterministicPdfAndTextOcrProvider()

    # 1 & 2. Uniformly negative and uniformly positive credit-note line items without an explicit declaration
    # must keep credit_note_sign_convention=None, fail validation on non-zero discount, and require human review.
    for tag, li_amt, disc_amt, sub_amt, tax_amt, tot_amt in (
        ("neg-undecl", "-1000.00", "100.00", "-900.00", "-90.00", "-990.00"),
        ("pos-undecl", "1000.00", "100.00", "900.00", "90.00", "990.00"),
    ):
        doc_bytes = (
            f"Invoice Number: CN-{tag}\n"
            f"Invoice Date: 2026-04-12\n"
            f"Currency: USD\n"
            f"ITEM: Reversal | qty=1 | unit_price={li_amt} | amount={li_amt}\n"
            f"Discount: {disc_amt}\n"
            f"Subtotal: {sub_amt}\n"
            f"Tax: {tax_amt}\n"
            f"Total: {tot_amt}\n"
        ).encode()
        ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"{tag}.txt")
        ext = extract_financial_document(ocr_doc=ocr_doc, document_category="credit_note")
        assert ext.payload["credit_note_sign_convention"] is None

        val = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert val.validation_passed is False
        assert val.status == "validation_failed"
        assert val.requires_human_review is True
        codes = {f.code for f in val.findings}
        assert codes == {"missing_credit_note_sign_convention"}

    # 3. Uniformly negative/positive line items without explicit declaration and zero/omitted discount:
    # convention stays None and validation does not fail merely because convention is absent.
    for tag, li_amt, disc_line, sub_amt, tax_amt, tot_amt in (
        ("neg-zero", "-1000.00", "Discount: 0.00\n", "-1000.00", "-100.00", "-1100.00"),
        ("pos-omit", "1000.00", "", "1000.00", "100.00", "1100.00"),
    ):
        doc_bytes = (
            f"Invoice Number: CN-{tag}\n"
            f"Invoice Date: 2026-04-12\n"
            f"Currency: USD\n"
            f"ITEM: Reversal | qty=1 | unit_price={li_amt} | amount={li_amt}\n"
            f"{disc_line}"
            f"Subtotal: {sub_amt}\n"
            f"Tax: {tax_amt}\n"
            f"Total: {tot_amt}\n"
        ).encode()
        ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"{tag}.txt")
        ext = extract_financial_document(ocr_doc=ocr_doc, document_category="credit_note")
        assert ext.payload["credit_note_sign_convention"] is None
        val = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert val.validation_passed is True
        assert val.requires_human_review is True
        assert val.findings == []

    # 4. Ambiguous convention with zero/omitted discount follows ambiguity policy without assigning convention
    amb_no_disc = (
        b"Invoice Number: CN-AMB-NODISC\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"Sign Convention: ambiguous\n"
        b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
        b"Discount: 0.00\n"
        b"Subtotal: -1000.00\n"
        b"Tax: -100.00\n"
        b"Total: -1100.00\n"
    )
    a_ocr = ocr.extract_document(content=amb_no_disc, mime_type="text/plain", filename="amb-nd.txt")
    a_ext = extract_financial_document(ocr_doc=a_ocr, document_category="credit_note")
    assert a_ext.payload["credit_note_sign_convention"] == "ambiguous"
    a_val = validate_extraction(
        ocr_doc=a_ocr,
        extraction=a_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert a_val.validation_passed is False
    assert a_val.requires_human_review is True
    assert {f.code for f in a_val.findings} == {"ambiguous_credit_note_sign_convention"}

    # 5. Independent subtotal + tax == total check runs even when convention is None or ambiguous
    indep_undecl = (
        b"Invoice Number: CN-INDEP-UNDECL\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
        b"Discount: 100.00\n"
        b"Subtotal: -900.00\n"
        b"Tax: -90.00\n"
        b"Total: -1050.00\n"
    )
    iu_ocr = ocr.extract_document(content=indep_undecl, mime_type="text/plain", filename="iu.txt")
    iu_ext = extract_financial_document(ocr_doc=iu_ocr, document_category="credit_note")
    assert iu_ext.payload["credit_note_sign_convention"] is None
    iu_val = validate_extraction(
        ocr_doc=iu_ocr,
        extraction=iu_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert iu_val.validation_passed is False
    assert {f.code for f in iu_val.findings} == {
        "missing_credit_note_sign_convention",
        "invoice_total_mismatch",
    }


def test_credit_note_explicit_declaration_contradiction_regression():
    ocr = DeterministicPdfAndTextOcrProvider()

    # 1. negative_signed declaration contradicted by a complete uniform source even when another matches
    neg_contradictions = [
        # Defect reproducer: uniformly positive line items + negative headers
        (
            "neg-decl-pos-li-neg-hdr",
            b"Sign Convention: negative_signed\n"
            b"ITEM: Service | qty=1 | unit_price=1000.00 | amount=1000.00\n"
            b"Discount: 100.00\nSubtotal: -900.00\nTax: -90.00\nTotal: -990.00\n",
            {"ambiguous_credit_note_sign_convention"},
        ),
        # Uniformly negative line items + uniformly positive headers
        (
            "neg-decl-neg-li-pos-hdr",
            b"Sign Convention: negative_signed\n"
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
            b"Discount: 100.00\nSubtotal: 900.00\nTax: 90.00\nTotal: 990.00\n",
            {"ambiguous_credit_note_sign_convention"},
        ),
        # No line items + uniformly positive headers
        (
            "neg-decl-no-li-pos-hdr",
            b"Sign Convention: negative_signed\n"
            b"Discount: 100.00\nSubtotal: 900.00\nTax: 90.00\nTotal: 990.00\n",
            {"ambiguous_credit_note_sign_convention"},
        ),
        # Uniformly positive line items + missing headers
        (
            "neg-decl-pos-li-no-hdr",
            b"Sign Convention: negative_signed\n"
            b"ITEM: Service | qty=1 | unit_price=1000.00 | amount=1000.00\n",
            {"ambiguous_credit_note_sign_convention", "missing_invoice_total"},
        ),
    ]
    for tag, body, expected_codes in neg_contradictions:
        doc_bytes = (
            f"Invoice Number: CN-{tag}\nInvoice Date: 2026-04-12\nCurrency: USD\n".encode() + body
        )
        ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"{tag}.txt")
        ext = extract_financial_document(ocr_doc=ocr_doc, document_category="credit_note")
        assert ext.payload["credit_note_sign_convention"] == "ambiguous"
        conv_fld = next(f for f in ext.fields if f.field_path == "credit_note_sign_convention")
        assert conv_fld.normalized_value_json == "ambiguous"
        assert conv_fld.raw_value_text == "Sign Convention: negative_signed"
        assert conv_fld.ocr_confidence is not None and conv_fld.ocr_confidence > Decimal("0")
        assert conv_fld.extraction_confidence == conv_fld.ocr_confidence

        val = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert val.validation_passed is False
        assert val.requires_human_review is True
        assert {f.code for f in val.findings} == expected_codes

    # 2. positive_magnitude declaration contradicted by a complete uniform source even when another matches
    pos_contradictions = [
        # Symmetric reproducer: uniformly negative line items + positive headers
        (
            "pos-decl-neg-li-pos-hdr",
            b"Sign Convention: positive_magnitude\n"
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
            b"Discount: 100.00\nSubtotal: 900.00\nTax: 90.00\nTotal: 990.00\n",
            {"ambiguous_credit_note_sign_convention"},
        ),
        # Uniformly positive line items + uniformly negative headers
        (
            "pos-decl-pos-li-neg-hdr",
            b"Sign Convention: positive_magnitude\n"
            b"ITEM: Service | qty=1 | unit_price=1000.00 | amount=1000.00\n"
            b"Discount: 100.00\nSubtotal: -900.00\nTax: -90.00\nTotal: -990.00\n",
            {"ambiguous_credit_note_sign_convention"},
        ),
        # No line items + uniformly negative headers
        (
            "pos-decl-no-li-neg-hdr",
            b"Sign Convention: positive_magnitude\n"
            b"Discount: 100.00\nSubtotal: -900.00\nTax: -90.00\nTotal: -990.00\n",
            {"ambiguous_credit_note_sign_convention"},
        ),
        # Uniformly negative line items + missing headers
        (
            "pos-decl-neg-li-no-hdr",
            b"Sign Convention: positive_magnitude\n"
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n",
            {"ambiguous_credit_note_sign_convention", "missing_invoice_total"},
        ),
    ]
    for tag, body, expected_codes in pos_contradictions:
        doc_bytes = (
            f"Invoice Number: CN-{tag}\nInvoice Date: 2026-04-12\nCurrency: USD\n".encode() + body
        )
        ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"{tag}.txt")
        ext = extract_financial_document(ocr_doc=ocr_doc, document_category="credit_note")
        assert ext.payload["credit_note_sign_convention"] == "ambiguous"
        conv_fld = next(f for f in ext.fields if f.field_path == "credit_note_sign_convention")
        assert conv_fld.normalized_value_json == "ambiguous"
        assert conv_fld.raw_value_text == "Sign Convention: positive_magnitude"
        assert conv_fld.ocr_confidence is not None and conv_fld.ocr_confidence > Decimal("0")
        assert conv_fld.extraction_confidence == conv_fld.ocr_confidence

        val = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert val.validation_passed is False
        assert val.requires_human_review is True
        assert {f.code for f in val.findings} == expected_codes

    # 3. Explicit declaration with matching line-item and header evidence -> accepted
    for conv_str, item_amt, sub_amt, tax_amt, tot_amt in (
        ("negative_signed", "-1000.00", "-900.00", "-90.00", "-990.00"),
        ("positive_magnitude", "1000.00", "900.00", "90.00", "990.00"),
    ):
        doc_bytes = (
            f"Invoice Number: CN-MATCH-{conv_str}\n"
            f"Invoice Date: 2026-04-12\n"
            f"Currency: USD\n"
            f"Sign Convention: {conv_str}\n"
            f"ITEM: Credit | qty=1 | unit_price={item_amt} | amount={item_amt}\n"
            f"Discount: 100.00\n"
            f"Subtotal: {sub_amt}\n"
            f"Tax: {tax_amt}\n"
            f"Total: {tot_amt}\n"
        ).encode()
        ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"m-{conv_str}.txt")
        ext = extract_financial_document(ocr_doc=ocr_doc, document_category="credit_note")
        assert ext.payload["credit_note_sign_convention"] == conv_str
        conv_fld = next(f for f in ext.fields if f.field_path == "credit_note_sign_convention")
        assert conv_fld.normalized_value_json == conv_str
        assert conv_fld.raw_value_text == f"Sign Convention: {conv_str}"
        val = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert val.validation_passed is True
        assert val.findings == []

    # 4. Explicit declaration with legitimate mixed-sign line items -> accepted when no genuine contradiction exists
    mixed_valid_cases = [
        (
            "neg-mixed-neg-hdr",
            "negative_signed",
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
            b"ITEM: Restocking fee | qty=1 | unit_price=200.00 | amount=200.00\n"
            b"Discount: 50.00\nSubtotal: -750.00\nTax: -75.00\nTotal: -825.00\n",
        ),
        (
            "neg-mixed-pos-hdr",
            "negative_signed",
            b"ITEM: Partial reversal | qty=1 | unit_price=-500.00 | amount=-500.00\n"
            b"ITEM: Restocking fee | qty=1 | unit_price=600.00 | amount=600.00\n"
            b"Discount: 25.00\nSubtotal: 125.00\nTax: 12.50\nTotal: 137.50\n",
        ),
        (
            "pos-mixed-pos-hdr",
            "positive_magnitude",
            b"ITEM: Credit | qty=1 | unit_price=1000.00 | amount=1000.00\n"
            b"ITEM: Restocking fee | qty=1 | unit_price=-200.00 | amount=-200.00\n"
            b"Discount: 50.00\nSubtotal: 750.00\nTax: 75.00\nTotal: 825.00\n",
        ),
        (
            "pos-mixed-neg-hdr",
            "positive_magnitude",
            b"ITEM: Partial credit | qty=1 | unit_price=500.00 | amount=500.00\n"
            b"ITEM: Restocking fee | qty=1 | unit_price=-600.00 | amount=-600.00\n"
            b"Discount: 25.00\nSubtotal: -125.00\nTax: -12.50\nTotal: -137.50\n",
        ),
    ]
    for tag, expected_conv, body in mixed_valid_cases:
        doc_bytes = (
            f"Invoice Number: CN-{tag}\nInvoice Date: 2026-04-12\nCurrency: USD\n"
            f"Sign Convention: {expected_conv}\n".encode()
            + body
        )
        ocr_doc = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"{tag}.txt")
        ext = extract_financial_document(ocr_doc=ocr_doc, document_category="credit_note")
        assert ext.payload["credit_note_sign_convention"] == expected_conv
        val = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert val.validation_passed is True
        assert val.findings == []

    # 5. Conflicting explicit declarations -> ambiguous
    conflict_decl = (
        b"Invoice Number: CN-CONFLICT-DECL\n"
        b"Invoice Date: 2026-04-12\n"
        b"Currency: USD\n"
        b"Sign Convention: negative_signed\n"
        b"Credit Note Sign Convention: positive_magnitude\n"
        b"ITEM: Credit | qty=1 | unit_price=1000.00 | amount=1000.00\n"
        b"Discount: 100.00\nSubtotal: 900.00\nTax: 90.00\nTotal: 990.00\n"
    )
    cd_ocr = ocr.extract_document(content=conflict_decl, mime_type="text/plain", filename="conflict-decl.txt")
    cd_ext = extract_financial_document(ocr_doc=cd_ocr, document_category="credit_note")
    assert cd_ext.payload["credit_note_sign_convention"] == "ambiguous"
    cd_fld = next(f for f in cd_ext.fields if f.field_path == "credit_note_sign_convention")
    assert "Sign Convention: negative_signed" in (cd_fld.raw_value_text or "")
    assert "Credit Note Sign Convention: positive_magnitude" in (cd_fld.raw_value_text or "")
    cd_val = validate_extraction(
        ocr_doc=cd_ocr,
        extraction=cd_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert cd_val.validation_passed is False
    assert {f.code for f in cd_val.findings} == {"ambiguous_credit_note_sign_convention"}

    # 6. No declaration + uniformly positive/negative line items -> None (never inferred)
    for tag, li_amt, disc_str, sub_amt, tax_amt, tot_amt, expected_passed, expected_codes in (
        ("undecl-pos-disc", "1000.00", "100.00", "900.00", "90.00", "990.00", False, {"missing_credit_note_sign_convention"}),
        ("undecl-neg-disc", "-1000.00", "100.00", "-900.00", "-90.00", "-990.00", False, {"missing_credit_note_sign_convention"}),
        ("undecl-pos-zero", "1000.00", "0.00", "1000.00", "100.00", "1100.00", True, set()),
        ("undecl-neg-zero", "-1000.00", "0.00", "-1000.00", "-100.00", "-1100.00", True, set()),
    ):
        doc_bytes = (
            f"Invoice Number: CN-{tag}\n"
            f"Invoice Date: 2026-04-12\n"
            f"Currency: USD\n"
            f"ITEM: Credit | qty=1 | unit_price={li_amt} | amount={li_amt}\n"
            f"Discount: {disc_str}\n"
            f"Subtotal: {sub_amt}\n"
            f"Tax: {tax_amt}\n"
            f"Total: {tot_amt}\n"
        ).encode()
        nd_ocr = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"{tag}.txt")
        nd_ext = extract_financial_document(ocr_doc=nd_ocr, document_category="credit_note")
        assert nd_ext.payload["credit_note_sign_convention"] is None
        nd_val = validate_extraction(
            ocr_doc=nd_ocr,
            extraction=nd_ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert nd_val.validation_passed is expected_passed
        assert nd_val.requires_human_review is True
        assert {f.code for f in nd_val.findings} == expected_codes

    # 7. No declaration + conflicting evidence -> ambiguous
    no_decl_conflicts = [
        # Mixed-sign line items without declaration
        (
            "undecl-mixed-li",
            b"ITEM: Credit | qty=1 | unit_price=1000.00 | amount=1000.00\n"
            b"ITEM: Fee | qty=1 | unit_price=-200.00 | amount=-200.00\n"
            b"Discount: 50.00\nSubtotal: 750.00\nTax: 75.00\nTotal: 825.00\n",
        ),
        # Positive line items + negative headers without declaration
        (
            "undecl-pos-li-neg-hdr",
            b"ITEM: Service | qty=1 | unit_price=1000.00 | amount=1000.00\n"
            b"Discount: 100.00\nSubtotal: -900.00\nTax: -90.00\nTotal: -990.00\n",
        ),
        # Negative line items + positive headers without declaration
        (
            "undecl-neg-li-pos-hdr",
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
            b"Discount: 100.00\nSubtotal: 900.00\nTax: 90.00\nTotal: 990.00\n",
        ),
        # Mixed-sign headers without declaration
        (
            "undecl-mixed-hdr",
            b"ITEM: Reversal | qty=1 | unit_price=-1000.00 | amount=-1000.00\n"
            b"Discount: 100.00\nSubtotal: -900.00\nTax: 90.00\nTotal: -810.00\n",
        ),
    ]
    for tag, body in no_decl_conflicts:
        doc_bytes = (
            f"Invoice Number: CN-{tag}\nInvoice Date: 2026-04-12\nCurrency: USD\n".encode() + body
        )
        nc_ocr = ocr.extract_document(content=doc_bytes, mime_type="text/plain", filename=f"{tag}.txt")
        nc_ext = extract_financial_document(ocr_doc=nc_ocr, document_category="credit_note")
        assert nc_ext.payload["credit_note_sign_convention"] == "ambiguous"
        nc_val = validate_extraction(
            ocr_doc=nc_ocr,
            extraction=nc_ext,
            ocr_review_threshold=0.75,
            extraction_review_threshold=0.75,
        )
        assert nc_val.validation_passed is False
        assert nc_val.requires_human_review is True
        assert {f.code for f in nc_val.findings} == {"ambiguous_credit_note_sign_convention"}


def test_f03_nested_corrections_normalization_validation_and_sod_guards(
    app_engine, app_session_factory, seeded_tenants, tmp_path
):
    app = _make_app(app_engine, tmp_path)
    prep_email = f"p5-f03-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    part1_email = f"p5-f03-p1-{uuid.uuid4().hex[:6]}@firm-a.test"
    part2_email = f"p5-f03-p2-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongPhase5Pass!123"
    for email, role_id in (
        (prep_email, ROLE_PREPARER),
        (part1_email, ROLE_PARTNER),
        (part2_email, ROLE_PARTNER),
    ):
        _create_verified_user(
            app_session_factory,
            email=email,
            password=pw,
            firm_id=seeded_tenants.firm_a_id,
            role_id=role_id,
        )

    # Invoice with incorrect line_items[0].amount -> fails subtotal check initially
    bad_inv = (
        f"Invoice Number: INV-F03-{uuid.uuid4().hex[:6]}\n"
        "Invoice Date: 2026-04-12\n"
        "Currency: USD\n"
        "ITEM: Consulting | qty=1 | unit_price=1000.00 | amount=900.00\n"
        "Discount: 0.00\n"
        "Subtotal: 1000.00\n"
        "Tax: 100.00\n"
        "Total: 1100.00\n"
    ).encode()

    with TestClient(app) as prep_cli, TestClient(app) as part1_cli, TestClient(app) as part2_cli:
        prep_hdrs = _login(prep_cli, email=prep_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        part1_hdrs = _login(part1_cli, email=part1_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        part2_hdrs = _login(part2_cli, email=part2_email, password=pw, firm_id=seeded_tenants.firm_a_id)

        up = prep_cli.post(
            "/api/v1/documents/upload",
            params={
                "client_id": str(seeded_tenants.client_a_id),
                "document_category": "sales_invoice",
            },
            headers={**prep_hdrs, "X-Filename": "f03-nested.txt", "Content-Type": "text/plain"},
            content=bad_inv,
        )
        assert up.status_code == 201, up.text
        doc_id = up.json()["data"]["id"]

        proc = prep_cli.post(
            f"/api/v1/ai/documents/{doc_id}/process",
            headers=prep_hdrs,
            json={"execute_synchronously": True},
        )
        assert proc.status_code == 202, proc.text
        run_id = proc.json()["data"]["extraction_run_id"]
        run1 = prep_cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
        assert run1["validation_passed"] is False
        assert run1["status"] == "validation_failed"

        # 1. Approval must fail while validation_passed is False (409)
        blocked_approve = part1_cli.post(
            f"/api/v1/ai/extractions/{run_id}/review",
            headers=part1_hdrs,
            json={"decision": "approved", "version": run1["version"]},
        )
        assert blocked_approve.status_code == 409

        # 2. Malformed / unsupported / out-of-bounds corrections rejected cleanly (422)
        for bad_path, bad_val in (
            ("subtotal", "bad-number"),
            ("subtotal", "1,23,456"),
            ("subtotal", True),
            ("evil_unrecognized_field", "100.00"),
            ("line_items[99].amount", "100.00"),
        ):
            bad_corr = prep_cli.post(
                f"/api/v1/ai/extractions/{run_id}/corrections",
                headers=prep_hdrs,
                json={
                    "version": run1["version"],
                    "corrections": [
                        {
                            "field_path": bad_path,
                            "corrected_value": bad_val,
                            "correction_reason": "Adversarial invalid input test",
                        }
                    ],
                },
            )
            assert bad_corr.status_code == 422, f"{bad_path}={bad_val!r} -> {bad_corr.text}"

        # 3. Formatted numeric correction (parenthesized negative) must normalize and still fail subtotal
        paren_corr = prep_cli.post(
            f"/api/v1/ai/extractions/{run_id}/corrections",
            headers=prep_hdrs,
            json={
                "version": run1["version"],
                "corrections": [
                    {
                        "field_path": "subtotal",
                        "corrected_value": "(50.00)",
                        "correction_reason": "Testing parenthesized normalization before validation",
                    }
                ],
            },
        )
        assert paren_corr.status_code == 200, paren_corr.text
        assert paren_corr.json()["data"]["effective_payload"]["subtotal"] == "-50.0000"
        run_after_paren = prep_cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
        assert run_after_paren["validation_passed"] is False
        assert "subtotal_mismatch" in {
            f["code"] for f in run_after_paren["validation_summary"]["findings"]
        }

        # 4. Partner 1 corrects nested line_items[0].amount and restores subtotal -> passes validation
        fix_corr = part1_cli.post(
            f"/api/v1/ai/extractions/{run_id}/corrections",
            headers=part1_hdrs,
            json={
                "version": run_after_paren["version"],
                "corrections": [
                    {
                        "field_path": "line_items[0].amount",
                        "corrected_value": "$1,000.00",
                        "correction_reason": "Verified line-item amount",
                    },
                    {
                        "field_path": "subtotal",
                        "corrected_value": "1000.00",
                        "correction_reason": "Restored verified subtotal",
                    },
                ],
            },
        )
        assert fix_corr.status_code == 200, fix_corr.text
        cmp_data = fix_corr.json()["data"]
        assert "line_items[0].amount" not in cmp_data["effective_payload"]
        assert cmp_data["effective_payload"]["line_items"][0]["amount"] == "1000.0000"
        assert cmp_data["original_extracted_payload"]["line_items"][0]["amount"] == "900.0000"

        run_fixed = part1_cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
        assert run_fixed["validation_passed"] is True
        assert run_fixed["status"] == "needs_review"

        # 5. Correction author (Partner 1) cannot self-approve even though Preparer created the run -> 403
        self_corr_approve = part1_cli.post(
            f"/api/v1/ai/extractions/{run_id}/review",
            headers=part1_hdrs,
            json={"decision": "approved", "version": run_fixed["version"]},
        )
        assert self_corr_approve.status_code == 403

        # 6. Independent Partner 2 approves cleanly -> 200
        ok_approve = part2_cli.post(
            f"/api/v1/ai/extractions/{run_id}/review",
            headers=part2_hdrs,
            json={"decision": "approved", "version": run_fixed["version"], "review_notes": "Independent signoff"},
        )
        assert ok_approve.status_code == 200
        assert ok_approve.json()["data"]["status"] == "approved"

    # 7. Negative bank statement debit/credit rejected deterministically
    ocr = DeterministicPdfAndTextOcrProvider()
    neg_bank_doc = ocr.extract_document(
        content=(
            b"Institution: Test Bank\nCurrency: USD\n"
            b"Opening Balance: 1000.00\n"
            b"TX: 2026-04-01 | ref=R1 | desc=Bad row | debit=-50.00 | credit=0.00 | balance=1050.00\n"
            b"Closing Balance: 1050.00\n"
        ),
        mime_type="text/plain",
        filename="neg-bank.txt",
    )
    neg_ext = extract_financial_document(ocr_doc=neg_bank_doc, document_category="bank_statement")
    neg_val = validate_extraction(
        ocr_doc=neg_bank_doc,
        extraction=neg_ext,
        ocr_review_threshold=0.75,
        extraction_review_threshold=0.75,
    )
    assert neg_val.validation_passed is False
    assert "negative_bank_statement_amount" in {f.code for f in neg_val.findings}
