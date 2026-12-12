# ClientVault Phase 4 — Authorization Matrix

Phase 4 maps every domain operation strictly onto the 14 seeded Phase 1 permissions and 5 seeded system roles (`firm_admin`, `partner_approver`, `senior_accountant`, `staff_preparer`, `read_only_auditor`) without altering IAM permission count invariants. Enforcement runs at both FastAPI router dependencies (`require_permission` / `require_any_permission`) and service-method entry points (`AuthorizationService.authorize` / `authorize_any`).

## Seeded Role Permission Mapping (Reference)

- `firm_admin`: All 14 permissions
- `partner_approver`: `exceptions:*`, `reconciliation:*`, `documents:*`, `adjustments:approve`, `close:signoff`, `audit:read`
- `senior_accountant`: `exceptions:{read,investigate,assign,review}`, `reconciliation:{read,run}`, `documents:{read,upload}`, `audit:read`
- `staff_preparer`: `exceptions:{read,investigate}`, `reconciliation:read`, `documents:{read,upload}`
- `read_only_auditor`: `exceptions:read`, `reconciliation:read`, `documents:read`, `audit:read`

## Domain Operation Matrix

| Operation | Required Permission(s) | Firm Admin | Partner / Manager | Senior Accountant | Staff Preparer | Read-Only Auditor |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Create / Update client | `users:manage` OR `close:signoff` | Yes | Yes | No | No | No |
| Archive client | `users:manage` OR `retention:manage` | Yes | No | No | No | No |
| List / Get / Status client | `reconciliation:read` | Yes | Yes | Yes | Yes | Yes |
| Create / Update accounting period | `reconciliation:run` | Yes | Yes | Yes | No | No |
| List / Get accounting periods | `reconciliation:read` | Yes | Yes | Yes | Yes | Yes |
| Close / Reopen accounting period | `close:signoff` | Yes | Yes | No | No | No |
| Create CoA / Financial account | `reconciliation:run` | Yes | Yes | Yes | No | No |
| Ingest / Update draft transaction | `documents:upload` OR `reconciliation:run` | Yes | Yes | Yes | Yes | No |
| List / Get transactions | `reconciliation:read` | Yes | Yes | Yes | Yes | Yes |
| Post transaction / Book ledger entry | `adjustments:approve` | Yes | Yes | No | No | No |
| Register document / Attach evidence | `documents:upload` | Yes | Yes | Yes | Yes | No |
| List / Get document metadata | `documents:read` | Yes | Yes | Yes | Yes | Yes |
| Create / Edit / Add note exception | `exceptions:investigate` | Yes | Yes | Yes | Yes | No |
| List / Get / Activity exception | `exceptions:read` | Yes | Yes | Yes | Yes | Yes |
| Assign / Reassign exception | `exceptions:assign` | Yes | Yes | Yes | No | No |
| Transition exception -> `reviewed` | `exceptions:review` | Yes | Yes | Yes | No | No |
| Transition exception -> `approved` / `resolved` / `dismissed` | `exceptions:approve` | Yes | Yes | No | No | No |
| Create / Status / Match reconciliation | `reconciliation:run` | Yes | Yes | Yes | No | No |
| List / Get reconciliation runs & matches | `reconciliation:read` | Yes | Yes | Yes | Yes | Yes |

Every request additionally requires a verified active `User`, an active `FirmMembership`, and an explicitly bound `active_firm_id` session context (`get_current_auth`). Client-supplied `firm_id` parameters are never accepted.
