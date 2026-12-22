-- Run as the database owner for the restricted acceptance runtime role.
GRANT SELECT, INSERT ON TABLE public.vendor_activity_events TO tc_gate2_runtime;
GRANT SELECT ON TABLE public.photos, public.sensor_data, public.campaign_locations TO tc_gate2_runtime;
GRANT SELECT, INSERT, UPDATE ON TABLE public.vendor_tracks TO tc_gate2_runtime;
