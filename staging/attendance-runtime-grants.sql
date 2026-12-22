-- Run as the database owner for the restricted acceptance runtime role.
GRANT SELECT, INSERT ON TABLE public.vendor_activity_events TO tc_gate2_runtime;
