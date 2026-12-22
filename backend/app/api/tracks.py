"""
GPS Tracking API — passive location tracking for vendor attendance proof.

Endpoints:
- POST /api/tracks/sync — Android sends batch of GPS points
- GET /api/tracks/vendor/{vendor_id}?date= — Get vendor's track for a day
- GET /api/tracks/summary?start_date=&end_date= — Attendance summary
"""
import math
from datetime import datetime, date, timedelta, timezone
from typing import Optional, List
from pydantic import BaseModel, Field

from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func, cast, Date, text
from uuid import UUID

from app.core.database import get_db
from app.core.deps import get_current_active_vendor, get_current_client
from app.models.vendor import Vendor
from app.models.client import Client
from app.models.vendor_track import VendorTrack
from app.models.campaign import Campaign
from app.models.campaign_vendor_assignment import CampaignVendorAssignment
from app.middleware.tenant_context import get_current_tenant

import logging

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/tracks", tags=["tracking"])


# --------------------------------------------------------------------------- #
# Client-entitlement predicates for vendor tracks (read endpoints only)
#
# Rule (owner-confirmed, date-bounded campaign scope with orphan fallback).
# A track (vendor V, date D) is visible to client C iff:
#   1. IN-WINDOW: C owns a campaign assigned to V whose [start_date, end_date]
#      covers D (inclusive both ends); OR
#   2. ORPHAN FALLBACK: NO client has such a covering campaign for (V, D) AND
#      C created V (vendors.created_by_client_id == C).
# If two clients both have covering campaigns, both are entitled (accepted
# overlap behavior; no assignment constraint is introduced). An in-window
# assignment suppresses the home-client orphan fallback for that day.
#
# Safety properties:
#   * Every predicate is correlated to the CANDIDATE VendorTrack row (vendor_id,
#     track_date, tenant_id) so entitlement is evaluated per row.
#   * Strict tenant correlation: campaigns and vendors consulted must carry the
#     same tenant_id as the candidate VendorTrack. campaign_vendor_assignments has
#     no tenant_id, so the tenant is enforced via the joined Campaign and Vendor.
#   * Campaign bounds are timestamptz; they are converted to a DATE explicitly in
#     UTC (timezone('UTC', ts)::date) so the result never depends on the
#     PostgreSQL session TimeZone setting.
# --------------------------------------------------------------------------- #
def _utc_date(column):
    """timestamptz -> DATE in UTC, independent of the session timezone."""
    return cast(func.timezone("UTC", column), Date)


def _covering_campaign_exists(client_id=None):
    """EXISTS(a campaign assignment covering the candidate VendorTrack's day).

    Correlated to the enclosing VendorTrack row. When client_id is given, only
    that client's campaigns count; otherwise any client's campaign counts.
    """
    conditions = [
        CampaignVendorAssignment.vendor_id == VendorTrack.vendor_id,
        # strict tenant correlation: campaign + vendor must match the track's tenant
        Campaign.tenant_id == VendorTrack.tenant_id,
        Vendor.tenant_id == VendorTrack.tenant_id,
        # inclusive UTC date window
        VendorTrack.track_date >= _utc_date(Campaign.start_date),
        VendorTrack.track_date <= _utc_date(Campaign.end_date),
    ]
    if client_id is not None:
        conditions.append(Campaign.client_id == client_id)
    return (
        select(1)
        .select_from(CampaignVendorAssignment)
        .join(Campaign, Campaign.campaign_id == CampaignVendorAssignment.campaign_id)
        .join(Vendor, Vendor.vendor_id == CampaignVendorAssignment.vendor_id)
        .where(*conditions)
        .exists()
    )


def _in_window_for_client(client_id):
    """C owns a campaign assigned to V that covers D (same tenant)."""
    return _covering_campaign_exists(client_id)


def _covered_by_any_client():
    """SOME client has a campaign assigned to V that covers D (same tenant)."""
    return _covering_campaign_exists(None)


def _created_by_client(client_id):
    """C created the candidate track's vendor, resolved within the same tenant."""
    return (
        select(1)
        .select_from(Vendor)
        .where(
            Vendor.vendor_id == VendorTrack.vendor_id,
            Vendor.tenant_id == VendorTrack.tenant_id,
            Vendor.created_by_client_id == client_id,
        )
        .exists()
    )


