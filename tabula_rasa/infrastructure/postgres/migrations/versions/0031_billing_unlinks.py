"""Identify active billing links and retain completed unlinks."""

from alembic import op

revision = "0031_billing_unlinks"
down_revision = "0030_billing_unlink_requests"
branch_labels = None
depends_on = None
rollout = {
    "mode": "maintenance",
    "data": "Assigns IDs to current billing links and adds private unlink history. Keeps existing links active.",
    "recovery": "forward_only",
    "grants": (),
}


def upgrade():
    op.execute("""
        ALTER TABLE billing_account_links
            ADD COLUMN id uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE;

        ALTER TABLE billing_link_requests
            ADD COLUMN retired_at timestamptz,
            DROP CONSTRAINT billing_link_requests_billing_account_id_organization_id_key;
        CREATE UNIQUE INDEX billing_link_requests_current
            ON billing_link_requests (billing_account_id, organization_id)
            WHERE retired_at IS NULL;

        CREATE TABLE billing_unlinks (
            link_id uuid PRIMARY KEY,
            organization_id text NOT NULL REFERENCES organization_entities(organization_id),
            billing_account_id text NOT NULL REFERENCES billing_accounts(id),
            unlinked_by text NOT NULL REFERENCES identity_users(id),
            unlinked_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX billing_unlinks_by_organization ON billing_unlinks (organization_id);
        ALTER TABLE billing_unlinks ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON billing_unlinks FROM PUBLIC;
    """)


def downgrade():
    raise ValueError("Billing unlink history is forward-only; use compatible recovery.")
