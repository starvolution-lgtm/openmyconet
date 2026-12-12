"""buchhaltung_schutz.py -- Datenbank-Trigger, die festgeschriebene Buchungen unveraenderbar machen (Stufe B1, 03.12.2026).

Spezifikation B3 (Kontrollzentrum 03_Website_Backend/Buchhaltung): festgeschriebene Buchungen sind dreifach
geschuetzt -- (1) die Oberflaeche bietet kein Bearbeiten, (2) diese Trigger lehnen Aendern/Loeschen ab,
(3) die Pruefsummen-Kette (omn/buchhaltung.py) zeigt Aenderungen direkt in der Datenbank.

Geschuetzt:
- buchung: UPDATE/DELETE einer Zeile mit status 'fest'.
- beleg: DELETE und Aendern von Datei/Zuordnung, sobald die Buchung fest ist (geloescht_am darf gesetzt werden:
  Loeschung nach Fristablauf, die Zeile bleibt).
- erstattung_zuordnung: UPDATE/DELETE, sobald die Erstattung fest ist.
- Stufe B3: fin_abgleich, fin_jahresabschluss und fin_abgleich_widerruf: nie UPDATE/DELETE; ein Kontoauszug-Beleg (abgleich_id gesetzt) ist
  wie ein Beleg einer festen Buchung geschuetzt.
- Stufe B4a: fin_veroeffentlichung, veroeffentlichung_datei und veroeffentlichung_rueckzug: nie UPDATE/DELETE
  (Veroeffentlichungsstaende, ihre Dateien und Rueckzuege werden nur angehaengt; die Datei- und Rueckzugstabelle gilt
  fuer beide Bereiche). Stufe B4b: veroeffentlichung_wiederfreigabe ebenso.

Reines SQL ohne App-Import: wird von models.py (create_all, Tests) und von der Migration aufgerufen.
ACHTUNG SQLite: ein Alembic-batch-Umbau dieser Tabellen baut sie neu und verliert die Trigger -- jede
Migration, die buchung/beleg/erstattung_zuordnung per batch_alter_table aendert, ruft danach
schutz_anlegen(op.get_bind()) auf. Die Pruefseite meldet fehlende Trigger (trigger_vorhanden).
"""
from sqlalchemy import text

TRIGGER = ('buchung_fest_schutz', 'beleg_fest_schutz', 'zuordnung_fest_schutz', 'abgleich_schutz',
           'jahresabschluss_schutz', 'abgleich_widerruf_schutz', 'fin_veroeffentlichung_schutz',
           'veroeffentlichung_datei_schutz', 'veroeffentlichung_rueckzug_schutz',
           'veroeffentlichung_wiederfreigabe_schutz')
# welche Tabelle ein Trigger braucht (aeltere Migrationen laufen, bevor es die B3-Tabellen gibt)
_TABELLE = {'buchung_fest_schutz': 'buchung', 'beleg_fest_schutz': 'beleg', 'zuordnung_fest_schutz': 'erstattung_zuordnung',
            'abgleich_schutz': 'fin_abgleich', 'jahresabschluss_schutz': 'fin_jahresabschluss',
            'abgleich_widerruf_schutz': 'fin_abgleich_widerruf', 'fin_veroeffentlichung_schutz': 'fin_veroeffentlichung',
            'veroeffentlichung_datei_schutz': 'veroeffentlichung_datei',
            'veroeffentlichung_rueckzug_schutz': 'veroeffentlichung_rueckzug',
            'veroeffentlichung_wiederfreigabe_schutz': 'veroeffentlichung_wiederfreigabe'}

_BELEG_FEST = "(SELECT status FROM buchung WHERE id = OLD.buchung_id) = 'fest'"
_BELEG_FEST_B3 = "((SELECT status FROM buchung WHERE id = OLD.buchung_id) = 'fest' OR OLD.abgleich_id IS NOT NULL)"


