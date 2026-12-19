# ClientVault — IAS 21 Professional Accounting Validation & Sign-Off Package

> **Gate Status**: **PENDING EXTERNAL SIGN-OFF**  
> **Notice**: Automated test suites verify deterministic software behavior and database invariants only. **No qualified accounting professional, chartered accountant, or external auditor has reviewed or signed off this package yet.** Do not cite this document as formal IAS 21 compliance certification.  
> **Alembic Head**: `20261219_0014`  
> **Policy Baseline**: Approved D1–D10 design register ([67-mc02b-ias21-architecture-and-policy.md](67-mc02b-ias21-architecture-and-policy.md))

---

## 1. Functional-Currency Determination Policies (IAS 21.9–14, 35–37)

- **Implemented Control**: Each client entity persists an explicit ISO-4217 `clients.functional_currency`. Firm default presentation currency lives on `firms.base_currency`. Mutation of `functional_currency` is hard-blocked (`ClientService` + `get_currency_governance_snapshot`) once transactions, journals, ledger entries, or FX snapshots exist.
- **Professional Review Required**:
  - Confirm primary and secondary economic-environment indicators for every onboarded entity (sales currency, regulatory currency, operating cost/financing currency).
  - Confirm prospective-only operational procedure if an entity legitimately changes functional currency (IAS 21.35–37).

## 2. Monetary vs. Non-Monetary Account Classifications (IAS 21.16)

- **Implemented Control**: `chart_of_accounts.monetary_classification` defaults to `'unclassified'` for all legacy/migrated accounts (`D3`). Automated period-end revaluation is hard-blocked whenever any foreign-currency open account remains `'unclassified'`. Only authorized roles (`fx:policy_manage`) may classify accounts as `'monetary'` or `'non_monetary'`. Non-monetary accounts are blocked from FX monetary settlement (`IAS21-AUD-003`).
- **Professional Review Required**:
  - Sign off classification of judgmental accounts: refundable deposits, contract assets/liabilities, deferred revenue/advances, prepaid expenses, deferred tax assets/liabilities, lease liabilities, and equity instruments.

## 3. Initial Recognition & Historical FX Rates (IAS 21.20–22)

- **Implemented Control**: Foreign-currency recognition preserves original currency, original amount, functional-currency debit/credit amounts (`NUMERIC(18,4)`), transaction-date spot rate, rate ID, source, effective timestamp, and conversion direction (`direct`/`inverse`). `fx_rates` validates currency pair alignment on draft journals (`IAS21-AUD-008`), enforces `72h` spot / `24h` closing staleness SLAs (`D6`), rejects conflicting reciprocal quotes (`409` if `abs(direct * inverse - 1) > 0.01`, `FX-AUD-005`), and prohibits silent multi-hop triangulation (`MC-01-08`).
- **Professional Review Required**:
  - Confirm approved authoritative FX market-data source(s) per jurisdiction and acceptable staleness tolerances for weekends/holidays.
  - Confirm fair-value measurement date rules for non-monetary items carried at fair value (IAS 21.23(c), 30).

## 4. Period-End Remeasurement / Revaluation (IAS 21.23(a))

- **Implemented Control**: `FxRevaluationService` identifies open monetary balances, applies governed closing rates, records immutable `fx_revaluation_runs` and `fx_revaluation_lines`, enforces single active draft/pending run per `(client_id, period_id)` (`IAS21-AUD-005`), blocks out-of-order `valuation_date` (`IAS21-AUD-004`), enforces idempotency and closed-period locking, respects `require_revaluation_before_close` (`D9`, default `false`), and enforces maker-checker SoD (`D10`).
- **Professional Review Required**:
  - Verify period-end cut-off convention for closing rates (spot at balance-sheet date vs. prior business day when markets are closed).
  - Confirm whether `require_revaluation_before_close` should be enabled globally (`true`) for production entities.

## 5. Realized / Unrealized FX Treatment, Reversals & Settlements (IAS 21.28)

