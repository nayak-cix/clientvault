"""Versioned /api/v1 router aggregation."""

from __future__ import annotations

from fastapi import APIRouter

from .ai import router as ai_router
from .auth import router as auth_router
from .clients import router as clients_router
from .documents import router as documents_router
from .exceptions import router as exceptions_router
from .health import router as health_router
from .meta import router as meta_router
from .periods import router as periods_router
from .reconciliations import router as reconciliations_router
from .transactions import router as transactions_router

v1_router = APIRouter()
v1_router.include_router(health_router)
v1_router.include_router(meta_router)
v1_router.include_router(auth_router)
v1_router.include_router(clients_router)
v1_router.include_router(periods_router)
v1_router.include_router(transactions_router)
v1_router.include_router(documents_router)
v1_router.include_router(exceptions_router)
v1_router.include_router(reconciliations_router)
v1_router.include_router(ai_router)
