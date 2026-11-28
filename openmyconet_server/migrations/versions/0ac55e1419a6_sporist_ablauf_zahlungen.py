"""Sporist-Ablauf neu (Robby 27.11.2026): Anfrage ohne Zahlung, Zahlungsseite, Laufzeit ab
Veroeffentlichung, Erinnerung + Verlaengerung; Hyphist-Einverstaendnis zur Nennung.

- sporist_zahlung: neue Tabelle, ein Jahresbeitrag (erste Zahlung oder Verlaengerung) je Zeile
  mit eigener Rechnung. Neue Tabelle -> timestamptz (Regel 23.09.2026).
- foerderer.angenommen_am / erinnert_am / zahlung_schluessel: Annahme, Erinnerung vor Ablauf,
  Schluessel der Zahlungsseite.
- foerderer.oeffentlich_nennen: Einverstaendnis zur Nennung (nur Kooperationen ausgewertet).
  Bestand -> True, damit heute Sichtbares sichtbar bleibt (Robby 27.11.).
Bestehende Eintraege bleiben sonst unveraendert (Status, laeuft_ab_am, Rechnungsfelder).

Revision ID: 0ac55e1419a6
Revises: b7e4c2a91d35
Create Date: 2026-11-27 17:27:06.512066

"""
import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision = '0ac55e1419a6'
down_revision = 'b7e4c2a91d35'
branch_labels = None
depends_on = None


def upgrade():
    # Idempotent wie 33c8e25dd93c: im Test-Adoptionspfad (db.create_all() vor stamp/upgrade)
    # gibt es Tabelle und Spalten schon.
    insp = sa.inspect(op.get_bind())
    if not insp.has_table('sporist_zahlung'):
        op.create_table('sporist_zahlung',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('foerderer_id', sa.Integer(), nullable=False),
        sa.Column('betrag', sa.Float(), nullable=False),
        sa.Column('art', sa.String(length=20), nullable=False),
        sa.Column('paypal_txn_id', sa.String(length=128), nullable=True),
        sa.Column('bezahlt_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('zeitraum_von', sa.Date(), nullable=False),
        sa.Column('zeitraum_bis', sa.Date(), nullable=False),
        sa.Column('rechnung_nr', sa.String(length=32), nullable=True),
        sa.Column('rechnung_token', sa.String(length=64), nullable=True),
        sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['foerderer_id'], ['foerderer.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('paypal_txn_id', name='uq_sporist_zahlung_paypal_txn_id'),
        sa.UniqueConstraint('rechnung_nr', name='uq_sporist_zahlung_rechnung_nr'),
        sa.UniqueConstraint('rechnung_token', name='uq_sporist_zahlung_rechnung_token'),
        )
        with op.batch_alter_table('sporist_zahlung', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_sporist_zahlung_foerderer_id'), ['foerderer_id'], unique=False)

    spalten = {c['name'] for c in insp.get_columns('foerderer')}
    if 'angenommen_am' not in spalten:
        with op.batch_alter_table('foerderer', schema=None) as batch_op:
            batch_op.add_column(sa.Column('angenommen_am', sa.DateTime(), nullable=True))
            batch_op.add_column(sa.Column('erinnert_am', sa.DateTime(), nullable=True))
            batch_op.add_column(sa.Column('zahlung_schluessel', sa.String(length=64), nullable=True))
            batch_op.add_column(sa.Column('oeffentlich_nennen', sa.Boolean(), server_default=sa.true(),
                                          nullable=False))
            batch_op.create_unique_constraint('uq_foerderer_zahlung_schluessel', ['zahlung_schluessel'])


def downgrade():
    with op.batch_alter_table('foerderer', schema=None) as batch_op:
        batch_op.drop_constraint('uq_foerderer_zahlung_schluessel', type_='unique')
        batch_op.drop_column('oeffentlich_nennen')
        batch_op.drop_column('zahlung_schluessel')
        batch_op.drop_column('erinnert_am')
        batch_op.drop_column('angenommen_am')
    with op.batch_alter_table('sporist_zahlung', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_sporist_zahlung_foerderer_id'))
    op.drop_table('sporist_zahlung')
