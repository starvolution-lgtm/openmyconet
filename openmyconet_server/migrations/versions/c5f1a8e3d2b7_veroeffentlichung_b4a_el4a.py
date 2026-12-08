"""Stufe B4a/EL4a (08.12.2026): Veroeffentlichungsstaende fuer „Finanzen & Transparenz“. Neue Tabellen
fin_veroeffentlichung, el_veroeffentlichung (getrennt je Ebene), veroeffentlichung_datei und veroeffentlichung_rueckzug
(alle nie UPDATE/DELETE) und je zwei neue, leere Spalten in fin_kettenanker und el_anker (Ende der Kette der
Veroeffentlichungen; bei bestehenden Ankern bleiben sie leer, bestehende Werte werden nicht beruehrt). Danach die
Schutz-Trigger beider Bereiche neu. Rein additiv: keine Buchung, kein Abschluss, kein Eintrag wird veraendert.

Revision ID: c5f1a8e3d2b7
Revises: b4e8c2f6a9d1
Create Date: 2026-12-08 14:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c5f1a8e3d2b7'
down_revision = 'b4e8c2f6a9d1'
branch_labels = None
depends_on = None


def _stand_spalten():
    return [
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('jahr', sa.Integer(), nullable=False),
        sa.Column('nr', sa.Integer(), nullable=False),
        sa.Column('kette_nr', sa.Integer(), nullable=False),
        sa.Column('art', sa.String(length=12), nullable=False),
        sa.Column('stichtag', sa.Date(), nullable=False),
        sa.Column('positionen', sa.Text(), nullable=False),
        sa.Column('oeffentlich', sa.Text(), nullable=False),
        sa.Column('zusammensetzung', sa.Text(), nullable=False),
        sa.Column('pruefbericht', sa.Text(), nullable=False),
        sa.Column('optionen', sa.Text(), nullable=False),
        sa.Column('hinweis', sa.Text(), nullable=True),
        sa.Column('pruefsumme', sa.String(length=64), nullable=False),
        sa.Column('freigegeben_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('freigegeben_von', sa.String(length=80), nullable=True),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
    ]


def upgrade():
    insp = sa.inspect(op.get_bind())   # idempotent (Legacy-Weg: create_all + stamp)
    tabellen = set(insp.get_table_names())
    if 'fin_veroeffentlichung' not in tabellen:
        op.create_table('fin_veroeffentlichung', *_stand_spalten(),
                        sa.Column('vorgaenger_id', sa.Integer(), nullable=True),
                        sa.Column('jahresabschluss_id', sa.Integer(), nullable=True),
                        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
                        sa.ForeignKeyConstraint(['vorgaenger_id'], ['fin_veroeffentlichung.id'], ),
                        sa.ForeignKeyConstraint(['jahresabschluss_id'], ['fin_jahresabschluss.id'], ),
                        sa.PrimaryKeyConstraint('id'),
                        sa.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_fin_veroeffentlichung_nr'),
                        sa.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_fin_veroeffentlichung_kette'))
        with op.batch_alter_table('fin_veroeffentlichung', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_fin_veroeffentlichung_rechtstraeger_id'), ['rechtstraeger_id'],
                                  unique=False)
    if 'el_veroeffentlichung' not in tabellen:
        op.create_table('el_veroeffentlichung', *_stand_spalten(),
                        sa.Column('vorgaenger_id', sa.Integer(), nullable=True),
                        sa.Column('jahresstand_id', sa.Integer(), nullable=False),
                        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
                        sa.ForeignKeyConstraint(['vorgaenger_id'], ['el_veroeffentlichung.id'], ),
                        sa.ForeignKeyConstraint(['jahresstand_id'], ['el_jahresstand.id'], ),
                        sa.PrimaryKeyConstraint('id'),
                        sa.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_el_veroeffentlichung_nr'),
                        sa.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_el_veroeffentlichung_kette'))
        with op.batch_alter_table('el_veroeffentlichung', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_veroeffentlichung_rechtstraeger_id'), ['rechtstraeger_id'],
                                  unique=False)
    if 'veroeffentlichung_datei' not in tabellen:
        op.create_table('veroeffentlichung_datei',
                        sa.Column('id', sa.Integer(), nullable=False),
                        sa.Column('bereich', sa.String(length=4), nullable=False),
                        sa.Column('stand_id', sa.Integer(), nullable=False),
                        sa.Column('art', sa.String(length=8), nullable=False),
                        sa.Column('sprache', sa.String(length=2), nullable=False),
                        sa.Column('name', sa.String(length=120), nullable=False),
                        sa.Column('inhalt', sa.LargeBinary(), nullable=False),
                        sa.Column('sha256', sa.String(length=64), nullable=False),
                        sa.Column('angelegt_am', sa.DateTime(timezone=True), nullable=False),
                        sa.PrimaryKeyConstraint('id'),
                        sa.UniqueConstraint('bereich', 'stand_id', 'art', 'sprache', name='uq_veroeffentlichung_datei'))
        with op.batch_alter_table('veroeffentlichung_datei', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_veroeffentlichung_datei_stand_id'), ['stand_id'], unique=False)
    if 'veroeffentlichung_rueckzug' not in tabellen:
        op.create_table('veroeffentlichung_rueckzug',
                        sa.Column('id', sa.Integer(), nullable=False),
                        sa.Column('bereich', sa.String(length=4), nullable=False),
                        sa.Column('stand_id', sa.Integer(), nullable=False),
                        sa.Column('anlass', sa.String(length=20), nullable=False),
                        sa.Column('grund', sa.String(length=500), nullable=False),
                        sa.Column('am', sa.DateTime(timezone=True), nullable=False),
                        sa.Column('von', sa.String(length=80), nullable=True),
                        sa.PrimaryKeyConstraint('id'),
                        sa.UniqueConstraint('bereich', 'stand_id', name='uq_veroeffentlichung_rueckzug'))
        with op.batch_alter_table('veroeffentlichung_rueckzug', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_veroeffentlichung_rueckzug_stand_id'), ['stand_id'], unique=False)
    for tabelle in ('fin_kettenanker', 'el_anker'):
        spalten = {s['name'] for s in insp.get_columns(tabelle)}
        neu = [s for s in (sa.Column('veroeffentlichung_nr', sa.Integer(), nullable=True),
                           sa.Column('veroeffentlichung_pruefsumme', sa.String(length=64), nullable=True))
               if s.name not in spalten]
        if neu:
            # ADD COLUMN (nullable, ohne Vorgabewert): bestehende Anker bleiben byte-gleich (auch ihre Ausgabe ans MCC)
            with op.batch_alter_table(tabelle, schema=None) as batch_op:
                for s in neu:
                    batch_op.add_column(s)
    from omn.buchhaltung_schutz import schutz_anlegen as fin_schutz
    from omn.eigenleistung_schutz import schutz_anlegen as el_schutz
    fin_schutz(op.get_bind())
    el_schutz(op.get_bind())


def downgrade():
    for tabelle in ('el_anker', 'fin_kettenanker'):
        with op.batch_alter_table(tabelle, schema=None) as batch_op:
            batch_op.drop_column('veroeffentlichung_pruefsumme')
            batch_op.drop_column('veroeffentlichung_nr')
    for tabelle in ('veroeffentlichung_rueckzug', 'veroeffentlichung_datei', 'el_veroeffentlichung',
                    'fin_veroeffentlichung'):
        op.drop_table(tabelle)
    from omn.buchhaltung_schutz import schutz_anlegen as fin_schutz
    from omn.eigenleistung_schutz import schutz_anlegen as el_schutz
    fin_schutz(op.get_bind())
    el_schutz(op.get_bind())
