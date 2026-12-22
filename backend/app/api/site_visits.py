"""
Site Visit Report API — attendance/field presence reports for campaigns.

Provides per-vendor per-day summaries with distance calculation,
filtered by date range and campaign. Excludes Quick Capture (no campaign).
"""
import math
import csv
import io
from datetime import datetime, timedelta, date
from typing import Optional, List, Dict, Any
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, status, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_
from uuid import UUID

from app.core.database import get_db
from app.core.deps import get_current_client
from app.models.client import Client
from app.models.campaign import Campaign, CampaignStatus
from app.models.vendor import Vendor
from app.models.evidence import Evidence

import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/reports/site-visits", tags=["site-visits"])


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate distance in meters between two GPS coordinates."""
    R = 6371000  # Earth radius in meters
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def calculate_route_distance(points: List[Dict[str, float]]) -> float:
    """Calculate total route distance from ordered GPS points. Returns meters."""
    total = 0.0
    for i in range(1, len(points)):
        prev = points[i - 1]
        curr = points[i]
        if prev["lat"] and prev["lon"] and curr["lat"] and curr["lon"]:
            total += haversine_distance(prev["lat"], prev["lon"], curr["lat"], curr["lon"])
    return total


@router.get("")
async def get_site_visits(
    start_date: str = Query(..., description="Start date (YYYY-MM-DD)"),
    end_date: str = Query(..., description="End date (YYYY-MM-DD)"),
    campaign_id: Optional[str] = Query(None, description="Filter by specific campaign"),
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client),
    vendor_id: Optional[str] = None,
    timezone_name: str = 'UTC',
):
    """
    Get site visit report — per vendor per campaign per day.

    Only includes campaign-assigned evidence (excludes Quick Capture).
    Only includes campaigns that were active during the report period.
    """
    # Parse dates
    from app.services.report_data import date_bounds
    from zoneinfo import ZoneInfo
    start_dt, end_dt = date_bounds(start_date, end_date, timezone_name)
    zone = ZoneInfo("Asia/Kolkata" if timezone_name == "Asia/Calcutta" else timezone_name)

    # Get eligible campaigns (active or ended during/after report start)
    campaign_query = select(Campaign).where(
        Campaign.client_id == client.client_id,
        Campaign.tenant_id == client.tenant_id,
    )
    if campaign_id:
        campaign_query = campaign_query.where(Campaign.campaign_id == campaign_id)

    campaign_result = await db.execute(campaign_query)
    campaigns = {str(c.campaign_id): c for c in campaign_result.scalars().all()}

    if not campaigns:
        return {"report_period": {"start": start_date, "end": end_date}, "rows": [], "summary": {
            "total_vendors_active": 0, "total_captures": 0, "total_distance_km": 0, "avg_hours_per_vendor": 0
        }}

    # Query evidence from BOTH tables for these campaigns in date range
    # 1. From evidence table
    evidence_time = func.coalesce(Evidence.capture_timestamp,Evidence.created_at)
    evidence_query = select(Evidence).where(
        Evidence.tenant_id == client.tenant_id,
        Evidence.campaign_id.in_([UUID(cid) for cid in campaigns.keys()]),
        evidence_time >= start_dt,
        evidence_time < end_dt,
    ).order_by(evidence_time)
    if vendor_id:
        evidence_query = evidence_query.where(Evidence.vendor_id == vendor_id)

    evidence_result = await db.execute(evidence_query)
    evidence_items = evidence_result.scalars().all()

    # 2. From photos table (legacy)
    from app.models import Photo, SensorData
    photo_time = func.coalesce(Photo.capture_timestamp,Photo.created_at)
    photo_query = (
        select(Photo, SensorData.gps_latitude, SensorData.gps_longitude)
        .join(SensorData, SensorData.photo_id == Photo.photo_id, isouter=True)
        .where(
            Photo.tenant_id == client.tenant_id,
            Photo.campaign_id.in_([UUID(cid) for cid in campaigns.keys()]),
            photo_time >= start_dt,
            photo_time < end_dt,
        )
        .order_by(photo_time)
    )
    if vendor_id:
        photo_query = photo_query.where(Photo.vendor_id == vendor_id)
    photo_result = await db.execute(photo_query)
    photo_rows = photo_result.all()

    # Get vendors info
    vendor_ids = set()
    for e in evidence_items:
        vendor_ids.add(e.vendor_id)
    for row in photo_rows:
        if row[0].vendor_id:
            vendor_ids.add(row[0].vendor_id)

    vendor_result = await db.execute(select(Vendor).where(Vendor.vendor_id.in_(list(vendor_ids)), Vendor.tenant_id == client.tenant_id))
    vendors = {v.vendor_id: v for v in vendor_result.scalars().all()}

    # Group by (campaign_id, vendor_id, date)
    # Key: (campaign_id_str, vendor_id, date_str) -> list of captures
    groups: Dict[tuple, List[Dict[str, Any]]] = defaultdict(list)

    for e in evidence_items:
        # Use capture_timestamp (device time) if available, fallback to created_at
        ts = e.capture_timestamp or e.created_at
        capture_date = ts.astimezone(zone).strftime("%Y-%m-%d") if ts else None
        if not capture_date:
            continue
        key = (str(e.campaign_id), e.vendor_id, capture_date)
        groups[key].append({
            "lat": e.latitude or 0,
            "lon": e.longitude or 0,
            "time": e.capture_timestamp or e.created_at,
            "type": e.evidence_type,
            "status": e.verification_status,
        })

    for row in photo_rows:
        photo = row[0]
        ts = photo.capture_timestamp or photo.created_at
        capture_date = ts.astimezone(zone).strftime("%Y-%m-%d") if ts else None
        if not capture_date or not photo.campaign_id:
            continue
        key = (str(photo.campaign_id), photo.vendor_id, capture_date)
        groups[key].append({
            "lat": float(row.gps_latitude) if row.gps_latitude else 0,
            "lon": float(row.gps_longitude) if row.gps_longitude else 0,
            "time": ts,
            "type": "photo",
            "status": photo.verification_status.value if hasattr(photo.verification_status, 'value') else str(photo.verification_status),
        })

    # Build report rows
    rows = []
    total_distance = 0.0
    active_vendors = set()

    for (campaign_id_str, vendor_id, capture_date), captures in sorted(groups.items(), key=lambda x: x[0][2], reverse=True):
        campaign = campaigns.get(campaign_id_str)
        vendor = vendors.get(vendor_id)
        if not campaign or not vendor:
            continue

        active_vendors.add(vendor_id)

        # Sort captures by time
        captures.sort(key=lambda c: c["time"] if c["time"] else datetime.min)

        # Count by type
        photos_count = sum(1 for c in captures if c["type"] == "photo")
        videos_count = sum(1 for c in captures if c["type"] == "video")
        voice_count = sum(1 for c in captures if c["type"] == "voice_note")
        text_count = sum(1 for c in captures if c["type"] == "text_note")

        # Count by status
        verified_count = sum(1 for c in captures if c["status"] == "verified")
        flagged_count = sum(1 for c in captures if c["status"] == "flagged")
        rejected_count = sum(1 for c in captures if c["status"] == "rejected")

        # Time range
        times = [c["time"] for c in captures if c["time"]]
        first_capture = min(times).astimezone(zone).strftime("%H:%M:%S") if times else None
        last_capture = max(times).astimezone(zone).strftime("%H:%M:%S") if times else None
        hours_active = 0.0
        if len(times) >= 2:
            hours_active = (max(times) - min(times)).total_seconds() / 3600.0

        # Distance calculation
        valid_points = [{"lat": c["lat"], "lon": c["lon"]} for c in captures if c["lat"] and c["lon"] and c["lat"] != 0 and c["lon"] != 0]
        distance_m = calculate_route_distance(valid_points) if len(valid_points) >= 2 else 0.0
        distance_km = round(distance_m / 1000.0, 2)
        total_distance += distance_km

        rows.append({
            "date": capture_date,
            "campaign_name": campaign.name,
            "campaign_code": campaign.campaign_code,
            "vendor_name": vendor.name,
            "vendor_id": vendor.vendor_id,
            "vendor_phone": vendor.phone_number,
            "total_captures": len(captures),
            "photos": photos_count,
            "videos": videos_count,
            "voice_notes": voice_count,
            "text_notes": text_count,
            "first_capture": first_capture,
            "last_capture": last_capture,
            "hours_active": round(hours_active, 2),
            "distance_km": distance_km,
            "verified": verified_count,
            "flagged": flagged_count,
            "rejected": rejected_count,
        })

    # Summary
    summary = {
        "total_vendors_active": len(active_vendors),
        "total_captures": sum(r["total_captures"] for r in rows),
        "total_distance_km": round(total_distance, 2),
        "avg_hours_per_vendor": round(
            sum(r["hours_active"] for r in rows) / len(active_vendors), 2
        ) if active_vendors else 0,
    }

    return {"report_period": {"start": start_date, "end": end_date}, "rows": rows, "summary": summary}


@router.get("/export/csv")
async def export_site_visits_csv(
    start_date: str = Query(...),
    end_date: str = Query(...),
    campaign_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client),
    vendor_id: Optional[str] = None,
    timezone_name: str = 'UTC',
):
    """Export site visit report as CSV."""
    # Reuse the main endpoint logic
    from starlette.datastructures import QueryParams
    from fastapi import Request

    # Call the main function directly (internal reuse)
    report = await get_site_visits(
        start_date=start_date, end_date=end_date, campaign_id=campaign_id, db=db, client=client, vendor_id=vendor_id, timezone_name=timezone_name
    )

    # Build CSV
    output = io.StringIO()
    writer = csv.writer(output)

    # Header
    writer.writerow([
        "Date", "Campaign", "Campaign Code", "Vendor Name", "Vendor ID", "Vendor Phone",
        "Total Captures", "Photos", "Videos", "Voice Notes", "Text Notes",
        "First Capture", "Last Capture", "Hours Active", "Distance (km)",
        "Verified", "Flagged", "Rejected"
    ])

    # Data rows
    for row in report["rows"]:
        writer.writerow([
            row["date"], row["campaign_name"], row["campaign_code"],
            row["vendor_name"], row["vendor_id"], row["vendor_phone"],
            row["total_captures"], row["photos"], row["videos"], row["voice_notes"], row["text_notes"],
            row["first_capture"], row["last_capture"], row["hours_active"], row["distance_km"],
            row["verified"], row["flagged"], row["rejected"],
        ])

    # Summary row
    writer.writerow([])
    writer.writerow(["SUMMARY"])
    writer.writerow(["Total Active Vendors", report["summary"]["total_vendors_active"]])
    writer.writerow(["Total Captures", report["summary"]["total_captures"]])
    writer.writerow(["Total Distance (km)", report["summary"]["total_distance_km"]])
    writer.writerow(["Avg Hours/Vendor", report["summary"]["avg_hours_per_vendor"]])

    csv_content = output.getvalue()
    filename = f"site_visits_{start_date}_to_{end_date}.csv"

    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@router.get("/export/pdf")
async def export_site_visits_pdf(
    start_date: str = Query(...),
    end_date: str = Query(...),
    campaign_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client),
    vendor_id: Optional[str] = None,
    timezone_name: str = 'UTC',
):
    """Export site visit report as PDF."""
    from app.services.report_exports import table_pdf

    report = await get_site_visits(
        start_date=start_date, end_date=end_date, campaign_id=campaign_id, db=db, client=client, vendor_id=vendor_id, timezone_name=timezone_name
    )
    summary = report["summary"]
    details = [[row[key] for key in (
        "date", "campaign_name", "vendor_name", "vendor_id", "total_captures",
        "photos", "videos", "voice_notes", "text_notes", "first_capture", "last_capture",
        "hours_active", "distance_km", "verified", "flagged", "rejected"
    )] for row in report["rows"]]
    content = table_pdf(
        "TrustCapture - Site Visit Report", f"Period: {start_date} to {end_date} | {timezone_name} | Vendor: {vendor_id or 'All'}",
        f"Vendors with captures: {summary['total_vendors_active']} | Captures: {summary['total_captures']} | "
        f"Capture-to-capture distance: {summary['total_distance_km']} km | Average observed span: {summary['avg_hours_per_vendor']} hours",
        ["Date", "Campaign", "Vendor", "ID", "Total", "Photos", "Videos", "Voice", "Text", "First", "Last", "Span (h)", "Dist (km)", "Verified", "Flagged", "Rejected"],
        details, (23, 34, 31, 18, 12, 11, 12, 11, 11, 19, 19, 13, 15, 15, 15, 15)
    )
    return Response(content=content, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=site_visits_{start_date}_to_{end_date}.pdf"})

@router.get("/export/geojson")
async def export_site_visits_geojson(
    start_date: str, end_date: str, vendor_id: Optional[str] = None,
    campaign_id: Optional[UUID] = None, timezone_name: str = "UTC",
    db: AsyncSession = Depends(get_db), client: Client = Depends(get_current_client)
):
    from app.services.report_data import load_report_rows
    from app.services.report_exports import evidence_geojson
    from fastapi.responses import JSONResponse
    rows = await load_report_rows(db, client, start_date, end_date, campaign_id=campaign_id,
                                  vendor_id=vendor_id, timezone_name=timezone_name, campaign_only=True)
    return JSONResponse(evidence_geojson(rows),media_type="application/geo+json",
                        headers={"Content-Disposition":"attachment; filename=site-visits.geojson"})
