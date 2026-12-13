"""Pressebilder (Stufe P2): Bild, Texte je Sprache, Bildzuordnung je Sprachfassung (Arbeits- und oeffentlicher Stand)

Zwei neue Tabellen und zwei neue, leere Spalten in pressemitteilung_fassung. Idempotent.

Revision ID: a9c4e7f2b5d1
Revises: f6a3d9c1e8b4
Create Date: 2026-12-13 18:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a9c4e7f2b5d1'
down_revision = 'f6a3d9c1e8b4'
branch_labels = None
depends_on = None


def upgrade():
    pruefer = sa.inspect(op.get_bind())
    vorhanden = set(pruefer.get_table_names())
    if 'pressebild' not in vorhanden:
        op.create_table(
            'pressebild',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('ordner', sa.String(length=32), nullable=False),
            sa.Column('format', sa.String(length=8), nullable=False),
            sa.Column('breite', sa.Integer(), nullable=False),
            sa.Column('hoehe', sa.Integer(), nullable=False),
            sa.Column('groesse', sa.Integer(), nullable=False),
            sa.Column('kategorie', sa.String(length=20), nullable=False),
            sa.Column('art', sa.String(length=30), nullable=False),
            sa.Column('entwicklungsstand', sa.String(length=20), nullable=False),
            sa.Column('ki_werkzeug', sa.String(length=120), nullable=False),
            sa.Column('urheber', sa.String(length=200), nullable=False),
            sa.Column('bildnachweis', sa.String(length=200), nullable=False),
            sa.Column('nutzung', sa.String(length=20), nullable=False),
            sa.Column('nutzung_text', sa.String(length=500), nullable=False),
            sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
            sa.Column('erstellt_von', sa.String(length=80), nullable=True),
            sa.Column('rechte_geprueft_am', sa.DateTime(timezone=True), nullable=True),
            sa.Column('rechte_geprueft_von', sa.String(length=80), nullable=True),
            sa.Column('freigegeben_am', sa.DateTime(timezone=True), nullable=True),
            sa.Column('freigegeben_von', sa.String(length=80), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('ordner'),
        )
    if 'pressebild_text' not in vorhanden:
        op.create_table(
            'pressebild_text',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('bild_id', sa.Integer(), nullable=False),
            sa.Column('sprache', sa.String(length=2), nullable=False),
            sa.Column('titel', sa.String(length=150), nullable=False),
            sa.Column('beschreibung', sa.String(length=1000), nullable=False),
            sa.Column('unterschrift', sa.String(length=400), nullable=False),
            sa.Column('alternativtext', sa.String(length=400), nullable=False),
            sa.Column('quelle_hash', sa.String(length=64), nullable=True),
            sa.ForeignKeyConstraint(['bild_id'], ['pressebild.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('bild_id', 'sprache', name='uq_pressebild_text_sprache'),
        )
    spalten = {c['name'] for c in pruefer.get_columns('pressemitteilung_fassung')}
    if 'bild_id' not in spalten:
        with op.batch_alter_table('pressemitteilung_fassung') as tabelle:
            for spalte, name in (('bild_id', 'fk_pressemitteilung_fassung_bild'),
                                 ('oeff_bild_id', 'fk_pressemitteilung_fassung_oeff_bild')):
                tabelle.add_column(sa.Column(spalte, sa.Integer(), nullable=True))
                tabelle.create_foreign_key(name, 'pressebild', [spalte], ['id'], ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('pressemitteilung_fassung') as tabelle:
        tabelle.drop_constraint('fk_pressemitteilung_fassung_oeff_bild', type_='foreignkey')
        tabelle.drop_constraint('fk_pressemitteilung_fassung_bild', type_='foreignkey')
        tabelle.drop_column('oeff_bild_id')
        tabelle.drop_column('bild_id')
    op.drop_table('pressebild_text')
    op.drop_table('pressebild')
