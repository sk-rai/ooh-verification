"""Vendor-facing campaign endpoints.
Provides endpoints for vendors to view their assigned campaigns."""

from fastapi import APIRouter, Depends, HTTPException, status
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.deps import get_current_active_vendor
from app.models import Vendor, Campaign
from app.models.campaign import CampaignStatus
from app.models.campaign_vendor_assignment import CampaignVendorAssignment

router = APIRouter(prefix="/api/vendors/me", tags=["vendor-campaigns"])


@router.get("/campaigns")
async def get_my_campaigns(
    vendor: Vendor = Depends(get_current_active_vendor),
    db: AsyncSession = Depends(get_db),
    active_only: bool = True,
):
    """Get current selectable campaigns, or assigned history with active_only=false.
    
    Returns campaigns with assignment details.
    Requires vendor JWT token.
    """
    # Get assignments with campaign data
    query = (select(CampaignVendorAssignment)
        .join(Campaign, Campaign.campaign_id == CampaignVendorAssignment.campaign_id)
        .where(CampaignVendorAssignment.vendor_id == vendor.vendor_id,
               Campaign.tenant_id == vendor.tenant_id))
    if active_only:
        now = datetime.now(timezone.utc)
        query = query.where(Campaign.status == CampaignStatus.ACTIVE,
                            Campaign.start_date <= now, Campaign.end_date > now)
    result = await db.execute(
        query.options(
            selectinload(CampaignVendorAssignment.campaign)
            .selectinload(Campaign.location_profile)
        )
    )
    assignments = result.scalars().all()

    campaigns = []
    for assignment in assignments:
        campaign = assignment.campaign
        if campaign:
            # Build locations list (multi-location support)
            locations = []
            lp_list = campaign.location_profile if isinstance(campaign.location_profile, list) else ([campaign.location_profile] if campaign.location_profile else [])
            for lp in lp_list:
                if lp:
                    locations.append({
                        "profile_id": str(lp.profile_id),
                        "expected_latitude": lp.expected_latitude,
                        "expected_longitude": lp.expected_longitude,
                        "tolerance_meters": lp.tolerance_meters,
                        "resolved_address": lp.resolved_address,
                    })

            campaigns.append({
                "campaign_id": str(campaign.campaign_id),
                "campaign_code": campaign.campaign_code,
                "name": campaign.name,
                "campaign_type": campaign.campaign_type.value if hasattr(campaign.campaign_type, 'value') else campaign.campaign_type,
                "status": campaign.status.value if hasattr(campaign.status, 'value') else campaign.status,
                "start_date": campaign.start_date.isoformat() if campaign.start_date else None,
                "end_date": campaign.end_date.isoformat() if campaign.end_date else None,
                "assigned_at": assignment.assigned_at.isoformat() if assignment.assigned_at else None,
                "assignment_address": assignment.assignment_address,
                "assignment_latitude": assignment.assignment_latitude,
                "assignment_longitude": assignment.assignment_longitude,
                "assignment_location_name": assignment.assignment_location_name,
                "locations": locations,
                "location_count": len(locations),
                # Per-campaign config — if None, Android uses global app config
                "config": getattr(campaign, 'campaign_config', None),
            })

    return {"campaigns": campaigns, "total": len(campaigns), "has_campaigns": len(campaigns) > 0}
