BEGIN;

CREATE TABLE gate2_form_draft (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    owner_client_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
    rules jsonb NOT NULL,
    UNIQUE (id, tenant_id, owner_client_id),
    FOREIGN KEY (owner_client_id, tenant_id)
        REFERENCES clients(client_id, tenant_id)
);

CREATE TABLE gate2_published_form (
    draft_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_client_id uuid NOT NULL,
    draft_revision integer NOT NULL,
    form_version_id uuid NOT NULL UNIQUE,
    PRIMARY KEY (draft_id, draft_revision),
    FOREIGN KEY (draft_id, tenant_id, owner_client_id)
        REFERENCES gate2_form_draft(id, tenant_id, owner_client_id),
    FOREIGN KEY (form_version_id, tenant_id, owner_client_id)
        REFERENCES inspection_form_version(id, tenant_id, owner_client_id)
);

CREATE FUNCTION gate2_reject_published_form_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Gate 2 publication is immutable' USING ERRCODE = '55000';
END;
$$;
CREATE TRIGGER gate2_published_form_immutable
BEFORE UPDATE OR DELETE ON gate2_published_form
FOR EACH ROW EXECUTE FUNCTION gate2_reject_published_form_change();

COMMIT;
