"""Authenticated, idempotent offline activity synchronization."""
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_active_vendor
from app.models.vendor import Vendor
from app.models.client import Client
from app.models.vendor_client_association import VendorClientAssociation, AssociationStatus

router = APIRouter(prefix="/api/tracks/activity", tags=["tracking"])

class ActivityEvent(BaseModel):
    event_id: UUID
    event_type: Literal["app_open", "duty_start", "duty_end"]
    occurred_at: datetime
    client_id: Optional[UUID] = None

    @field_validator("occurred_at")
    @classmethod
    def aware_time(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("An explicit timestamp timezone is required")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def scoped_duty(self):
        if (self.event_type == "app_open") != (self.client_id is None):
            raise ValueError("Duty events require client_id; app_open has no customer scope")
        return self

class ActivityBatch(BaseModel):
    events: list[ActivityEvent] = Field(min_length=1, max_length=500)

@router.get("/customers")
async def activity_customers(request: Request, db: AsyncSession = Depends(get_db),
                             vendor: Vendor = Depends(get_current_active_vendor)):
    """Current customers for whom the authenticated vendor can record duty."""
    header=request.headers.get("X-Tenant-ID")
    if header and header != str(vendor.tenant_id):
        raise HTTPException(403,"Tenant mismatch")
    now=datetime.now(timezone.utc)
    rows=(await db.execute(select(Client.client_id,Client.company_name)
        .join(VendorClientAssociation,VendorClientAssociation.client_id==Client.client_id)
        .where(Client.tenant_id==vendor.tenant_id,
               VendorClientAssociation.tenant_id==vendor.tenant_id,
               VendorClientAssociation.vendor_id==vendor.vendor_id,
               VendorClientAssociation.status==AssociationStatus.ACTIVE,
               VendorClientAssociation.enrolled_at<=now,
               (VendorClientAssociation.deactivated_at.is_(None) |
                (VendorClientAssociation.deactivated_at>now)))
        .order_by(Client.company_name,Client.client_id))).all()
    return {"customers":[{"client_id":str(row.client_id),"company_name":row.company_name} for row in rows]}

@router.post("/sync")
async def sync_activity(data: ActivityBatch, request: Request,
                        db: AsyncSession = Depends(get_db),
                        vendor: Vendor = Depends(get_current_active_vendor)):
    tenant=vendor.tenant_id
    header=request.headers.get("X-Tenant-ID")
    if header and header != str(tenant):
        raise HTTPException(403,"Tenant mismatch")
    now=datetime.now(timezone.utc)
    events={}
    for event in data.events:
        if event.occurred_at > now + timedelta(minutes=5):
            raise HTTPException(422,"Activity timestamp is in the future")
        if event.event_id in events and events[event.event_id] != event:
            raise HTTPException(409,"Conflicting activity event ID")
        events[event.event_id]=event
    await db.execute(select(Vendor.vendor_id).where(Vendor.vendor_id==vendor.vendor_id,
        Vendor.tenant_id==tenant).with_for_update())
    scope={"tenant":tenant,"vendor":vendor.vendor_id}
    existing=(await db.execute(text("""
        SELECT event_id,event_type,client_id,occurred_at FROM public.vendor_activity_events
        WHERE tenant_id=:tenant AND vendor_id=:vendor AND event_id=ANY(CAST(:ids AS uuid[]))
    """),scope|{"ids":list(events)})).mappings().all()
    stored={row["event_id"]:row for row in existing}
    for event in events.values():
        old=stored.get(event.event_id)
        if old:
            if (old["event_type"],old["client_id"],old["occurred_at"]) != (event.event_type,event.client_id,event.occurred_at):
                raise HTTPException(409,"Conflicting activity event ID")
            continue
        if event.client_id:
            eligible=(await db.execute(select(VendorClientAssociation.association_id).where(
                VendorClientAssociation.tenant_id==tenant,
                VendorClientAssociation.vendor_id==vendor.vendor_id,
                VendorClientAssociation.client_id==event.client_id,
                VendorClientAssociation.enrolled_at<=event.occurred_at,
                (VendorClientAssociation.deactivated_at.is_(None) |
                 (VendorClientAssociation.deactivated_at>event.occurred_at))))).scalar_one_or_none()
            if not eligible:
                raise HTTPException(403,"Customer association was not eligible at event time")
        await db.execute(text("""
            INSERT INTO public.vendor_activity_events(tenant_id,vendor_id,event_id,event_type,client_id,occurred_at)
            VALUES (:tenant,:vendor,:event_id,:event_type,:client_id,:occurred_at)
        """),scope|event.model_dump())
    await db.commit()
    return {"status":"synced","accepted_event_ids":[str(key) for key in events]}
