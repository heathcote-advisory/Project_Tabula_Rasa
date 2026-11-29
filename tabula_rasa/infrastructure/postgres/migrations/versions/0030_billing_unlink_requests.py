"""Retain a pending unlink request against the exact current billing link."""

from alembic import op

revision = "0030_billing_unlink_requests"
down_revision = "0029_account_subscriptions"
branch_labels = None
depends_on = None
rollout = {
    "mode": "maintenance",
    "data": "Adds nullable request metadata to billing links and keeps all current links.",
    "recovery": "forward_only",
    "grants": (),
}


def upgrade():
    op.execute("""
        ALTER TABLE billing_account_links
            ADD COLUMN unlink_requested_by text REFERENCES identity_users(id),
            ADD COLUMN unlink_requested_at timestamptz,
            ADD CHECK ((unlink_requested_by IS NULL) = (unlink_requested_at IS NULL))
    """)


def downgrade():
    raise ValueError("Billing unlink requests are forward-only; use compatible recovery.")
