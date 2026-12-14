"""Persist campaign media upload attempts and their committed acknowledgements."""
from alembic import op

revision = "034_evidence_upload_attempt"
down_revision = "033_inspection_campaign_link"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE public.evidence_upload_attempt (
            tenant_id uuid NOT NULL,
            vendor_id varchar(6) NOT NULL,
            upload_key varchar(128) NOT NULL,
            request_digest varchar(64) NOT NULL,
            media_id uuid NOT NULL UNIQUE,
            response jsonb,
            PRIMARY KEY (tenant_id, vendor_id, upload_key)
        )
    """)


def downgrade():
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.evidence_upload_attempt IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.evidence_upload_attempt) THEN
                RAISE EXCEPTION 'Cannot downgrade with retained evidence upload keys';
            END IF;
        END
        $$
    """)
    op.drop_table("evidence_upload_attempt", schema="public")
