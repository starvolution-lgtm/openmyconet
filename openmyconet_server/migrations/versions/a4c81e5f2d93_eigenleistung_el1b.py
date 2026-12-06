"""Eigenleistungsdokumentation Stufe EL1b (06.12.2026): el_stundensatz (Satzversionen, nie aendern) und el_bewertung
(Bewertungsversionen BW-n, eigene Pruefsummen-Kette). Danach die Schutz-Trigger (omn/eigenleistung_schutz.py).
Rein additiv: keine Finanztabelle und keine EL1a-Tabelle wird veraendert.

Revision ID: a4c81e5f2d93
Revises: ef7a0b27a2b0
Create Date: 2026-12-06 14:20:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a4c81e5f2d93'
down_revision = 'ef7a0b27a2b0'
branch_labels = None
depends_on = None


def upgrade():
    tabellen = set(sa.inspect(op.get_bind()).get_table_names())   # idempotent (Legacy-Weg: create_all + stamp)
    if 'el_stundensatz' not in tabellen:
        op.create_table('el_stundensatz',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('taetigkeitsart_id', sa.Integer(), nullable=True),
        sa.Column('gueltig_ab', sa.Date(), nullable=False),
        sa.Column('cent_pro_stunde', sa.Integer(), nullable=False),
        sa.Column('begruendung', sa.String(length=500), nullable=False),
        sa.Column('angelegt_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('angelegt_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.ForeignKeyConstraint(['taetigkeitsart_id'], ['el_taetigkeitsart.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('el_stundensatz', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_stundensatz_rechtstraeger_id'), ['rechtstraeger_id'], unique=False)
    if 'el_bewertung' not in tabellen:
        op.create_table('el_bewertung',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('nr', sa.Integer(), nullable=False),
        sa.Column('saetze', sa.Text(), nullable=False),
        sa.Column('grund', sa.String(length=500), nullable=False),
        sa.Column('angelegt_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('angelegt_von', sa.String(length=80), nullable=True),
        sa.Column('pruefsumme', sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rechtstraeger_id', 'nr', name='uq_el_bewertung_nr')
        )
        with op.batch_alter_table('el_bewertung', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_bewertung_rechtstraeger_id'), ['rechtstraeger_id'], unique=False)
    from omn.eigenleistung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())


def downgrade():
    op.drop_table('el_bewertung')
    op.drop_table('el_stundensatz')
    if op.get_bind().dialect.name == 'postgresql':      # Trigger gehen mit den Tabellen, die Funktionen nicht
        op.execute('DROP FUNCTION IF EXISTS el_bewertung_schuetzen()')
        op.execute('DROP FUNCTION IF EXISTS el_stundensatz_schuetzen()')
