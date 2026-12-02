"""Sporist: Rechnungsanschrift (Robby 02.12.2026, Pflichtangaben der Rechnung).

- foerderer.rechnungsanschrift: Anschrift des Rechnungsempfaengers, im Sporist-Antrag Pflicht,
  im Admin nachtragbar. Bestehende Eintraege -> leer (NULL).

Revision ID: c4d81e2f7a90
Revises: 0ac55e1419a6
Create Date: 2026-12-02 18:00:00

"""
import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision = 'c4d81e2f7a90'
down_revision = '0ac55e1419a6'
branch_labels = None
depends_on = None


def upgrade():
    # Idempotent wie 0ac55e1419a6 (Test-Adoptionspfad legt die Spalte per create_all schon an).
    spalten = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('foerderer')}
    if 'rechnungsanschrift' not in spalten:
        with op.batch_alter_table('foerderer', schema=None) as batch_op:
            batch_op.add_column(sa.Column('rechnungsanschrift', sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table('foerderer', schema=None) as batch_op:
        batch_op.drop_column('rechnungsanschrift')
