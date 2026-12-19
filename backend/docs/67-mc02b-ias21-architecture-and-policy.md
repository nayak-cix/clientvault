# MC-02B — IAS 21 Functional-Currency Accounting Architecture & Approved Policy Register

> **Document Status**: MC-02B Phases 1–10 Implemented (`D1–D10` with mandatory amendments; Alembic head `20261219_0014`). Pending independent professional accounting-domain audit prior to any blanket IAS 21 compliance claim. See [68-mc02b-ias21-api-and-verification.md](68-mc02b-ias21-api-and-verification.md) for APIs, migrations, and verification evidence.
> **Scope Boundary**: Addresses `FX-AUD-004` only. Does not include Roadmap Phase 6, Stage B, or unrelated MC-02C findings (`FX-AUD-005..015`).

## 1. Three-Tier Currency Model

- **Transaction Currency**: Original ISO-4217 currency of source documents, invoices, bank feeds, or contracts. Always preserved alongside original amount.
- **Functional Currency (`clients.functional_currency`)**: Primary economic environment currency of each managed accounting entity (IAS 21.9–14). Immutable via MC-01E once transactions, ledger entries, journals, or FX snapshots exist.
- **Presentation Currency (default `firms.base_currency`)**: Reporting currency used for non-mutating financial statement translation (IAS 21.38). Overridable per translation run. Multi-entity consolidation requires an explicit caller-selected client set and per-entity `ClientAccessGrant` ABAC.

## 2. Approved Design Decisions (D1–D10)

| ID | Topic | Approved Policy / Amendment |
|---|---|---|
| D1 | Legacy single-sided posting | Preserve deprecated legacy single-sided posting with explicit audit marking (`is_legacy_single_sided=true`) and policy disablement (`allow_legacy_single_sided_posting`). No automatic suspense offsets. |
| D2 | Entity vs. firm currency roles | Preserve `clients.functional_currency` and `firms.base_currency` as default presentation currency. Consolidation requires explicit entity selection and per-entity `ClientAccessGrant` ABAC. |
| D3 | Existing CoA classification | Backfill existing `chart_of_accounts` rows as `'unclassified'`. Block automated revaluation until explicitly classified by an authorized user. |
| D4 | Period-end revaluation reversal | Default `revaluation_reversal_policy = 'no_reversal_cumulative'`; support `'auto_reverse_next_period'` with correct settlement-basis derecognition and reversal integrity. |
| D5 | Unrealized FX P&L vs. OCI | Default monetary FX differences to P&L (IAS 21.28). Restrict OCI to validated IAS 21 qualifying cases (IAS 21.30 non-monetary OCI items, IAS 21.32 net investments, IAS 21.39(c) consolidation/translation CTA). |
| D6 | Rate selection & staleness SLAs | Initial policy defaults: `spot_rate_max_age_hours = 72`, `closing_rate_max_age_hours = 24`. Permit governed inverse rates (`allow_inverse_rates = true`); prohibit silent multi-hop triangulation. |
| D7 | Cross-currency GL posting | Permit foreign-currency transactions to post into functional-currency GL accounts after validated conversion. Preserve strict currency matching for foreign-currency bank/subledger accounts. |
| D8 | Multi-line rounding residual | Explicit audited `fx_rounding_variance` lines using `ROUND_HALF_UP` (configurable `ROUND_HALF_EVEN`). Enforce **both** mathematical line-count cap (`line_count * minor_unit`) **and** configurable absolute residual cap (`max_rounding_residual_abs`). Reject excessive residuals. |
| D9 | Period-close revaluation gate | Default `require_revaluation_before_close = false` for migration compatibility; enforce hard gate when enabled and audit all policy changes. |
| D10 | Approval & SoD controls | Default `auto_post_requires_approval = true`. Enforce maker-checker separation via immutable journal-level `requires_approval` flag and PostgreSQL `CHECK` constraints (`approved_by_membership_id <> created_by_membership_id`). |

## 3. Compliance Boundary

Passing automated tests does **not** by itself establish IAS 21 compliance. Professional accounting validation is required for entity functional-currency determination (IAS 21.9–14), monetary/non-monetary classification of edge accounts, qualifying net-investment designations (IAS 21.32), fair-value measurement dates (IAS 21.23(c)), permitted average-rate volatility checks (IAS 21.40), and hyperinflationary economies requiring IAS 29 restatement (IAS 21.42–43).
