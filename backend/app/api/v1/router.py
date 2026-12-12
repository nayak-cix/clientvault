"""Versioned /api/v1 router aggregation."""

from __future__ import annotations

from fastapi import APIRouter

from .auth import router as auth_router
from .health import router as health_router
from .meta import router as meta_router

v1_router = APIRouter()
v1_router.include_router(health_router)
v1_router.include_router(meta_router)
v1_router.include_router(auth_router)
