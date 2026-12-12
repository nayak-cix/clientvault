# API Foundation & Contract Conventions (Phase 2)

## 1. Versioning & Compatibility Policy

- **Scheme**: URI path versioning mounted under `AppSettings.api_prefix` (default `/api/v1`).
- **Active Version**: `v1`.
- **Compatibility Policy**: Non-breaking additive fields may be introduced within `v1`; breaking contract changes require a new major prefix (`/api/v2`) and a minimum 90-day deprecation notice.
- **OpenAPI**: Served at `/api/v1/openapi.json`, `/api/v1/docs`, and `/api/v1/redoc` when `CLIENTVAULT_DOCS_ENABLED=true`. Disabled automatically/enforced false in `production`.

## 2. Implemented Phase 2 Endpoints

| Method | Path | Response Model | Status Codes | Purpose |
|---|---|---|---|---|
| `GET` | `/api/v1/health/live` | `LivenessResponse` | `200` | In-process liveness check (no external DB/Redis calls). |
| `GET` | `/api/v1/health/ready` | `ReadinessResponse` | `200`, `503` | Verifies PostgreSQL (`SELECT 1`) and Redis (`PING`, if configured/required). |
| `GET` | `/api/v1/meta` | `ApiEnvelope[ApiMetaResponse]` | `200` | Returns API version, deprecation policy, and pagination defaults. |

Business endpoints (authentication, clients, transactions, reconciliations, exceptions, approvals) are deferred to Phases 3 and 4.

## 3. Standard Response & Error Envelopes

### Single-Resource Envelope (`ApiEnvelope[T]`)
```json
{
  "data": { "...": "..." },
  "meta": {}
}
```

### Paginated Collection Envelope (`PaginatedResponse[T]`)
```json
{
  "data": [],
  "pagination": {
    "page": 1,
    "page_size": 25,
    "total_items": 0,
    "total_pages": 0
  }
}
```

### Standard Error Envelope (`ErrorResponse`)
All application errors, Pydantic `RequestValidationError` (`422`), `StarletteHTTPException`, `SQLAlchemyError`, and payload-limit rejections (`413`) serialize to:
```json
{
  "error": {
    "code": "validation_error",
    "message": "Request validation failed",
    "details": [
      {
        "loc": ["body", "field"],
        "msg": "Field required",
        "type": "missing"
      }
    ],
    "request_id": "req-123",
    "correlation_id": "req-123"
  }
}
```

## 4. Pagination, Filtering & Sorting Conventions

Provided by reusable FastAPI dependencies (`app/api/dependencies/container.py`) and Pydantic schemas (`app/schemas/common.py`):
- `page`: `int`, `>= 1`, `<= 10000` (default `1`).
- `page_size`: `int`, `>= 1`, `<= 100` (default `25`).
- `sort_by`: alphanumeric + underscore field name (default `"created_at"`).
- `sort_order`: `"asc"` | `"desc"` (default `"desc"`).
- `search`: optional bounded query string (`max_length=120`).

## 5. HTTP Status Code & Request Guardrail Conventions

- `200 OK`: Successful read / probe.
- `400 Bad Request`: Invalid tenant context or malformed header (`Content-Length`).
- `403 Forbidden`: Policy violation or PostgreSQL RLS/grant denial (`ProgrammingError` mapped safely).
- `404 Not Found`: Resource not found (or hidden by RLS).
- `409 Conflict`: Integrity / uniqueness / optimistic lock conflict (`IntegrityError` or `ConflictError`).
- `413 Payload Too Large`: Request body exceeds `CLIENTVAULT_MAX_REQUEST_BODY_BYTES` (enforced on both `Content-Length` and streamed chunks).
- `422 Unprocessable Entity`: Request schema/query validation failure.
- `503 Service Unavailable`: PostgreSQL or required Redis dependency failure.
- **CORS**: Explicit allowlist via `CLIENTVAULT_CORS_ORIGINS` (default `["http://localhost:3000"]`); wildcard `*` is rejected in `staging` and `production`.