- **Implemented Control**:
  - Supports both `'no_reversal_cumulative'` (default `D4`) and `'auto_reverse_next_period'` reversal workflows with partial unique reversal index `uq_fxrev_posted_reversal_je`.
  - `FxSettlementService` links settlements directly to origin ledger entries via immutable `settlement_allocations`, handles partial/multiple settlements, prevents over-allocation under advisory locking (`[201, 409]` concurrent race test), excludes reversed settlement journals (`IAS21-AUD-002`), blocks reversing origin journals while active settlements exist (`IAS21-AUD-009`), and pro-rates cumulative revaluation deltas per distinct posted `valuation_date` using exact posted open exposure (`IAS21-AUD-001`).
  - Rounding residuals use explicit audited `fx_rounding_variance` lines capped by **both** line-count cap and `max_rounding_residual_abs` (`D8`).
- **Professional Review Required**:
  - Confirm firm-standard policy choice between `no_reversal_cumulative` and `auto_reverse_next_period` for statutory reporting and tax-basis reconciliation.
  - Validate GL account mapping for unrealized vs. realized FX gains/losses and rounding variance materiality thresholds (`max_rounding_residual_abs`).

## 6. P&L vs. OCI Treatment (IAS 21.28, 30, 32, 39(c))

- **Implemented Control**: Monetary FX differences default to P&L (`D5`). OCI posting is restricted to validated qualifying cases: `is_net_investment_item=true` (`IAS 21.32`) and presentation/consolidation CTA (`IAS 21.39(c)`).
- **Professional Review Required**:
  - Validate legal documentation and designation criteria for any balance flagged `is_net_investment_item=true`.

## 7. Presentation Translation & Consolidation Limitations (IAS 21.38–43)

- **Implemented Control**: `PresentationTranslationService` translates non-mutating reporting snapshots: assets/liabilities at closing rate, equity at historical `entry_date` spot rate for `(func_cur -> pres_cur)` (`IAS21-AUD-007` intentional safety rule avoiding misuse of `(tx_ccy -> func_cur)` recognition FKs), and income/expense at either `transaction_date` spot (effective rate preserved at 12dp, `IAS21-AUD-006`) or `period_average`. Multi-entity consolidation requires explicit entity selection and per-entity `ClientAccessGrant` ABAC. Hyperinflationary economies are hard-blocked when `hyperinflation_flag=true` (`IAS 21.42–43`).
- **Known Out-of-Scope Limitations Requiring Manual Accounting Process**:
  1. Intercompany eliminations (balances, transactions, unrealized profit).
  2. Non-controlling interest (NCI) attribution of CTA.
  3. IAS 29 hyperinflationary restatement prior to translation.
  4. Goodwill & fair-value acquisition adjustments at closing rates (IAS 21.47).
  5. Automated recycling of cumulative CTA on disposal of a foreign operation (IAS 21.48).

## 8. Supporting Software Verification Evidence

- `backend/tests/test_mc02b_phase2_functional_gl.py` — Functional GL schema, `FORCE RLS`, deferred balance triggers, immutable `requires_approval`, DB SoD, CoA classification, FX policy, `ExceptionRecord.impact_amount` fix.
- `backend/tests/test_mc02b_phases3_to_7_ias21.py` — End-to-end Phases 3–7 lifecycle, D1–D10 controls, dual rounding caps, hyperinflation block, `auto_reverse_next_period`, net-investment OCI, concurrent settlement race, supersession, consolidation ABAC.
- `backend/tests/test_workstreams_a_to_d_hardening.py` — `IAS21-AUD-001..009`, `DEF-004` legacy ABAC, reciprocal quote `409` conflict, `reconciliation_run` snapshot determinism, security headers.
- Exact final test run counts are recorded in [70-final-production-acceptance.md](70-final-production-acceptance.md).

---

## 9. Formal Sign-Off Block (Uncompleted — External Action Required)

| Role | Name & Credentials | Scope | Decision | Date | Signature |
|---|---|---|---|---|---|
| Engagement Partner / CPA / CA | *Pending Assignment* | Functional currency, CoA classification, P&L/OCI, D1–D10 policies | **PENDING EXTERNAL SIGN-OFF** | — | — |
| External Statutory Auditor (if applicable) | *Pending Assignment* | IAS 21 compliance, CTA, consolidation limitations | **PENDING EXTERNAL SIGN-OFF** | — | — |
