"""Deterministic-first & configurable fuzzy reconciliation candidate matcher."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Sequence

from app.db.models.accounting import LedgerEntry, Transaction


@dataclass(frozen=True)
class CandidateMatchSuggestion:
    """Advisory scored reconciliation candidate with explicit component evidence."""

    source_transaction_id: uuid.UUID
    ledger_entry_id: uuid.UUID
    match_kind: str  # deterministic_exact | fuzzy_candidate
    total_score: Decimal
    score_components: dict[str, str]
    rationale: str


def _description_similarity(a: str, b: str) -> Decimal:
    ta = set(a.lower().split())
    tb = set(b.lower().split())
    if ta and tb:
        jaccard = len(ta & tb) / len(ta | tb)
    else:
        jaccard = 0.0
    seq = SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()
    combined = (0.5 * jaccard) + (0.5 * seq)
    return Decimal(f"{combined:.4f}")


def generate_reconciliation_candidates(
    *,
    transactions: Sequence[Transaction],
    ledger_entries: Sequence[LedgerEntry],
    fuzzy_enabled: bool = True,
    fuzzy_threshold: float = 0.72,
    max_date_lag_days: int = 5,
) -> tuple[list[CandidateMatchSuggestion], list[uuid.UUID]]:
    """Pair transactions against ledger entries deterministically first, then via fuzzy candidates.

    Strictly non-mutating: returns advisory suggestions and unmatched transaction IDs only.
    """
    suggestions: list[CandidateMatchSuggestion] = []
    matched_tx_ids: set[uuid.UUID] = set()
    used_ledger_ids: set[uuid.UUID] = set()

    # Pass 1: Deterministic exact reference + exact Decimal amount + currency + date window
    for tx in transactions:
        for le in ledger_entries:
            if le.id in used_ledger_ids or tx.currency != le.currency:
                continue
            le_amt = le.debit_amount if tx.direction == "debit" else le.credit_amount
            if le_amt != tx.amount:
                continue
            day_diff = abs((tx.transaction_date - le.entry_date).days)
            ref_exact = (
                tx.external_transaction_ref.strip().lower() in le.journal_batch_ref.strip().lower()
                or le.transaction_id == tx.id
            )
            if ref_exact and day_diff <= max_date_lag_days:
                suggestions.append(
                    CandidateMatchSuggestion(
                        source_transaction_id=tx.id,
                        ledger_entry_id=le.id,
                        match_kind="deterministic_exact",
                        total_score=Decimal("1.0000"),
                        score_components={
                            "amount_score": "1.0000",
                            "currency_score": "1.0000",
                            "reference_score": "1.0000",
                            "date_score": "1.0000",
                            "day_difference": str(day_diff),
                        },
                        rationale=(
                            f"Exact {tx.currency} {tx.amount} amount, exact reference/FK alignment, "
                            f"and {day_diff}-day date delta"
                        ),
                    )
                )
                matched_tx_ids.add(tx.id)
                used_ledger_ids.add(le.id)
                break

    # Pass 2: Configurable fuzzy candidate scoring on remaining unmatched items
    if fuzzy_enabled:
        for tx in transactions:
            if tx.id in matched_tx_ids:
                continue
            best: CandidateMatchSuggestion | None = None
            for le in ledger_entries:
                if le.id in used_ledger_ids or tx.currency != le.currency:
                    continue
                le_amt = le.debit_amount if tx.direction == "debit" else le.credit_amount
                if le_amt <= Decimal("0"):
                    continue
                amt_diff = abs(tx.amount - le_amt)
                amt_ratio = max(Decimal("0"), Decimal("1") - (amt_diff / max(tx.amount, le_amt)))
                day_diff = abs((tx.transaction_date - le.entry_date).days)
                date_score = (
                    max(Decimal("0"), Decimal("1") - (Decimal(day_diff) / Decimal(max(1, max_date_lag_days * 2))))
                )
                desc_score = _description_similarity(tx.description, le.journal_batch_ref)
                weighted = (
                    (amt_ratio * Decimal("0.55"))
                    + (date_score * Decimal("0.25"))
                    + (desc_score * Decimal("0.20"))
                ).quantize(Decimal("0.0001"))

                if float(weighted) >= fuzzy_threshold:
                    cand = CandidateMatchSuggestion(
                        source_transaction_id=tx.id,
                        ledger_entry_id=le.id,
                        match_kind="fuzzy_candidate",
                        total_score=weighted,
                        score_components={
                            "amount_score": f"{amt_ratio:.4f}",
                            "currency_score": "1.0000",
                            "date_score": f"{date_score:.4f}",
                            "description_score": f"{desc_score:.4f}",
                            "day_difference": str(day_diff),
                        },
                        rationale=(
                            f"Fuzzy candidate match ({weighted}): amount_ratio={amt_ratio:.4f}, "
                            f"date_delta={day_diff}d, token_similarity={desc_score:.4f}"
                        ),
                    )
                    if best is None or cand.total_score > best.total_score:
                        best = cand
            if best is not None:
                suggestions.append(best)
                matched_tx_ids.add(tx.id)
                used_ledger_ids.add(best.ledger_entry_id)

    unmatched = [tx.id for tx in transactions if tx.id not in matched_tx_ids]
    suggestions.sort(key=lambda s: s.total_score, reverse=True)
    return suggestions, unmatched
