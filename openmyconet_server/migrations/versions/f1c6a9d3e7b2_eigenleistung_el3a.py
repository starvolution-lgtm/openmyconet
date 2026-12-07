"""Eigenleistungsdokumentation Stufe EL3a (07.12.2026): Jahresstaende und Zwischenstaende (el_jahresstand) und externer Kettenanker
(el_anker + el_anker_versand). Danach die Schutz-Trigger neu (omn/eigenleistung_schutz.py): alle drei Tabellen nie
UPDATE/DELETE. Rein additiv: keine Finanztabelle und keine bisherige el_-Tabelle wird veraendert.

Revision ID: f1c6a9d3e7b2
Revises: e3b5d8f0a2c4
Create Date: 2026-12-07 12:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f1c6a9d3e7b2'
down_revision = 'e3b5d8f0a2c4'
branch_labels = None
depends_on = None


def upgrade():
    tabellen = set(sa.inspect(op.get_bind()).get_table_names())   # idempotent (Legacy-Weg: create_all + stamp)
    if 'el_jahresstand' not in tabellen:
        op.create_table('el_jahresstand',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('jahr', sa.Integer(), nullable=False),
        sa.Column('art', sa.String(length=20), nullable=False),
        sa.Column('stichtag', sa.Date(), nullable=False),
        sa.Column('nr', sa.Integer(), nullable=False),
        sa.Column('kette_nr', sa.Integer(), nullable=False),
        sa.Column('vorgaenger_id', sa.Integer(), nullable=True),
        sa.Column('grund', sa.String(length=500), nullable=True),
        sa.Column('eintrag_kette_bis', sa.Integer(), nullable=False),
        sa.Column('ergebnis_kette_bis', sa.Integer(), nullable=False),
        sa.Column('bw_nr', sa.Integer(), nullable=True),
        sa.Column('nachweis_bis', sa.Integer(), nullable=False),
        sa.Column('stufe_bis', sa.Integer(), nullable=False),
        sa.Column('schnappschuss', sa.Text(), nullable=False),
        sa.Column('schnappschuss_sha', sa.String(length=64), nullable=False),
        sa.Column('veraenderung', sa.Text(), nullable=True),
        sa.Column('pruefsumme', sa.String(length=64), nullable=False),
        sa.Column('angelegt_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('angelegt_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.ForeignKeyConstraint(['vorgaenger_id'], ['el_jahresstand.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rechtstraeger_id', 'jahr', 'art', 'nr', name='uq_el_jahresstand_nr'),
        sa.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_el_jahresstand_kette')
        )
        with op.batch_alter_table('el_jahresstand', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_jahresstand_rechtstraeger_id'), ['rechtstraeger_id'], unique=False)
    if 'el_anker' not in tabellen:
        op.create_table('el_anker',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('datum', sa.Date(), nullable=False),
        sa.Column('eintrag_nr', sa.Integer(), nullable=False),
        sa.Column('eintrag_pruefsumme', sa.String(length=64), nullable=True),
        sa.Column('ergebnis_nr', sa.Integer(), nullable=False),
        sa.Column('ergebnis_pruefsumme', sa.String(length=64), nullable=True),
        sa.Column('bw_nr', sa.Integer(), nullable=False),
        sa.Column('bw_pruefsumme', sa.String(length=64), nullable=True),
        sa.Column('stand_nr', sa.Integer(), nullable=False),
        sa.Column('stand_pruefsumme', sa.String(length=64), nullable=True),
        sa.Column('nachweis_bis', sa.Integer(), nullable=False),
        sa.Column('nachweis_anzahl', sa.Integer(), nullable=False),
        sa.Column('nachweis_liste', sa.String(length=64), nullable=False),
        sa.Column('stufe_bis', sa.Integer(), nullable=False),
        sa.Column('stufe_anzahl', sa.Integer(), nullable=False),
        sa.Column('stufe_liste', sa.String(length=64), nullable=False),
        sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rechtstraeger_id', 'datum', name='uq_el_anker')
        )
        with op.batch_alter_table('el_anker', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_anker_rechtstraeger_id'), ['rechtstraeger_id'], unique=False)
    if 'el_anker_versand' not in tabellen:
        op.create_table('el_anker_versand',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('anker_id', sa.Integer(), nullable=False),
        sa.Column('versendet_am', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['anker_id'], ['el_anker.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('el_anker_versand', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_anker_versand_anker_id'), ['anker_id'], unique=False)
    from omn.eigenleistung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())


def downgrade():
    op.drop_table('el_anker_versand')
    op.drop_table('el_anker')
    op.drop_table('el_jahresstand')
    if op.get_bind().dialect.name == 'postgresql':
        for funktion in ('el_jahresstand_schuetzen', 'el_anker_schuetzen', 'el_anker_versand_schuetzen'):
            op.execute(f'DROP FUNCTION IF EXISTS {funktion}()')
