# Backend Architecture (Phase 2)

## 1. Layered Package Layout

The Phase 2 backend builds directly on Phase 1's `backend/app/db/` and `backend/alembic/` layers using a modular, domain-oriented layout:

```text
backend/
  alembic/
    versions/
      20261209_0001_phase1_initial_schema.py
      20261212_0002_phase2_role_grant_hardening.py
  app/
    main.py                        # FastAPI factory & lifespan management
    api/
      dependencies/container.py    # Explicit DI container & query/session providers
      v1/
        router.py                  # /api/v1 router aggregation
        health.py                  # /api/v1/health/live & /api/v1/health/ready
        meta.py                    # /api/v1/meta API contract metadata
    core/
      config.py                    # Pydantic v2 AppSettings + environment rules
      exceptions.py                # Domain error hierarchy & safe exception handlers
      logging.py                   # Structured JSON/text logging + secret redaction
      middleware.py                # Request/Correlation IDs, body limits, security headers
    db/                            # Preserved Phase 1 SQLAlchemy models, config, session
    integrations/
      redis_client.py              # Optional Redis lifecycle, health check, TypedCache
    observability/
      metrics.py                   # Thread-safe in-process health/readiness counters
    repositories/
      base.py                      # TenantScopedRepository, SystemCatalogRepository, governance helpers
    schemas/
      common.py                    # ApiEnvelope, PaginatedResponse, PaginationParams, ErrorResponse
      health.py                    # LivenessResponse, ReadinessResponse, ApiMetaResponse
    services/
      health_service.py            # Health & dependency readiness orchestration
      system_service.py            # API versioning & pagination contract service
    workers/
      retry.py                     # Capped exponential backoff RetryPolicy
      jobs.py                      # Idempotent BackgroundJobDispatcher over background_jobs
```

## 2. Separation of Concerns

1. **API Layer (`app/api/`)**: Translates HTTP requests into Pydantic schemas, injects dependencies via `Depends(...)`, delegates to services, and never embeds business rules or raw SQL.
2. **Service Layer (`app/services/`)**: Owns orchestration, dependency health aggregation, and operational policies.
3. **Repository Layer (`app/repositories/`)**: Isolates parameterized SQLAlchemy 2.x persistence queries and enforces `TenantScopedRepository` session context assertions (`app.current_firm_id`).
4. **Schemas vs. ORM Models**: Pydantic v2 models (`app/schemas/`) are strictly decoupled from SQLAlchemy ORM classes (`app/db/models/`).
5. **Explicit Dependency Container (`AppContainer`)**: Initialized during FastAPI `lifespan` startup and stored on `app.state.container`, supporting deterministic test overrides (`engine_override`, `redis_manager_override`).

## 3. Redis & Background Execution Evaluation

- **Redis (`app/integrations/redis_client.py`)**: Integrated as an **optional** operational cache and readiness dependency (`CLIENTVAULT_REDIS_URL` optional, `CLIENTVAULT_REDIS_REQUIRED=false` by default). When unconfigured and optional, health probes report `disabled` and cache reads degrade safely to cache misses. `TypedCache` enforces bounded TTLs, JSON-only serialization, `SCAN`-based namespace invalidation, and blocks sensitive keys/terms (`password`, `token`, `secret`, `encryption_key`, `document_blob`, etc.).
- **Background Jobs (`app/workers/`)**: `BackgroundJobDispatcher` persists idempotent job state in PostgreSQL's `background_jobs` table inside `tenant_session()`, executes handlers inside nested `SAVEPOINT`s, scrubs errors with `redact_string()`, and applies `RetryPolicy` exponential backoff until `succeeded` or `dead_letter`.

## 4. Deployment Portability

- **Local Development**: Runs against local PostgreSQL 15 with optional Redis and `/api/v1/docs` enabled.
- **Firm Self-Hosted / On-Premises**: Configured via `.env` / environment variables; supports non-root least-privilege PostgreSQL roles without cloud vendor dependencies.
- **Docker Compose / Cloud (Later Phases)**: `create_app` exposes stateless ASGI workers (`uvicorn app.main:create_app --factory`) with `/api/v1/health/live` and `/api/v1/health/ready` container probes and `staging`/`production` configuration guardrails.

## 5. Phase 3+ Deferrals

Authentication/MFA, full RBAC enforcement, client/transaction/reconciliation/exception endpoints, AI/LLM pipelines, and cloud infrastructure are intentionally omitted from Phase 2.
