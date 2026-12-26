BEGIN;

GRANT SELECT, INSERT
ON inspection_correction_link,
   inspection_correction_decision,
   inspection_correction_retirement,
   inspection_correction_slot
TO :"runtime_role";

GRANT UPDATE (current_follow_up_visit_id)
ON inspection_correction_slot
TO :"runtime_role";

GRANT UPDATE (status)
ON vendor_client_associations
TO :"runtime_role";

GRANT INSERT, DELETE
ON campaign_vendor_assignments
TO :"runtime_role";

GRANT SELECT, INSERT, UPDATE
ON task_queue
TO :"runtime_role";

COMMIT;
