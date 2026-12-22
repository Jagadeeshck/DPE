"""Access requests, connectors and plugins (task 17.3)."""
from __future__ import annotations

from fastapi import APIRouter

from dpe_api.access.plugins import router as _plugins
from dpe_api.access.routes import router as _routes

router = APIRouter()
router.include_router(_routes)
router.include_router(_plugins)

__all__ = ["router"]
