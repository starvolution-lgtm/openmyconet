"""Eigenleistungsdokumentation Stufe EL2b (06.12.2026): Verknuepfung Eintrag <-> Ergebnis. el_verknuepfung bekommt
herkunft (erfassung | nachtraeglich | uebernahme) und uebernommen_von_id; neue Tabelle el_vormerkung (Entwurf ->
Ergebnis). Danach die Schutz-Trigger neu (omn/eigenleistung_schutz.py; ein SQLite-Batch-Umbau verliert sie).
Rein additiv: keine Finanztabelle und keine EL1-Tabelle wird veraendert; el_verknuepfung ist bis hier leer.

Revision ID: e3b5d8f0a2c4
Revises: c7d2e9a4b1f6
Create Date: 2026-12-06 20:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e3b5d8f0a2c4'
down_revision = 'c7d2e9a4b1f6'
branch_labels = None
depends_on = None


def upgrade():
    insp = sa.inspect(op.get_bind())                               # idempotent (Legacy-Weg: create_all + stamp)
    spalten = {s['name'] for s in insp.get_columns('el_verknuepfung')}
    if 'herkunft' not in spalten:
        with op.batch_alter_table('el_verknuepfung', schema=None) as batch_op:
            batch_op.add_column(sa.Column('herkunft', sa.String(length=14), nullable=False,
                                          server_default='nachtraeglich'))
            batch_op.add_column(sa.Column('uebernommen_von_id', sa.Integer(), nullable=True))
            batch_op.create_foreign_key('fk_el_verknuepfung_uebernommen_von', 'el_verknuepfung',
                                        ['uebernommen_von_id'], ['id'])
    if 'el_vormerkung' not in insp.get_table_names():
        op.create_table('el_vormerkung',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('eintrag_id', sa.Integer(), nullable=False),
        sa.Column('ergebnis_id', sa.Integer(), nullable=False),
        sa.Column('am', sa.DateTime(timezone=True), nullable=False),
        sa.Column('von', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['eintrag_id'], ['el_eintrag.id'], ),
        sa.ForeignKeyConstraint(['ergebnis_id'], ['el_ergebnis.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('eintrag_id', 'ergebnis_id', name='uq_el_vormerkung')
        )
        with op.batch_alter_table('el_vormerkung', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_el_vormerkung_eintrag_id'), ['eintrag_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_el_vormerkung_ergebnis_id'), ['ergebnis_id'], unique=False)
    from omn.eigenleistung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())


def downgrade():
    op.drop_table('el_vormerkung')
    with op.batch_alter_table('el_verknuepfung', schema=None) as batch_op:
        batch_op.drop_constraint('fk_el_verknuepfung_uebernommen_von', type_='foreignkey')
        batch_op.drop_column('uebernommen_von_id')
        batch_op.drop_column('herkunft')
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('DROP FUNCTION IF EXISTS el_vormerkung_schuetzen()')
    from omn.eigenleistung_schutz import schutz_anlegen
    schutz_anlegen(op.get_bind())
