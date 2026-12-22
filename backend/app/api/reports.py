"""
Reports API endpoints.
Provides CSV, GeoJSON, PDF, charts, and analytics for campaigns.
"""
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
import io

from app.core.database import get_db
from app.core.deps import get_current_client
from app.models.client import Client
from app.services.report_generator import ReportGenerator
from app.services.chart_generator import ChartGenerator
from app.services.map_generator import MapGenerator

router = APIRouter(prefix="/api/reports", tags=["reports"])


def get_report_generator(
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client)
) -> ReportGenerator:
    """Dependency for report generator scoped to the authenticated client's tenant AND ownership."""
    chart_gen = ChartGenerator()
    map_gen = MapGenerator()
    return ReportGenerator(
        db, chart_gen, map_gen,
        tenant_id=client.tenant_id, client_id=client.client_id,
    )


@router.get("/campaigns/{campaign_code}/csv")
async def download_csv_report(
    campaign_code: str,
    report_format: str = "detailed",
    current_client: Client = Depends(get_current_client),
    report_gen: ReportGenerator = Depends(get_report_generator),
    start_date: str = None, end_date: str = None, vendor_id: str = None, timezone_name: str = 'UTC'
):
    """Download all campaign evidence or the detailed photo CSV."""
    from app.services.report_exports import evidence_csv
    if report_format not in ("detailed", "activity"):
        raise HTTPException(400, "Invalid report format")
    try:
        if report_format == "activity":
            report = await report_gen.get_campaign_report(campaign_code,start_date,end_date,vendor_id,timezone_name)
            content = evidence_csv(report["rows"])
        else:
            content = await report_gen.generate_csv_report(campaign_code,start_date,end_date,vendor_id,timezone_name)
        return StreamingResponse(
            io.StringIO(content), media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=campaign_{campaign_code}_report.csv"}
        )
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.get("/campaigns/{campaign_code}/activity")
async def get_campaign_activity(campaign_code: str, report_gen: ReportGenerator = Depends(get_report_generator),
                                start_date: str = None, end_date: str = None, vendor_id: str = None, timezone_name: str = 'UTC'):
    try:
        return await report_gen.get_campaign_report(campaign_code,start_date,end_date,vendor_id,timezone_name)
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.get("/campaigns/{campaign_code}/geojson")
async def download_geojson_report(
    campaign_code: str,
    current_client: Client = Depends(get_current_client),
    report_gen: ReportGenerator = Depends(get_report_generator),
    start_date: str = None, end_date: str = None, vendor_id: str = None, timezone_name: str = 'UTC'
):
    """
    Download GeoJSON report for a campaign.
    
    Returns GeoJSON FeatureCollection with all photo locations.
    Can be used with mapping libraries like Mapbox, Leaflet, etc.
    
    Requirements: 3.1, 3.2, 3.3, 3.4
    """
    try:
        if start_date or end_date or vendor_id:
            from app.services.report_exports import evidence_geojson
            report = await report_gen.get_campaign_report(campaign_code,start_date,end_date,vendor_id,timezone_name)
            geojson_data = evidence_geojson(report["rows"])
        else:
            geojson_data = await report_gen.generate_geojson_report(campaign_code)
        
        return JSONResponse(
            content=geojson_data,
            headers={
                "Content-Disposition": f"attachment; filename=campaign_{campaign_code}_map.geojson"
            }
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating GeoJSON report: {str(e)}")


@router.get("/campaigns/{campaign_code}/pdf")
async def download_pdf_report(
    campaign_code: str,
    current_client: Client = Depends(get_current_client),
    report_gen: ReportGenerator = Depends(get_report_generator),
    start_date: str = None, end_date: str = None, vendor_id: str = None, timezone_name: str = 'UTC'
):
    """
    Download PDF report for a campaign.
    
    Returns comprehensive PDF report with:
    - Campaign summary
    - Statistics and metrics
    - Verification status charts
    - Photo timeline
    - Vendor performance
    
    Requirements: 3.1, 3.2, 3.3, 3.4
    """
    try:
        # Authorize first: the ownership lookup must run before anything that can fail for
        # every caller (e.g. the PDF renderer being unavailable), so unauthorized or
        # nonexistent campaigns always get the same 404 as the other report endpoints.
        stats = await report_gen.get_campaign_statistics(campaign_code)
        from app.services.pdf_generator import PDFGenerator
        report = await report_gen.get_campaign_report(campaign_code,start_date,end_date,vendor_id,timezone_name)
        stats["report_rows"] = report["rows"]
        if start_date or end_date or vendor_id:
            stats["report_period"] = f"{start_date or 'All'} to {end_date or 'Current'} | {timezone_name} | Vendor: {vendor_id or 'All'}"
        pdf_bytes = PDFGenerator().generate_campaign_report(
            campaign_data=report["campaign"], statistics=stats, chart_images={}
        )

        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename=campaign_{campaign_code}_report.pdf"
            }
        )
    except ImportError as e:
        raise HTTPException(
            status_code=500,
            detail="PDF generation dependencies are unavailable."
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating PDF report: {str(e)}")


@router.get("/campaigns/{campaign_code}/statistics")
async def get_campaign_statistics(
    campaign_code: str,
    current_client: Client = Depends(get_current_client),
    report_gen: ReportGenerator = Depends(get_report_generator)
):
    """
    Get campaign statistics and analytics.
    
    Returns:
    - Total photo count
    - Verification status breakdown
    - Average confidence score
    - Flagged photos count
    - Vendor performance
    - Audit flag distribution
    """
    try:
        stats = await report_gen.get_campaign_statistics(campaign_code)
        return stats
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating statistics: {str(e)}")


@router.get("/campaigns/{campaign_code}/charts/{chart_type}")
async def get_campaign_chart(
    campaign_code: str,
    chart_type: str,
    format: str = "json",
    current_client: Client = Depends(get_current_client),
    report_gen: ReportGenerator = Depends(get_report_generator)
):
    """
    Get chart data for a campaign.
    
    Chart types:
    - verification: Pie chart of verification status distribution
    - confidence: Histogram of confidence scores
    - timeline: Line chart of photos over time
    
    Formats:
    - json: Plotly JSON (for web UI)
    - html: Standalone HTML with embedded chart
    - png: PNG image (for PDF reports)
    """
    valid_types = ['verification', 'confidence', 'timeline']
    valid_formats = ['json', 'html', 'png']
    
    if chart_type not in valid_types:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid chart type. Must be one of: {', '.join(valid_types)}"
        )
    
    if format not in valid_formats:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid format. Must be one of: {', '.join(valid_formats)}"
        )
    
    try:
        chart_data = await report_gen.generate_chart_data(campaign_code, chart_type, format)
        
        if format == 'json':
            return Response(content=chart_data, media_type="application/json")
        elif format == 'html':
            return Response(content=chart_data, media_type="text/html")
        elif format == 'png':
            return Response(content=chart_data, media_type="image/png")
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating chart: {str(e)}")


