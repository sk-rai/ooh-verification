import asyncio,json,os
from datetime import date,datetime,timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit
from uuid import UUID
import asyncpg

HOST="dpg-dce14e8u01pc73c0gndg-a"
DB="tc_gate2_acceptance"
OWNER="tc_gate2_acceptance_user"
TENANT=UUID("9a0b9a26-61a9-42f5-a9e7-b44881fbbf47")
CLIENT=UUID("f0cdffcb-71f0-4086-8ef0-82410e2ef294")
VENDOR="HCP9CO"
DAY=date(2026,12,23)
EXPECTED={
    UUID("07b3408d-d4cc-49a4-825a-a8b56d3e529b"):("duty_start",datetime.fromisoformat("2026-12-23T07:21:47.943+00:00"),CLIENT),
    UUID("eee861a8-c65a-49c6-9b4d-3ca213ae4c76"):("duty_end",datetime.fromisoformat("2026-12-23T08:01:20.093+00:00"),CLIENT),
    UUID("33ba84f5-a4d6-4ca9-ba2d-fd35b2ce75f5"):("app_open",None,None),
}

async def main():
    url=os.environ["STAGING_MIGRATION_DATABASE_URL"].replace("postgresql+asyncpg://","postgresql://",1)
    parsed=urlsplit(url)
    assert (parsed.hostname,parsed.path,parsed.username)==(HOST,"/"+DB,OWNER)
    conn=await asyncpg.connect(url,timeout=20)
    try:
        async with conn.transaction(readonly=True):
            row=await conn.fetchrow("SELECT current_database() AS db,current_user AS role,version_num FROM alembic_version")
            assert dict(row)=={"db":DB,"role":OWNER,"version_num":"036_merge_gate3_attendance"},dict(row)
            rows=await conn.fetch("""
                SELECT event_id,event_type,client_id,occurred_at,received_at
                FROM vendor_activity_events
                WHERE tenant_id=$1 AND vendor_id=$2 AND event_id=ANY($3::uuid[])
                ORDER BY occurred_at
            """,TENANT,VENDOR,list(EXPECTED))
            assert len(rows)==3 and len({row['event_id'] for row in rows})==3,[dict(r) for r in rows]
            for row in rows:
                kind,stamp,client=EXPECTED[row['event_id']]
                assert row['event_type']==kind and row['client_id']==client,dict(row)
                if stamp: assert row['occurred_at']==stamp,dict(row)
                else: assert row['occurred_at'].date()==DAY,dict(row)
                print("Event:",dict(row),flush=True)
            seconds=(EXPECTED[UUID('eee861a8-c65a-49c6-9b4d-3ca213ae4c76')][1]-EXPECTED[UUID('07b3408d-d4cc-49a4-825a-a8b56d3e529b')][1]).total_seconds()
            print(f"PASS exact duty timestamps and three unique event IDs; declared span {seconds:.3f} seconds",flush=True)
            tracks=await conn.fetch("""
                SELECT track_id,track_date,points,point_count,total_distance_meters,start_time,end_time
                FROM vendor_tracks WHERE tenant_id=$1 AND vendor_id=$2 AND track_date=$3
            """,TENANT,VENDOR,DAY)
            assert len(tracks)==1,len(tracks)
            track=tracks[0];points=json.loads(track['points']) if isinstance(track['points'],str) else track['points']
            assert len(points)==track['point_count'] and len(points)>=11
            timestamps=[int(p['timestamp_ms']) for p in points]
            assert len(set(timestamps))==len(timestamps)
            assert all(datetime.fromtimestamp(ms/1000,timezone.utc).date()==DAY for ms in timestamps)
            print("GPS track:",{key:track[key] for key in ('track_id','track_date','point_count','total_distance_meters','start_time','end_time')},flush=True)
            if len(points)==11: assert abs(track['total_distance_meters']-306)<=30,track['total_distance_meters']
            print("PASS GPS persistence and unique original UTC timestamps",flush=True)
        print("PASS ANDROID HOSTED ATTENDANCE RECORD VERIFICATION",flush=True)
    finally:
        await conn.close()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path=="/health" else 404)
        self.end_headers()
    def do_HEAD(self): self.do_GET()

if __name__=="__main__":
    asyncio.run(main())
    HTTPServer(("0.0.0.0",int(os.getenv("PORT","8000"))),Handler).serve_forever()
