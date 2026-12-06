"""eigenleistung_schutz.py -- Datenbank-Trigger fuer die Eigenleistungsdokumentation (Stufe EL1a, 06.12.2026).

Spezifikation V2.2, Abschnitt 8.1: festgeschriebene Eintraege sind dreifach geschuetzt -- (1) die Oberflaeche bietet
kein Bearbeiten, (2) diese Trigger lehnen Aendern/Loeschen ab, (3) die eigene Pruefsummen-Kette (omn/eigenleistung.py)
zeigt Aenderungen direkt in der Datenbank. Getrennt von den Finanz-Triggern (omn/buchhaltung_schutz.py).

Geschuetzt:
- el_eintrag: UPDATE/DELETE einer Zeile mit status 'fest'.
- el_nachweis: UPDATE/DELETE, sobald der Eintrag fest ist -- das gilt auch fuer nachgereichte Nachweise und ihre
  Zuordnung (eintrag_id). Ebenso kein UPDATE, das einen Nachweis an einen festen Eintrag haengt (umhaengen).
- el_nachweis INSERT an einen festen Eintrag nur als Nachtrag (nachgereicht = wahr): nachreichen bleibt moeglich,
  ein „Nachweis von damals“ laesst sich nicht nachtraeglich unterschieben (Pruefung 06.12.2026, Robby Punkt 3).
- el_taetigkeitsart_version, el_stufe_vorgang: nie UPDATE/DELETE (Stufen-Vorgaenge = Protokoll, nur anhaengen).
- el_stundensatz, el_bewertung (Stufe EL1b): nie UPDATE/DELETE -- Satzversionen und Bewertungsversionen BW-n werden nur
  neu angelegt (Spezifikation 7 + 16.3).

Reines SQL ohne App-Import: wird von models.py (create_all, Tests) und von der Migration aufgerufen. Eine spaetere
Migration, die eine dieser Tabellen per batch_alter_table umbaut (SQLite), ruft danach schutz_anlegen() auf.
"""
from sqlalchemy import text

TRIGGER = ('el_eintrag_fest_schutz', 'el_nachweis_fest_schutz', 'el_nachweis_nachtrag_schutz',
           'el_taetigkeitsart_version_schutz', 'el_stufe_vorgang_schutz', 'el_stundensatz_schutz',
           'el_bewertung_schutz')
_TABELLE = {'el_eintrag_fest_schutz': 'el_eintrag', 'el_nachweis_fest_schutz': 'el_nachweis',
            'el_nachweis_nachtrag_schutz': 'el_nachweis',
            'el_taetigkeitsart_version_schutz': 'el_taetigkeitsart_version',
            'el_stufe_vorgang_schutz': 'el_stufe_vorgang', 'el_stundensatz_schutz': 'el_stundensatz',
            'el_bewertung_schutz': 'el_bewertung'}

_NACHWEIS_FEST = "(SELECT status FROM el_eintrag WHERE id = OLD.eintrag_id) = 'fest'"
_NACHWEIS_NEU_FEST = "(SELECT status FROM el_eintrag WHERE id = NEW.eintrag_id) = 'fest'"
_NACHTRAG_TEXT = 'Nachweis an festgeschriebenen Eintrag nur als Nachtrag (nachgereicht)'


