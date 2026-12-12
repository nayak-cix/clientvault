# ClientVault Phase 4 — API Reference (`/api/v1`)

All Phase 4 endpoints inherit Phase 2 `ApiEnvelope[T]`, `PaginatedResponse[T]`, `ErrorResponse`, strict query parameter allowlists, request correlation IDs, and Phase 3 cookie + `X-CSRF-Token` session authentication.

## Client Management (`/api/v1/clients`)

| Method | Path | Purpose | Status Codes |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/clients` | Create client (`Idempotency-Key` optional) | `201`, `200` (replay), `403`, `409`, `422` |
| `GET` | `/api/v1/clients` | List firm clients (`status`, `search`, `page`, `page_size`, `sort_by`, `sort_order`) | `200`, `403`, `422` |
| `GET` | `/api/v1/clients/{client_id}` | Retrieve firm client | `200`, `403`, `404` |
| `PATCH` | `/api/v1/clients/{client_id}` | Update non-archived client metadata | `200`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/clients/{client_id}/archive` | Soft-archive client (`status='archived'`) | `200`, `403`, `404`, `409` |
| `GET` | `/api/v1/clients/{client_id}/status` | Operational close/exception/reconciliation counts | `200`, `403`, `404` |

## Financial Period Management (`/api/v1/periods`)

| Method | Path | Purpose | Status Codes |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/periods` | Create period (`Idempotency-Key` optional; overlap checked) | `201`, `200` (replay), `403`, `404`, `409`, `422` |
| `GET` | `/api/v1/periods` | List periods (`client_id`, `close_status`, pagination, sort) | `200`, `403`, `422` |
| `GET` | `/api/v1/periods/{period_id}` | Retrieve accounting period | `200`, `403`, `404` |
| `PATCH` | `/api/v1/periods/{period_id}` | Update open/reopened period metadata (`version` optimistic lock) | `200`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/periods/{period_id}/close` | Close period (`close:signoff` required, `version` lock) | `200`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/periods/{period_id}/reopen` | Reopen closed period with mandatory `reopened_reason` | `200`, `403`, `404`, `409`, `422` |

## Accounts & Transactions (`/api/v1/accounts/*`, `/api/v1/transactions`)

| Method | Path | Purpose | Status Codes |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/accounts/chart-of-accounts` | Register GL chart-of-accounts entry | `201`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/accounts/financial-accounts` | Register financial account mapped to client GL account | `201`, `403`, `404`, `422` |
| `POST` | `/api/v1/transactions` | Register transaction with required `idempotency_key` | `201`, `200` (replay), `403`, `409`, `422` |
| `GET` | `/api/v1/transactions` | List/filter (`client_id`, `period_id`, `financial_account_id`, `status`, `direction`) | `200`, `403`, `422` |
| `GET` | `/api/v1/transactions/{transaction_id}` | Retrieve single transaction | `200`, `403`, `404` |
| `PATCH` | `/api/v1/transactions/{transaction_id}` | Update draft (`'imported'`) transaction fields | `200`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/transactions/{transaction_id}/post` | Post transaction (`adjustments:approve`) and optionally book `LedgerEntry` | `200`, `403`, `404`, `409`, `422` |

## Documents & Evidence (`/api/v1/documents`)

| Method | Path | Purpose | Status Codes |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/documents` | Register validated document metadata (`Idempotency-Key` optional) | `201`, `200` (replay), `403`, `409`, `422` |
| `GET` | `/api/v1/documents` | List sanitized document metadata | `200`, `403`, `422` |
| `GET` | `/api/v1/documents/{document_id}` | Retrieve sanitized document metadata (no `storage_key` / KMS key ID) | `200`, `403`, `404` |
| `POST` | `/api/v1/documents/evidence-links` | Attach document to transaction, exception, or reconciliation match | `201`, `403`, `404`, `422` |

## Exception Management (`/api/v1/exceptions`)

| Method | Path | Purpose | Status Codes |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/exceptions` | Create exception (`Idempotency-Key` optional) | `201`, `200` (replay), `403`, `409`, `422` |
| `GET` | `/api/v1/exceptions` | List/filter (`client_id`, `period_id`, `severity`, `classification`, `status`) | `200`, `403`, `422` |
| `GET` | `/api/v1/exceptions/{exception_id}` | Retrieve single exception | `200`, `403`, `404` |
| `PATCH` | `/api/v1/exceptions/{exception_id}` | Update non-terminal exception metadata (`version` lock) | `200`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/exceptions/{exception_id}/assign` | Assign or unassign active firm member (`version` lock) | `200`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/exceptions/{exception_id}/transition` | Execute controlled status transition (`version` lock) | `200`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/exceptions/{exception_id}/notes` | Append comment to exception timeline | `201`, `403`, `404`, `422` |
| `GET` | `/api/v1/exceptions/{exception_id}/activity` | Retrieve sorted assignment, comment, evidence, and audit timeline | `200`, `403`, `404` |

## Reconciliation Foundation (`/api/v1/reconciliations`)

| Method | Path | Purpose | Status Codes |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/reconciliations/runs` | Create idempotent reconciliation run | `201`, `200` (replay), `403`, `409`, `422` |
| `GET` | `/api/v1/reconciliations/runs` | List runs (`client_id`, `period_id`, `run_status`) | `200`, `403`, `422` |
| `GET` | `/api/v1/reconciliations/runs/{run_id}` | Retrieve single run | `200`, `403`, `404` |
| `POST` | `/api/v1/reconciliations/runs/{run_id}/status` | Transition run status (`version` lock) | `200`, `403`, `404`, `409`, `422` |
| `POST` | `/api/v1/reconciliations/runs/{run_id}/matches` | Record match/discrepancy row; matched transitions `posted -> reconciled` | `201`, `403`, `404`, `409`, `422` |
| `GET` | `/api/v1/reconciliations/runs/{run_id}/matches` | List recorded matches for a run | `200`, `403`, `404` |
