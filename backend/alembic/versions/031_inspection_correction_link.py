"""Store immutable Gate 2 correction links and issuance results."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "031_inspection_correction_link"
down_revision = "030_multi_document_seal"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inspection_correction_link",
        sa.Column("source_submission_id", sa.Uuid(), primary_key=True),
        sa.Column("source_visit_id", sa.Uuid(), nullable=False),
        sa.Column("follow_up_visit_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("owner_client_id", sa.Uuid(), nullable=False),
        sa.Column("issued_by_client_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("attempt_key", sa.String(128), nullable=False),
        sa.Column("issuance_response", postgresql.JSONB(), nullable=False),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.UniqueConstraint(
            "follow_up_visit_id", name="uq_correction_follow_up_visit",
        ),
        sa.UniqueConstraint(
            "tenant_id", "owner_client_id", "attempt_key",
            name="uq_correction_issuance_attempt",
        ),
        sa.ForeignKeyConstraint(
            ["source_submission_id", "source_visit_id"],
            ["inspection_visit_submission.id", "inspection_visit_submission.visit_id"],
            name="fk_correction_source_submission", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_visit_id", "tenant_id", "owner_client_id"],
            ["inspection_visit.id", "inspection_visit.tenant_id", "inspection_visit.owner_client_id"],
            name="fk_correction_source_scope", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["follow_up_visit_id", "tenant_id", "owner_client_id"],
            ["inspection_visit.id", "inspection_visit.tenant_id", "inspection_visit.owner_client_id"],
            name="fk_correction_follow_up_scope", ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "source_visit_id <> follow_up_visit_id", name="ck_correction_distinct_visits",
        ),
        sa.CheckConstraint(
            "issued_by_client_id = owner_client_id", name="ck_correction_issued_by_owner",
        ),
        sa.CheckConstraint(
            "length(btrim(reason)) > 0", name="ck_correction_reason_nonblank",
        ),
        sa.CheckConstraint(
            "attempt_key ~ '^[A-Za-z0-9_-]{1,128}$'", name="ck_correction_attempt_key",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(issuance_response) = 'object' "
            "AND (issuance_response->>'visit_id') IS NOT DISTINCT FROM follow_up_visit_id::text",
            name="ck_correction_response_visit",
        ),
    )
    op.execute("""
        CREATE FUNCTION public.guard_inspection_correction_link()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'inspection correction issuance is immutable'
                USING ERRCODE = '55000';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER inspection_correction_link_immutable
        BEFORE UPDATE OR DELETE ON public.inspection_correction_link
        FOR EACH ROW EXECUTE FUNCTION public.guard_inspection_correction_link()
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.inspection_correction_link IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.inspection_correction_link) THEN
                RAISE EXCEPTION 'inspection correction links exist'
                    USING ERRCODE = '55000';
            END IF;
        END;
        $$
    """)
    op.drop_table("inspection_correction_link")
    op.execute("DROP FUNCTION public.guard_inspection_correction_link()")
