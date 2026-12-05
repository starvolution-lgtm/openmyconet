"""Finanzverwaltung Stufe B3a (05.12.2026): Kontenabgleich (fin_abgleich), Jahresabschluss (fin_jahresabschluss);
ein Beleg kann statt zu einer Buchung zu einem Abgleich gehoeren (Kontoauszug): beleg.buchung_id wird optional,
neu beleg.abgleich_id. fin_abgleich.kette_bis (welche Buchungen der Abgleich umfasst); buchung.tatsaechlich_am +
buchung.betrifft_jahr (Korrektur/verspaeteter Eingang zu einem abgeschlossenen Jahr, Auflage 05.12.2026);
fin_abgleich_widerruf (dokumentierte Ungueltigerklaerung eines fehlerhaften Abgleichs, Auflage 05.12.2026 abends).

SQLite baut `beleg` dabei neu (batch) und verliert die Schutz-Trigger -> danach schutz_anlegen(), das auch die neuen
Trigger fuer fin_abgleich / fin_jahresabschluss / fin_abgleich_widerruf anlegt (nie aendern, nie loeschen). Idempotent.

Revision ID: d7e3a5b2c8f4
Revises: c4d2e8f1a9b3
Create Date: 2026-12-05 16:00:00

"""
import sqlalchemy as sa
from alembic import op

revision = 'd7e3a5b2c8f4'
down_revision = 'c4d2e8f1a9b3'
branch_labels = None
depends_on = None


def upgrade():
    from omn.buchhaltung_schutz import schutz_anlegen
    bind = op.get_bind()
    inspektor = sa.inspect(bind)
    tabellen = set(inspektor.get_table_names())

    if 'fin_abgleich' not in tabellen:
        op.create_table('fin_abgleich',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('konto_id', sa.Integer(), nullable=False),
        sa.Column('stichtag', sa.Date(), nullable=False),
        sa.Column('stand_auszug_cent', sa.Integer(), nullable=False),
        sa.Column('stand_gebucht_cent', sa.Integer(), nullable=False),
        sa.Column('ergebnis', sa.String(length=12), nullable=False),
        sa.Column('art', sa.String(length=10), nullable=False),
        sa.Column('bemerkung', sa.String(length=300), nullable=True),
        sa.Column('erfasst_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('erfasst_von', sa.String(length=80), nullable=True),
        sa.Column('kette_bis', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['konto_id'], ['fin_konto.id'], ),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        op.create_index('ix_fin_abgleich_konto_id', 'fin_abgleich', ['konto_id'], unique=False)
        op.create_index('ix_fin_abgleich_rechtstraeger_id', 'fin_abgleich', ['rechtstraeger_id'], unique=False)

    if 'fin_jahresabschluss' not in tabellen:
        op.create_table('fin_jahresabschluss',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('jahr', sa.Integer(), nullable=False),
        sa.Column('geldbestand_cent', sa.Integer(), nullable=False),
        sa.Column('offen_cent', sa.Integer(), nullable=False),
        sa.Column('ungeklaert_cent', sa.Integer(), nullable=False),
        sa.Column('frei_cent', sa.Integer(), nullable=False),
        sa.Column('kontostaende', sa.Text(), nullable=False),
        sa.Column('kennzahlen', sa.Text(), nullable=False),
        sa.Column('pruefsumme', sa.String(length=64), nullable=False),
        sa.Column('abgeschlossen_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('abgeschlossen_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rechtstraeger_id', 'jahr', name='uq_fin_jahresabschluss')
        )
        op.create_index('ix_fin_jahresabschluss_rechtstraeger_id', 'fin_jahresabschluss', ['rechtstraeger_id'],
                        unique=False)

    # Korrektur zu einem abgeschlossenen Jahr: tatsaechliches Zahlungsdatum + Ursprungsjahr (nullable ADD COLUMN,
    # auch auf SQLite ohne Tabellen-Neubau -> Trigger bleiben)
    b_spalten = {s['name'] for s in inspektor.get_columns('buchung')}
    if 'tatsaechlich_am' not in b_spalten:
        op.add_column('buchung', sa.Column('tatsaechlich_am', sa.Date(), nullable=True))
    if 'betrifft_jahr' not in b_spalten:
        op.add_column('buchung', sa.Column('betrifft_jahr', sa.Integer(), nullable=True))

    spalten = {s['name']: s for s in inspektor.get_columns('beleg')}
    if 'abgleich_id' not in spalten or not spalten['buchung_id']['nullable']:
        with op.batch_alter_table('beleg') as batch:
            if not spalten['buchung_id']['nullable']:
                batch.alter_column('buchung_id', existing_type=sa.Integer(), nullable=True)
            if 'abgleich_id' not in spalten:
                batch.add_column(sa.Column('abgleich_id', sa.Integer(), nullable=True))
                batch.create_index('ix_beleg_abgleich_id', ['abgleich_id'], unique=False)
                batch.create_foreign_key('fk_beleg_abgleich_id', 'fin_abgleich', ['abgleich_id'], ['id'])

    if 'fin_abgleich_widerruf' not in tabellen:
        op.create_table('fin_abgleich_widerruf',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rechtstraeger_id', sa.Integer(), nullable=False),
        sa.Column('abgleich_id', sa.Integer(), nullable=False),
        sa.Column('grund', sa.String(length=500), nullable=False),
        sa.Column('beleg_id', sa.Integer(), nullable=True),
        sa.Column('abschluss_jahr', sa.Integer(), nullable=True),
        sa.Column('erfasst_am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('erfasst_von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['abgleich_id'], ['fin_abgleich.id'], ),
        sa.ForeignKeyConstraint(['beleg_id'], ['beleg.id'], ),
        sa.ForeignKeyConstraint(['rechtstraeger_id'], ['rechtstraeger.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('abgleich_id')
        )
        op.create_index('ix_fin_abgleich_widerruf_rechtstraeger_id', 'fin_abgleich_widerruf', ['rechtstraeger_id'],
                        unique=False)

    schutz_anlegen(bind)


def downgrade():
    # Bewusst nur die neuen Tabellen; beleg.buchung_id bleibt optional (Kontoauszug-Belege haetten sonst kein Ziel).
    op.drop_index('ix_fin_abgleich_widerruf_rechtstraeger_id', table_name='fin_abgleich_widerruf')
    op.drop_table('fin_abgleich_widerruf')
    with op.batch_alter_table('beleg') as batch:
        batch.drop_constraint('fk_beleg_abgleich_id', type_='foreignkey')
        batch.drop_index('ix_beleg_abgleich_id')
        batch.drop_column('abgleich_id')
    op.drop_index('ix_fin_jahresabschluss_rechtstraeger_id', table_name='fin_jahresabschluss')
    op.drop_table('fin_jahresabschluss')
    op.drop_index('ix_fin_abgleich_rechtstraeger_id', table_name='fin_abgleich')
    op.drop_index('ix_fin_abgleich_konto_id', table_name='fin_abgleich')
    op.drop_table('fin_abgleich')
    with op.batch_alter_table('buchung') as batch:
        batch.drop_column('betrifft_jahr')
        batch.drop_column('tatsaechlich_am')
    from omn.buchhaltung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())          # SQLite: batch hat buchung neu gebaut -> Trigger wieder anlegen