def _visible_to(client_id):
    """Entitlement predicate over the candidate VendorTrack row for client C."""
    return _in_window_for_client(client_id) | and_(
        ~_covered_by_any_client(),
        _created_by_client(client_id),
    )


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance in meters between two GPS points."""
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def compute_track_stats(points: List[dict]) -> dict:
    """Compute distance, start/end time from points array."""
    if not points:
        return {"distance": 0, "start_time": None, "end_time": None, "duration": 0}

    sorted_points = sorted(points, key=lambda p: p.get("timestamp_ms", 0))

    total_dist = 0.0
    for i in range(1, len(sorted_points)):
        p1, p2 = sorted_points[i - 1], sorted_points[i]
        lat1, lon1 = p1.get("lat", 0), p1.get("lon", 0)
        lat2, lon2 = p2.get("lat", 0), p2.get("lon", 0)
        if lat1 and lon1 and lat2 and lon2:
            total_dist += haversine(lat1, lon1, lat2, lon2)

    first_ts = sorted_points[0].get("timestamp_ms")
    last_ts = sorted_points[-1].get("timestamp_ms")

    start_time = datetime.utcfromtimestamp(first_ts / 1000) if first_ts else None
    end_time = datetime.utcfromtimestamp(last_ts / 1000) if last_ts else None
    duration = (last_ts - first_ts) / 1000.0 if first_ts and last_ts else 0

    return {"distance": total_dist, "start_time": start_time, "end_time": end_time, "duration": duration}


class TrackSyncRequest(BaseModel):
    """Request body for syncing GPS points."""
    points: List[dict] = Field(..., description="Array of {lat, lon, accuracy, timestamp_ms, battery_pct}")
    campaign_id: Optional[str] = Field(None, description="Optional campaign context")


@router.post("/sync")
async def sync_track(
    data: TrackSyncRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    vendor: Vendor = Depends(get_current_active_vendor),
):
    """
    Sync GPS track points from Android.

    Android sends batch of GPS points periodically.
    Points are grouped by their original UTC collection date.
    """
    # Tenant must come from the authenticated vendor — never from an untrusted header.
    tenant_id = str(vendor.tenant_id)
    header_tenant = request.headers.get("X-Tenant-ID") if request else None
    if header_tenant and header_tenant != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant mismatch: X-Tenant-ID does not match your account",
        )

    if not data.points:
        return {"status": "no_points", "points_received": 0}

    today = datetime.now(timezone.utc).date()
    by_day = {}
    incoming = set()
    for point in data.points:
        try:
            stamp = point["timestamp_ms"]
            if isinstance(stamp, bool) or not isinstance(stamp, int) or stamp <= 0:
                raise ValueError("Invalid timestamp")
            day = datetime.fromtimestamp(stamp / 1000, timezone.utc).date()
            lat, lon = point["lat"], point["lon"]
            if (isinstance(lat, bool) or isinstance(lon, bool) or
                    not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or
                    not math.isfinite(lat) or not math.isfinite(lon) or
                    not -90 <= lat <= 90 or not -180 <= lon <= 180):
                raise ValueError("Invalid coordinates")
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            raise HTTPException(422, "Each GPS point needs valid coordinates and a positive integer timestamp_ms")
        if stamp not in incoming:
            by_day.setdefault(day, []).append(point)
            incoming.add(stamp)

    # Serialize batches for this vendor, including first-day row creation.
    await db.execute(select(Vendor.vendor_id).where(
        Vendor.vendor_id == vendor.vendor_id, Vendor.tenant_id == tenant_id,
    ).with_for_update())

    # Historical offline batches may have been stored under their upload date.
    # Preserve existing rows and detect retries across those old dates as well.
    matches = (await db.execute(text("""
        SELECT DISTINCT t.track_date, sample->>'timestamp_ms' AS stamp
        FROM vendor_tracks t
        CROSS JOIN LATERAL jsonb_array_elements(t.points) AS sample
        WHERE t.tenant_id = CAST(:tenant AS uuid) AND t.vendor_id = :vendor
          AND sample->>'timestamp_ms' = ANY(CAST(:timestamps AS text[]))
    """), {"tenant": tenant_id, "vendor": vendor.vendor_id,
            "timestamps": [str(stamp) for stamp in incoming]})).all()
    seen = {int(row.stamp) for row in matches}
    relevant_days = set(by_day) | {row.track_date for row in matches} | {today}
    tracks = {track.track_date: track for track in (await db.execute(
        select(VendorTrack).where(VendorTrack.vendor_id == vendor.vendor_id,
                                  VendorTrack.tenant_id == tenant_id,
                                  VendorTrack.track_date.in_(relevant_days))
    )).scalars()}
    affected = {row.track_date for row in matches}
    for day, samples in by_day.items():
        new_points = [point for point in samples if point["timestamp_ms"] not in seen]
        if not new_points:
            continue
        track = tracks.get(day)
        if track is None:
            track = VendorTrack(tenant_id=tenant_id, vendor_id=vendor.vendor_id,
                                track_date=day, points=[], point_count=0, status="active")
            db.add(track)
            tracks[day] = track
        track.points = list(track.points or []) + new_points
        track.point_count = len(track.points)
        stats = compute_track_stats(track.points)
        track.total_distance_meters = stats["distance"]
        track.start_time = stats["start_time"]
        track.end_time = stats["end_time"]
        track.duration_seconds = stats["duration"]
        affected.add(day)

    await db.flush()
    primary = tracks[today] if today in affected else tracks[max(affected)]
    # Retain the original response fields for released Android clients.
    response = {
        "status": "synced",
        "track_id": str(primary.track_id),
        "points_received": len(data.points),
        "total_points_today": tracks[today].point_count if today in tracks else 0,
        "distance_km": round((primary.total_distance_meters or 0) / 1000, 2),
        "tracks": [{"date": day.isoformat(), "track_id": str(tracks[day].track_id),
                    "point_count": tracks[day].point_count} for day in sorted(affected)],
    }
    await db.commit()
    return response


@router.get("/vendor/{vendor_id}")
async def get_vendor_track(
    vendor_id: str,
    track_date: str = Query(..., alias="date", description="Date (YYYY-MM-DD)"),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client),
):
    """Get a vendor's GPS track for a specific day."""
    # Tenant from authenticated principal — header must match or be absent.
    tenant_id = str(client.tenant_id)
    header_tenant = request.headers.get("X-Tenant-ID") if request else None
    if header_tenant and header_tenant != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant mismatch: X-Tenant-ID does not match your account",
        )

    try:
        query_date = datetime.fromisoformat(track_date).date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    # Tenant match is defense-in-depth; _visible_to enforces client entitlement for
    # this exact (vendor, date). Not entitled -> same empty shape as "no track"
    # (never a 404), so a client cannot probe another client's vendor.
    result = await db.execute(
        select(VendorTrack).where(
            VendorTrack.tenant_id == tenant_id,
            VendorTrack.vendor_id == vendor_id,
            VendorTrack.track_date == query_date,
            _visible_to(client.client_id),
        )
    )
    track = result.scalar_one_or_none()

    if not track:
        return {"vendor_id": vendor_id, "date": track_date, "points": [], "stats": None}

    return {
        "vendor_id": vendor_id,
        "date": track_date,
        "track_id": str(track.track_id),
        "points": track.points or [],
        "point_count": track.point_count,
        "stats": {
            "distance_km": round((track.total_distance_meters or 0) / 1000, 2),
            "start_time": track.start_time.isoformat() if track.start_time else None,
            "end_time": track.end_time.isoformat() if track.end_time else None,
            "duration_hours": round((track.duration_seconds or 0) / 3600, 2),
        },
    }


