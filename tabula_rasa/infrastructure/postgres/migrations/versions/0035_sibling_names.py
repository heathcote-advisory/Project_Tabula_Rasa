"""Scope account and category name keys to siblings, including roots."""

from alembic import op

revision = '0035_sibling_names'
down_revision = '0034_zero_journals'
branch_labels = None
depends_on = None
rollout = {
    'mode': 'maintenance',
    'data': 'Replace account and category uniqueness constraints without changing any ledger rows.',
    'recovery': 'forward_only',
    'grants': (),
}


def upgrade():
    op.execute("""ALTER TABLE accounts DROP CONSTRAINT uq_accounts_name_key,
        ADD CONSTRAINT uq_accounts_sibling_name UNIQUE NULLS NOT DISTINCT (entity_id, parent_id, name_key)""")
    op.execute("""ALTER TABLE categories DROP CONSTRAINT uq_categories_kind_name_key,
        ADD CONSTRAINT uq_categories_sibling_name UNIQUE NULLS NOT DISTINCT (entity_id, kind, parent_id, name_key)""")


def downgrade():
    raise ValueError('Sibling name migrations are forward-only. Use verified recovery.')
