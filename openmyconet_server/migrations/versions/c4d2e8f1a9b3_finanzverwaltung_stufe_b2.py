"""Finanzverwaltung Stufe B2 (03.12.2026): Zahlungseingaenge mit Meldungsverlauf, Nacharbeit (Rechnung/Mail),
Kettenanker, taeglicher Prueflauf; Buchung bekommt Herkunft (zahlungseingang_id) + Fremdwaehrungsfelder.

Die neuen Buchungs-Spalten kommen per einfachem ADD COLUMN (kein batch_alter_table): ein batch-Rebuild der Tabelle
wuerde auf SQLite die Schutz-Trigger entfernen. Deshalb auch kein DB-Fremdschluessel auf zahlungseingang_id.

Revision ID: c4d2e8f1a9b3
Revises: 8b5301a1be32
Create Date: 2026-12-03 18:00:00

"""
import sqlalchemy as sa
from alembic import op

revision = 'c4d2e8f1a9b3'
down_revision = '8b5301a1be32'
branch_labels = None
depends_on = None

BUCHUNG_SPALTEN = (
    ('zahlungseingang_id', sa.Integer()),
    ('betrag_original_cent', sa.Integer()),
    ('waehrung', sa.String(length=3)),
    ('kurs', sa.String(length=20)),
    ('kurs_quelle', sa.String(length=20)),
)


def upgrade():
    inspektor = sa.inspect(op.get_bind())
    tabellen = set(inspektor.get_table_names())
    vorhanden = {s['name'] for s in inspektor.get_columns('buchung')}
    for name, typ in BUCHUNG_SPALTEN:
        if name not in vorhanden:
            op.add_column('buchung', sa.Column(name, typ, nullable=True))
    if 'ix_buchung_zahlungseingang_id' not in {i['name'] for i in inspektor.get_indexes('buchung')}:
        op.create_index('ix_buchung_zahlungseingang_id', 'buchung', ['zahlungseingang_id'], unique=False)

    if 'zahlungseingang' not in tabellen:
        op.create_table('zahlungseingang',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('quelle', sa.String(length=12), nullable=False),
        sa.Column('referenz', sa.String(length=128), nullable=False),
        sa.Column('zustand', sa.String(length=12), nullable=False),
        sa.Column('foerderer_id', sa.Integer(), nullable=True),
        sa.Column('token', sa.String(length=128), nullable=True),
        sa.Column('betrag_original_cent', sa.Integer(), nullable=True),
        sa.Column('waehrung', sa.String(length=3), nullable=True),
        sa.Column('betrag_eur_cent', sa.Integer(), nullable=True),
        sa.Column('gebuehr_cent', sa.Integer(), nullable=True),
        sa.Column('kurs', sa.String(length=20), nullable=True),
        sa.Column('kurs_quelle', sa.String(length=20), nullable=True),
        sa.Column('zahlungsdatum', sa.Date(), nullable=True),
        sa.Column('zahler', sa.String(length=200), nullable=True),
        sa.Column('grund', sa.String(length=300), nullable=True),
        sa.Column('versuche', sa.Integer(), nullable=False),
        sa.Column('letzter_fehler', sa.Text(), nullable=True),
        sa.Column('empfangen_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('verarbeitet_am', sa.DateTime(timezone=True), nullable=True),
        sa.Column('erfasst_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['foerderer_id'], ['foerderer.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('referenz')
        )
        op.create_index('ix_zahlungseingang_foerderer_id', 'zahlungseingang', ['foerderer_id'], unique=False)
    if 'zahlungseingang_meldung' not in tabellen:
        op.create_table('zahlungseingang_meldung',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('eingang_id', sa.Integer(), nullable=False),
        sa.Column('txn_id', sa.String(length=128), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=False),
        sa.Column('zeitpunkt', sa.DateTime(timezone=True), nullable=False),
        sa.Column('betrag_cent', sa.Integer(), nullable=True),
        sa.Column('gebuehr_cent', sa.Integer(), nullable=True),
        sa.Column('rohdaten', sa.Text(), nullable=False),
        sa.Column('empfangen_am', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['eingang_id'], ['zahlungseingang.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('txn_id', 'status', 'zeitpunkt', name='uq_zahlungseingang_meldung')
        )
        op.create_index('ix_zahlungseingang_meldung_eingang_id', 'zahlungseingang_meldung', ['eingang_id'],
                        unique=False)
    if 'fin_nacharbeit' not in tabellen:
        op.create_table('fin_nacharbeit',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('art', sa.String(length=24), nullable=False),
        sa.Column('bezug', sa.String(length=60), nullable=False),
        sa.Column('zustand', sa.String(length=10), nullable=False),
        sa.Column('versuche', sa.Integer(), nullable=False),
        sa.Column('letzter_fehler', sa.Text(), nullable=True),
        sa.Column('daten', sa.Text(), nullable=True),
        sa.Column('ergebnis', sa.String(length=60), nullable=True),
        sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('erledigt_am', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('art', 'bezug', name='uq_fin_nacharbeit')
        )
    if 'fin_kettenanker' not in tabellen:
        op.create_table('fin_kettenanker',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('datum', sa.Date(), nullable=False),
        sa.Column('kette_nr', sa.Integer(), nullable=False),
        sa.Column('nummer', sa.String(length=20), nullable=True),
        sa.Column('pruefsumme', sa.String(length=64), nullable=False),
        sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('versendet_am', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rechtstraeger_id', 'datum', name='uq_fin_kettenanker')
        )
        op.create_index('ix_fin_kettenanker_rechtstraeger_id', 'fin_kettenanker', ['rechtstraeger_id'], unique=False)
    if 'fin_prueflauf' not in tabellen:
        op.create_table('fin_prueflauf',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('zeitpunkt', sa.DateTime(timezone=True), nullable=False),
        sa.Column('fehler', sa.Integer(), nullable=False),
        sa.Column('hinweise', sa.Integer(), nullable=False),
        sa.Column('ergebnis', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('id')
        )
        op.create_index('ix_fin_prueflauf_zeitpunkt', 'fin_prueflauf', ['zeitpunkt'], unique=False)


def downgrade():
    op.drop_table('fin_prueflauf')
    op.drop_table('fin_kettenanker')
    op.drop_table('fin_nacharbeit')
    op.drop_table('zahlungseingang_meldung')
    op.drop_table('zahlungseingang')
    op.drop_index('ix_buchung_zahlungseingang_id', table_name='buchung')
    for name, _typ in reversed(BUCHUNG_SPALTEN):
        op.drop_column('buchung', name)   # SQLite >= 3.35 kann DROP COLUMN ohne Tabellen-Neubau
