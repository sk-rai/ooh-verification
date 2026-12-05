"""Allow explicitly opted-in workflows to seal two issued documents."""

from alembic import op
import sqlalchemy as sa

revision = "030_multi_document_seal"
down_revision = "029_inspection_staging"
branch_labels = None
depends_on = None

SINGLE_DOCUMENT_CHECK = """
    (SELECT count(*) FROM public.inspection_submission_document
     WHERE submission_id = OLD.id) = 1
    AND EXISTS (
        SELECT 1
        FROM public.inspection_submission_document AS m
        JOIN public.inspection_document_instance AS d
          ON d.id = m.document_instance_id
        WHERE m.submission_id = OLD.id AND m.ordinal = 1
          AND d.ordinal = 1 AND d.instance_number = 1
    )
"""

MULTI_DOCUMENT_CHECK = """
    EXISTS (
        SELECT 1
        FROM public.inspection_visit AS v
        JOIN public.inspection_workflow_version AS w
          ON w.id = v.workflow_version_id
        WHERE v.id = OLD.visit_id AND w.multi_document_submission
          AND v.package_sealed_at IS NOT NULL
    )
    AND (SELECT count(*) FROM public.inspection_document_instance
         WHERE visit_id = OLD.visit_id) = 2
    AND (SELECT count(*) FROM public.inspection_submission_document
         WHERE submission_id = OLD.id) = 2
    AND NOT EXISTS (
        SELECT 1
        FROM public.inspection_document_instance AS d
        WHERE d.visit_id = OLD.visit_id
          AND (
              d.ordinal NOT IN (1, 2)
              OR d.instance_number <> 1
              OR NOT EXISTS (
                  SELECT 1
                  FROM public.inspection_submission_document AS m
                  WHERE m.submission_id = OLD.id
                    AND m.visit_id = OLD.visit_id
                    AND m.document_instance_id = d.id
                    AND m.ordinal = d.ordinal
              )
          )
    )
"""

OPTED_IN_WORKFLOW = """
    EXISTS (
        SELECT 1
        FROM public.inspection_visit AS v
        JOIN public.inspection_workflow_version AS w
          ON w.id = v.workflow_version_id
        WHERE v.id = OLD.visit_id AND w.multi_document_submission
    )
"""


def replace_seal_guard(document_check: str) -> None:
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.guard_inspection_submission()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NOT NEW.sealed THEN RETURN NEW; END IF;
            ELSIF TG_OP = 'UPDATE' AND NOT OLD.sealed AND NEW.sealed
                AND (to_jsonb(NEW) - 'sealed') = (to_jsonb(OLD) - 'sealed') THEN
                IF ({document_check}) THEN RETURN NEW; END IF;
            END IF;
            RAISE EXCEPTION 'invalid inspection seal or immutable submission'
                USING ERRCODE = '55000';
        END;
        $$
    """)


def upgrade() -> None:
    op.add_column(
        "inspection_workflow_version",
        sa.Column(
            "multi_document_submission",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    replace_seal_guard(
        f"({MULTI_DOCUMENT_CHECK}) OR "
        f"(NOT ({OPTED_IN_WORKFLOW}) AND ({SINGLE_DOCUMENT_CHECK}))"
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM public.inspection_workflow_version
                WHERE multi_document_submission
            ) THEN
                RAISE EXCEPTION 'multi-document workflows exist'
                    USING ERRCODE = '55000';
            END IF;
        END;
        $$
    """)
    replace_seal_guard(SINGLE_DOCUMENT_CHECK)
    op.drop_column("inspection_workflow_version", "multi_document_submission")
