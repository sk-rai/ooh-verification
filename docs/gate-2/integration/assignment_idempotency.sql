BEGIN;
CREATE TABLE gate2_assignment_attempt (
    tenant_id uuid NOT NULL,
    owner_client_id uuid NOT NULL,
    attempt_key varchar(128) NOT NULL,
    visit_id uuid NOT NULL UNIQUE,
    request jsonb NOT NULL,
    response jsonb NOT NULL,
    PRIMARY KEY (tenant_id, owner_client_id, attempt_key),
    FOREIGN KEY (owner_client_id, tenant_id) REFERENCES clients(client_id, tenant_id),
    FOREIGN KEY (visit_id, tenant_id) REFERENCES inspection_visit(id, tenant_id)
);
COMMIT;
