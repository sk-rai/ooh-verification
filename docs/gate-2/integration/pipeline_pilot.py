"""Optional production pilot restriction; ordinary local Gate 2 tests remain unscoped."""
from dataclasses import dataclass
import os
from uuid import UUID

from pipeline_transport import WireError


@dataclass(frozen=True)
class Pilot:
    owner_email: str
    vendor_id: str
    campaign_id: UUID


def pilot_scope():
    email = os.getenv("GATE2_PILOT_OWNER_EMAIL", "").strip().lower()
    vendor = os.getenv("GATE2_PILOT_VENDOR_ID", "").strip()
    campaign = os.getenv("GATE2_PILOT_CAMPAIGN_ID", "").strip()
    if not any((email, vendor, campaign)):
        return None
    if not all((email, vendor, campaign)):
        raise RuntimeError("Configure all three Gate 2 pilot settings together")
    return Pilot(email, vendor, UUID(campaign))


def require_pilot_campaign(campaign_id):
    pilot = pilot_scope()
    if pilot and UUID(str(campaign_id)) != pilot.campaign_id:
        raise WireError(404, "CAMPAIGN_NOT_FOUND")
    return pilot
