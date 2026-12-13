"""Projekte & Themen zum Filtern: Nachrichten im Austausch und Diskussionen der Themenraeume

Drei neue Tabellen (schlagwort, kommentar_schlagwort, diskussion_schlagwort) und vier
Start-Themen. Rein additiv, idempotent. Robby, 13.12.2026.

Revision ID: e4b8c2d7a913
Revises: d7a2b9f4c6e1
Create Date: 2026-12-13 11:00:00

"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e4b8c2d7a913'
down_revision = 'd7a2b9f4c6e1'
branch_labels = None
depends_on = None

START = [
    ('Platinenfertigung', 'PCB manufacturing', 'Printplaatproductie', 'Fabrication de circuits imprimés',
     'Fabricación de placas'),
    ('Bodensonden', 'Soil probes', 'Bodemsondes', 'Sondes de sol', 'Sondas de suelo'),
    ('Firmware', 'Firmware', 'Firmware', 'Firmware', 'Firmware'),
    ('Datenanalyse', 'Data analysis', 'Data-analyse', 'Analyse de données', 'Análisis de datos'),
]


def _zuordnung(tabelle, ziel):
    op.create_table(
        tabelle,
        sa.Column(f'{ziel}_id', sa.Integer(), nullable=False),
        sa.Column('schlagwort_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint([f'{ziel}_id'], [f'{ziel}.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['schlagwort_id'], ['schlagwort.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint(f'{ziel}_id', 'schlagwort_id'),
    )
    op.create_index(f'ix_{tabelle}_schlagwort_id', tabelle, ['schlagwort_id'], unique=False)


def upgrade():
    vorhanden = set(sa.inspect(op.get_bind()).get_table_names())
    if 'schlagwort' not in vorhanden:
        tabelle = op.create_table(
            'schlagwort',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('art', sa.String(length=10), nullable=False),
            *(sa.Column(f'name_{s}', sa.String(length=80), nullable=False) for s in ('de', 'en', 'nl', 'fr', 'es')),
            sa.Column('reihenfolge', sa.Integer(), nullable=False),
            sa.Column('aktiv', sa.Boolean(), nullable=False),
            sa.Column('erstellt_am', sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint('id'),
        )
        op.bulk_insert(tabelle, [
            {'art': 'thema', 'name_de': de, 'name_en': en, 'name_nl': nl, 'name_fr': fr, 'name_es': es,
             'reihenfolge': (i + 1) * 10, 'aktiv': True, 'erstellt_am': datetime.now(timezone.utc)}
            for i, (de, en, nl, fr, es) in enumerate(START)])
    for tabelle, ziel in (('kommentar_schlagwort', 'kommentar'), ('diskussion_schlagwort', 'diskussion')):
        if tabelle not in vorhanden:
            _zuordnung(tabelle, ziel)


def downgrade():
    op.drop_table('diskussion_schlagwort')
    op.drop_table('kommentar_schlagwort')
    op.drop_table('schlagwort')
