"""Berichte Dritter (Stufe P3): Bezug (OpenMycoNet oder Thema allgemein) und Art der Veroeffentlichung

Vorhandene Eintraege sind Berichte ueber Mykorrhiza allgemein und werden 'thema'. Idempotent.

Revision ID: b7d2f5a8c3e6
Revises: a9c4e7f2b5d1
Create Date: 2026-12-13 21:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7d2f5a8c3e6'
down_revision = 'a9c4e7f2b5d1'
branch_labels = None
depends_on = None


def upgrade():
    spalten = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('presseeintrag')}
    with op.batch_alter_table('presseeintrag') as tabelle:
        for name, wert in (('bezug', 'thema'), ('art', 'artikel')):
            if name not in spalten:
                tabelle.add_column(sa.Column(name, sa.String(length=12), nullable=False, server_default=wert))


def downgrade():
    with op.batch_alter_table('presseeintrag') as tabelle:
        tabelle.drop_column('art')
        tabelle.drop_column('bezug')
