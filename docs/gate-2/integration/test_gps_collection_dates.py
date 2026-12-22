
import asyncio,csv,io,json
from collections import Counter
from datetime import date,datetime,timezone
from pathlib import Path
from uuid import UUID,uuid4
import httpx
from sqlalchemy import text,select
from app.main import app
from app.core.database import AsyncSessionLocal,engine
from app.core.security import create_access_token
from app.models.client import Client
from app.models.vendor import Vendor
from app.models.vendor_client_association import VendorClientAssociation
from app.models.vendor_track import VendorTrack
from app.models.campaign import Campaign,CampaignType
from app.models.campaign_vendor_assignment import CampaignVendorAssignment
from app.models.location_profile import LocationProfile
from app.models.evidence import Evidence

tenant=UUID("5276a009-016b-4dfe-8c41-66fff93021b8")
owner=UUID("aced78f0-4dae-46c1-bdea-aafa810cb92c")
sibling=uuid4()
foreign=UUID("fd85b2d2-1e14-4a20-91fb-20a38af56978")
foreign_tenant=UUID("1d195654-dba8-45b1-8f2c-aa44f558af01")
def token(client,tenant_id):
    return {"Authorization":"Bearer "+create_access_token({"sub":str(client),"type":"client"}),
            "X-Tenant-ID":str(tenant_id)}
def ts(day,hour,minute=0):
    return datetime(2026,12,day,hour,minute,tzinfo=timezone.utc)

