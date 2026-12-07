"""Alembic-Migrationen: laufen sauber durch und decken sich mit den Modellen.

Nutzt bewusst NICHT die `app`-Fixture aus conftest -- die legt das Schema per
`db.create_all()` an, dann wuerde `flask db upgrade` die Baseline gegen schon
existierende Tabellen fahren. Hier stattdessen eine frische, leere Temp-DB.
"""
import os
import re
import sqlite3
import tempfile

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_migrate import downgrade, stamp, upgrade

from omn import create_app
from omn.config import TestConfig
from omn.extensions import db

BASELINE_REV = '959850bfc924'
BIOCOMM_REV = '3f1b2c4d5e6a'
HEAD_REV = 'b4e8c2f6a9d1'
BIOCOMM_VORHER = 'fa5a744c1177'
# BioComm-Migration 0005 (Schema v5). Der Idempotenz-Test faehrt nur bis hier
# erneut hoch -- die public-Migrationen dahinter (da901ffb142f ... 4c8c3b65f64f)
# sind nicht fuer einen zweiten Lauf gebaut, und biocomm_0006 (7a1c5e9d2b84)
# haengt hinter ihnen. Daher bleibt der Wert auf 0005 stehen; die Idempotenz von
# 0006 steckt in ihrer Spaltenpruefung (_eingerichtet) und wird beim normalen
# upgrade() auf einer frischen DB sowie in test_biocomm_sondenspalten geprueft.
BIOCOMM_LETZTE = '6d9e1a4b3f57'
BIOCOMM_SCHEMAS = ('sandbox', 'sandbox_private', 'live', 'live_private', 'biocomm_common')
REGELN_SQL = os.path.join(os.path.dirname(__file__), 'sql', 'biocomm_regeln.sql')

# nutzer-Tabelle so, wie sie ueber Jahre per ALTER TABLE ADD COLUMN auf
# Prod/Staging gewachsen ist. Plus die weiteren Legacy-Quirks anderer Tabellen
# (fehlende DB-FKs, news.slug ohne UNIQUE, ansprechpartner TEXT,
# fehlerprotokoll.id ohne NOT NULL) -- siehe LEGACY_DRIFT.
_LEGACY_SCHEMA = """
CREATE TABLE nutzer (
    id INTEGER NOT NULL, name VARCHAR(100) NOT NULL, email VARCHAR(150) NOT NULL,
    sprache VARCHAR(10), land VARCHAR(100), gruppe VARCHAR(50), bestaetigt BOOLEAN,
    token VARCHAR(100), registriert_am DATETIME, ip VARCHAR(45), fachrolle VARCHAR(30),
    login_token VARCHAR(100), login_token_angefordert_am DATETIME,
    rolle VARCHAR(20) DEFAULT 'mycelist',
    ist_hyphist BOOLEAN DEFAULT 0, ist_sporist BOOLEAN DEFAULT 0, keine_mails BOOLEAN DEFAULT 0,
    PRIMARY KEY (id), UNIQUE (email), UNIQUE (token)
);
CREATE UNIQUE INDEX ix_nutzer_login_token ON nutzer (login_token);
CREATE TABLE bewerbung (
    id INTEGER NOT NULL, name VARCHAR(100), email VARCHAR(150) NOT NULL,
    rolle VARCHAR(50), profession VARCHAR(200), substrat VARCHAR(200), adresse VARCHAR(300),
    lat FLOAT, lon FLOAT, motivation TEXT, sprache VARCHAR(10), status VARCHAR(20),
    erstellt_am DATETIME, nutzer_id INTEGER, ip VARCHAR(45),
    PRIMARY KEY (id)
);
CREATE INDEX ix_bewerbung_status ON bewerbung (status);
CREATE INDEX ix_bewerbung_nutzer_id ON bewerbung (nutzer_id);
CREATE TABLE foerderer (
    id INTEGER NOT NULL, token VARCHAR(64) NOT NULL, status VARCHAR(20),
    firma VARCHAR(120) NOT NULL, beschreibung TEXT NOT NULL, website VARCHAR(255),
    kategorie VARCHAR(80), email VARCHAR(180) NOT NULL, betrag FLOAT, logo_datei VARCHAR(255),
    paypal_txn_id VARCHAR(128), rechnung_nr VARCHAR(32), erstellt_am DATETIME, aktiviert_am DATETIME,
    laeuft_ab_am DATE, typ VARCHAR(20) DEFAULT 'foerderer', gegenleistung_erwartet TEXT DEFAULT '',
    ansprechpartner TEXT DEFAULT '', status_geaendert_am DATETIME, nutzer_id INTEGER,
    PRIMARY KEY (id), UNIQUE (token)
);
CREATE INDEX ix_foerderer_status ON foerderer (status);
CREATE INDEX ix_foerderer_nutzer_id ON foerderer (nutzer_id);
CREATE TABLE fehlerprotokoll (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    zeitpunkt DATETIME, pfad VARCHAR(300), methode VARCHAR(10), ip VARCHAR(45),
    fehlertyp VARCHAR(120), nachricht TEXT, traceback TEXT
);
CREATE INDEX ix_fehlerprotokoll_zeitpunkt ON fehlerprotokoll (zeitpunkt);
CREATE TABLE news (
    id INTEGER NOT NULL, titel VARCHAR(200) NOT NULL, inhalt TEXT NOT NULL, sprache VARCHAR(10),
    veroeffentlicht DATETIME, bild_dateiname VARCHAR(255), untertitel VARCHAR(300),
    tags VARCHAR(255), slug VARCHAR(250),
    PRIMARY KEY (id)
);
CREATE INDEX ix_news_veroeffentlicht ON news (veroeffentlicht);
INSERT INTO nutzer (id, name, email, ist_hyphist, ist_sporist, keine_mails)
    VALUES (1, 'Bestand', 'bestand@example.test', 0, 1, 0);
"""

