
import asyncio
import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text

from app.main import app
from app.core.database import AsyncSessionLocal, engine
from app.core.security import create_access_token
from app.models.photo import Photo, VerificationStatus
from app.models.sensor_data import SensorData
from app.models.evidence import Evidence
from app.models.vendor_track import VendorTrack
from app.services.report_exports import evidence_csv, table_pdf

TENANT = "5276a009-016b-4dfe-8c41-66fff93021b8"
OWNER = "aced78f0-4dae-46c1-bdea-aafa810cb92c"
CAMPAIGN = "8b127b6f-94ea-4241-bb4c-4352c29899d3"
OTHER = "fd85b2d2-1e14-4a20-91fb-20a38af56978"
OTHER_TENANT = "1d195654-dba8-45b1-8f2c-aa44f558af01"

def auth(owner, tenant):
    return {"Authorization": "Bearer "+create_access_token({"sub": owner, "type":"client"}),
            "X-Tenant-ID": tenant}

async def main():
    async with engine.connect() as db:
        name, revision = (await db.execute(text("SELECT current_database(),version_num FROM alembic_version"))).one()
    assert name.startswith("tc_reports_export_") and revision == "034_evidence_upload_attempt"

    pid, eid, qid, modern_photo, delayed = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    stamp = datetime(2026,12,20,12,0,tzinfo=timezone.utc)
    async with AsyncSessionLocal.begin() as db:
        vendor = await db.scalar(text("""
            SELECT a.vendor_id FROM campaign_vendor_assignments a
            JOIN vendors v ON v.vendor_id=a.vendor_id
            WHERE a.campaign_id=CAST(:campaign AS uuid)
              AND v.tenant_id=CAST(:tenant AS uuid)
            ORDER BY a.vendor_id
            LIMIT 1
        """), {"campaign":CAMPAIGN,"owner":OWNER,"tenant":TENANT})
        assert vendor, "No synthetic assigned vendor"
        campaign_code = await db.scalar(text("SELECT campaign_code FROM campaigns WHERE campaign_id=CAST(:campaign AS uuid)"), {"campaign":CAMPAIGN})
        await db.execute(text("""
            INSERT INTO vendor_client_associations (
                association_id, vendor_id, client_id, tenant_id, status, enrolled_at
            ) VALUES (
                gen_random_uuid(), :vendor, CAST(:owner AS uuid),
                CAST(:tenant AS uuid), 'active', now()
            ) ON CONFLICT (vendor_id, client_id)
            DO UPDATE SET status='active', deactivated_at=NULL
        """), {"vendor":vendor, "owner":OWNER, "tenant":TENANT})
        db.add(Photo(photo_id=pid,tenant_id=UUID(TENANT),campaign_id=UUID(CAMPAIGN),
                     vendor_id=vendor,capture_timestamp=stamp,upload_timestamp=stamp,
                     created_at=stamp,s3_key="synthetic-report-export",verification_status=VerificationStatus.VERIFIED,
                     verification_confidence=0.95,verification_flags=[]))
        await db.flush()
        db.add(SensorData(photo_id=pid,gps_latitude=19.035145,gps_longitude=72.86632,gps_accuracy=5))
        db.add(Evidence(evidence_id=eid,tenant_id=UUID(TENANT),campaign_id=UUID(CAMPAIGN),
                        vendor_id=vendor,evidence_type="video",capture_timestamp=stamp,created_at=stamp,
                        verification_status="flagged",verification_confidence=0.65,verification_flags=["synthetic, review"],
                        latitude=19.035145,longitude=72.86632,accuracy=5))
        db.add(Evidence(evidence_id=qid,tenant_id=UUID(TENANT),campaign_id=None,vendor_id=vendor,
                        evidence_type="photo",capture_timestamp=stamp,created_at=stamp,
                        verification_status="pending",verification_flags=[],latitude=19.035145,longitude=72.86632))
        db.add(Evidence(evidence_id=modern_photo,tenant_id=UUID(TENANT),campaign_id=UUID(CAMPAIGN),vendor_id=vendor,
                        evidence_type="photo",capture_timestamp=stamp,created_at=stamp,
                        verification_status="verified",verification_flags=[],latitude=19.035145,longitude=72.86632))
        db.add(Evidence(evidence_id=delayed,tenant_id=UUID(TENANT),campaign_id=UUID(CAMPAIGN),vendor_id=vendor,
                        evidence_type="photo",capture_timestamp=datetime(2026,12,19,20,0,tzinfo=timezone.utc),
                        created_at=datetime(2026,12,21,12,0,tzinfo=timezone.utc),
                        verification_status="verified",verification_flags=[],latitude=19.035145,longitude=72.86632))
        await db.execute(text("UPDATE campaigns SET start_date='2026-12-01',end_date='2026-12-31' WHERE campaign_id=CAST(:campaign AS uuid)"),{"campaign":CAMPAIGN})
        from datetime import date
        db.add(VendorTrack(tenant_id=UUID(TENANT),vendor_id=vendor,track_date=date(2026,12,20),
                           points=[{"lat":19.035145,"lon":72.86632,"timestamp_ms":int(stamp.timestamp()*1000)}],
                           point_count=1,start_time=stamp,end_time=stamp,duration_seconds=0,total_distance_meters=0))
    print("PASS synthetic legacy photo, current video and Quick Capture seeded",flush=True)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://local") as c:
        params={"start_date":"2026-12-20","end_date":"2026-12-20"}
        owner=auth(OWNER,TENANT)
        async def get(path, headers=owner, dates=params):
            r=await c.get(path,headers=headers,params=dates)
            assert r.status_code==200,(path,r.status_code,r.text[:300])
            return r
        table=(await get("/api/reports/table-data")).json()
        export=await get("/api/reports/export/csv")
        rows=list(csv.DictReader(io.StringIO(export.text)))
        assert Counter(r["photo_id"] for r in table)==Counter(r["photo_id"] for r in rows)
        ids={r["photo_id"] for r in rows}
        assert {str(pid),str(eid),str(qid),str(modern_photo)} <= ids
        assert str(delayed) not in ids
        video=next(r for r in rows if r["photo_id"]==str(eid))
        assert video["evidence_type"]=="video" and video["rejection_reasons"]=="synthetic, review"
        print("PASS report table and CSV return identical authorized records",len(rows),flush=True)
        Path("/output/evidence.csv").write_text(export.text)
        pdf=await get("/api/reports/export/pdf")
        assert pdf.content.startswith(b"%PDF-")
        Path("/output/evidence.pdf").write_bytes(pdf.content)
        expected={"evidence_count":len(rows),"vendor":vendor}
        other=auth(OTHER,OTHER_TENANT)
        foreign=list(csv.DictReader(io.StringIO((await get("/api/reports/export/csv",other)).text)))
        assert not ids.intersection({r["photo_id"] for r in foreign})
        print("PASS cross-tenant export isolation",flush=True)
        empty={"start_date":"1900-01-01","end_date":"1900-01-01"}
        assert not (await get("/api/reports/table-data",dates=empty)).json()
        assert not list(csv.DictReader(io.StringIO((await get("/api/reports/export/csv",dates=empty)).text)))
        Path("/output/empty.pdf").write_bytes((await get("/api/reports/export/pdf",dates=empty)).content)
        print("PASS empty period exports",flush=True)
        visits=(await get("/api/reports/site-visits")).json()
        visit_csv=(await get("/api/reports/site-visits/export/csv")).text
        assert sum(r["total_captures"] for r in visits["rows"])>=2
        assert "Text Notes" in visit_csv.splitlines()[0]
        Path("/output/site-visits.csv").write_text(visit_csv)
        Path("/output/site-visits.pdf").write_bytes((await get("/api/reports/site-visits/export/pdf")).content)
        print("PASS Site Visits CSV and PDF",flush=True)
        prefix=f"/api/reports/campaigns/{campaign_code}"
        activity=(await get(prefix+"/activity",dates={})).json()
        campaign_ids={r["photo_id"] for r in activity["rows"]}
        assert {str(pid),str(eid),str(modern_photo)} <= campaign_ids and str(qid) not in campaign_ids
        campaign_csv=list(csv.DictReader(io.StringIO((await get(prefix+"/csv",dates={"report_format":"activity"})).text)))
        assert Counter(row["photo_id"] for row in campaign_csv)==Counter(row["photo_id"] for row in activity["rows"])
        detailed=list(csv.DictReader(io.StringIO((await get(prefix+"/csv",dates={})).text)))
        assert {str(pid),str(modern_photo)} <= {row["Photo ID"] for row in detailed}
        geo=(await get(prefix+"/geojson",dates={})).json()
        geo_ids={str(f["properties"]["photo_id"]) for f in geo["features"]}
        assert {str(pid),str(eid),str(modern_photo)} <= geo_ids and str(qid) not in geo_ids
        Path("/output/campaign.pdf").write_bytes((await get(prefix+"/pdf",dates={})).content)
        expected["campaign_count"]=len(activity["rows"])
        Path("/output/expected.json").write_text(json.dumps(expected))
        for endpoint in ("/activity","/csv","/pdf","/geojson"):
            assert (await c.get(prefix+endpoint,headers=other)).status_code==404
        print("PASS campaign activity, detailed CSV, PDF, GeoJSON and foreign-owner denial",flush=True)
        selected={"start_date":"2026-12-20","end_date":"2026-12-20","vendor_id":vendor,"timezone_name":"Asia/Kolkata"}
        filtered=(await get("/api/reports/table-data",dates=selected)).json()
        filtered_ids={row["photo_id"] for row in filtered}
        assert str(delayed) in filtered_ids and all(row["vendor_id"]==vendor for row in filtered)
        selected_csv=list(csv.DictReader(io.StringIO((await get("/api/reports/export/csv",dates=selected)).text)))
        assert {row["photo_id"] for row in selected_csv}==filtered_ids
        selected_geo=(await get("/api/reports/export/geojson",dates=selected)).json()
        assert {f["properties"]["photo_id"] for f in selected_geo["features"]}==filtered_ids
        map_data=(await get("/api/photos/locations",dates=selected)).json()
        map_ids={f["properties"]["photo_id"] for f in map_data["features"]}
        assert {str(pid),str(eid),str(modern_photo),str(delayed)}<=map_ids
        map_csv=list(csv.DictReader(io.StringIO((await get("/api/photos/locations/export/csv",dates=selected)).text)))
        assert {row["photo_id"] for row in map_csv}==map_ids
        map_geo=(await get("/api/photos/locations/export/geojson",dates=selected)).json()
        assert {f["properties"]["photo_id"] for f in map_geo["features"]}==map_ids
        Path("/output/map-filtered.pdf").write_bytes((await get("/api/photos/locations/export/pdf",dates=selected)).content)
        visits_filtered=(await get("/api/reports/site-visits",dates=selected)).json()
        assert all(row["vendor_id"]==vendor for row in visits_filtered["rows"])
        visit_geo=(await get("/api/reports/site-visits/export/geojson",dates=selected)).json()
        assert str(delayed) in {f["properties"]["photo_id"] for f in visit_geo["features"]}
        campaign_filtered=(await get(prefix+"/activity",dates=selected)).json()["rows"]
        campaign_filtered_ids={row["photo_id"] for row in campaign_filtered}
        assert str(delayed) in campaign_filtered_ids and str(qid) not in campaign_filtered_ids
        campaign_csv=list(csv.DictReader(io.StringIO((await get(prefix+"/csv",dates=selected|{"report_format":"activity"})).text)))
        assert {row["photo_id"] for row in campaign_csv}==campaign_filtered_ids
        campaign_geo=(await get(prefix+"/geojson",dates=selected)).json()
        assert {f["properties"]["photo_id"] for f in campaign_geo["features"]}==campaign_filtered_ids
        Path("/output/campaign-filtered.pdf").write_bytes((await get(prefix+"/pdf",dates=selected)).content)
        print("PASS filtered campaign activity and all export formats",flush=True)
        print("PASS IST capture-date filtering including delayed media; report, map and site downloads agree",flush=True)
        track_params={"start_date":"2026-12-20","end_date":"2026-12-20","vendor_id":vendor}
        tracks=(await get("/api/tracks/summary",dates=track_params)).json()["rows"]
        assert tracks and all(row["vendor_id"]==vendor for row in tracks)
        track_csv=list(csv.DictReader(io.StringIO((await get("/api/tracks/export/csv",dates=track_params)).text)))
        assert {row["track_id"] for row in tracks}=={row["track_id"] for row in track_csv}
        track_geo=(await get("/api/tracks/export/geojson",dates=track_params)).json()
        assert {f["id"] for f in track_geo["features"]}=={row["track_id"] for row in tracks}
        Path("/output/tracking-filtered.pdf").write_bytes((await get("/api/tracks/export/pdf",dates=track_params)).content)
        assert not (await get("/api/tracks/summary",other,track_params)).json()["rows"]
        assert not (await get("/api/photos/locations",other,selected)).json()["features"]
        print("PASS filtered tracking exports and tenant isolation",flush=True)
        # More than 100 rows must survive PDF pagination.
        long=table_pdf("Pagination test","Synthetic records","101 rows",["ID","Description"],
                       [[f"ROW-{n:03d}","Synthetic fixture"] for n in range(1,102)],(30,100))
        Path("/output/pagination.pdf").write_bytes(long)
        bad=evidence_csv([{"photo_id":"test","vendor_name":"=1+1","rejection_reasons":["comma, test"]}])
        assert list(csv.DictReader(io.StringIO(bad)))[0]["vendor_name"]=="'=1+1"
        print("PASS spreadsheet-safe text escaping",flush=True)
    await engine.dispose()

asyncio.run(main())