@router.get("/summary")
async def get_tracking_summary(
    start_date: str = Query(..., description="Start date (YYYY-MM-DD)"),
    end_date: str = Query(..., description="End date (YYYY-MM-DD)"),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client),
    vendor_id: Optional[str] = None,
):
    report, _ = await tracking_report(start_date,end_date,request,db,client,vendor_id)
    return report


async def tracking_report(start_date,end_date,request,db,client,vendor_id=None):
    """Get attendance summary for all vendors in date range."""
    # Tenant from authenticated principal — header must match or be absent.
    tenant_id = str(client.tenant_id)
    header_tenant = request.headers.get("X-Tenant-ID") if request else None
    if header_tenant and header_tenant != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant mismatch: X-Tenant-ID does not match your account",
        )

    try:
        start_dt = datetime.fromisoformat(start_date).date()
        end_dt = datetime.fromisoformat(end_date).date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    if start_dt > end_dt:
        raise HTTPException(400, "Invalid date range")
    query = select(VendorTrack).where(
            VendorTrack.tenant_id == tenant_id,
            VendorTrack.track_date >= start_dt,
            VendorTrack.track_date <= end_dt,
            _visible_to(client.client_id),
        ).order_by(VendorTrack.track_date.desc(), VendorTrack.vendor_id)
    if vendor_id:
        query = query.where(VendorTrack.vendor_id == vendor_id)
    tracks = (await db.execute(query)).scalars().all()

    # Get vendor names
    vendor_ids = list(set(t.vendor_id for t in tracks))
    if vendor_ids:
        vendor_result = await db.execute(
            select(Vendor).where(Vendor.vendor_id.in_(vendor_ids), Vendor.tenant_id == tenant_id)
        )
        vendors = {v.vendor_id: v for v in vendor_result.scalars().all()}
    else:
        vendors = {}

    rows = []
    for track in tracks:
        vendor = vendors.get(track.vendor_id)
        rows.append({
            "date": track.track_date.isoformat(),
            "track_id": str(track.track_id),
            "vendor_id": track.vendor_id,
            "vendor_name": vendor.name if vendor else "",
            "vendor_phone": vendor.phone_number if vendor else "",
            "point_count": track.point_count,
            "distance_km": round((track.total_distance_meters or 0) / 1000, 2),
            "start_time": track.start_time.strftime("%H:%M:%S") if track.start_time else None,
            "end_time": track.end_time.strftime("%H:%M:%S") if track.end_time else None,
            "duration_hours": round((track.duration_seconds or 0) / 3600, 2),
            "status": track.status,
        })

    return {
        "period": {"start": start_date, "end": end_date},
        "total_vendors": len(vendor_ids),
        "total_tracks": len(tracks),
        "rows": rows,
    }, tracks



