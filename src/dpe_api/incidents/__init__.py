"""Incident intake, remediation, clearance, day-2 changes and notification channels (FEAT-002)."""
from __future__ import annotations

from fastapi import APIRouter

from dpe_api.incidents.alert_signal import router as _alert_signal
from dpe_api.incidents.day2 import router as _day2
from dpe_api.incidents.notify import router as _notify
from dpe_api.incidents.routes import router as _routes
from dpe_api.incidents.webhook import router as _webhook

router = APIRouter()
router.include_router(_webhook)
router.include_router(_alert_signal)
router.include_router(_routes)
router.include_router(_day2)
router.include_router(_notify)

__all__ = ["router"]
