"""buchhaltung_schutz.py -- Datenbank-Trigger, die festgeschriebene Buchungen unveraenderbar machen (Stufe B1, 03.12.2026).

Spezifikation B3 (Kontrollzentrum 03_Website_Backend/Buchhaltung): festgeschriebene Buchungen sind dreifach
geschuetzt -- (1) die Oberflaeche bietet kein Bearbeiten, (2) diese Trigger lehnen Aendern/Loeschen ab,
(3) die Pruefsummen-Kette (omn/buchhaltung.py) zeigt Aenderungen direkt in der Datenbank.

Geschuetzt:
- buchung: UPDATE/DELETE einer Zeile mit status 'fest'.
- beleg: DELETE und Aendern von Datei/Zuordnung, sobald die Buchung fest ist (geloescht_am darf gesetzt werden:
  Loeschung nach Fristablauf, die Zeile bleibt).
- erstattung_zuordnung: UPDATE/DELETE, sobald die Erstattung fest ist.

Reines SQL ohne App-Import: wird von models.py (create_all, Tests) und von der Migration aufgerufen.
ACHTUNG SQLite: ein Alembic-batch-Umbau dieser Tabellen baut sie neu und verliert die Trigger -- jede
Migration, die buchung/beleg/erstattung_zuordnung per batch_alter_table aendert, ruft danach
schutz_anlegen(op.get_bind()) auf. Die Pruefseite meldet fehlende Trigger (trigger_vorhanden).
"""
from sqlalchemy import text

TRIGGER = ('buchung_fest_schutz', 'beleg_fest_schutz', 'zuordnung_fest_schutz')

_PG = [
    """CREATE OR REPLACE FUNCTION buchung_fest_schuetzen() RETURNS trigger AS $$
BEGIN
  IF OLD.status = 'fest' THEN
    RAISE EXCEPTION 'Festgeschriebene Buchung % ist unveraenderbar', OLD.id;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS buchung_fest_schutz ON buchung",
    """CREATE TRIGGER buchung_fest_schutz BEFORE UPDATE OR DELETE ON buchung
FOR EACH ROW EXECUTE FUNCTION buchung_fest_schuetzen()""",
    """CREATE OR REPLACE FUNCTION beleg_fest_schuetzen() RETURNS trigger AS $$
BEGIN
  IF (SELECT status FROM buchung WHERE id = OLD.buchung_id) = 'fest' THEN
    IF TG_OP = 'DELETE' THEN
      RAISE EXCEPTION 'Beleg % gehoert zu einer festgeschriebenen Buchung', OLD.id;
    END IF;
    IF NEW.buchung_id IS DISTINCT FROM OLD.buchung_id OR NEW.sha256 IS DISTINCT FROM OLD.sha256
       OR NEW.pfad IS DISTINCT FROM OLD.pfad OR NEW.original_name IS DISTINCT FROM OLD.original_name THEN
      RAISE EXCEPTION 'Beleg % gehoert zu einer festgeschriebenen Buchung', OLD.id;
    END IF;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS beleg_fest_schutz ON beleg",
    """CREATE TRIGGER beleg_fest_schutz BEFORE UPDATE OR DELETE ON beleg
FOR EACH ROW EXECUTE FUNCTION beleg_fest_schuetzen()""",
    """CREATE OR REPLACE FUNCTION zuordnung_fest_schuetzen() RETURNS trigger AS $$
BEGIN
  IF (SELECT status FROM buchung WHERE id = OLD.erstattung_id) = 'fest' THEN
    RAISE EXCEPTION 'Zuordnung % gehoert zu einer festgeschriebenen Erstattung', OLD.id;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS zuordnung_fest_schutz ON erstattung_zuordnung",
    """CREATE TRIGGER zuordnung_fest_schutz BEFORE UPDATE OR DELETE ON erstattung_zuordnung
FOR EACH ROW EXECUTE FUNCTION zuordnung_fest_schuetzen()""",
]

_SQLITE = [
    """CREATE TRIGGER IF NOT EXISTS buchung_fest_schutz BEFORE UPDATE ON buchung WHEN OLD.status = 'fest'
BEGIN SELECT RAISE(ABORT, 'Festgeschriebene Buchung ist unveraenderbar'); END""",
    """CREATE TRIGGER IF NOT EXISTS buchung_fest_schutz_loeschen BEFORE DELETE ON buchung WHEN OLD.status = 'fest'
BEGIN SELECT RAISE(ABORT, 'Festgeschriebene Buchung ist unveraenderbar'); END""",
    """CREATE TRIGGER IF NOT EXISTS beleg_fest_schutz BEFORE UPDATE OF buchung_id, sha256, pfad, original_name ON beleg
WHEN (SELECT status FROM buchung WHERE id = OLD.buchung_id) = 'fest'
BEGIN SELECT RAISE(ABORT, 'Beleg gehoert zu einer festgeschriebenen Buchung'); END""",
    """CREATE TRIGGER IF NOT EXISTS beleg_fest_schutz_loeschen BEFORE DELETE ON beleg
WHEN (SELECT status FROM buchung WHERE id = OLD.buchung_id) = 'fest'
BEGIN SELECT RAISE(ABORT, 'Beleg gehoert zu einer festgeschriebenen Buchung'); END""",
    """CREATE TRIGGER IF NOT EXISTS zuordnung_fest_schutz BEFORE UPDATE ON erstattung_zuordnung
WHEN (SELECT status FROM buchung WHERE id = OLD.erstattung_id) = 'fest'
BEGIN SELECT RAISE(ABORT, 'Zuordnung gehoert zu einer festgeschriebenen Erstattung'); END""",
    """CREATE TRIGGER IF NOT EXISTS zuordnung_fest_schutz_loeschen BEFORE DELETE ON erstattung_zuordnung
WHEN (SELECT status FROM buchung WHERE id = OLD.erstattung_id) = 'fest'
BEGIN SELECT RAISE(ABORT, 'Zuordnung gehoert zu einer festgeschriebenen Erstattung'); END""",
]


def schutz_anlegen(verbindung):
    """Legt die Trigger an (idempotent). verbindung: SQLAlchemy-Connection."""
    befehle = _PG if verbindung.dialect.name == 'postgresql' else _SQLITE
    for befehl in befehle:
        verbindung.execute(text(befehl))


def trigger_vorhanden(verbindung):
    """Liefert die Namen der vorhandenen Schutz-Trigger (fuer die Pruefseite)."""
    if verbindung.dialect.name == 'postgresql':
        zeilen = verbindung.execute(text(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname IN "
            "('buchung_fest_schutz', 'beleg_fest_schutz', 'zuordnung_fest_schutz')"))
        return {z[0] for z in zeilen}
    zeilen = verbindung.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))
    return {z[0] for z in zeilen} & set(TRIGGER)