# Bekannte Legacy-Abweichungen Prod/Staging <-> Modell, die auf SQLite alle
# wirkungslos sind (FKs mangels PRAGMA foreign_keys=ON nicht erzwungen,
# VARCHAR==TEXT Storage-Klasse, INTEGER PRIMARY KEY nie NULL, slug-Eindeutigkeit
# schon per generate_unique_slug() im Code). Werden beim Postgres-Cutover
# (Postgres-Block-Plan Schritt 3) automatisch sauber. Signatur: "op:tabelle:detail".
LEGACY_DRIFT = {
    'add_fk:bewerbung:nutzer_id',
    'add_fk:foerderer:nutzer_id',
    'modify_type:foerderer:ansprechpartner',
    'modify_nullable:fehlerprotokoll:id',
    'add_constraint:news:slug',
}


def _signatur(eintrag):
    """Kurzsignatur eines compare_metadata-Diff-Eintrags: 'op:tabelle:detail'."""
    e = eintrag[0] if isinstance(eintrag, list) else eintrag
    op_name = e[0]
    text = repr(e)
    m_tab = re.search(r"table=<?(?:Table\(')?([a-z_]+)", text) or re.search(r", '([a-z_]+)',", text)
    tab = m_tab.group(1) if m_tab else '?'
    if op_name in ('modify_nullable', 'modify_type', 'modify_default'):
        return f'{op_name}:{e[2]}:{e[3]}'
    m_col = re.search(r"Column\('([a-z_]+)'", text)
    return f'{op_name}:{tab}:{m_col.group(1) if m_col else "?"}'


PG_URL = (os.getenv('DATABASE_URL') or '').strip()
nur_sqlite = pytest.mark.skipif(bool(PG_URL), reason='SQLite-spezifisch (rohes SQLite-DDL)')


