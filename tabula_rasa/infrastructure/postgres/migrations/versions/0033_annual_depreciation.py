"""Annual asset schedules and immutable adjustment journals."""

from pathlib import Path

from alembic import op

revision = '0033_annual_depreciation'
down_revision = '0032_journal_parity'
branch_labels = None
depends_on = None
rollout = {
    'mode': 'maintenance',
    'data': 'Adds annual depreciation terms, override provenance and signed adjustment events.',
    'recovery': 'forward_only',
    'grants': (),
}


def upgrade():
    with op.get_bind().connection.driver_connection.cursor() as cursor:
        cursor.execute(Path(__file__).with_suffix('.sql').read_text(encoding='utf-8'), prepare=False)


def downgrade():
    raise ValueError('Annual depreciation migrations are forward-only; use verified recovery.')