def _pg(name, beleg_b3):
    beleg_wann = _BELEG_FEST_B3 if beleg_b3 else _BELEG_FEST
    if name == 'buchung_fest_schutz':
        return ["""CREATE OR REPLACE FUNCTION buchung_fest_schuetzen() RETURNS trigger AS $$
BEGIN
  IF OLD.status = 'fest' THEN
    RAISE EXCEPTION 'Festgeschriebene Buchung % ist unveraenderbar', OLD.id;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
                "DROP TRIGGER IF EXISTS buchung_fest_schutz ON buchung",
                """CREATE TRIGGER buchung_fest_schutz BEFORE UPDATE OR DELETE ON buchung
FOR EACH ROW EXECUTE FUNCTION buchung_fest_schuetzen()"""]
    if name == 'beleg_fest_schutz':
        abgleich = 'OR NEW.abgleich_id IS DISTINCT FROM OLD.abgleich_id ' if beleg_b3 else ''
        return [f"""CREATE OR REPLACE FUNCTION beleg_fest_schuetzen() RETURNS trigger AS $$
BEGIN
  IF {beleg_wann} THEN
    IF TG_OP = 'DELETE' THEN
      RAISE EXCEPTION 'Beleg % gehoert zu einer festgeschriebenen Buchung', OLD.id;
    END IF;
    IF NEW.buchung_id IS DISTINCT FROM OLD.buchung_id OR NEW.sha256 IS DISTINCT FROM OLD.sha256
       OR NEW.pfad IS DISTINCT FROM OLD.pfad OR NEW.original_name IS DISTINCT FROM OLD.original_name {abgleich}THEN
      RAISE EXCEPTION 'Beleg % gehoert zu einer festgeschriebenen Buchung', OLD.id;
    END IF;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
                "DROP TRIGGER IF EXISTS beleg_fest_schutz ON beleg",
                """CREATE TRIGGER beleg_fest_schutz BEFORE UPDATE OR DELETE ON beleg
FOR EACH ROW EXECUTE FUNCTION beleg_fest_schuetzen()"""]
    if name == 'zuordnung_fest_schutz':
        return ["""CREATE OR REPLACE FUNCTION zuordnung_fest_schuetzen() RETURNS trigger AS $$
BEGIN
  IF (SELECT status FROM buchung WHERE id = OLD.erstattung_id) = 'fest' THEN
    RAISE EXCEPTION 'Zuordnung % gehoert zu einer festgeschriebenen Erstattung', OLD.id;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
                "DROP TRIGGER IF EXISTS zuordnung_fest_schutz ON erstattung_zuordnung",
                """CREATE TRIGGER zuordnung_fest_schutz BEFORE UPDATE OR DELETE ON erstattung_zuordnung
FOR EACH ROW EXECUTE FUNCTION zuordnung_fest_schuetzen()"""]
    tabelle = _TABELLE[name]            # abgleich(_widerruf)_schutz / jahresabschluss_schutz: nie aendern/loeschen
    return ["""CREATE OR REPLACE FUNCTION fin_unveraenderbar() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '% % ist unveraenderbar', TG_TABLE_NAME, OLD.id;
END $$ LANGUAGE plpgsql""",
            f"DROP TRIGGER IF EXISTS {name} ON {tabelle}",
            f"""CREATE TRIGGER {name} BEFORE UPDATE OR DELETE ON {tabelle}
FOR EACH ROW EXECUTE FUNCTION fin_unveraenderbar()"""]


def _sqlite(name, beleg_b3):
    """SQLite: je Trigger DROP + CREATE (so wird auch eine geaenderte Bedingung uebernommen)."""
    beleg_wann = _BELEG_FEST_B3 if beleg_b3 else _BELEG_FEST
    tabelle = _TABELLE[name]
    if name == 'buchung_fest_schutz':
        wann, text_ = "OLD.status = 'fest'", 'Festgeschriebene Buchung ist unveraenderbar'
        aendern = 'UPDATE'
    elif name == 'beleg_fest_schutz':
        wann, text_ = beleg_wann, 'Beleg gehoert zu einer festgeschriebenen Buchung'
        aendern = 'UPDATE OF buchung_id, sha256, pfad, original_name' + (', abgleich_id' if beleg_b3 else '')
    elif name == 'zuordnung_fest_schutz':
        wann = "(SELECT status FROM buchung WHERE id = OLD.erstattung_id) = 'fest'"
        text_, aendern = 'Zuordnung gehoert zu einer festgeschriebenen Erstattung', 'UPDATE'
    else:
        wann, text_, aendern = '1', f'{tabelle} ist unveraenderbar', 'UPDATE'
    return [f'DROP TRIGGER IF EXISTS {name}', f'DROP TRIGGER IF EXISTS {name}_loeschen',
            f"""CREATE TRIGGER {name} BEFORE {aendern} ON {tabelle} WHEN {wann}
BEGIN SELECT RAISE(ABORT, '{text_}'); END""",
            f"""CREATE TRIGGER {name}_loeschen BEFORE DELETE ON {tabelle} WHEN {wann}
BEGIN SELECT RAISE(ABORT, '{text_}'); END"""]


def schutz_anlegen(verbindung):
    """Legt die Trigger an bzw. erneuert sie (idempotent), soweit die Tabellen schon existieren.
    verbindung: SQLAlchemy-Connection."""
    from sqlalchemy import inspect
    inspektor = inspect(verbindung)
    tabellen = set(inspektor.get_table_names())
    beleg_b3 = 'beleg' in tabellen and 'abgleich_id' in {s['name'] for s in inspektor.get_columns('beleg')}
    bauen = _pg if verbindung.dialect.name == 'postgresql' else _sqlite
    for name in TRIGGER:
        if _TABELLE[name] in tabellen:
            for befehl in bauen(name, beleg_b3):
                verbindung.execute(text(befehl))


def trigger_vorhanden(verbindung):
    """Liefert die Namen der vorhandenen Schutz-Trigger (fuer die Pruefseite)."""
    if verbindung.dialect.name == 'postgresql':
        zeilen = verbindung.execute(text(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname = ANY(:namen)"), {'namen': list(TRIGGER)})
        return {z[0] for z in zeilen}
    zeilen = verbindung.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))
    return {z[0] for z in zeilen} & set(TRIGGER)
