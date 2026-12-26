"""Allow explicit zero postings in ordinary journals."""

from pathlib import Path

from alembic import op

revision = '0034_zero_journals'
down_revision = '0033_annual_depreciation'
branch_labels = None
depends_on = None
rollout = {
    'mode': 'maintenance',
    'data': 'Allows zero amounts on ordinary journal postings and nested compatible reference hierarchies. Existing records are unchanged.',
    'recovery': 'forward_only',
    'grants': (),
}


def upgrade():
    with op.get_bind().connection.driver_connection.cursor() as cursor:
        cursor.execute(Path(__file__).with_suffix('.sql').read_text(encoding='utf-8'), prepare=False)


def downgrade():
    raise ValueError('Journal amount migrations are forward-only; use verified recovery.')
