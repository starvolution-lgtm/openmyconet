"""Eigenleistungsdokumentation Stufe EL3b (07.12.2026): Protokoll der Jahres- und Gesamtexporte (el_mappe, spaeter auch
die Nachweismappen aus EL3c). Danach die Schutz-Trigger neu (omn/eigenleistung_schutz.py): el_mappe nie UPDATE/DELETE.
Rein additiv: keine Finanztabelle und keine bisherige el_-Tabelle wird veraendert.

Revision ID: a7d2e9c4b1f8
Revises: f1c6a9d3e7b2
Create Date: 2026-12-07 18:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7d2e9c4b1f8'
down_revision = 'f1c6a9d3e7b2'
branch_labels = None
depends_on = None


def upgrade():
    tabellen = set(sa.inspect(op.get_bind()).get_table_names())   # idempotent (Legacy-Weg: create_all + stamp)
    if 'el_mappe' not in tabellen:
        op.create_table('el_mappe',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('art', sa.String(length=10), nullable=False),
        sa.Column('umfang', sa.String(length=10), nullable=False),
        sa.Column('jahr', sa.Integer(), nullable=True),
        sa.Column('stand_id', sa.Integer(), nullable=True),
        sa.Column('aktuell', sa.Boolean(), nullable=False),
        sa.Column('titel', sa.String(length=200), nullable=False),
        sa.Column('dateiname', sa.String(length=120), nullable=False),
        sa.Column('auswahl', sa.Text(), nullable=False),
        sa.Column('uebersicht', sa.Text(), nullable=False),
        sa.Column('uebersicht_sha', sa.String(length=64), nullable=False),
        sa.Column('dateien', sa.Text(), nullable=False),
        sa.Column('manifest_sha', sa.String(length=64), nullable=False),
        sa.Column('paket_sha', sa.String(length=64), nullable=False),
        sa.Column('zweck', sa.String(length=500), nullable=True),
        sa.Column('summen', sa.String(length=20), nullable=True),
        sa.Column('vertraulich_anzahl', sa.Integer(), nullable=False),
        sa.Column('vertraulich_bestaetigt', sa.Boolean(), nullable=False),
        sa.Column('platzhalter_anzahl', sa.Integer(), nullable=False),
        sa.Column('angelegt_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('angelegt_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.ForeignKeyConstraint(['stand_id'], ['el_jahresstand.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('el_mappe', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_mappe_rechtstraeger_id'), ['rechtstraeger_id'], unique=False)
    from omn.eigenleistung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())


def downgrade():
    op.drop_table('el_mappe')
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('DROP FUNCTION IF EXISTS el_mappe_schuetzen()')