@pytest.fixture()
def leere_db_app():
    fd = pfad = None
    if PG_URL:
        db_uri = PG_URL
    else:
        fd, pfad = tempfile.mkstemp(suffix='.db')
        db_uri = f'sqlite:///{pfad}'
    instance = tempfile.mkdtemp(suffix='_mig_instance')

    class _Cfg(TestConfig):
        SQLALCHEMY_DATABASE_URI = db_uri

    app = create_app(_Cfg, instance_path=instance)
    with app.app_context():
        db.drop_all()  # Reste (v.a. bei geteiltem Postgres); alembic_version separat
        _aufraeumen_extra()
    yield app
    with app.app_context():
        db.drop_all()
        _aufraeumen_extra()
        db.session.remove()
        db.engine.dispose()
    if fd is not None:
        os.close(fd)
        os.unlink(pfad)


def _aufraeumen_extra():
    """alembic_version + (nur Postgres) die BioComm-Schemas der Migration
    3f1b2c4d5e6a -- die kennt db.drop_all() nicht, weil es keine Modelle dafuer gibt."""
    try:
        db.session.execute(db.text('DROP TABLE IF EXISTS alembic_version'))
        if db.engine.dialect.name == 'postgresql':
            db.session.execute(db.text('DROP SCHEMA IF EXISTS ' + ', '.join(BIOCOMM_SCHEMAS) + ' CASCADE'))
        db.session.commit()
    except Exception:
        db.session.rollback()


def _drift(metadata=None):
    with db.engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={'compare_type': True})
        roh = compare_metadata(ctx, db.metadata)
    return [d for d in roh if 'alembic_version' not in repr(d)]


def test_upgrade_laeuft_bis_head(leere_db_app):
    with leere_db_app.app_context():
        upgrade()
        tabellen = db.inspect(db.engine).get_table_names()
    assert {'nutzer', 'messung', 'alembic_version'} <= set(tabellen)


def test_kein_schema_drift_frische_db(leere_db_app):
    """Frische Installation: Modelle == Migrations-Kette, ZERO Toleranz.
    Faengt eine Model-Aenderung ohne zugehoerige Migration."""
    with leere_db_app.app_context():
        upgrade()
        diff = _drift()
    assert diff == [], f'Modelle weichen von der Migrations-Kette ab:\n{diff}'


@nur_sqlite
def test_legacy_adoption(leere_db_app):
    """Prod-/Staging-Weg: bestehende Tabellen mit den ueber Jahre gewachsenen
    Abweichungen -> stamp Baseline -> upgrade head. Danach: rolle weg,
    Bestandszeile erhalten, und der Rest-Drift ist GENAU die bekannte
    Legacy-Allowlist (nichts Unerwartetes)."""
    with leere_db_app.app_context():
        dbfile = db.engine.url.database
        con = sqlite3.connect(dbfile)
        con.executescript(_LEGACY_SCHEMA)
        con.commit()
        con.close()
        db.create_all()

        stamp(revision=BASELINE_REV)
        upgrade()

        con = sqlite3.connect(dbfile)
        nutzer_cols = {r[1] for r in con.execute('PRAGMA table_info(nutzer)')}
        zeile = list(con.execute('SELECT id, name, ist_sporist FROM nutzer'))
        con.close()

        rest = {_signatur(d) for d in _drift()}

    assert 'rolle' not in nutzer_cols, 'Geisterspalte nicht entfernt'
    assert zeile == [(1, 'Bestand', 1)], 'Bestandszeile verloren'
    unerwartet = rest - LEGACY_DRIFT
    assert not unerwartet, f'Neuer, nicht abgedeckter Drift nach Adoption: {unerwartet}'


