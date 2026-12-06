"""Preserve correction attempts and add a current slot and owner decisions."""

from alembic import op

revision = "032_inspection_correction_decisions"
down_revision = "031_inspection_correction_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.inspection_correction_link
            DROP CONSTRAINT inspection_correction_link_pkey,
            ADD CONSTRAINT inspection_correction_link_pkey PRIMARY KEY (follow_up_visit_id),
            ADD CONSTRAINT uq_correction_attempt_scope
                UNIQUE (follow_up_visit_id, source_submission_id, tenant_id, owner_client_id)
    """)
    op.execute("""
        CREATE TABLE public.inspection_correction_slot (
            source_submission_id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            owner_client_id uuid NOT NULL,
            current_follow_up_visit_id uuid NOT NULL,
            CONSTRAINT fk_correction_slot_attempt FOREIGN KEY
                (current_follow_up_visit_id, source_submission_id, tenant_id, owner_client_id)
                REFERENCES public.inspection_correction_link
                (follow_up_visit_id, source_submission_id, tenant_id, owner_client_id)
        )
    """)
    op.execute("""
        INSERT INTO public.inspection_correction_slot
            (source_submission_id, tenant_id, owner_client_id, current_follow_up_visit_id)
        SELECT source_submission_id, tenant_id, owner_client_id, follow_up_visit_id
        FROM public.inspection_correction_link
    """)
    op.execute("""
        CREATE TABLE public.inspection_correction_decision (
            follow_up_visit_id uuid PRIMARY KEY,
            source_submission_id uuid NOT NULL,
            tenant_id uuid NOT NULL,
            owner_client_id uuid NOT NULL,
            follow_up_submission_id uuid NOT NULL,
            decided_by_client_id uuid NOT NULL CHECK (decided_by_client_id = owner_client_id),
            outcome text NOT NULL CHECK (outcome IN ('accepted', 'rejected')),
            reason varchar(1000),
            attempt_key varchar(128) NOT NULL CHECK (attempt_key ~ '^[A-Za-z0-9_-]{1,128}$'),
            decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT ck_correction_decision_reason CHECK (
                (outcome = 'accepted' AND reason IS NULL) OR
                (outcome = 'rejected' AND reason IS NOT NULL AND length(btrim(reason)) > 0)
            ),
            CONSTRAINT uq_correction_decision_key UNIQUE (tenant_id, owner_client_id, attempt_key),
            CONSTRAINT fk_correction_decision_attempt FOREIGN KEY
                (follow_up_visit_id, source_submission_id, tenant_id, owner_client_id)
                REFERENCES public.inspection_correction_link
                (follow_up_visit_id, source_submission_id, tenant_id, owner_client_id),
            CONSTRAINT fk_correction_decision_submission FOREIGN KEY
                (follow_up_submission_id, follow_up_visit_id)
                REFERENCES public.inspection_visit_submission (id, visit_id)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_correction_accepted_source
        ON public.inspection_correction_decision (source_submission_id)
        WHERE outcome = 'accepted'
    """)
    op.execute("""
        CREATE TABLE public.inspection_correction_retirement (
            follow_up_visit_id uuid PRIMARY KEY,
            source_submission_id uuid NOT NULL,
            tenant_id uuid NOT NULL,
            owner_client_id uuid NOT NULL,
            cause text NOT NULL CHECK (cause IN ('expired', 'revoked', 'rejected')),
            retired_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT fk_correction_retirement_attempt FOREIGN KEY
                (follow_up_visit_id, source_submission_id, tenant_id, owner_client_id)
                REFERENCES public.inspection_correction_link
                (follow_up_visit_id, source_submission_id, tenant_id, owner_client_id)
        )
    """)
    for table in ("inspection_correction_decision", "inspection_correction_retirement"):
        op.execute(f"""
            CREATE TRIGGER {table}_immutable
            BEFORE UPDATE OR DELETE ON public.{table}
            FOR EACH ROW EXECUTE FUNCTION public.guard_inspection_correction_link()
        """)
    op.execute("""
        CREATE FUNCTION public.guard_correction_decision_insert()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE current_attempt uuid;
        BEGIN
            SELECT current_follow_up_visit_id INTO current_attempt
            FROM public.inspection_correction_slot
            WHERE source_submission_id = NEW.source_submission_id
              AND tenant_id = NEW.tenant_id AND owner_client_id = NEW.owner_client_id
            FOR UPDATE;
            IF current_attempt IS DISTINCT FROM NEW.follow_up_visit_id OR NOT EXISTS (
                SELECT 1 FROM public.inspection_visit_submission
                WHERE id = NEW.follow_up_submission_id
                  AND visit_id = NEW.follow_up_visit_id AND sealed
            ) THEN
                RAISE EXCEPTION 'decision requires the current sealed correction'
                    USING ERRCODE = '55000';
            END IF;
            NEW.decided_at := clock_timestamp();
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER correction_decision_current_seal
        BEFORE INSERT ON public.inspection_correction_decision
        FOR EACH ROW EXECUTE FUNCTION public.guard_correction_decision_insert()
    """)
    op.execute("""
        CREATE FUNCTION public.guard_correction_slot_advance()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF (NEW.source_submission_id, NEW.tenant_id, NEW.owner_client_id)
                    IS NOT DISTINCT FROM
                    (OLD.source_submission_id, OLD.tenant_id, OLD.owner_client_id)
                    AND NEW.current_follow_up_visit_id <> OLD.current_follow_up_visit_id
                    AND NOT EXISTS (
                        SELECT 1 FROM public.inspection_correction_retirement
                        WHERE follow_up_visit_id = NEW.current_follow_up_visit_id
                    )
                    AND EXISTS (
                        SELECT 1
                        FROM public.inspection_correction_retirement r
                        JOIN public.inspection_visit v ON v.id = r.follow_up_visit_id
                        LEFT JOIN public.inspection_visit_submission s
                          ON s.visit_id = v.id AND s.sealed
                        LEFT JOIN public.inspection_correction_decision d
                          ON d.follow_up_visit_id = v.id
                        WHERE r.follow_up_visit_id = OLD.current_follow_up_visit_id
                          AND (
                              (s.id IS NULL AND v.revoked_at IS NOT NULL AND r.cause = 'revoked')
                              OR (s.id IS NULL AND v.revoked_at > v.expires_at AND r.cause = 'expired')
                              OR (s.id IS NOT NULL AND d.outcome = 'rejected' AND r.cause = 'rejected')
                          )
                    )
                THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'invalid correction slot advancement' USING ERRCODE = '55000';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER correction_slot_advance_guard
        BEFORE UPDATE OR DELETE ON public.inspection_correction_slot
        FOR EACH ROW EXECUTE FUNCTION public.guard_correction_slot_advance()
    """)


    op.execute("""
        CREATE FUNCTION public.guard_correction_retirement_insert()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE current_attempt uuid;
        DECLARE visit_revoked_at timestamptz;
        DECLARE visit_expires_at timestamptz;
        DECLARE visit_submitted_at timestamptz;
        DECLARE sealed_submission uuid;
        DECLARE decision_outcome text;
        BEGIN
            SELECT current_follow_up_visit_id INTO current_attempt
            FROM public.inspection_correction_slot
            WHERE source_submission_id = NEW.source_submission_id
              AND tenant_id = NEW.tenant_id AND owner_client_id = NEW.owner_client_id
            FOR UPDATE;
            IF current_attempt IS DISTINCT FROM NEW.follow_up_visit_id THEN
                RAISE EXCEPTION 'retirement requires the current correction attempt'
                    USING ERRCODE = '55000';
            END IF;

            SELECT revoked_at, expires_at, submitted_at
            INTO STRICT visit_revoked_at, visit_expires_at, visit_submitted_at
            FROM public.inspection_visit
            WHERE id = NEW.follow_up_visit_id
            FOR UPDATE;

            SELECT id INTO sealed_submission
            FROM public.inspection_visit_submission
            WHERE visit_id = NEW.follow_up_visit_id AND sealed;

            SELECT outcome INTO decision_outcome
            FROM public.inspection_correction_decision
            WHERE follow_up_visit_id = NEW.follow_up_visit_id;

            IF (
                (NEW.cause = 'rejected' AND sealed_submission IS NOT NULL
                 AND decision_outcome = 'rejected')
                OR
                (sealed_submission IS NULL AND visit_submitted_at IS NULL
                 AND visit_revoked_at IS NOT NULL AND (
                     (NEW.cause = 'expired' AND visit_revoked_at > visit_expires_at)
                     OR
                     (NEW.cause = 'revoked' AND visit_revoked_at <= visit_expires_at)
                 ))
            ) IS NOT TRUE THEN
                RAISE EXCEPTION 'retirement requires a matching terminal correction state'
                    USING ERRCODE = '55000';
            END IF;

            NEW.retired_at := clock_timestamp();
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER correction_retirement_terminal_state
        BEFORE INSERT ON public.inspection_correction_retirement
        FOR EACH ROW EXECUTE FUNCTION public.guard_correction_retirement_insert()
    """)
    op.execute("""
        CREATE FUNCTION public.require_correction_attempt_disposition()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE is_current boolean;
        DECLARE is_retired boolean;
        BEGIN
            SELECT EXISTS (
                SELECT 1 FROM public.inspection_correction_slot
                WHERE source_submission_id = NEW.source_submission_id
                  AND tenant_id = NEW.tenant_id AND owner_client_id = NEW.owner_client_id
                  AND current_follow_up_visit_id = NEW.follow_up_visit_id
            ), EXISTS (
                SELECT 1 FROM public.inspection_correction_retirement
                WHERE follow_up_visit_id = NEW.follow_up_visit_id
            ) INTO is_current, is_retired;

            IF is_current = is_retired THEN
                RAISE EXCEPTION 'correction attempt must be current or retired at commit'
                    USING ERRCODE = '55000';
            END IF;
            RETURN NULL;
        END;
        $$
    """)
    for table in ("inspection_correction_link", "inspection_correction_retirement"):
        op.execute(f"""
            CREATE CONSTRAINT TRIGGER correction_attempt_disposition
            AFTER INSERT ON public.{table} DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION public.require_correction_attempt_disposition()
        """)

def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.inspection_correction_link, public.inspection_correction_slot,
                public.inspection_correction_decision, public.inspection_correction_retirement
                IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.inspection_correction_decision)
                OR EXISTS (SELECT 1 FROM public.inspection_correction_retirement)
                OR EXISTS (
                    SELECT 1 FROM public.inspection_correction_link
                    GROUP BY source_submission_id HAVING count(*) > 1
                )
            THEN
                RAISE EXCEPTION 'Stage 2 correction history exists' USING ERRCODE = '55000';
            END IF;
        END;
        $$
    """)
    op.execute("""
        DROP TRIGGER IF EXISTS correction_attempt_disposition ON public.inspection_correction_link
    """)
    op.drop_table("inspection_correction_decision")
    op.drop_table("inspection_correction_retirement")
    op.drop_table("inspection_correction_slot")
    op.execute("DROP FUNCTION public.guard_correction_decision_insert()")
    op.execute("DROP FUNCTION public.guard_correction_slot_advance()")
    op.execute("DROP FUNCTION IF EXISTS public.guard_correction_retirement_insert()")
    op.execute("DROP FUNCTION IF EXISTS public.require_correction_attempt_disposition()")
    op.execute("""
        ALTER TABLE public.inspection_correction_link
            DROP CONSTRAINT uq_correction_attempt_scope,
            DROP CONSTRAINT inspection_correction_link_pkey,
            ADD CONSTRAINT inspection_correction_link_pkey PRIMARY KEY (source_submission_id)
    """)
