BEGIN;

GRANT INSERT ON clients TO tc_gate2_runtime;

GRANT SELECT, INSERT
ON subscriptions
TO tc_gate2_runtime;

GRANT UPDATE (
    photos_used,
    vendors_used,
    campaigns_used,
    storage_used_mb,
    updated_at
)
ON subscriptions
TO tc_gate2_runtime;

GRANT INSERT
ON campaigns, location_profiles, vendors,
   vendor_client_associations
TO tc_gate2_runtime;

GRANT SELECT, INSERT
ON page_views
TO tc_gate2_runtime;

DO $$
DECLARE
    sequence_name text;
BEGIN
    sequence_name := pg_get_serial_sequence('public.page_views', 'id');

    IF sequence_name IS NOT NULL THEN
        EXECUTE format(
            'GRANT USAGE ON SEQUENCE %s TO tc_gate2_runtime',
            sequence_name
        );
    END IF;
END;
$$;

COMMIT;
