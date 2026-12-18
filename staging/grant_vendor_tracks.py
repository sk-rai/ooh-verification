"""Repair GPS route access on the temporary hosted Gate 2 database only."""
import getpass
import os
import subprocess
from urllib.parse import unquote, urlsplit

url = urlsplit(getpass.getpass("Render staging External Database URL: ").strip())
if (url.scheme not in ("postgresql", "postgres")
        or url.hostname != "dpg-dce14e8u01pc73c0gndg-a.singapore-postgres.render.com"
        or url.path != "/tc_gate2_acceptance"
        or url.username != "tc_gate2_acceptance_user"
        or url.port not in (None, 5432) or not url.password):
    raise SystemExit("STOP: Expected the temporary Gate 2 staging owner External Database URL.")

env = dict(os.environ, PGHOST=url.hostname, PGPORT="5432",
           PGDATABASE="tc_gate2_acceptance", PGUSER=url.username,
           PGPASSWORD=unquote(url.password), PGSSLMODE="require",
           PGCONNECT_TIMEOUT="10", PGOPTIONS="-c timezone=UTC")
sql = """BEGIN;
DO $$ BEGIN
    IF current_database() <> 'tc_gate2_acceptance'
       OR current_user <> 'tc_gate2_acceptance_user'
       OR (SELECT version_num FROM public.alembic_version) <> '034_evidence_upload_attempt'
       OR NOT EXISTS (SELECT 1 FROM public.vendors WHERE vendor_id='G10000'
                      AND tenant_id='5c5d9e45-649d-402a-9506-e9391fe80665') THEN
        RAISE EXCEPTION 'Unexpected staging database identity or fixture';
    END IF;
END $$;
GRANT SELECT, INSERT, UPDATE ON public.vendor_tracks TO tc_gate2_runtime;
COMMIT;
BEGIN READ ONLY;
SELECT has_table_privilege('tc_gate2_runtime','public.vendor_tracks','SELECT') AS can_read,
       has_table_privilege('tc_gate2_runtime','public.vendor_tracks','INSERT') AS can_insert,
       has_table_privilege('tc_gate2_runtime','public.vendor_tracks','UPDATE') AS can_update;
SELECT track_id, track_date, point_count, jsonb_array_length(points) AS stored_points,
       start_time, end_time, updated_at
FROM public.vendor_tracks
WHERE tenant_id='5c5d9e45-649d-402a-9506-e9391fe80665' AND vendor_id='G10000'
      AND track_date='2026-12-18';
ROLLBACK;"""
subprocess.run(["psql", "-Xw", "-P", "pager=off", "-v", "ON_ERROR_STOP=1"],
               env=env, input=sql, text=True, check=True)
print("PASS staging GPS route grants installed and baseline read back")
