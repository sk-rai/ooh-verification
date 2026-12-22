
"""Customer attendance and field activity reports."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.deps import get_current_client
from app.models.client import Client
from app.services.attendance_report import attendance_report, attendance_csv, attendance_pdf, attendance_geojson

router=APIRouter(prefix="/api/reports/attendance",tags=["attendance"])

@router.get("")
async def get_attendance(start_date: str,end_date: str,vendor_id: str=None,timezone_name: str="Asia/Kolkata",
                         db: AsyncSession=Depends(get_db),client: Client=Depends(get_current_client)):
    return await attendance_report(db,client,start_date,end_date,vendor_id,timezone_name)

@router.get("/export/{report_format}")
async def export_attendance(report_format: str,start_date: str,end_date: str,vendor_id: str=None,
                            timezone_name: str="Asia/Kolkata",detail: str="daily",
                            db: AsyncSession=Depends(get_db),client: Client=Depends(get_current_client)):
    if report_format not in ("csv","pdf","geojson") or detail not in ("daily","sites","monthly"):
        raise HTTPException(400,"Unsupported attendance report format")
    report=await attendance_report(db,client,start_date,end_date,vendor_id,timezone_name)
    headers={"Content-Disposition":f"attachment; filename=trustcapture-attendance.{report_format}"}
    if report_format=="csv":
        return Response(attendance_csv(report,detail),media_type="text/csv",headers=headers)
    if report_format=="pdf":
        return Response(attendance_pdf(report,client.company_name or "Customer"),media_type="application/pdf",headers=headers)
    return JSONResponse(attendance_geojson(report),media_type="application/geo+json",headers=headers)