@router.get("/export/{report_format}")
async def export_tracking_report(
    report_format: str, start_date: str, end_date: str,
    vendor_id: Optional[str] = None, request: Request = None,
    db: AsyncSession = Depends(get_db), client: Client = Depends(get_current_client)
):
    import csv, io
    from fastapi.responses import Response, JSONResponse
    from app.services.report_exports import table_pdf, safe_csv_value
    if report_format not in ("csv","pdf","geojson"):
        raise HTTPException(400,"Unsupported report format")
    report, tracks = await tracking_report(start_date,end_date,request,db,client,vendor_id)
    rows = report["rows"]
    keys = ["date","vendor_id","vendor_name","start_time","end_time","duration_hours","distance_km","point_count","status","track_id"]
    headers={"Content-Disposition":f"attachment; filename=trustcapture-tracking.{report_format}"}
    if report_format=="csv":
        output=io.StringIO(newline="")
        writer=csv.writer(output); writer.writerow(keys)
        for row in rows:
            writer.writerow([safe_csv_value(row[key]) for key in keys])
        return Response(output.getvalue(),media_type="text/csv",headers=headers)
    if report_format=="pdf":
        content=table_pdf("TrustCapture - GPS tracking report",
                          f"Stored track dates (UTC): {start_date} to {end_date} | Vendor: {vendor_id or 'All'}",
                          f"Vendors: {report['total_vendors']} | GPS tracks: {report['total_tracks']} | Span is time between recorded samples.",
                          ["Track date","Vendor ID","Vendor","First (UTC)","Last (UTC)","Span (h)","Distance (km)","Points","Status"],
                          [[row[key] for key in keys[:-1]] for row in rows],
                          (24,20,58,26,26,22,25,20,22))
        return Response(content,media_type="application/pdf",headers=headers)
    features=[]
    for row,track in zip(rows,tracks):
        points=[]
        for point in sorted(track.points or [],key=lambda p: p.get("timestamp_ms") or 0):
            try:
                lat,lon=float(point["lat"]),float(point["lon"])
                if math.isfinite(lat) and math.isfinite(lon) and -90<=lat<=90 and -180<=lon<=180:
                    points.append([lon,lat])
            except (KeyError,ValueError,TypeError):
                continue
        if points:
            geometry={"type":"LineString","coordinates":points} if len(points)>1 else {"type":"Point","coordinates":points[0]}
            properties={key:row[key] for key in keys}
            features.append({"type":"Feature","id":row["track_id"],"geometry":geometry,"properties":properties})
    return JSONResponse({"type":"FeatureCollection","features":features},media_type="application/geo+json",headers=headers)


@router.get("/me")
async def get_my_track(
    track_date: str = Query(None, alias="date", description="Date YYYY-MM-DD, defaults to today"),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    vendor: Vendor = Depends(get_current_active_vendor),
):
    """Get current vendor own GPS track. Used by Android My Route Today screen."""
    if track_date:
        try:
            query_date = datetime.fromisoformat(track_date).date()
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format")
    else:
        query_date = datetime.now(timezone.utc).date()

    result = await db.execute(
        select(VendorTrack).where(
            VendorTrack.vendor_id == vendor.vendor_id,
            VendorTrack.track_date == query_date,
            VendorTrack.tenant_id == vendor.tenant_id,  # enforce principal tenant
        )
    )
    track = result.scalar_one_or_none()

    if not track:
        return {"vendor_id": vendor.vendor_id, "date": str(query_date), "points": [], "stats": None}

    return {
        "vendor_id": vendor.vendor_id,
        "date": str(query_date),
        "track_id": str(track.track_id),
        "points": track.points or [],
        "point_count": track.point_count,
        "stats": {
            "distance_km": round((track.total_distance_meters or 0) / 1000, 2),
            "start_time": track.start_time.isoformat() if track.start_time else None,
            "end_time": track.end_time.isoformat() if track.end_time else None,
            "duration_hours": round((track.duration_seconds or 0) / 3600, 2),
        },
    }
