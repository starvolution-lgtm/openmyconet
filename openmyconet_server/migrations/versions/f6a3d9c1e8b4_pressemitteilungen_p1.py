"""Pressemitteilungen (Stufe P1): Mitteilung, Sprachfassungen mit Arbeits- und oeffentlichem Text, Portal-Links

Drei neue Tabellen, rein additiv, idempotent. Bestehende Tabellen (news, presseeintrag) bleiben unveraendert.

Revision ID: f6a3d9c1e8b4
Revises: e4b8c2d7a913
Create Date: 2026-12-13 16:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f6a3d9c1e8b4'
down_revision = 'e4b8c2d7a913'
branch_labels = None
depends_on = None


def upgrade():
    vorhanden = set(sa.inspect(op.get_bind()).get_table_names())
    if 'pressemitteilung' not in vorhanden:
        op.create_table(
            'pressemitteilung',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('original_sprache', sa.String(length=2), nullable=False),
            sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
            sa.Column('erstellt_von', sa.String(length=80), nullable=True),
            sa.PrimaryKeyConstraint('id'),
        )
    if 'pressemitteilung_fassung' not in vorhanden:
        op.create_table(
            'pressemitteilung_fassung',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('mitteilung_id', sa.Integer(), nullable=False),
            sa.Column('sprache', sa.String(length=2), nullable=False),
            sa.Column('status', sa.String(length=16), nullable=False),
            sa.Column('slug', sa.String(length=220), nullable=True),
            sa.Column('titel', sa.String(length=200), nullable=False),
            sa.Column('untertitel', sa.String(length=300), nullable=False),
            sa.Column('teaser', sa.String(length=600), nullable=False),
            sa.Column('inhalt', sa.Text(), nullable=False),
            sa.Column('oeff_titel', sa.String(length=200), nullable=True),
            sa.Column('oeff_untertitel', sa.String(length=300), nullable=True),
            sa.Column('oeff_teaser', sa.String(length=600), nullable=True),
            sa.Column('oeff_inhalt', sa.Text(), nullable=True),
            sa.Column('herkunft', sa.String(length=10), nullable=False),
            sa.Column('quelle_hash', sa.String(length=64), nullable=True),
            sa.Column('geprueft_am', sa.DateTime(timezone=True), nullable=True),
            sa.Column('geprueft_von', sa.String(length=80), nullable=True),
            sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
            sa.Column('bearbeitet_am', sa.DateTime(timezone=True), nullable=False),
            sa.Column('veroeffentlicht_am', sa.DateTime(timezone=True), nullable=True),
            sa.Column('geaendert_am', sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(['mitteilung_id'], ['pressemitteilung.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('slug'),
            sa.UniqueConstraint('mitteilung_id', 'sprache', name='uq_pressemitteilung_fassung_sprache'),
        )
        op.create_index('ix_pressemitteilung_fassung_status', 'pressemitteilung_fassung', ['status'], unique=False)
    if 'pressemitteilung_link' not in vorhanden:
        op.create_table(
            'pressemitteilung_link',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('fassung_id', sa.Integer(), nullable=False),
            sa.Column('portal', sa.String(length=100), nullable=False),
            sa.Column('url', sa.String(length=500), nullable=False),
            sa.Column('datum', sa.Date(), nullable=True),
            sa.ForeignKeyConstraint(['fassung_id'], ['pressemitteilung_fassung.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_pressemitteilung_link_fassung_id', 'pressemitteilung_link', ['fassung_id'], unique=False)


def downgrade():
    op.drop_table('pressemitteilung_link')
    op.drop_table('pressemitteilung_fassung')
    op.drop_table('pressemitteilung')
