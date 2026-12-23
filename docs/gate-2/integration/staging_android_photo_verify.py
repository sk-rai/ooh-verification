import asyncio,json,os,re
from datetime import datetime,timezone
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
CAMPAIGN=UUID("2e1c5b17-e664-4299-987e-fc9d09e12878")
NOTE="Attendance acceptance - offline photo test"

async def main():
    url=os.environ["STAGING_MIGRATION_DATABASE_URL"].replace("postgresql+asyncpg://","postgresql://",1)
    parsed=urlsplit(url)
    assert (parsed.hostname,parsed.path,parsed.username)==(HOST,"/"+DB,OWNER)
    conn=await asyncpg.connect(url,timeout=20)
    try:
        async with conn.transaction(readonly=True):
            identity=await conn.fetchrow("SELECT current_database() AS db,current_user AS role,version_num FROM alembic_version")
            assert dict(identity)=={"db":DB,"role":OWNER,"version_num":"036_merge_gate3_attendance"}
            rows=await conn.fetch("""
                SELECT e.evidence_id,e.capture_timestamp,e.created_at,e.file_size_bytes,e.verification_status,
                       e.signature_outcome,e.file_url IS NOT NULL AS storage_present
                FROM evidence e JOIN campaigns c ON c.campaign_id=e.campaign_id AND c.tenant_id=e.tenant_id
                WHERE e.tenant_id=$1 AND e.vendor_id=$2 AND e.campaign_id=$3 AND c.client_id=$4
                  AND c.campaign_code='CAM-2026-SHAX' AND e.evidence_type='photo' AND btrim(e.text_content)=$5
            """,TENANT,VENDOR,CAMPAIGN,CLIENT,NOTE)
            assert len(rows)==1,f"Expected one exact-note photo, found {len(rows)}"
            media=rows[0]
            assert media['capture_timestamp'] and media['created_at']>=media['capture_timestamp']
            assert media['storage_present'] and media['file_size_bytes']>0
            expected=datetime.fromisoformat('2026-12-23T15:51:25+00:00')
            assert abs((media['created_at']-expected).total_seconds())<=300
            print('Stored photo:',dict(media),flush=True)
            print('Original capture to receipt delay (seconds):',(media['created_at']-media['capture_timestamp']).total_seconds(),flush=True)
            attempts=await conn.fetch("""
                SELECT upload_key,request_digest,media_id,response FROM evidence_upload_attempt
                WHERE tenant_id=$1 AND vendor_id=$2 AND media_id=$3
            """,TENANT,VENDOR,media['evidence_id'])
            assert len(attempts)==1,f"Expected one idempotency acknowledgement, found {len(attempts)}"
            attempt=attempts[0]
            assert attempt['upload_key'] and re.fullmatch('[0-9a-f]{64}',attempt['request_digest'])
            ack=json.loads(attempt['response']) if isinstance(attempt['response'],str) else attempt['response']
            assert ack and ack['evidence_id']==str(media['evidence_id']) and ack['evidence_type']=='photo'
            assert ack['message']=='Evidence uploaded successfully'
            print('Persisted acknowledgement:',{'upload_key':attempt['upload_key'],'media_id':str(attempt['media_id']),'message':ack['message'],'verification_status':ack['verification_status'],'request_digest':attempt['request_digest']},flush=True)
            print('PASS exactly one stored photo and committed idempotency acknowledgement',flush=True)
        print('PASS ANDROID HOSTED OFFLINE PHOTO DATABASE VERIFICATION',flush=True)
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
