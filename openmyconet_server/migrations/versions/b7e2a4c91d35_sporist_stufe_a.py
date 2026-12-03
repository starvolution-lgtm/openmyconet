"""Sporist Stufe A (Robby 03.12.2026): Einstellungen, Platzkontingent, Sitz + Vormerkung.

- einstellung: im Admin aenderbare Werte (Beitragsgrenzen, Plaetze, Umsatzgrenze, Freigabe ...).
- sporist_kontingent: eine Sperrzeile je Jahr (transaktionssichere Platz-/Umsatzpruefung).
- sporist_platz: reservierte/belegte Plaetze, UNIQUE(jahr, nr).
- foerderer: land, vormerk_grund, vorgemerkt_fuer_jahr, vorgemerkt_bis, vormerk_erinnert_am,
  vormerk_schluessel. Bestehende Eintraege -> leer (NULL).

Revision ID: b7e2a4c91d35
Revises: c4d81e2f7a90
Create Date: 2026-12-03 20:00:00

"""
import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision = 'b7e2a4c91d35'
down_revision = 'c4d81e2f7a90'
branch_labels = None
depends_on = None


def upgrade():
    # Idempotent (Test-Adoptionspfad legt Tabellen/Spalten per create_all schon an).
    insp = sa.inspect(op.get_bind())
    tabellen = set(insp.get_table_names())
    if 'einstellung' not in tabellen:
        op.create_table(
            'einstellung',
            sa.Column('schluessel', sa.String(length=60), nullable=False),
            sa.Column('wert', sa.Text(), nullable=False),
            sa.Column('geaendert_am', sa.DateTime(timezone=True), nullable=False),
            sa.Column('geaendert_von', sa.String(length=80), nullable=True),
            sa.PrimaryKeyConstraint('schluessel'),
        )
    if 'sporist_kontingent' not in tabellen:
        op.create_table(
            'sporist_kontingent',
            sa.Column('jahr', sa.Integer(), autoincrement=False, nullable=False),
            sa.PrimaryKeyConstraint('jahr'),
        )
    if 'sporist_platz' not in tabellen:
        op.create_table(
            'sporist_platz',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('jahr', sa.Integer(), nullable=False),
            sa.Column('nr', sa.Integer(), nullable=False),
            sa.Column('foerderer_id', sa.Integer(), nullable=False),
            sa.Column('zustand', sa.String(length=12), nullable=False),
            sa.Column('art', sa.String(length=14), nullable=False),
            sa.Column('reserviert_bis', sa.Date(), nullable=True),
            sa.Column('zahlungsjahr', sa.Integer(), nullable=False),
            sa.Column('betrag_cent', sa.Integer(), nullable=False),
            sa.Column('sporist_zahlung_id', sa.Integer(), nullable=True),
            sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(['foerderer_id'], ['foerderer.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['sporist_zahlung_id'], ['sporist_zahlung.id'], ondelete='SET NULL'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('jahr', 'nr', name='uq_sporist_platz_jahr_nr'),
        )
        with op.batch_alter_table('sporist_platz', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_sporist_platz_foerderer_id'), ['foerderer_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_sporist_platz_jahr'), ['jahr'], unique=False)

    spalten = {c['name'] for c in insp.get_columns('foerderer')}
    neu = [
        ('land', sa.String(length=2)), ('vormerk_grund', sa.String(length=20)),
        ('vorgemerkt_fuer_jahr', sa.Integer()), ('vorgemerkt_bis', sa.Date()),
        ('vormerk_erinnert_am', sa.DateTime()), ('vormerk_schluessel', sa.String(length=64)),
    ]
    fehlend = [(n, t) for n, t in neu if n not in spalten]
    if fehlend:
        with op.batch_alter_table('foerderer', schema=None) as batch_op:
            for name, typ in fehlend:
                batch_op.add_column(sa.Column(name, typ, nullable=True))
            if 'vormerk_schluessel' in dict(fehlend):
                batch_op.create_unique_constraint('uq_foerderer_vormerk_schluessel', ['vormerk_schluessel'])


def downgrade():
    with op.batch_alter_table('foerderer', schema=None) as batch_op:
        batch_op.drop_constraint('uq_foerderer_vormerk_schluessel', type_='unique')
        for name in ('vormerk_schluessel', 'vormerk_erinnert_am', 'vorgemerkt_bis', 'vorgemerkt_fuer_jahr',
                     'vormerk_grund', 'land'):
            batch_op.drop_column(name)
    with op.batch_alter_table('sporist_platz', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_sporist_platz_jahr'))
        batch_op.drop_index(batch_op.f('ix_sporist_platz_foerderer_id'))
    op.drop_table('sporist_platz')
    op.drop_table('sporist_kontingent')
    op.drop_table('einstellung')
