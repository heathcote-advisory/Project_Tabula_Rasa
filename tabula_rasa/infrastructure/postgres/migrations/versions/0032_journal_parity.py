"""Allow journal metadata, tags, and whole-entry document links."""

from pathlib import Path

from alembic import op

revision = '0032_journal_parity'
down_revision = '0031_billing_unlinks'
branch_labels = None
depends_on = None
rollout = {
    'mode': 'maintenance',
    'data': 'Allows journals to use the existing reference, tag, and document-link fields. Existing records are unchanged.',
    'recovery': 'forward_only',
    'grants': (),
}


def upgrade():
    with op.get_bind().connection.driver_connection.cursor() as cursor:
        cursor.execute(Path(__file__).with_suffix('.sql').read_text(encoding='utf-8'), prepare=False)


def downgrade():
    raise ValueError('Journal metadata migrations are forward-only; use verified recovery.')
