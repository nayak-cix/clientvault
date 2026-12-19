"""MC-01G tests: Multi-currency trace redaction and Decimal per-currency anomaly detection."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from app.observability.tracing import sanitize_trace_payload, sanitize_trace_string
from app.services.ai_intelligence_service import detect_unusual_amounts_by_currency


@dataclass
class _StubTx:
    id: uuid.UUID
    currency: str | None
    amount: object


def test_trace_redaction_covers_global_currencies_and_symbols() -> None:
    samples = [
        "Invoice settled for INR 4,82,600.00 on GL 1010",
        "Remittance advice ₹ 86,250 matched",
        "Tokyo settlement ¥125,000 completed",
        "Wire batch 125000 JPY released",
        "Kuwaiti dinar transfer KWD 30.754 and 45.125 KWD verified",
        "Cross-border $12,500.00 / €8,200.50 / £4,100.00 / CHF 950.00",
    ]
    for s in samples:
        out = sanitize_trace_string(s)
        assert "4,82,600" not in out
        assert "86,250" not in out
        assert "125,000" not in out
        assert "125000" not in out
        assert "30.754" not in out
        assert "45.125" not in out
        assert "12,500.00" not in out
        assert "8,200.50" not in out
        assert "4,100.00" not in out
        assert "950.00" not in out
        assert "[REDACTED]" in out

    # Structured payload preserves safe operational telemetry counts while redacting sensitive money
    payload = sanitize_trace_payload(
        {
            "prompt_tokens": 350,
            "completion_tokens": 120,
            "summary": "Prepared for 45.125 KWD review in 18 ms",
            "raw_amount": Decimal("1234.56"),
            "metric_ratio": Decimal("0.75"),
        }
    )
    assert payload["prompt_tokens"] == 350
    assert payload["completion_tokens"] == 120
    assert "45.125" not in payload["summary"]
    assert "18 ms" in payload["summary"]
    assert payload["raw_amount"] == "[REDACTED]"
    assert payload["metric_ratio"] == "[REDACTED_DECIMAL]"


def test_decimal_per_currency_anomaly_detection_isolates_currencies_and_handles_malformed() -> None:
    # 1. Mixed currencies without outliers: USD (~100) vs JPY (~150000) MUST NOT cross-contaminate!
    normal_usd = [_StubTx(uuid.uuid4(), "USD", Decimal("100.00")) for _ in range(4)] + [
        _StubTx(uuid.uuid4(), "USD", Decimal("104.00")),
        _StubTx(uuid.uuid4(), "USD", Decimal("102.00")),
    ]
    normal_jpy = [_StubTx(uuid.uuid4(), "JPY", Decimal("150000")) for _ in range(4)] + [
        _StubTx(uuid.uuid4(), "JPY", Decimal("151000")),
        _StubTx(uuid.uuid4(), "JPY", Decimal("152000")),
    ]
    assert detect_unusual_amounts_by_currency(normal_usd + normal_jpy) == []

    # 2. Outlier inside KWD cohort detected with pure Decimal math & exact 3dp threshold
    kwd_cluster = [_StubTx(uuid.uuid4(), "KWD", Decimal("30.000")) for _ in range(9)]
    kwd_outlier = _StubTx(uuid.uuid4(), "KWD", Decimal("195.555"))
    # Include malformed / unsupported rows that must be ignored cleanly
    malformed = [
        _StubTx(uuid.uuid4(), None, Decimal("999999")),
        _StubTx(uuid.uuid4(), "XXX", Decimal("999999")),
        _StubTx(uuid.uuid4(), "USD", "not-a-number"),
        _StubTx(uuid.uuid4(), "USD", Decimal("NaN")),
    ]
    findings = detect_unusual_amounts_by_currency(
        normal_jpy + kwd_cluster + [kwd_outlier] + malformed
    )
    assert len(findings) == 1
    assert findings[0]["entity_id"] == str(kwd_outlier.id)
    assert findings[0]["currency"] == "KWD"
    assert "KWD 195.555" in findings[0]["explanation"]
