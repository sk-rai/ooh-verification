"""Preserve the campaign membership occurrence for a linked inspection."""

from alembic import op


revision = "033_inspection_campaign_link"
down_revision = "032_inspection_correction_decisions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE public.inspection_campaign_link (
            visit_id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            owner_client_id uuid NOT NULL,
            inspection_assignment_id uuid NOT NULL,
            generation bigint NOT NULL,
            campaign_id uuid NOT NULL,
            campaign_assignment_id uuid NOT NULL,
            CONSTRAINT fk_inspection_campaign_visit_scope
                FOREIGN KEY (visit_id, tenant_id, owner_client_id)
                REFERENCES public.inspection_visit (id, tenant_id, owner_client_id)
                ON UPDATE RESTRICT ON DELETE RESTRICT,
            CONSTRAINT fk_inspection_campaign_assignment_scope
                FOREIGN KEY (inspection_assignment_id, visit_id, generation)
                REFERENCES public.inspection_assignment (id, visit_id, generation)
                ON UPDATE RESTRICT ON DELETE RESTRICT
        )
    """)
    op.execute("""
        CREATE FUNCTION public.guard_inspection_campaign_link() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                RAISE EXCEPTION 'inspection campaign link is immutable'
                    USING ERRCODE = '55000';
            END IF;

            -- The membership UUID is retained as a historical reference.
            -- Lock its live row through the transaction that creates the link.
            PERFORM 1
            FROM public.campaign_vendor_assignments AS membership
            JOIN public.campaigns AS campaign
              ON campaign.campaign_id = membership.campaign_id
            JOIN public.inspection_visit AS visit
              ON visit.id = NEW.visit_id
            JOIN public.inspection_assignment AS assignment
              ON assignment.id = NEW.inspection_assignment_id
             AND assignment.visit_id = visit.id
             AND assignment.generation = NEW.generation
             AND assignment.tenant_id = NEW.tenant_id
             AND assignment.vendor_id = membership.vendor_id
            WHERE membership.assignment_id = NEW.campaign_assignment_id
              AND campaign.campaign_id = NEW.campaign_id
              AND campaign.tenant_id = NEW.tenant_id
              AND campaign.client_id = NEW.owner_client_id
              AND visit.tenant_id = NEW.tenant_id
              AND visit.owner_client_id = NEW.owner_client_id
              AND visit.vendor_id = membership.vendor_id
              AND visit.assignment_id = assignment.id
              AND visit.generation = assignment.generation
              AND visit.revoked_at IS NULL
              AND visit.submitted_at IS NULL
            FOR SHARE OF membership;

            IF NOT FOUND THEN
                RAISE EXCEPTION 'invalid inspection campaign membership'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER inspection_campaign_link_guard
        BEFORE INSERT OR UPDATE OR DELETE ON public.inspection_campaign_link
        FOR EACH ROW EXECUTE FUNCTION public.guard_inspection_campaign_link()
    """)


def downgrade():
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.inspection_campaign_link IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.inspection_campaign_link) THEN
                RAISE EXCEPTION 'campaign-linked inspection history exists'
                    USING ERRCODE = '55000';
            END IF;
        END;
        $$
    """)
    op.execute("DROP TABLE public.inspection_campaign_link")
    op.execute("DROP FUNCTION public.guard_inspection_campaign_link()")
