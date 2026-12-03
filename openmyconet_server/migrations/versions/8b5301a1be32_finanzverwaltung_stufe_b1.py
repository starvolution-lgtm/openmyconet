"""Finanzverwaltung Stufe B1 (Robby 03.12.2026): Rechtstraeger, Konten, Kategorien (versioniert), Bereiche,
Buchungen, Belege, Erstattungs-Zuordnung -- dazu die Schutz-Trigger fuer festgeschriebene Buchungen
(omn/buchhaltung_schutz.py). Grunddaten (Rechtstraeger, Konten, Kategorien, Bereiche) legt
omn/buchhaltung.py::grunddaten_sicherstellen beim ersten Aufruf von /admin/buchhaltung an.

Revision ID: 8b5301a1be32
Revises: b7e2a4c91d35
Create Date: 2026-12-03 14:15:48

"""
import sqlalchemy as sa
from alembic import op

from omn.buchhaltung_schutz import schutz_anlegen


# revision identifiers, used by Alembic.
revision = '8b5301a1be32'
down_revision = 'b7e2a4c91d35'
branch_labels = None
depends_on = None


def upgrade():
    # Idempotent (Test-Adoptionspfad legt die Tabellen per create_all schon an).
    tabellen = set(sa.inspect(op.get_bind()).get_table_names())
    if 'fin_bereich' not in tabellen:
        op.create_table('fin_bereich',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('aktiv', sa.Boolean(), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name')
        )
    if 'fin_kategorie' not in tabellen:
        op.create_table('fin_kategorie',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('schluessel', sa.String(length=30), nullable=False),
        sa.Column('art', sa.String(length=10), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('oeffentlich', sa.Boolean(), nullable=False),
        sa.Column('aktiv', sa.Boolean(), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('schluessel')
        )
    if 'rechtstraeger' not in tabellen:
        op.create_table('rechtstraeger',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=160), nullable=False),
        sa.Column('kurz', sa.String(length=40), nullable=False),
        sa.Column('aktiv_ab', sa.Date(), nullable=False),
        sa.Column('aktiv_bis', sa.Date(), nullable=True),
        sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('kurz')
        )
    if 'fin_kategorie_version' not in tabellen:
        op.create_table('fin_kategorie_version',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('kategorie_id', sa.Integer(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('namen', sa.Text(), nullable=False),
        sa.Column('finanzierungsart', sa.String(length=20), nullable=True),
        sa.Column('umsatz', sa.Boolean(), nullable=False),
        sa.Column('balken', sa.Boolean(), nullable=False),
        sa.Column('euer_zeile', sa.String(length=20), nullable=True),
        sa.Column('gueltig_ab', sa.DateTime(timezone=True), nullable=False),
        sa.Column('von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['kategorie_id'], ['fin_kategorie.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('kategorie_id', 'version', name='uq_fin_kategorie_version')
        )
        with op.batch_alter_table('fin_kategorie_version', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_fin_kategorie_version_kategorie_id'), ['kategorie_id'], unique=False)
    if 'fin_konto' not in tabellen:
        op.create_table('fin_konto',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('art', sa.String(length=10), nullable=False),
        sa.Column('hinweis', sa.String(length=120), nullable=True),
        sa.Column('aktiv', sa.Boolean(), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('fin_konto', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_fin_konto_rechtstraeger_id'), ['rechtstraeger_id'], unique=False)
    if 'buchung' not in tabellen:
        op.create_table('buchung',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=8), nullable=False),
        sa.Column('jahr', sa.Integer(), nullable=True),
        sa.Column('nr', sa.Integer(), nullable=True),
        sa.Column('kette_nr', sa.Integer(), nullable=True),
        sa.Column('vorgang', sa.String(length=16), nullable=False),
        sa.Column('belegdatum', sa.Date(), nullable=False),
        sa.Column('zahlungsdatum', sa.Date(), nullable=True),
        sa.Column('erfasst_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('erfasst_von', sa.String(length=80), nullable=True),
        sa.Column('betrag_cent', sa.Integer(), nullable=False),
        sa.Column('konto_id', sa.Integer(), nullable=True),
        sa.Column('gegenkonto_id', sa.Integer(), nullable=True),
        sa.Column('kategorie_id', sa.Integer(), nullable=True),
        sa.Column('kategorie_version_id', sa.Integer(), nullable=True),
        sa.Column('bereich_id', sa.Integer(), nullable=True),
        sa.Column('gegenpartei', sa.String(length=160), nullable=True),
        sa.Column('beschreibung', sa.Text(), nullable=False),
        sa.Column('erstattung', sa.String(length=8), nullable=True),
        sa.Column('bezug_id', sa.Integer(), nullable=True),
        sa.Column('ersetzt_id', sa.Integer(), nullable=True),
        sa.Column('korrektur_grund', sa.String(length=300), nullable=True),
        sa.Column('berichtigung_folgt', sa.Boolean(), nullable=False),
        sa.Column('quelle', sa.String(length=30), nullable=True),
        sa.Column('quelle_ref', sa.String(length=120), nullable=True),
        sa.Column('pruefsumme', sa.String(length=64), nullable=True),
        sa.Column('festgeschrieben_am', sa.DateTime(timezone=True), nullable=True),
        sa.Column('festgeschrieben_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['bereich_id'], ['fin_bereich.id'], ),
        sa.ForeignKeyConstraint(['bezug_id'], ['buchung.id'], ),
        sa.ForeignKeyConstraint(['ersetzt_id'], ['buchung.id'], ),
        sa.ForeignKeyConstraint(['gegenkonto_id'], ['fin_konto.id'], ),
        sa.ForeignKeyConstraint(['kategorie_id'], ['fin_kategorie.id'], ),
        sa.ForeignKeyConstraint(['kategorie_version_id'], ['fin_kategorie_version.id'], ),
        sa.ForeignKeyConstraint(['konto_id'], ['fin_konto.id'], ),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('quelle', 'quelle_ref', name='uq_buchung_quelle'),
        sa.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_buchung_nr'),
        sa.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_buchung_kette')
        )
        with op.batch_alter_table('buchung', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_buchung_bezug_id'), ['bezug_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_buchung_ersetzt_id'), ['ersetzt_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_buchung_rechtstraeger_id'), ['rechtstraeger_id'], unique=False)
    if 'beleg' not in tabellen:
        op.create_table('beleg',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('buchung_id', sa.Integer(), nullable=False),
        sa.Column('original_name', sa.String(length=255), nullable=False),
        sa.Column('mime', sa.String(length=80), nullable=False),
        sa.Column('groesse', sa.Integer(), nullable=False),
        sa.Column('sha256', sa.String(length=64), nullable=False),
        sa.Column('pfad', sa.String(length=255), nullable=False),
        sa.Column('belegart', sa.String(length=20), nullable=False),
        sa.Column('aufbewahren_bis', sa.Date(), nullable=False),
        sa.Column('nachgereicht', sa.Boolean(), nullable=False),
        sa.Column('hochgeladen_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('hochgeladen_von', sa.String(length=80), nullable=True),
        sa.Column('geloescht_am', sa.DateTime(timezone=True), nullable=True),
        sa.Column('geloescht_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['buchung_id'], ['buchung.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('beleg', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_beleg_buchung_id'), ['buchung_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_beleg_sha256'), ['sha256'], unique=False)
    if 'erstattung_zuordnung' not in tabellen:
        op.create_table('erstattung_zuordnung',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('erstattung_id', sa.Integer(), nullable=False),
        sa.Column('auslage_id', sa.Integer(), nullable=False),
        sa.Column('betrag_cent', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['auslage_id'], ['buchung.id'], ),
        sa.ForeignKeyConstraint(['erstattung_id'], ['buchung.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('erstattung_zuordnung', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_erstattung_zuordnung_auslage_id'), ['auslage_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_erstattung_zuordnung_erstattung_id'), ['erstattung_id'], unique=False)
    schutz_anlegen(op.get_bind())


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        for funktion in ('buchung_fest_schuetzen', 'beleg_fest_schuetzen', 'zuordnung_fest_schuetzen'):
            op.execute(f'DROP FUNCTION IF EXISTS {funktion}() CASCADE')
    with op.batch_alter_table('erstattung_zuordnung', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_erstattung_zuordnung_erstattung_id'))
        batch_op.drop_index(batch_op.f('ix_erstattung_zuordnung_auslage_id'))

    op.drop_table('erstattung_zuordnung')
    with op.batch_alter_table('beleg', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_beleg_sha256'))
        batch_op.drop_index(batch_op.f('ix_beleg_buchung_id'))

    op.drop_table('beleg')
    with op.batch_alter_table('buchung', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_buchung_rechtstraeger_id'))
        batch_op.drop_index(batch_op.f('ix_buchung_ersetzt_id'))
        batch_op.drop_index(batch_op.f('ix_buchung_bezug_id'))

    op.drop_table('buchung')
    with op.batch_alter_table('fin_konto', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_fin_konto_rechtstraeger_id'))

    op.drop_table('fin_konto')
    with op.batch_alter_table('fin_kategorie_version', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_fin_kategorie_version_kategorie_id'))

    op.drop_table('fin_kategorie_version')
    op.drop_table('rechtstraeger')
    op.drop_table('fin_kategorie')
    op.drop_table('fin_bereich')