async def main():
    async with engine.connect() as db:
        current,revision=(await db.execute(text("SELECT current_database(),version_num FROM alembic_version"))).one()
        assert current.startswith("tc_attendance_")
        assert (await db.execute(text("SELECT to_regclass('public.vendor_activity_events') IS NOT NULL"))).scalar_one(), "Attendance migration required"
    active="A"+uuid4().hex[:5].upper()
    absent="N"+uuid4().hex[:5].upper()
    campaign=uuid4()
    code="CAM-ATT-"+uuid4().hex[:8].upper()
    async with AsyncSessionLocal.begin() as db:
        db.add(Client(client_id=sibling,tenant_id=tenant,email=f"{sibling}@example.invalid",
                      password_hash="synthetic",company_name="Synthetic sibling",phone_number="+15550110009",country="India"))
        db.add_all([
            Vendor(vendor_id=active,tenant_id=tenant,name="Attendance Active Fixture",phone_number="+15550110101",created_by_client_id=owner,created_at=ts(1,0)),
            Vendor(vendor_id=absent,tenant_id=tenant,name="Attendance No Record Fixture",phone_number="+15550110102",created_by_client_id=owner,created_at=ts(1,0)),
            Campaign(campaign_id=campaign,tenant_id=tenant,client_id=owner,campaign_code=code,
                name="Attendance synthetic sites",campaign_type=CampaignType.PROPERTY_MANAGEMENT,start_date=ts(18,0),end_date=ts(25,0)),
        ])
        await db.flush()
        db.add_all([
            VendorClientAssociation(vendor_id=active,client_id=owner,tenant_id=tenant,enrolled_at=ts(18,0)),
            VendorClientAssociation(vendor_id=absent,client_id=owner,tenant_id=tenant,enrolled_at=ts(19,0)),
            CampaignVendorAssignment(campaign_id=campaign,vendor_id=active,assigned_at=ts(18,0)),
            LocationProfile(campaign_id=campaign,expected_latitude=19.12345,expected_longitude=72.54321,tolerance_meters=25,resolved_address="Fixture evidence site"),
            LocationProfile(campaign_id=campaign,expected_latitude=19.12445,expected_longitude=72.54321,tolerance_meters=25,resolved_address="Fixture GPS-only site"),
        ])
        for stamp,status in [(ts(19,20),"verified"),(ts(20,3),"flagged")]:
            db.add(Evidence(evidence_id=uuid4(),tenant_id=tenant,campaign_id=campaign,vendor_id=active,
                            evidence_type="photo",capture_timestamp=stamp,created_at=ts(21,8),
                            latitude=19.12345,longitude=72.54321,verification_status=status,verification_flags=[]))
        p1={"lat":19.12345,"lon":72.54321,"timestamp_ms":int(ts(19,20).timestamp()*1000)}
        p2={"lat":19.12445,"lon":72.54321,"timestamp_ms":int(ts(19,20,2).timestamp()*1000)}
        # Simulate historical store dates that differ from the two samples' collection time.
        db.add(VendorTrack(tenant_id=tenant,vendor_id=active,track_date=date(2026,12,20),points=[p1],point_count=1))
        db.add(VendorTrack(tenant_id=tenant,vendor_id=active,track_date=date(2026,12,21),points=[p1,p2],point_count=2))
    print("PASS attendance synthetic roster, two sites, delayed evidence and GPS retries seeded",flush=True)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://local") as c:
        params={"start_date":"2026-12-20","end_date":"2026-12-21","timezone_name":"Asia/Kolkata"}
        headers=token(owner,tenant)
        async def call(path,params=params,headers=headers):
            r=await c.get(path,params=params,headers=headers)
            assert r.status_code==200,(path,r.status_code,r.text[:500])
            return r
        report=(await call("/api/reports/attendance")).json()
        rows=report["rows"]
        assert len({(r["vendor_id"],r["date"]) for r in rows})==len(rows)
        selected=next(r for r in rows if r["vendor_id"]==active and r["date"]=="2026-12-20")
        assert selected["media_count"]==2 and selected["evidence_site_matches"]==1
        assert selected["verified_evidence_sites"]==1
        assert selected["gps_points"]==2 and selected["gps_only_sites"]==1
        assert selected["activity_status"]=="field_activity"
        assert selected["app_open_observed"] is None
        day2=next(r for r in rows if r["vendor_id"]==active and r["date"]=="2026-12-21")
        assert day2["media_count"]==0 and day2["gps_points"]==0
        print("PASS IST day attribution, late uploads, deduplication and distinct site matching",flush=True)
        absent_rows=[r for r in rows if r["vendor_id"]==absent]
        assert len(absent_rows)==2 and all(r["activity_status"]=="no_recorded_activity" for r in absent_rows)
        assert all(r["latest_login_observed"] is None and r["app_open_observed"] is None for r in absent_rows)
        print("PASS zero-activity roster included and historical app opening unknown",flush=True)
        selected_params=params|{"vendor_id":active}
        filtered=(await call("/api/reports/attendance",selected_params)).json()
        assert len(filtered["rows"])==2 and all(r["vendor_id"]==active for r in filtered["rows"])
        csv_text=(await call("/api/reports/attendance/export/csv",selected_params)).text
        csv_rows=list(csv.DictReader(io.StringIO(csv_text)))
        assert len(csv_rows)==len(filtered["rows"])
        assert all(r["vendor_id"]==active for r in csv_rows)
        assert csv_rows[0]["app_open_observed"]=="Unknown"
        sites_text=(await call("/api/reports/attendance/export/csv",selected_params|{"detail":"sites"})).text
        assert len(list(csv.DictReader(io.StringIO(sites_text))))==2
        geo=(await call("/api/reports/attendance/export/geojson",selected_params)).json()
        assert len(geo["features"])==2 and all(f["properties"]["vendor_id"]==active for f in geo["features"])
        pdf=await call("/api/reports/attendance/export/pdf",selected_params)
        assert pdf.content.startswith(b"%PDF-")
        Path("/output/attendance.pdf").write_bytes(pdf.content)
        Path("/output/attendance.csv").write_text(csv_text)
        Path("/output/sites.csv").write_text(sites_text)
        print("PASS filtered attendance JSON, CSV, PDF and GeoJSON",flush=True)
        for other in (token(sibling,tenant),token(foreign,foreign_tenant)):
            hidden=(await call("/api/reports/attendance",selected_params,other)).json()
            assert not hidden["rows"] and not hidden["site_details"]
            hidden_csv=(await call("/api/reports/attendance/export/csv",selected_params,other)).text
            assert not list(csv.DictReader(io.StringIO(hidden_csv)))
        print("PASS same-tenant customer and cross-tenant attendance isolation",flush=True)
        invalid=await c.get("/api/reports/attendance",headers=headers,params={"start_date":"2026-12-22","end_date":"2026-12-20"})
        assert invalid.status_code==400
        print("PASS date validation",flush=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://local") as c:
        headers={"Authorization":"Bearer "+create_access_token({"sub":str(owner),"type":"vendor","vendor_id":active}),"X-Tenant-ID":str(tenant)}
        new1={"lat":19.12345,"lon":72.54321,"timestamp_ms":int(ts(19,21).timestamp()*1000)}
        new2={"lat":19.12445,"lon":72.54321,"timestamp_ms":int(ts(20,2).timestamp()*1000)}
        batch={"points":[p1,new1,new2,new2]}
        replies=await asyncio.gather(*[c.post("/api/tracks/sync",headers=headers,json=batch) for _ in range(2)])
        assert all(r.status_code==200 for r in replies),[(r.status_code,r.text) for r in replies]
        assert all(r.json()["points_received"]==4 and "track_id" in r.json() for r in replies)
        async with AsyncSessionLocal() as db:
            tracks=(await db.execute(select(VendorTrack).where(VendorTrack.vendor_id==active))).scalars().all()
            samples=[(t.track_date,p["timestamp_ms"]) for t in tracks for p in t.points]
            assert samples.count((date(2026,12,19),new1["timestamp_ms"]))==1
            assert samples.count((date(2026,12,20),new2["timestamp_ms"]))==1
            assert sum(stamp==p1["timestamp_ms"] for _,stamp in samples)==2
            assert len(samples)==5,samples
        print("PASS multi-day offline sync, concurrent retries and legacy replay deduplication",flush=True)
        for day,point in [("2026-12-19",new1),("2026-12-20",new2)]:
            r=await c.get("/api/tracks/me",headers=headers,params={"date":day})
            assert r.status_code==200 and point in r.json()["points"],r.text
        print("PASS Android self-read of original collection dates",flush=True)
        wrong={**headers,"X-Tenant-ID":str(foreign_tenant)}
        r=await c.post("/api/tracks/sync",headers=wrong,json=batch)
        assert r.status_code==403,r.text
        bad=await c.post("/api/tracks/sync",headers=headers,json={"points":[new1,{"lat":91,"lon":0,"timestamp_ms":new2["timestamp_ms"]+1}]})
        assert bad.status_code==422,bad.text
        async with AsyncSessionLocal() as db:
            tracks=(await db.execute(select(VendorTrack).where(VendorTrack.vendor_id==active))).scalars().all()
            assert sum(len(t.points) for t in tracks)==5
        print("PASS invalid GPS batch atomicity and tenant mismatch rejection",flush=True)
    await engine.dispose()
asyncio.run(main())
