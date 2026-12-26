"""Preserve campaign membership scope across correction follow-ups."""

from alembic import op

revision = "035_correction_campaign_scope"
down_revision = "034_evidence_upload_attempt"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM inspection_correction_link c
                LEFT JOIN inspection_campaign_link source
                    ON source.visit_id = c.source_visit_id
                LEFT JOIN inspection_campaign_link follow_up
                    ON follow_up.visit_id = c.follow_up_visit_id
                WHERE (
                    source.campaign_id,
                    source.campaign_assignment_id
                ) IS DISTINCT FROM (
                    follow_up.campaign_id,
                    follow_up.campaign_assignment_id
                )
            ) THEN
                RAISE EXCEPTION 'Existing correction campaign mismatch';
            END IF;
        END;
        $$;
    """)

    op.execute("""
        CREATE FUNCTION public.guard_correction_campaign_scope()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            source_campaign uuid;
            source_membership uuid;
            follow_up_campaign uuid;
            follow_up_membership uuid;
        BEGIN
            PERFORM 1 FROM public.inspection_visit
            WHERE id = NEW.follow_up_visit_id
            FOR UPDATE;

            SELECT campaign_id, campaign_assignment_id
            INTO source_campaign, source_membership
            FROM public.inspection_campaign_link
            WHERE visit_id = NEW.source_visit_id
              AND tenant_id = NEW.tenant_id
              AND owner_client_id = NEW.owner_client_id;

            SELECT campaign_id, campaign_assignment_id
            INTO follow_up_campaign, follow_up_membership
            FROM public.inspection_campaign_link
            WHERE visit_id = NEW.follow_up_visit_id
              AND tenant_id = NEW.tenant_id
              AND owner_client_id = NEW.owner_client_id;

            IF (source_campaign, source_membership)
                IS DISTINCT FROM
                (follow_up_campaign, follow_up_membership)
            THEN
                RAISE EXCEPTION 'Correction campaign membership mismatch'
                    USING ERRCODE = '55000';
            END IF;

            RETURN NEW;
        END;
        $$;
    """)

    op.execute("""
        CREATE TRIGGER correction_campaign_scope_guard
        BEFORE INSERT ON public.inspection_correction_link
        FOR EACH ROW
        EXECUTE FUNCTION public.guard_correction_campaign_scope();
    """)

    op.execute("""
        CREATE FUNCTION public.guard_late_correction_campaign_link()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM 1 FROM public.inspection_visit
            WHERE id = NEW.visit_id
            FOR UPDATE;

            IF EXISTS (
                SELECT 1
                FROM public.inspection_correction_link correction
                WHERE correction.follow_up_visit_id = NEW.visit_id
                  AND NOT EXISTS (
                      SELECT 1
                      FROM public.inspection_campaign_link source
                      WHERE source.visit_id = correction.source_visit_id
                        AND source.tenant_id = NEW.tenant_id
                        AND source.owner_client_id = NEW.owner_client_id
                        AND source.campaign_id = NEW.campaign_id
                        AND source.campaign_assignment_id =
                            NEW.campaign_assignment_id
                  )
            ) THEN
                RAISE EXCEPTION 'Invalid late correction campaign link'
                    USING ERRCODE = '55000';
            END IF;

            RETURN NEW;
        END;
        $$;
    """)

    op.execute("""
        CREATE TRIGGER late_correction_campaign_link_guard
        BEFORE INSERT ON public.inspection_campaign_link
        FOR EACH ROW
        EXECUTE FUNCTION public.guard_late_correction_campaign_link();
    """)


def downgrade():
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.inspection_correction_link,
                       public.inspection_campaign_link
            IN ACCESS EXCLUSIVE MODE;

            IF EXISTS (
                SELECT 1
                FROM public.inspection_correction_link c
                JOIN public.inspection_campaign_link l
                  ON l.visit_id = c.follow_up_visit_id
            ) THEN
                RAISE EXCEPTION 'Linked correction history exists'
                    USING ERRCODE = '55000';
            END IF;
        END;
        $$;
    """)

    op.execute("""
        DROP TRIGGER late_correction_campaign_link_guard
            ON public.inspection_campaign_link
    """)
    op.execute("""
        DROP FUNCTION public.guard_late_correction_campaign_link()
    """)
    op.execute("""
        DROP TRIGGER correction_campaign_scope_guard
            ON public.inspection_correction_link
    """)
    op.execute("""
        DROP FUNCTION public.guard_correction_campaign_scope()
    """)
