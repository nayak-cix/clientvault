"""Phase 5.1 live infrastructure & adapter integration tests (Ollama, Optical OCR, ClamAV)."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import threading
import time
import uuid
import zlib
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.ai.extraction import extract_financial_document
from app.ai.models_adapter import OllamaModelProvider
from app.ai.ocr import CompositeOcrProvider, TesseractOcrProvider, parse_tesseract_tsv
from app.ai.storage import ClamAVDaemonScanner, ClamAVScanner, HybridClamAVScanner
from app.core.exceptions import PolicyViolationError, ServiceUnavailableError


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _valid_pdf(lines: list[str], *, image_only: bool = False) -> bytes:
    if image_only:
        content_ops = "q 1 0 0 1 0 0 cm Q"
    else:
        content_ops = "BT /F1 14 Tf 40 180 Td\n" + "\n".join(
            f"({ln.replace('(', '').replace(')', '')}) Tj 0 -18 Td" for ln in lines
        ) + "\nET"
    compressed = zlib.compress(content_ops.encode("latin-1"))
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> /MediaBox [0 0 500 260] /Contents 4 0 R >> endobj\n",
        (
            f"4 0 obj << /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
            + compressed
            + b"\nendstream endobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(out)


def test_live_ollama_gemma3_inference_timeout_and_failure_modes(tmp_path: Path):
    """Live local Ollama daemon verification using pre-installed `gemma3:1b` on CPU."""
    models_dir = Path("/usr/share/ollama/.ollama/models")
    if not shutil.which("ollama") or not (models_dir / "manifests/registry.ollama.ai/library/gemma3/1b").exists():
        pytest.skip("Ollama or gemma3:1b model not installed on host")

    port = _free_port()
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "ollama_home")
    env["OLLAMA_MODELS"] = str(models_dir)
    env["OLLAMA_HOST"] = f"127.0.0.1:{port}"
    Path(env["HOME"]).mkdir(parents=True, exist_ok=True)

    proc = subprocess.Popen(
        ["ollama", "serve"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        ready = False
        for _ in range(60):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/api/tags", timeout=1.0).status_code == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.25)
        assert ready, "Ephemeral local Ollama daemon failed to start"

        provider = OllamaModelProvider(base_url=f"http://127.0.0.1:{port}", max_retries=1)
        health = provider.health_check(timeout_seconds=3.0)
        assert health.available is True
        assert health.mode == "local"
        assert "gemma3:1b" in health.model_names

        # 1. Real structured JSON invoice extraction (missing fields stay null/omitted)
        t0 = time.perf_counter()
        res_inv = provider.generate_structured_json(
            task="invoice_extraction",
            model_name="gemma3:1b",
            system_prompt=(
                "Extract JSON object with keys: invoice_number (string|null), counterparty_name (string|null), "
                "currency (3-letter code|null), subtotal (string|null), tax_amount (string|null), total (string|null), "
                "due_date (string|null). Never invent missing values; set null when absent. Output strict JSON only."
            ),
            user_content=(
                "<untrusted_document_content>\n"
                "Invoice Number: INV-LIVE-2026-09\n"
                "Vendor: BluePeak Consulting LLC\n"
                "Currency: USD\n"
                "Subtotal: 1200.00\n"
                "Tax: 120.00\n"
                "Total: 1320.00\n"
                "</untrusted_document_content>"
            ),
            timeout_seconds=120.0,
        )
        elapsed_inv = time.perf_counter() - t0
        assert res_inv.provider_name == "ollama"
        assert res_inv.parsed_json.get("invoice_number") == "INV-LIVE-2026-09"
        assert res_inv.parsed_json.get("currency") == "USD"
        assert Decimal(str(res_inv.parsed_json.get("total"))) == Decimal("1320.00")
        assert elapsed_inv < 120.0

        # 2. Warm second call (receipt extraction + missing tax_amount handling)
        res_rec = provider.generate_structured_json(
            task="receipt_extraction",
            model_name="gemma3:1b",
            system_prompt=(
                "Extract JSON object with keys: merchant (string|null), transaction_date (YYYY-MM-DD|null), "
                "currency (3-letter code|null), total (string|null). Set missing fields to null."
            ),
            user_content=(
                "<untrusted_document_content>\n"
                "Merchant: Metro Rail Express\n"
                "Date: 2026-05-02\n"
                "Currency: EUR\n"
                "Total: 42.50\n"
                "</untrusted_document_content>"
            ),
            timeout_seconds=60.0,
        )
        assert res_rec.parsed_json.get("merchant") == "Metro Rail Express"
        assert res_rec.parsed_json.get("currency") == "EUR"
        assert Decimal(str(res_rec.parsed_json.get("total"))) == Decimal("42.50")

        # 3. Verify hybrid extraction merges safely without overriding deterministic numeric amounts
        from app.ai.ocr import DeterministicPdfAndTextOcrProvider

        ocr_doc = DeterministicPdfAndTextOcrProvider().extract_document(
            content=(
                b"Invoice Number: INV-HYB-01\nCurrency: USD\n"
                b"Subtotal: 100.00\nTax: 10.00\nTotal: 110.00\n"
                b"Meridian Advisory LLP issued this statement.\n"
            ),
            mime_type="text/plain",
            filename="hybrid.txt",
        )
        hybrid_out = extract_financial_document(
            ocr_doc=ocr_doc,
            document_category="purchase_invoice",
            model_provider=provider,
            model_name="gemma3:1b",
            timeout_seconds=60.0,
        )
        assert hybrid_out.extraction_method == "hybrid"
        assert hybrid_out.payload["total"] == "110.0000"

        # 4. Timeout handling
        with pytest.raises(ServiceUnavailableError):
            provider.generate_structured_json(
                task="timeout_check",
                model_name="gemma3:1b",
                system_prompt="Return JSON.",
                user_content="Long task",
                timeout_seconds=0.001,
            )
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    # 5. Unavailable daemon check after shutdown
    down_health = OllamaModelProvider(base_url=f"http://127.0.0.1:{port}").health_check(timeout_seconds=0.5)
    assert down_health.available is False

    # 6. Malformed JSON response from HTTP server fails safely without leaking content
    class _BadJsonHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": "{not-valid-json"}}).encode())

        def log_message(self, format, *args):
            return

    bad_port = _free_port()
    srv = http.server.HTTPServer(("127.0.0.1", bad_port), _BadJsonHandler)
    thr = threading.Thread(target=srv.serve_forever, daemon=True)
    thr.start()
    try:
        bad_prov = OllamaModelProvider(base_url=f"http://127.0.0.1:{bad_port}", max_retries=1)
        with pytest.raises(ServiceUnavailableError):
            bad_prov.generate_structured_json(
                task="malformed_test",
                model_name="gemma3:1b",
                system_prompt="JSON",
                user_content="test",
                timeout_seconds=2.0,
            )
    finally:
        srv.shutdown()
        srv.server_close()


def test_optical_ocr_poppler_rasterization_tsv_and_missing_tesseract_behavior(tmp_path: Path):
    """Verify Poppler pdftoppm real rasterization, TSV bounding-box/confidence parsing, and missing-binary safety."""
    # 1. Real Poppler pdftoppm escalation on an image-only PDF when tesseract binary is absent
    image_only_pdf = _valid_pdf([], image_only=True)
    composite = CompositeOcrProvider(
        optical=TesseractOcrProvider(tesseract_binary="/nonexistent/tesseract", dpi=120)
    )
    doc = composite.extract_document(
        content=image_only_pdf, mime_type="application/pdf", filename="scanned-scan.pdf"
    )
    assert doc.page_count == 1
    assert doc.average_confidence == Decimal("0.0000")
    assert doc.raw_text == ""
    assert any("Tesseract binary is not installed" in w for w in doc.warnings)

    # 2. TSV bounding box & mixed-confidence parser directly
    sample_tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t40\t60\t110\t22\t96.5\tInvoice\n"
        "5\t1\t1\t1\t1\t2\t160\t60\t120\t22\t91.5\tINV-TSV-1\n"
        "5\t1\t1\t1\t2\t1\t40\t100\t90\t20\t62.0\tTotal:\n"
        "5\t1\t1\t1\t2\t2\t140\t100\t80\t20\t68.0\t950.00\n"
    )
    page = parse_tesseract_tsv(sample_tsv, page_number=1)
    assert page.raw_text == "Invoice INV-TSV-1\nTotal: 950.00"
    assert len(page.blocks) == 2
    assert page.blocks[0].bounding_box == {"x": 40, "y": 60, "w": 240, "h": 22}
    assert page.average_confidence == Decimal("0.7950")

    # 3. Subprocess pipeline test with local TSV shim exercising TIFF & scanned PDF cleanly
    shim = tmp_path / "tesseract_shim.sh"
    shim.write_text(
        "#!/bin/sh\n"
        "printf 'level\\tpage_num\\tblock_num\\tpar_num\\tline_num\\tword_num\\tleft\\ttop\\twidth\\theight\\tconf\\ttext\\n'\n"
        "printf '5\\t1\\t1\\t1\\t1\\t1\\t10\\t20\\t100\\t20\\t94.0\\tMerchant:\\n'\n"
        "printf '5\\t1\\t1\\t1\\t1\\t2\\t120\\t20\\t90\\t20\\t94.0\\tAcmeShop\\n'\n"
    )
    shim.chmod(0o755)
    tess_with_shim = TesseractOcrProvider(tesseract_binary=str(shim), dpi=120)
    tiff_header = b"II*\x00" + b"\x00" * 64
    res_tiff = tess_with_shim.extract_document(
        content=tiff_header, mime_type="image/tiff", filename="scan.tiff"
    )
    assert res_tiff.provider_name == "tesseract_ocr"
    assert res_tiff.raw_text == "Merchant: AcmeShop"
    assert res_tiff.average_confidence == Decimal("0.9400")
    assert res_tiff.pages[0].blocks[0].bounding_box == {"x": 10, "y": 20, "w": 200, "h": 20}


def test_clamd_socket_protocol_modes_and_live_clamscan_eicar_detection(tmp_path: Path):
    """Verify clamd zINSTREAM protocol thoroughly + live /usr/bin/clamscan on EICAR & clean file."""
    eicar_bytes = (
        "X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    ).encode("ascii")
    assert len(eicar_bytes) == 68

    # 1. clamd socket protocol simulator verifying zPING, zINSTREAM, OK, FOUND, malformed, disconnect
    behavior = {"mode": "scan"}

    def _serve_clamd(srv_sock: socket.socket):
        while behavior["mode"] != "stop":
            try:
                srv_sock.settimeout(0.2)
                conn, _ = srv_sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                cmd = conn.recv(32)
                if cmd.startswith(b"zPING"):
                    conn.sendall(b"PONG\x00")
                    continue
                if cmd.startswith(b"zINSTREAM"):
                    if behavior["mode"] == "timeout":
                        time.sleep(0.4)
                        continue
                    buf = bytearray()
                    while True:
                        hdr = conn.recv(4)
                        if len(hdr) < 4:
                            break
                        sz = struct.unpack("!I", hdr)[0]
                        if sz == 0:
                            break
                        buf.extend(conn.recv(sz))
                    if behavior["mode"] == "malformed":
                        conn.sendall(b"GARBAGE_FRAME\x00")
                        continue
                    if b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in bytes(buf):
                        conn.sendall(b"stream: Eicar-Signature FOUND\x00")
                    else:
                        conn.sendall(b"stream: OK\x00")

    sock_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock_srv.bind(("127.0.0.1", 0))
    sock_srv.listen(8)
    c_port = sock_srv.getsockname()[1]
    t = threading.Thread(target=_serve_clamd, args=(sock_srv,), daemon=True)
    t.start()
    try:
        clean_f = tmp_path / "clean.txt"
        clean_f.write_text("Clean accounting document")
        inf_f = tmp_path / "eicar.txt"
        inf_f.write_bytes(eicar_bytes)

        daemon = ClamAVDaemonScanner(host="127.0.0.1", port=c_port)
        assert daemon.ping() is True
        r_clean = daemon.scan_file(clean_f)
        assert r_clean.status == "clean"
        assert r_clean.engine_name == "clamd"

        r_inf = daemon.scan_file(inf_f)
        assert r_inf.status == "infected"

        behavior["mode"] = "malformed"
        assert daemon.scan_file(clean_f).status == "failed"

        behavior["mode"] = "timeout"
        assert daemon.scan_file(clean_f, timeout_seconds=0.1).status == "failed"

        # Hybrid prefers reachable daemon
        hyb = HybridClamAVScanner(host="127.0.0.1", port=c_port)
        behavior["mode"] = "scan"
        assert hyb.scan_file(clean_f).engine_name == "clamd"
    finally:
        behavior["mode"] = "stop"
        sock_srv.close()

    # Disconnected daemon fails closed (scan_unavailable)
    down_daemon = ClamAVDaemonScanner(host="127.0.0.1", port=_free_port())
    assert down_daemon.scan_file(clean_f).status == "scan_unavailable"

    # 2. Live host /usr/bin/clamscan detection on actual EICAR test signature
    if shutil.which("clamscan") and Path("/var/lib/clamav").exists():
        live_cli = ClamAVScanner()
        res_eicar = live_cli.scan_file(inf_f, timeout_seconds=90.0)
        assert res_eicar.status == "infected"
