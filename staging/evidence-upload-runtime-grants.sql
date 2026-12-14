BEGIN;
GRANT SELECT, INSERT, UPDATE ON public.evidence_upload_attempt TO :"runtime_role";
COMMIT;
