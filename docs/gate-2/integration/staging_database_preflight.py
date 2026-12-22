import asyncio
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

import asyncpg

async def main():
    url = os.environ["STAGING_MIGRATION_DATABASE_URL"]
    url = url.replace("postgresql+asyncpg://", "postgresql://", 1)

    parsed = urlsplit(url)

    assert parsed.hostname == "dpg-dce14e8u01pc73c0gndg-a"
    assert parsed.path == "/tc_gate2_acceptance"
    assert parsed.username == "tc_gate2_acceptance_user"

    conn = await asyncpg.connect(url, timeout=20)

    try:
        async with conn.transaction(readonly=True):
            record = await conn.fetchrow("""
                SELECT current_database(), current_user,
                       version_num
                FROM alembic_version
            """)

            print(dict(record), flush=True)

            rows = await conn.fetch("""
                SELECT c.relname,
                       pg_get_userbyid(c.relowner) AS owner,
                       pg_has_role(
                           current_user, c.relowner, 'USAGE'
                       ) AS owner_authority
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND c.relname IN (
                      'alembic_version',
                      'inspection_correction_link',
                      'inspection_campaign_link',
                      'inspection_correction_slot',
                      'inspection_correction_decision',
                      'inspection_correction_retirement',
                      'task_queue',
                      'campaign_vendor_assignments',
                      'vendor_client_associations'
                  )
                ORDER BY c.relname
            """)

            for row in rows:
                print(dict(row), flush=True)

            runtime = await conn.fetchrow("""
                SELECT rolname, rolcanlogin, rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname = 'tc_gate2_runtime'
            """)

            assert runtime is not None
            print(dict(runtime), flush=True)

        assert len(rows) == 9
        assert all(row["owner_authority"] for row in rows)

        print("PASS staging internal connectivity", flush=True)
        print("PASS migration-owner authority", flush=True)
        print("PASS READ-ONLY STAGING PREFLIGHT", flush=True)

    finally:
        await conn.close()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

asyncio.run(main())

HTTPServer(
    ("0.0.0.0", int(os.getenv("PORT", "8000"))),
    Handler
).serve_forever()