@nur_sqlite
def test_prod_cleanup_reghosting(leere_db_app):
    """Prod hat nach dem ersten Deploy `rolle` + `ix_nutzer_login_token` erneut
    bekommen (alte migrate_add_columns.py-Kopie lief nochmal). 27180ec9ca6f muss
    beide bei `upgrade` wieder entfernen -- idempotent, ohne Datenverlust."""
    with leere_db_app.app_context():
        dbfile = db.engine.url.database
        con = sqlite3.connect(dbfile)
        con.executescript(_LEGACY_SCHEMA)
        con.commit()
        con.close()
        db.create_all()

        stamp(revision=BASELINE_REV)
        upgrade(revision='966393848d7c')  # nur bis zur Adoption

        # simuliert den erneuten migrate_add_columns.py-Lauf
        con = sqlite3.connect(dbfile)
        con.execute("ALTER TABLE nutzer ADD COLUMN rolle VARCHAR(20) DEFAULT 'mycelist'")
        con.execute('CREATE UNIQUE INDEX ix_nutzer_login_token ON nutzer (login_token)')
        con.commit()
        con.close()

        upgrade()  # 27180ec9ca6f raeumt auf

        con = sqlite3.connect(dbfile)
        cols = {r[1] for r in con.execute('PRAGMA table_info(nutzer)')}
        idx = {i[1] for i in con.execute('PRAGMA index_list(nutzer)')}
        zeile = list(con.execute('SELECT id, name, ist_sporist FROM nutzer'))
        con.close()

    assert 'rolle' not in cols
    assert 'ix_nutzer_login_token' not in idx
    assert zeile == [(1, 'Bestand', 1)]


# --- BioComm-Schemas (Migration 3f1b2c4d5e6a) ---------------------------------
nur_postgres = pytest.mark.skipif(not PG_URL, reason='BioComm-Schemas gibt es nur auf PostgreSQL')


def _schemas_und_tabellen():
    zeilen = db.session.execute(db.text(
        "SELECT table_schema, table_name FROM information_schema.tables"
        " WHERE table_schema IN :s AND table_type = 'BASE TABLE'"
    ).bindparams(db.bindparam('s', expanding=True)), {'s': list(BIOCOMM_SCHEMAS)}).all()
    ergebnis = {}
    for schema, tabelle in zeilen:
        ergebnis.setdefault(schema, set()).add(tabelle)
    return ergebnis


def test_biocomm_migration_auf_sqlite_noop(leere_db_app):
    """Auf SQLite (lokal, CI-Job backend) legt die Migration nichts an."""
    if PG_URL:
        pytest.skip('SQLite-Pfad')
    with leere_db_app.app_context():
        upgrade()
        rev = db.session.execute(db.text('SELECT version_num FROM alembic_version')).scalar()
    assert rev == HEAD_REV


@nur_postgres
def test_biocomm_schemas_paritaet(leere_db_app):
    """sandbox und live aus einer Quelle: identische Tabellen, bis auf die
    Sandbox-exklusiven Szenario-Tabellen; private Koordinaten je eigenes Schema."""
    with leere_db_app.app_context():
        upgrade()
        t = _schemas_und_tabellen()
    assert t['sandbox'] - t['live'] == {'sandbox_scenario', 'sandbox_scenario_series'}
    assert t['live'] - t['sandbox'] == set()
    assert t['live_private'] == t['sandbox_private'] == {'site_location_private'}
    assert {'origin_batch', 'sample_block', 'quality_annotation', 'recording_plan_interval'} <= t['live']


@nur_postgres
def test_biocomm_regeln(leere_db_app):
    """Die 43 Regeltests aus dem Entwurf (Konflikt-Batch, Ist-Zeiten,
    Unveraenderlichkeit, Exclusion auf sample_index, ...). Das Skript bricht
    bei jeder Abweichung mit 'TEST FEHLGESCHLAGEN' ab und rollt am Ende zurueck."""
    with open(REGELN_SQL, encoding='utf-8') as f:
        regeln = f.read()
    with leere_db_app.app_context():
        upgrade()
        conn = db.engine.raw_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(regeln)
            conn.rollback()
        finally:
            conn.close()