@router.get("/campaigns/{campaign_code}/dashboard")
async def get_campaign_dashboard(
    campaign_code: str,
    current_client: Client = Depends(get_current_client),
    report_gen: ReportGenerator = Depends(get_report_generator)
):
    """
    Get complete dashboard data for a campaign.
    
    Returns:
    - Campaign statistics
    - All charts in JSON format
    - GeoJSON map data
    
    This endpoint provides all data needed for a web dashboard in one call.
    """
    try:
        stats = await report_gen.get_campaign_statistics(campaign_code)
        geojson_data = await report_gen.generate_geojson_report(campaign_code)
        
        # Generate all charts (parse JSON strings to dicts to avoid double-encoding)
        import json as _json
        charts = {}
        for chart_type in ['verification', 'confidence', 'timeline']:
            try:
                chart_json_str = await report_gen.generate_chart_data(
                    campaign_code, chart_type, 'json'
                )
                charts[chart_type] = _json.loads(chart_json_str) if isinstance(chart_json_str, str) else chart_json_str
            except:
                charts[chart_type] = None
        
        return {
            'statistics': stats,
            'charts': charts,
            'map': geojson_data
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating dashboard: {str(e)}")


@router.get("/statistics")
async def get_aggregate_statistics(
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client)
):
    """Get aggregate statistics across all campaigns."""
    from sqlalchemy import func
    from app.models import Campaign, Photo, Vendor
    from app.models.photo import VerificationStatus
    from app.models.campaign import CampaignStatus
    from app.models.vendor import VendorStatus
    from app.models.vendor_client_association import VendorClientAssociation

    # Client-scoped subqueries for proper data isolation
    client_campaign_ids = select(Campaign.campaign_id).where(Campaign.client_id == client.client_id)
    # Photos: campaign owned by this client; campaign and photo both in this client's tenant.
    from app.core.photo_visibility import photo_visibility_clause
    photo_vis = photo_visibility_clause(client)
    client_vendor_ids = select(VendorClientAssociation.vendor_id).where(VendorClientAssociation.client_id == client.client_id)

    total_photos = (await db.execute(
        select(func.count()).select_from(Photo).where(photo_vis)
    )).scalar() or 0
    verified = (await db.execute(
        select(func.count()).select_from(Photo).where(
            photo_vis, Photo.verification_status == VerificationStatus.VERIFIED
        )
    )).scalar() or 0
    rejected = (await db.execute(
        select(func.count()).select_from(Photo).where(
            photo_vis, Photo.verification_status == VerificationStatus.REJECTED
        )
    )).scalar() or 0
    pending = total_photos - verified - rejected

    total_campaigns = (await db.execute(
        select(func.count()).select_from(Campaign).where(Campaign.client_id == client.client_id)
    )).scalar() or 0
    active_campaigns = (await db.execute(
        select(func.count()).select_from(Campaign).where(
            Campaign.client_id == client.client_id, Campaign.status == CampaignStatus.ACTIVE
        )
    )).scalar() or 0

    total_vendors = (await db.execute(
        select(func.count()).select_from(VendorClientAssociation).where(VendorClientAssociation.client_id == client.client_id)
    )).scalar() or 0
    active_vendors = (await db.execute(
        select(func.count()).select_from(Vendor).where(
            Vendor.vendor_id.in_(client_vendor_ids), Vendor.status == VendorStatus.ACTIVE
        )
    )).scalar() or 0

    # Also count evidence table records (campaign-bound + authorized Quick Capture).
    # Uses the shared visibility predicate so counts match the Gallery/Map surfaces
    # exactly; each evidence row is counted at most once.
    from app.models.evidence import Evidence
    from app.core.evidence_visibility import evidence_visibility_clause
    _vis = evidence_visibility_clause(client)
    evidence_total = (await db.execute(
        select(func.count()).select_from(Evidence).where(_vis)
    )).scalar() or 0
    evidence_verified = (await db.execute(
        select(func.count()).select_from(Evidence).where(
            _vis, Evidence.verification_status == "verified"
        )
    )).scalar() or 0
    evidence_rejected = (await db.execute(
        select(func.count()).select_from(Evidence).where(
            _vis, Evidence.verification_status == "rejected"
        )
    )).scalar() or 0
    evidence_pending = evidence_total - evidence_verified - evidence_rejected

    return {
        "total_photos": total_photos + evidence_total,
        "verified_photos": verified + evidence_verified,
        "failed_photos": rejected + evidence_rejected,
        "pending_photos": pending + evidence_pending,
        "total_campaigns": total_campaigns,
        "active_campaigns": active_campaigns,
        "total_vendors": total_vendors,
        "active_vendors": active_vendors,
    }

