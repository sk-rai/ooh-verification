"""Identify or release one approved emulator binding in the isolated staging DB."""
import asyncio
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit
import asyncpg

HOST="dpg-dce14e8u01pc73c0gndg-a"
DB="tc_gate2_acceptance"
USER="tc_gate2_acceptance_user"
DEVICE="0a29f1e590e5a855"
TARGET="HCP9CO"
TARGET_TENANT="9a0b9a26-61a9-42f5-a9e7-b44881fbbf47"

async def main():
    url=os.environ["STAGING_MIGRATION_DATABASE_URL"].replace("postgresql+asyncpg://","postgresql://",1)
    parsed=urlsplit(url)
    assert (parsed.hostname,parsed.path,parsed.username)==(HOST,"/"+DB,USER),"Wrong database destination"
    conn=await asyncpg.connect(url,timeout=20)
    try:
        identity=await conn.fetchrow("SELECT current_database() AS db,current_user AS role,version_num FROM alembic_version")
        assert dict(identity)=={"db":DB,"role":USER,"version_num":"036_merge_gate3_attendance"},dict(identity)
        approved=os.environ.get("STAGING_DEVICE_RELEASE_VENDOR_ID", "").strip()
        async with conn.transaction(readonly=not bool(approved)):
            query="""
                SELECT vendor_id,tenant_id::text,created_by_client_id::text,status::text,
                       device_id,device_verified,last_login_at
                FROM public.vendors WHERE vendor_id=$1 OR device_id=$2 ORDER BY vendor_id
            """
            rows=await conn.fetch(query+(" FOR UPDATE" if approved else ""),TARGET,DEVICE)
            target=next((r for r in rows if r["vendor_id"]==TARGET),None)
            assert target and target["tenant_id"]==TARGET_TENANT and target["status"]=="active","Unexpected target vendor"
            print("Approved target:",dict(target),flush=True)
            existing=next((r for r in rows if r["device_id"]==DEVICE and r["vendor_id"]!=TARGET),None)
            print("Existing binding:",dict(existing) if existing else None,flush=True)
            if approved:
                assert approved!=TARGET,"Cannot release target binding"
                if existing:
                    assert existing["vendor_id"]==approved,"Unexpected existing binding; no change made"
                    result=await conn.execute("""
                        UPDATE public.vendors
                        SET device_id=NULL,device_verified=false,inspection_enrollment_nonce=NULL,updated_at=now()
                        WHERE vendor_id=$1 AND device_id=$2 AND tenant_id::text=$3
                    """,approved,DEVICE,existing["tenant_id"])
                    assert result=="UPDATE 1",result
                    print("PASS cleared only approved stale emulator binding; public keys and history retained",flush=True)
                else:
                    print("PASS no competing emulator binding remains",flush=True)
            else:
                print("PASS READ-ONLY STAGING DEVICE PREFLIGHT",flush=True)
        if approved:
            assert not await conn.fetchval("SELECT EXISTS(SELECT 1 FROM vendors WHERE device_id=$1 AND vendor_id<>$2)",DEVICE,TARGET)
            print("PASS STAGING DEVICE BINDING READY",flush=True)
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
    HTTPServer(("0.0.0.0",int(os.getenv("PORT","8000"))),Handler).serve_forever()
