"""Phase 5 tests: OCR, financial extraction, validation, provenance, evaluation, and human review."""

from __future__ import annotations

import base64
import uuid
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.ai.evaluation import run_synthetic_evaluation
from app.ai.storage import AntivirusScanResult, LocalFilesystemStorageAdapter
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