@router.get("/campaigns")
async def get_campaigns_report(
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client)
):
    """Get campaign-level report data."""
    from sqlalchemy import func
    from app.models import Campaign, Photo
    from app.core.photo_visibility import photo_visibility_clause, owned_campaigns_subquery
    photo_vis = photo_visibility_clause(client)

    campaigns = await db.execute(
        select(Campaign).where(Campaign.campaign_id.in_(owned_campaigns_subquery(client))).order_by(Campaign.created_at.desc())
    )
    from app.models.photo import VerificationStatus
    result = []
    for c in campaigns.scalars().all():
        photo_count = (await db.execute(
            select(func.count()).select_from(Photo).where(Photo.campaign_id == c.campaign_id, photo_vis)
        )).scalar() or 0
        verified_count = (await db.execute(
            select(func.count()).select_from(Photo).where(
                Photo.campaign_id == c.campaign_id,
                photo_vis,
                Photo.verification_status == VerificationStatus.VERIFIED
            )
        )).scalar() or 0
        result.append({
            "campaign_id": str(c.campaign_id),
            "campaign_code": c.campaign_code,
            "campaign_name": c.name,
            "name": c.name,
            "status": c.status.value if hasattr(c.status, 'value') else str(c.status),
            "campaign_type": c.campaign_type,
            "photo_count": photo_count,
            "verified_count": verified_count,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        })
    return result