@nur_postgres
def test_biocomm_idempotent_und_downgrade(leere_db_app):
    """Ein zweiter Lauf (Version zurueckgesetzt, Schemas noch da) laeuft durch;
    downgrade entfernt die Schemas vollstaendig."""
    with leere_db_app.app_context():
        upgrade()
        stamp(revision=BIOCOMM_VORHER)
        upgrade(revision=BIOCOMM_LETZTE)            # Schemas schon da -> No-op
        assert set(_schemas_und_tabellen()) == set(BIOCOMM_SCHEMAS) - {'biocomm_common'}
        downgrade(revision=BIOCOMM_VORHER)
        db.session.commit()
        assert _schemas_und_tabellen() == {}
        rest = db.session.execute(db.text(
            "SELECT count(*) FROM pg_namespace WHERE nspname IN :s"
        ).bindparams(db.bindparam('s', expanding=True)), {'s': list(BIOCOMM_SCHEMAS)}).scalar()
    assert rest == 0


@nur_postgres
def test_biocomm_sondenspalten(leere_db_app):
    """biocomm_0006: probe traegt in sandbox und live Revision und Sensormodelle
    (beide NULL erlaubt); sensor_models muss ein JSON-Objekt sein."""
    from sqlalchemy.exc import IntegrityError
    with leere_db_app.app_context():
        upgrade()
        for schema in ('sandbox', 'live'):
            spalten = {z[0] for z in db.session.execute(db.text(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_schema = :s AND table_name = 'probe'"), {'s': schema})}
            assert {'revision', 'sensor_models'} <= spalten
        db.session.execute(db.text(
            "INSERT INTO sandbox.probe (probe_serial, probe_kind, revision, sensor_models)"
            " VALUES ('SBX-OK', 'EXTERNAL_BIOCOMM', 'B', CAST('{\"DS18B20\": \"DS18B20+\"}' AS jsonb))"))
        db.session.execute(db.text(
            "INSERT INTO sandbox.probe (probe_serial, probe_kind) VALUES ('SBX-OHNE', 'EXTERNAL_BIOCOMM')"))
        with pytest.raises(IntegrityError):
            db.session.execute(db.text(
                "INSERT INTO sandbox.probe (probe_serial, probe_kind, sensor_models)"
                " VALUES ('SBX-LISTE', 'EXTERNAL_BIOCOMM', CAST('[1]' AS jsonb))"))
        db.session.rollback()


def test_biocomm_owner_url_ohne_fremdes_passwort():
    """Die omn_owner-Verbindung darf das Passwort aus DATABASE_URL (das von omn)
    NICHT uebernehmen -- sonst schlaegt die Anmeldung fehl (Staging, 2026-09-24).
    Laeuft auf jeder Engine, reine URL-Logik."""
    import importlib.util

    from sqlalchemy.engine import make_url

    pfad = os.path.join(os.path.dirname(__file__), '..', 'migrations', 'versions',
                        '3f1b2c4d5e6a_biocomm_schemas_sandbox_live.py')
    spec = importlib.util.spec_from_file_location('mig_biocomm', pfad)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    url = make_url('postgresql+psycopg://omn:geheim@127.0.0.1:5432/omn_staging?sslmode=disable')
    owner = mig._owner_url(url)
    assert owner.username == 'omn_owner'
    assert owner.password is None
    assert (owner.host, owner.port, owner.database) == ('127.0.0.1', 5432, 'omn_staging')
    assert owner.drivername == 'postgresql+psycopg'
    assert dict(owner.query) == {'sslmode': 'disable'}


def test_themenraeume_startgebiete_in_fuenf_sprachen(leere_db_app):
    """Phase 2a: die Migrationen legen die vorgegebenen Themengebiete (6 + 2 seit 14.11.) auf Deutsch an,
    ihre Fassungen in en/nl/fr/es als Handuebersetzung, gebunden an den Hash des
    Originals (omn/themen.py::quelltext_hash)."""
    from omn.models import Themengebiet, Uebersetzung
    from omn.themen import anzeige
    with leere_db_app.app_context():
        upgrade()
        gebiete = Themengebiet.query.order_by(Themengebiet.reihenfolge).all()
        assert [g.titel for g in gebiete][:2] == ['Bioelektrische Signale & Elektrophysiologie', 'Mykologie & Mykorrhiza']
        assert len(gebiete) == 8 and all(g.vorgegeben and g.von_team for g in gebiete)
        # 14.11.2026: Gebiet 7 (Bodenleben) sichtbar, Gebiet 8 (Praxisfragen) bis zur Oeffnung ausgeblendet
        assert [g.sichtbar for g in gebiete] == [True] * 7 + [False]
        assert gebiete[6].titel == 'Bodenleben & Bodengesundheit'
        assert anzeige(gebiete[7], 'titel', 'en')['text'] == 'Questions from practice'
        assert Uebersetzung.query.filter_by(anbieter='manuell').count() == 8 * 2 * 4
        assert anzeige(gebiete[1], 'titel', 'fr')['text'] == 'Mycologie & mycorhize'
        assert anzeige(gebiete[1], 'titel', 'fr')['uebersetzt'] is True
        assert anzeige(gebiete[1], 'titel', 'de')['uebersetzt'] is False
        # zweites upgrade (schon auf head) legt nichts doppelt an
        upgrade()
        assert Themengebiet.query.count() == 8


def test_b3a_beleg_umbau_behaelt_daten_und_schutz(leere_db_app):
    """Stufe B3a: beleg.buchung_id wird optional (SQLite: Tabelle wird neu gebaut) -> vorhandene Belege bleiben,
    alle Schutz-Trigger sind danach wieder da und wirken (Falle aus B1: batch-Umbau verliert Trigger)."""
    from omn.buchhaltung_schutz import TRIGGER, trigger_vorhanden
    with leere_db_app.app_context():
        upgrade(revision='c4d2e8f1a9b3')
        jetzt = "'2026-12-01 10:00:00'"
        for befehl in (
                f"INSERT INTO rechtstraeger (id, name, kurz, aktiv_ab, erstellt_am) VALUES (1, 'RT', 'rt', '2025-01-01', {jetzt})",
                "INSERT INTO buchung (id, rechtstraeger_id, status, vorgang, belegdatum, erfasst_am, betrag_cent, "
                f"beschreibung, berichtigung_folgt) VALUES (1, 1, 'fest', 'ausgabe', '2026-12-01', {jetzt}, 100, 'x', false)",
                "INSERT INTO beleg (id, buchung_id, original_name, mime, groesse, sha256, pfad, belegart, aufbewahren_bis, "
                f"nachgereicht, hochgeladen_am) VALUES (1, 1, 'r.pdf', 'application/pdf', 3, '{'a' * 64}', 'p', "
                f"'eingangsrechnung', '2036-12-31', false, {jetzt})"):
            db.session.execute(db.text(befehl))
        db.session.commit()
        upgrade()
        assert trigger_vorhanden(db.session.connection()) == set(TRIGGER)
        spalten = {s['name']: s for s in db.inspect(db.engine).get_columns('beleg')}
        assert spalten['buchung_id']['nullable'] and 'abgleich_id' in spalten
        assert db.session.execute(db.text('SELECT buchung_id, sha256 FROM beleg')).all() == [(1, 'a' * 64)]
        # Auflage 05.12.2026: neue Spalten an buchung (ADD COLUMN, kein Neubau) -- Zeile unveraendert, Werte leer
        assert db.session.execute(db.text('SELECT id, betrag_cent, status, tatsaechlich_am, betrifft_jahr '
                                          'FROM buchung')).all() == [(1, 100, 'fest', None, None)]
        assert 'kette_bis' in {s['name'] for s in db.inspect(db.engine).get_columns('fin_abgleich')}
        from sqlalchemy.exc import DatabaseError
        with pytest.raises(DatabaseError):
            db.session.execute(db.text("UPDATE beleg SET sha256 = 'b' WHERE id = 1"))
        db.session.rollback()
