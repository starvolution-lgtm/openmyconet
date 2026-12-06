"""Eigenleistungsdokumentation Stufe EL2a (06.12.2026): Entwicklungsergebnisse, Fundstellen, datierte Vorgaenge,
Verknuepfungen (+ Widerruf) und die Ergebnis-Kette. Danach die Schutz-Trigger (omn/eigenleistung_schutz.py).
Rein additiv: keine Finanztabelle und keine EL1-Tabelle wird veraendert.

Revision ID: c7d2e9a4b1f6
Revises: a4c81e5f2d93
Create Date: 2026-12-06 17:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c7d2e9a4b1f6'
down_revision = 'a4c81e5f2d93'
branch_labels = None
depends_on = None


def _index(tabelle, *spalten):
    with op.batch_alter_table(tabelle, schema=None) as batch_op:
        for spalte in spalten:
            batch_op.create_index(batch_op.f(f'ix_{tabelle}_{spalte}'), [spalte], unique=False)


def upgrade():
    tabellen = set(sa.inspect(op.get_bind()).get_table_names())   # idempotent (Legacy-Weg: create_all + stamp)
    if 'el_ergebnis' not in tabellen:
        op.create_table('el_ergebnis',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=8), nullable=False),
        sa.Column('jahr', sa.Integer(), nullable=True),
        sa.Column('nr', sa.Integer(), nullable=True),
        sa.Column('typ', sa.String(length=14), nullable=False),
        sa.Column('bezeichnung', sa.String(length=160), nullable=False),
        sa.Column('version', sa.String(length=60), nullable=True),
        sa.Column('datum', sa.Date(), nullable=False),
        sa.Column('beschreibung', sa.String(length=500), nullable=True),
        sa.Column('vorgaenger_id', sa.Integer(), nullable=True),
        sa.Column('ersetzt_id', sa.Integer(), nullable=True),
        sa.Column('korrektur_grund', sa.String(length=300), nullable=True),
        sa.Column('lizenz', sa.String(length=40), nullable=False),
        sa.Column('lizenz_text', sa.String(length=200), nullable=True),
        sa.Column('stufe', sa.String(length=12), nullable=False),
        sa.Column('sr_art', sa.String(length=16), nullable=True),
        sa.Column('sr_amt', sa.String(length=8), nullable=True),
        sa.Column('sr_amt_text', sa.String(length=80), nullable=True),
        sa.Column('sr_status', sa.String(length=16), nullable=True),
        sa.Column('sr_aktenzeichen', sa.String(length=80), nullable=True),
        sa.Column('sr_anmeldedatum', sa.Date(), nullable=True),
        sa.Column('sr_erteilungsdatum', sa.Date(), nullable=True),
        sa.Column('sr_inhaber', sa.String(length=200), nullable=True),
        sa.Column('erfasst_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('erfasst_von', sa.String(length=80), nullable=True),
        sa.Column('festgeschrieben_am', sa.DateTime(timezone=True), nullable=True),
        sa.Column('festgeschrieben_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['ersetzt_id'], ['el_ergebnis.id'], ),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.ForeignKeyConstraint(['vorgaenger_id'], ['el_ergebnis.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_el_ergebnis_nr')
        )
        _index('el_ergebnis', 'ersetzt_id', 'rechtstraeger_id', 'vorgaenger_id')
    if 'el_fundstelle' not in tabellen:
        op.create_table('el_fundstelle',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ergebnis_id', sa.Integer(), nullable=False),
        sa.Column('art', sa.String(length=14), nullable=False),
        sa.Column('wert', sa.String(length=500), nullable=True),
        sa.Column('beschreibung', sa.String(length=300), nullable=True),
        sa.Column('original_name', sa.String(length=255), nullable=True),
        sa.Column('mime', sa.String(length=40), nullable=True),
        sa.Column('groesse', sa.Integer(), nullable=True),
        sa.Column('sha256', sa.String(length=64), nullable=True),
        sa.Column('pfad', sa.String(length=255), nullable=True),
        sa.Column('nachgetragen', sa.Boolean(), nullable=False),
        sa.Column('angelegt_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('angelegt_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['ergebnis_id'], ['el_ergebnis.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        _index('el_fundstelle', 'ergebnis_id', 'sha256')
    if 'el_ergebnis_vorgang' not in tabellen:
        op.create_table('el_ergebnis_vorgang',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ergebnis_id', sa.Integer(), nullable=False),
        sa.Column('feld', sa.String(length=20), nullable=False),
        sa.Column('wert', sa.String(length=200), nullable=True),
        sa.Column('wert_text', sa.String(length=200), nullable=True),
        sa.Column('fundstelle_id', sa.Integer(), nullable=True),
        sa.Column('gueltig_ab', sa.Date(), nullable=False),
        sa.Column('grund', sa.String(length=300), nullable=False),
        sa.Column('am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['ergebnis_id'], ['el_ergebnis.id'], ),
        sa.ForeignKeyConstraint(['fundstelle_id'], ['el_fundstelle.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        _index('el_ergebnis_vorgang', 'ergebnis_id')
    if 'el_verknuepfung' not in tabellen:
        op.create_table('el_verknuepfung',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('eintrag_id', sa.Integer(), nullable=False),
        sa.Column('ergebnis_id', sa.Integer(), nullable=False),
        sa.Column('nachtraeglich', sa.Boolean(), nullable=False),
        sa.Column('grund', sa.String(length=300), nullable=True),
        sa.Column('am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['eintrag_id'], ['el_eintrag.id'], ),
        sa.ForeignKeyConstraint(['ergebnis_id'], ['el_ergebnis.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        _index('el_verknuepfung', 'eintrag_id', 'ergebnis_id')
    if 'el_verknuepfung_widerruf' not in tabellen:
        op.create_table('el_verknuepfung_widerruf',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('verknuepfung_id', sa.Integer(), nullable=False),
        sa.Column('grund', sa.String(length=300), nullable=False),
        sa.Column('am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['verknuepfung_id'], ['el_verknuepfung.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('verknuepfung_id')
        )
    if 'el_ergebnis_kette' not in tabellen:
        op.create_table('el_ergebnis_kette',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('kette_nr', sa.Integer(), nullable=False),
        sa.Column('ereignis', sa.String(length=14), nullable=False),
        sa.Column('ergebnis_id', sa.Integer(), nullable=True),
        sa.Column('vorgang_id', sa.Integer(), nullable=True),
        sa.Column('verknuepfung_id', sa.Integer(), nullable=True),
        sa.Column('widerruf_id', sa.Integer(), nullable=True),
        sa.Column('am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('pruefsumme', sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(['ergebnis_id'], ['el_ergebnis.id'], ),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.ForeignKeyConstraint(['verknuepfung_id'], ['el_verknuepfung.id'], ),
        sa.ForeignKeyConstraint(['vorgang_id'], ['el_ergebnis_vorgang.id'], ),
        sa.ForeignKeyConstraint(['widerruf_id'], ['el_verknuepfung_widerruf.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_el_ergebnis_kette')
        )
        _index('el_ergebnis_kette', 'ergebnis_id', 'rechtstraeger_id')
    from omn.eigenleistung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())


def downgrade():
    for tabelle in ('el_ergebnis_kette', 'el_verknuepfung_widerruf', 'el_verknuepfung', 'el_ergebnis_vorgang',
                    'el_fundstelle', 'el_ergebnis'):
        op.drop_table(tabelle)
    if op.get_bind().dialect.name == 'postgresql':      # Trigger gehen mit den Tabellen, die Funktionen nicht
        for funktion in ('el_ergebnis_fest_schuetzen', 'el_fundstelle_fest_schuetzen',
                         'el_fundstelle_nachtrag_schuetzen', 'el_ergebnis_vorgang_schuetzen',
                         'el_verknuepfung_schuetzen', 'el_verknuepfung_widerruf_schuetzen',
                         'el_ergebnis_kette_schuetzen'):
            op.execute(f'DROP FUNCTION IF EXISTS {funktion}()')