@router.get("/vendors")
async def get_vendors_report(
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client)
):
    """Get vendor-level report data."""
    from sqlalchemy import func
    from app.models import Vendor, Photo
    from app.models.vendor_client_association import VendorClientAssociation
    from app.core.photo_visibility import photo_visibility_clause
    # Count only photos in campaigns THIS client owns, even if the vendor also works for other clients.
    photo_vis = photo_visibility_clause(client)

    vendors = await db.execute(
        select(Vendor).join(
            VendorClientAssociation, Vendor.vendor_id == VendorClientAssociation.vendor_id
        ).where(VendorClientAssociation.client_id == client.client_id)
    )
    from app.models.photo import VerificationStatus
    result = []
    for v in vendors.scalars().all():
        photo_count = (await db.execute(
            select(func.count()).select_from(Photo).where(Photo.vendor_id == v.vendor_id, photo_vis)
        )).scalar() or 0
        verified_count = (await db.execute(
            select(func.count()).select_from(Photo).where(
                Photo.vendor_id == v.vendor_id,
                photo_vis,
                Photo.verification_status == VerificationStatus.VERIFIED
            )
        )).scalar() or 0
        result.append({
            "vendor_id": v.vendor_id,
            "vendor_name": v.name,
            "name": v.name,
            "status": v.status.value if hasattr(v.status, 'value') else str(v.status),
            "photo_count": photo_count,
            "verified_count": verified_count,
            "verification_rate": (verified_count / photo_count) if photo_count > 0 else 0,
        })
    return result

@router.get("/time-series")
async def get_time_series(
    start: str = None,
    end: str = None,
    db: AsyncSession = Depends(get_db),
    client: Client = Depends(get_current_client)
):
    """Get photo upload time series data."""
    from sqlalchemy import func, cast, Date
    from app.models import Photo, Campaign
    from datetime import datetime, timedelta, timedelta

    client_campaign_ids = select(Campaign.campaign_id).where(Campaign.client_id == client.client_id)
    # Photos: campaign owned by this client; campaign and photo both in this client's tenant.
    from app.core.photo_visibility import photo_visibility_clause
    photo_vis = photo_visibility_clause(client)
    query = select(
        cast(Photo.created_at, Date).label("date"),
        func.count().label("count")
    ).where(photo_vis)

    if start:
        query = query.where(Photo.created_at >= datetime.fromisoformat(start))
    if end:
        query = query.where(Photo.created_at <= datetime.fromisoformat(end) + timedelta(days=1))

    query = query.group_by(cast(Photo.created_at, Date)).order_by(cast(Photo.created_at, Date))
    result = await db.execute(query)
    return [{"date": str(row.date), "photo_count": row.count, "count": row.count} for row in result.all()]


@router.get("/table-data")
async def get_table_data(
    start_date: str = None, end_date: str = None,
    db: AsyncSession = Depends(get_db), client: Client = Depends(get_current_client),
    vendor_id: str = None, campaign_code: str = None, timezone_name: str = "UTC"
):
    from app.services.report_data import load_report_rows
    return await load_report_rows(db, client, start_date, end_date,
                                  vendor_id=vendor_id, campaign_code=campaign_code, timezone_name=timezone_name)


@router.get("/export/{report_format}")
async def export_report(
    report_format: str, start_date: str = None, end_date: str = None,
    vendor_id: str = None, campaign_code: str = None, timezone_name: str = "UTC",
    db: AsyncSession = Depends(get_db), client: Client = Depends(get_current_client)
):
    from app.services.report_data import load_report_rows
    from app.services.report_exports import evidence_csv, evidence_pdf, evidence_geojson
    if report_format not in ("csv","pdf","geojson"):
        raise HTTPException(400,"Unsupported report format")
    rows = await load_report_rows(db, client, start_date, end_date,
                                  vendor_id=vendor_id, campaign_code=campaign_code, timezone_name=timezone_name)
    filename = f"trustcapture-report.{report_format}"
    headers = {"Content-Disposition": f"attachment; filename={filename}"}
    if report_format == "csv":
        return StreamingResponse(io.StringIO(evidence_csv(rows)),media_type="text/csv",headers=headers)
    if report_format == "pdf":
        period = f"{start_date or 'All'} to {end_date or 'Current'} | {timezone_name} | Vendor: {vendor_id or 'All'}"
        return Response(content=evidence_pdf(rows,start_date,end_date,period=period),media_type="application/pdf",headers=headers)
    return JSONResponse(content=evidence_geojson(rows),media_type="application/geo+json",headers=headers)
