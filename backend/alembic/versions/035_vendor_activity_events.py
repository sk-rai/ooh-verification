"""Record immutable vendor app and customer duty events."""
from alembic import op

revision = "035_vendor_activity_events"
down_revision = "034_evidence_upload_attempt"
branch_labels = None
depends_on = None

def upgrade():
    op.execute("""
        CREATE TABLE public.vendor_activity_events (
            tenant_id uuid NOT NULL,
            vendor_id varchar(6) NOT NULL,
            event_id uuid NOT NULL,
            event_type varchar(16) NOT NULL CHECK (event_type IN ('app_open','duty_start','duty_end')),
            client_id uuid,
            occurred_at timestamptz NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id,vendor_id,event_id),
            CHECK ((event_type='app_open' AND client_id IS NULL) OR
                   (event_type IN ('duty_start','duty_end') AND client_id IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_vendor_activity_event_time ON public.vendor_activity_events (tenant_id,vendor_id,occurred_at)")

def downgrade():
    op.execute("""
        DO $$ BEGIN
            LOCK TABLE public.vendor_activity_events IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.vendor_activity_events) THEN
                RAISE EXCEPTION 'Cannot downgrade with retained vendor activity events';
            END IF;
        END $$
    """)
    op.drop_table("vendor_activity_events", schema="public")
