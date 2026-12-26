"""Optional production pilot restriction; ordinary local Gate 2 tests remain unscoped."""
from contextvars import ContextVar
from dataclasses import dataclass
import os
from uuid import UUID

from pipeline_transport import WireError


@dataclass(frozen=True)
class Pilot:
    owner_email: str
    vendor_id: str
    campaign_id: UUID


_gate3_request = ContextVar("gate3_request", default=False)


def configured_pilot(gate):
    email = os.getenv(f"{gate}_PILOT_OWNER_EMAIL", "").strip().lower()
    vendor = os.getenv(f"{gate}_PILOT_VENDOR_ID", "").strip()
    campaign = os.getenv(f"{gate}_PILOT_CAMPAIGN_ID", "").strip()
    if gate == "GATE3" and os.getenv("GATE3_PILOT_REQUIRED", "false").lower() == "true" and not all((email, vendor, campaign)):
        raise RuntimeError("Gate 3 requires an explicit pilot owner, vendor and campaign")
    if not any((email, vendor, campaign)):
        return None
    if not all((email, vendor, campaign)):
        raise RuntimeError(f"Configure all three {gate} pilot settings together")
    return Pilot(email, vendor, UUID(campaign))


def pilot_scope():
    if _gate3_request.get():
        return configured_pilot("GATE3") or configured_pilot("GATE2")
    return configured_pilot("GATE2")


class Gate3PilotContext:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/v3/"):
            await self.app(scope, receive, send)
            return
        token = _gate3_request.set(True)
        try:
            await self.app(scope, receive, send)
        finally:
            _gate3_request.reset(token)


def require_pilot_campaign(campaign_id):
    pilot = pilot_scope()
    if pilot and UUID(str(campaign_id)) != pilot.campaign_id:
        raise WireError(404, "CAMPAIGN_NOT_FOUND")
    return pilot
