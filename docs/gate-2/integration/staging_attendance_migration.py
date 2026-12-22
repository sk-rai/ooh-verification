"""Run only on the isolated Gate 2 acceptance database inside Render."""
import asyncio
import os
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit
import asyncpg

HOST="dpg-dce14e8u01pc73c0gndg-a"
DATABASE="tc_gate2_acceptance"
OWNER="tc_gate2_acceptance_user"
RUNTIME="tc_gate2_runtime"
HEAD="036_merge_gate3_attendance"

async def main():
    url=os.environ["STAGING_MIGRATION_DATABASE_URL"].replace("postgresql+asyncpg://","postgresql://",1)
    parsed=urlsplit(url)
    assert parsed.hostname==HOST and parsed.path=="/"+DATABASE and parsed.username==OWNER,"Wrong staging migration destination"
    runtime_url=urlsplit(os.environ["DATABASE_URL"])
    assert runtime_url.hostname==HOST and runtime_url.path=="/"+DATABASE and runtime_url.username==RUNTIME,"Wrong runtime database destination"
    assert os.environ.get("STAGING_ATTENDANCE_MIGRATION_APPLY")=="true","Explicit staging migration switch required"
    conn=await asyncpg.connect(url,timeout=20)
    try:
        row=await conn.fetchrow("SELECT current_database() AS db,current_user AS role,version_num FROM alembic_version")
        assert row["db"]==DATABASE and row["role"]==OWNER and row["version_num"] in ("035_correction_campaign_scope",HEAD),dict(row)
        role=await conn.fetchrow("SELECT rolcanlogin,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=$1",RUNTIME)
        assert role and role["rolcanlogin"] and not role["rolsuper"] and not role["rolbypassrls"]
        print("PASS staging migration destination and restricted runtime role",dict(row),flush=True)
        env=os.environ.copy()
        env["DATABASE_URL"]=url.replace("postgresql://","postgresql+asyncpg://",1)
        subprocess.run(["alembic","upgrade",HEAD],cwd="/app",env=env,check=True)
        assert await conn.fetchval("SELECT version_num FROM alembic_version")==HEAD
        async with conn.transaction():
            await conn.execute("GRANT SELECT, INSERT ON public.vendor_activity_events TO tc_gate2_runtime")
            await conn.execute("GRANT SELECT ON public.photos, public.sensor_data, public.campaign_locations TO tc_gate2_runtime")
            await conn.execute("GRANT SELECT, INSERT, UPDATE ON public.vendor_tracks TO tc_gate2_runtime")
            checks=await conn.fetchrow("""
                SELECT has_table_privilege('tc_gate2_runtime','vendor_activity_events','SELECT') AS event_read,
                       has_table_privilege('tc_gate2_runtime','vendor_activity_events','INSERT') AS event_insert,
                       has_table_privilege('tc_gate2_runtime','vendor_activity_events','UPDATE') AS event_update,
                       has_table_privilege('tc_gate2_runtime','vendor_activity_events','DELETE') AS event_delete,
                       has_table_privilege('tc_gate2_runtime','vendor_activity_events','TRUNCATE') AS event_truncate,
                       has_table_privilege('tc_gate2_runtime','vendor_tracks','SELECT') AS gps_read,
                       has_table_privilege('tc_gate2_runtime','vendor_tracks','INSERT') AS gps_insert,
                       has_table_privilege('tc_gate2_runtime','vendor_tracks','UPDATE') AS gps_update,
                       has_table_privilege('tc_gate2_runtime','inspection_correction_decision','INSERT') AS correction_insert,
                       has_table_privilege('tc_gate2_runtime','inspection_correction_decision','UPDATE') AS correction_update,
                       has_table_privilege('tc_gate2_runtime','inspection_correction_decision','DELETE') AS correction_delete
            """)
            assert all(checks[k] for k in ('event_read','event_insert','gps_read','gps_insert','gps_update','correction_insert')),dict(checks)
            assert not any(checks[k] for k in ('event_update','event_delete','event_truncate','correction_update','correction_delete')),dict(checks)
            print(dict(checks),flush=True)
            triggers=await conn.fetchval("""
                SELECT count(*) FROM pg_trigger
                WHERE tgname IN ('correction_campaign_scope_guard','late_correction_campaign_link_guard')
                  AND tgenabled IN ('O','A') AND NOT tgisinternal
            """)
            assert triggers==2
        print("PASS merged staging migration 036 and scoped attendance grants",flush=True)
    finally:
        await conn.close()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path=="/health" else 404)
        self.end_headers()
    def do_HEAD(self):
        self.do_GET()

if __name__=="__main__":
    asyncio.run(main())
    print("PASS HOSTED ATTENDANCE MIGRATION",flush=True)
    HTTPServer(("0.0.0.0",int(os.getenv("PORT","8000"))),Handler).serve_forever()
