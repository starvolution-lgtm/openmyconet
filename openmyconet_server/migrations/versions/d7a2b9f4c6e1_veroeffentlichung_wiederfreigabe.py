"""Stufe B4b/EL4b (12.12.2026): ausdrueckliche Wiederfreigabe automatisch gesperrter Veroeffentlichungsstaende (P9).
Eine neue Tabelle veroeffentlichung_wiederfreigabe (nie UPDATE/DELETE). Rein additiv.

Revision ID: d7a2b9f4c6e1
Revises: c5f1a8e3d2b7
Create Date: 2026-12-12 12:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd7a2b9f4c6e1'
down_revision = 'c5f1a8e3d2b7'
branch_labels = None
depends_on = None


def upgrade():
    if 'veroeffentlichung_wiederfreigabe' not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table('veroeffentlichung_wiederfreigabe',
                        sa.Column('id', sa.Integer(), nullable=False),
                        sa.Column('bereich', sa.String(length=4), nullable=False),
                        sa.Column('stand_id', sa.Integer(), nullable=False),
                        sa.Column('ergebnis_kette', sa.Integer(), nullable=False),
                        sa.Column('grund', sa.String(length=500), nullable=False),
                        sa.Column('am', sa.DateTime(timezone=True), nullable=False),
                        sa.Column('von', sa.String(length=80), nullable=True),
                        sa.PrimaryKeyConstraint('id'))
        with op.batch_alter_table('veroeffentlichung_wiederfreigabe', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_veroeffentlichung_wiederfreigabe_stand_id'), ['stand_id'], unique=False)
    from omn.buchhaltung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())


def downgrade():
    op.drop_table('veroeffentlichung_wiederfreigabe')
