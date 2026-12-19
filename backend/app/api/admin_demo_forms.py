"""Authenticated, synthetic template library independent of customer form issuance."""
import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from app.core.admin_deps import get_current_admin

router = APIRouter(prefix="/api/admin/demo-forms", tags=["admin-demo-forms"],
                   dependencies=[Depends(get_current_admin)])

ASSETS = Path(__file__).resolve().parents[1] / "demo_forms"
DEMO_IDS = (
    "elevator-amc-door-service",
    "lift-handover-threshold-review",
    "escalator-step-skirt-service",
)
PRIVATE_HEADERS = {"Cache-Control": "private, no-store"}


def demo_path(demo_id: str, extension: str) -> Path:
    if demo_id not in DEMO_IDS:
        raise HTTPException(404, "Demo form not found")
    return ASSETS / f"{demo_id}.{extension}"


@router.get("")
async def list_demo_forms():
    forms = []
    for demo_id in DEMO_IDS:
        packet = json.loads(demo_path(demo_id, "json").read_text(encoding="utf-8"))
        forms.append({
            "demo_id": demo_id,
            "title": packet["title"],
            "summary": packet["summary"],
            "demo_version": packet["demo_version"],
            "observation_count": len(packet["observations"]),
            "json_path": f"/api/admin/demo-forms/{demo_id}/json",
            "pdf_path": f"/api/admin/demo-forms/{demo_id}/pdf",
        })
    return JSONResponse({"forms": forms}, headers=PRIVATE_HEADERS)


@router.get("/{demo_id}/json", response_class=FileResponse,
            responses={200: {"content": {"application/json": {}}}})
async def demo_json(demo_id: str):
    return FileResponse(demo_path(demo_id, "json"), media_type="application/json",
                        filename=f"{demo_id}.json", headers=PRIVATE_HEADERS,
                        content_disposition_type="inline")


@router.get("/{demo_id}/pdf", response_class=FileResponse,
            responses={200: {"content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}}})
async def demo_pdf(demo_id: str):
    return FileResponse(demo_path(demo_id, "pdf"), media_type="application/pdf",
                        filename=f"{demo_id}.pdf", headers=PRIVATE_HEADERS,
                        content_disposition_type="inline")
