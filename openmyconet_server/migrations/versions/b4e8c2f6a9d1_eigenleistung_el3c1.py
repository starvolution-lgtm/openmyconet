"""Eigenleistungsdokumentation Stufe EL3c1 (07.12.2026): Mappen-Wurzel. Neue Tabelle el_blatt (Blaetter des gesalzenen
Hash-Baums samt Salz, nie UPDATE/DELETE) und drei neue, leere Spalten in el_anker (blatt_anzahl, wurzel,
wurzel_verfahren -- bei bestehenden Ankern bleiben sie leer, bestehende Werte werden nicht beruehrt). Danach die
Schutz-Trigger neu (omn/eigenleistung_schutz.py). Rein additiv: keine Finanztabelle und keine bestehende Zeile wird
veraendert.

Revision ID: b4e8c2f6a9d1
Revises: a7d2e9c4b1f8
Create Date: 2026-12-07 21:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b4e8c2f6a9d1'
down_revision = 'a7d2e9c4b1f8'
branch_labels = None
depends_on = None


def upgrade():
    insp = sa.inspect(op.get_bind())   # idempotent (Legacy-Weg: create_all + stamp)
    tabellen = set(insp.get_table_names())
    if 'el_blatt' not in tabellen:
        op.create_table('el_blatt',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('art', sa.String(length=20), nullable=False),
        sa.Column('bezug_id', sa.Integer(), nullable=False),
        sa.Column('schluessel', sa.String(length=80), nullable=False),
        sa.Column('verfahren', sa.Integer(), nullable=False),
        sa.Column('salz', sa.String(length=64), nullable=False),
        sa.Column('blatt', sa.String(length=64), nullable=False),
        sa.Column('angelegt_am', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rechtstraeger_id', 'art', 'bezug_id', name='uq_el_blatt_bezug'),
        sa.UniqueConstraint('rechtstraeger_id', 'position', name='uq_el_blatt_position')
        )
        with op.batch_alter_table('el_blatt', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_blatt_rechtstraeger_id'), ['rechtstraeger_id'], unique=False)
    spalten = {s['name'] for s in insp.get_columns('el_anker')}
    neu = [s for s in (sa.Column('blatt_anzahl', sa.Integer(), nullable=True),
                       sa.Column('wurzel', sa.String(length=64), nullable=True),
                       sa.Column('wurzel_verfahren', sa.Integer(), nullable=True)) if s.name not in spalten]
    if neu:
        # ADD COLUMN (nullable, ohne Vorgabewert): bestehende Anker-Zeilen werden nicht umgeschrieben, ihre Werte und
        # damit ihre Ausgabe ans MCC bleiben byte-gleich.
        with op.batch_alter_table('el_anker', schema=None) as batch_op:
            for s in neu:
                batch_op.add_column(s)
    from omn.eigenleistung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())


def downgrade():
    with op.batch_alter_table('el_anker', schema=None) as batch_op:
        batch_op.drop_column('wurzel_verfahren')
        batch_op.drop_column('wurzel')
        batch_op.drop_column('blatt_anzahl')
    op.drop_table('el_blatt')
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('DROP FUNCTION IF EXISTS el_blatt_schuetzen()')
    from omn.eigenleistung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())
