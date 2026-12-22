"""Shared authorized report-row query."""
from sqlalchemy import select, func, cast, String
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import HTTPException

def date_bounds(start_date, end_date, timezone_name="UTC"):
    try:
        zone = ZoneInfo("Asia/Kolkata" if timezone_name == "Asia/Calcutta" else timezone_name)
        def parse(value):
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return result.replace(tzinfo=zone) if result.tzinfo is None else result.astimezone(zone)
        start = parse(start_date).astimezone(timezone.utc) if start_date else None
        end = (parse(end_date) + timedelta(days=1)).astimezone(timezone.utc) if end_date else None
    except (ValueError, OverflowError, ZoneInfoNotFoundError):
        raise HTTPException(400, "Invalid report date or time zone") from None
    if start and end and start >= end:
        raise HTTPException(400, "Start date must precede or equal end date")
    return start, end


async def load_report_rows(db, client, start_date=None, end_date=None, campaign_id=None,
                           vendor_id=None, campaign_code=None, status_filter=None,
                           timezone_name="UTC", campaign_only=False):
    """Get photo data as JSON for the reports table view."""
    from app.models import Photo, Campaign, Vendor, SensorData
    start, end = date_bounds(start_date, end_date, timezone_name)

    # Photos: campaign owned by this client; campaign and photo both in this client's tenant.
    from app.core.photo_visibility import photo_visibility_clause
    photo_vis = photo_visibility_clause(client)
    query = (
        select(Photo, Campaign.name.label("campaign_name"), Campaign.campaign_code,
               Vendor.name.label("vendor_name"), Vendor.vendor_id.label("vid"),
               SensorData.gps_latitude, SensorData.gps_longitude, SensorData.gps_accuracy)
        .join(Campaign, Campaign.campaign_id == Photo.campaign_id, isouter=True)
        .join(Vendor, Vendor.vendor_id == Photo.vendor_id, isouter=True)
        .join(SensorData, SensorData.photo_id == Photo.photo_id, isouter=True)
        .where(photo_vis)
    )
    if campaign_id is not None:
        query = query.where(Photo.campaign_id == campaign_id)
    if vendor_id:
        query = query.where(Photo.vendor_id == vendor_id)
    if campaign_code:
        query = query.where(Campaign.campaign_code == campaign_code)
    if status_filter:
        query = query.where(cast(Photo.verification_status, String) == status_filter)
    photo_time = func.coalesce(Photo.capture_timestamp, Photo.created_at)
    if start is not None:
        query = query.where(photo_time >= start)
    if end is not None:
        query = query.where(photo_time < end)
    query = query.order_by(photo_time.desc())

    result = await db.execute(query)
    rows = result.all()

    photos_data = [
        {
            "photo_id": str(row[0].photo_id),
            "evidence_type": "photo",
            "campaign_code": row.campaign_code or "",
            "campaign_name": row.campaign_name or "",
            "vendor_id": row.vid or "",
            "vendor_name": row.vendor_name or "",
            "status": row[0].verification_status.value if hasattr(row[0].verification_status, 'value') else str(row[0].verification_status),
            "confidence": row[0].verification_confidence or 0,
            "latitude": float(row.gps_latitude) if row.gps_latitude else 0,
            "longitude": float(row.gps_longitude) if row.gps_longitude else 0,
            "accuracy": float(row.gps_accuracy) if row.gps_accuracy else 0,
            "has_location": row.gps_latitude is not None and row.gps_longitude is not None,
            "captured_at": (row[0].capture_timestamp or row[0].created_at).isoformat() if (row[0].capture_timestamp or row[0].created_at) else None,
            "received_at": row[0].created_at.isoformat() if row[0].created_at else None,
            "timestamp_source": "capture" if row[0].capture_timestamp else "received",
            "rejection_reasons": row[0].verification_flags or [],
        }
        for row in rows
    ]

    # Also include evidence table records using the shared visibility predicate
    # (campaign-bound + authorized Quick Capture; ACTIVE association + tenant guard).
    from app.models.evidence import Evidence
    from app.core.evidence_visibility import evidence_visibility_clause
    evidence_query = (
        select(Evidence, Campaign.name.label("campaign_name"), Campaign.campaign_code,
               Vendor.name.label("vendor_name"), Vendor.vendor_id.label("vid"))
        .join(Campaign, Campaign.campaign_id == Evidence.campaign_id, isouter=True)
        .join(Vendor, Vendor.vendor_id == Evidence.vendor_id, isouter=True)
        .where(evidence_visibility_clause(client))
    )
    if campaign_id is not None:
        evidence_query = evidence_query.where(Evidence.campaign_id == campaign_id)
    if vendor_id:
        evidence_query = evidence_query.where(Evidence.vendor_id == vendor_id)
    if campaign_code:
        evidence_query = evidence_query.where(Campaign.campaign_code == campaign_code)
    if campaign_only:
        evidence_query = evidence_query.where(Evidence.campaign_id.isnot(None))
    if status_filter:
        evidence_query = evidence_query.where(Evidence.verification_status == status_filter)
    evidence_time = func.coalesce(Evidence.capture_timestamp, Evidence.created_at)
    if start is not None:
        evidence_query = evidence_query.where(evidence_time >= start)
    if end is not None:
        evidence_query = evidence_query.where(evidence_time < end)
    evidence_query = evidence_query.order_by(evidence_time.desc())

    evidence_result = await db.execute(evidence_query)
    evidence_rows = evidence_result.all()

    evidence_data = [
        {
            "photo_id": str(row[0].evidence_id),
            "evidence_type": row[0].evidence_type,
            "campaign_code": row.campaign_code or "",
            "campaign_name": row.campaign_name or "Quick Capture",
            "vendor_id": row.vid or "",
            "vendor_name": row.vendor_name or "",
            "status": row[0].verification_status or "pending",
            "confidence": row[0].verification_confidence or 0,
            "latitude": row[0].latitude or 0,
            "longitude": row[0].longitude or 0,
            "accuracy": row[0].accuracy or 0,
            "has_location": row[0].latitude is not None and row[0].longitude is not None,
            "captured_at": (row[0].capture_timestamp or row[0].created_at).isoformat() if (row[0].capture_timestamp or row[0].created_at) else None,
            "received_at": row[0].created_at.isoformat() if row[0].created_at else None,
            "timestamp_source": "capture" if row[0].capture_timestamp else "received",
            "rejection_reasons": row[0].verification_flags or [],
        }
        for row in evidence_rows
    ]

    # Merge and sort
    combined = photos_data + evidence_data
    combined.sort(key=lambda x: x.get("captured_at") or "", reverse=True)
    return combined