def _nachtrag_pg():
    return ["""CREATE OR REPLACE FUNCTION el_nachweis_nachtrag_schuetzen() RETURNS trigger AS $$
BEGIN
  IF """ + _NACHWEIS_NEU_FEST + """ AND NOT COALESCE(NEW.nachgereicht, FALSE) THEN
    RAISE EXCEPTION '""" + _NACHTRAG_TEXT + """';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
            "DROP TRIGGER IF EXISTS el_nachweis_nachtrag_schutz ON el_nachweis",
            """CREATE TRIGGER el_nachweis_nachtrag_schutz BEFORE INSERT ON el_nachweis
FOR EACH ROW EXECUTE FUNCTION el_nachweis_nachtrag_schuetzen()"""]


def _nachtrag_sqlite():
    return ['DROP TRIGGER IF EXISTS el_nachweis_nachtrag_schutz',
            f"""CREATE TRIGGER el_nachweis_nachtrag_schutz BEFORE INSERT ON el_nachweis
WHEN {_NACHWEIS_NEU_FEST} AND NOT COALESCE(NEW.nachgereicht, 0)
BEGIN SELECT RAISE(ABORT, '{_NACHTRAG_TEXT}'); END"""]


def _pg(name):
    tabelle = _TABELLE[name]
    if name == 'el_eintrag_fest_schutz':
        wann, text_ = "OLD.status = 'fest'", 'Festgeschriebener Eigenleistungs-Eintrag % ist unveraenderbar'
    elif name == 'el_nachweis_fest_schutz':
        wann = f"{_NACHWEIS_FEST} OR (TG_OP = 'UPDATE' AND {_NACHWEIS_NEU_FEST})"
        text_ = 'Nachweis % gehoert zu einem festgeschriebenen Eintrag'
    elif name == 'el_nachweis_nachtrag_schutz':
        return _nachtrag_pg()
    else:
        wann, text_ = 'TRUE', tabelle + ' % ist unveraenderbar'
    funktion = name.replace('_schutz', '_schuetzen')
    return [f"""CREATE OR REPLACE FUNCTION {funktion}() RETURNS trigger AS $$
BEGIN
  IF {wann} THEN
    RAISE EXCEPTION '{text_}', OLD.id;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
            f"DROP TRIGGER IF EXISTS {name} ON {tabelle}",
            f"""CREATE TRIGGER {name} BEFORE UPDATE OR DELETE ON {tabelle}
FOR EACH ROW EXECUTE FUNCTION {funktion}()"""]


def _sqlite(name):
    tabelle = _TABELLE[name]
    if name == 'el_eintrag_fest_schutz':
        wann, text_ = "OLD.status = 'fest'", 'Festgeschriebener Eigenleistungs-Eintrag ist unveraenderbar'
    elif name == 'el_nachweis_fest_schutz':
        wann, text_ = _NACHWEIS_FEST, 'Nachweis gehoert zu einem festgeschriebenen Eintrag'
    elif name == 'el_nachweis_nachtrag_schutz':
        return _nachtrag_sqlite()
    else:
        wann, text_ = '1', f'{tabelle} ist unveraenderbar'
    wann_update = f'{wann} OR {_NACHWEIS_NEU_FEST}' if name == 'el_nachweis_fest_schutz' else wann
    return [f'DROP TRIGGER IF EXISTS {name}', f'DROP TRIGGER IF EXISTS {name}_loeschen',
            f"""CREATE TRIGGER {name} BEFORE UPDATE ON {tabelle} WHEN {wann_update}
BEGIN SELECT RAISE(ABORT, '{text_}'); END""",
            f"""CREATE TRIGGER {name}_loeschen BEFORE DELETE ON {tabelle} WHEN {wann}
BEGIN SELECT RAISE(ABORT, '{text_}'); END"""]


def schutz_anlegen(verbindung):
    """Legt die Trigger an bzw. erneuert sie (idempotent), soweit die Tabellen existieren."""
    from sqlalchemy import inspect
    tabellen = set(inspect(verbindung).get_table_names())
    bauen = _pg if verbindung.dialect.name == 'postgresql' else _sqlite
    for name in TRIGGER:
        if _TABELLE[name] in tabellen:
            for befehl in bauen(name):
                verbindung.execute(text(befehl))


def trigger_vorhanden(verbindung):
    """Namen der vorhandenen Schutz-Trigger (fuer die Pruefseite)."""
    if verbindung.dialect.name == 'postgresql':
        zeilen = verbindung.execute(text(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname = ANY(:namen)"), {'namen': list(TRIGGER)})
        return {z[0] for z in zeilen}
    zeilen = verbindung.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))
    return {z[0] for z in zeilen} & set(TRIGGER)
