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
- Stufe EL2a: el_ergebnis (UPDATE/DELETE bei status 'fest'), el_fundstelle (wie el_nachweis: fest = unveraenderbar,
  INSERT an ein festes Ergebnis nur als Nachtrag), el_ergebnis_vorgang, el_verknuepfung, el_verknuepfung_widerruf,
  el_ergebnis_kette: nie UPDATE/DELETE (nur anhaengen).
- Stufe EL2b: el_vormerkung (Entwurf <-> Ergebnis, frei aenderbar) -- INSERT/UPDATE an einen festen Eintrag abgelehnt;
  geloescht werden Vormerkungen beim Festschreiben (dann sind sie Verknuepfungen).
- Stufe EL3a: el_jahresstand, el_anker, el_anker_versand: nie UPDATE/DELETE (Jahresstaende und Anker werden nur
  angehaengt; ein Folgestand aendert fruehere Staende nie).
- Stufe EL3b: el_mappe (Protokoll je Export/Mappe): nie UPDATE/DELETE.
- Stufe EL3c1: el_blatt (Blaetter der Mappen-Wurzel samt Salz): nie UPDATE/DELETE -- spaetere Aenderungen eines
  Bausteins sind eigene Bausteine mit eigenem Blatt, ein bestehendes Blatt aendert sich nie (Auflage P1).
- Stufe EL4a: el_veroeffentlichung (Veroeffentlichungsstaende der Eigenleistung): nie UPDATE/DELETE.

Reines SQL ohne App-Import: wird von models.py (create_all, Tests) und von der Migration aufgerufen. Eine spaetere
Migration, die eine dieser Tabellen per batch_alter_table umbaut (SQLite), ruft danach schutz_anlegen() auf.
"""
from sqlalchemy import text

TRIGGER = ('el_eintrag_fest_schutz', 'el_nachweis_fest_schutz', 'el_nachweis_nachtrag_schutz',
           'el_taetigkeitsart_version_schutz', 'el_stufe_vorgang_schutz', 'el_stundensatz_schutz',
           'el_bewertung_schutz', 'el_ergebnis_fest_schutz', 'el_fundstelle_fest_schutz',
           'el_fundstelle_nachtrag_schutz', 'el_ergebnis_vorgang_schutz', 'el_verknuepfung_schutz',
           'el_verknuepfung_widerruf_schutz', 'el_ergebnis_kette_schutz', 'el_vormerkung_schutz',
           'el_jahresstand_schutz', 'el_anker_schutz', 'el_anker_versand_schutz', 'el_mappe_schutz',
           'el_blatt_schutz', 'el_veroeffentlichung_schutz')
_TABELLE = {'el_eintrag_fest_schutz': 'el_eintrag', 'el_nachweis_fest_schutz': 'el_nachweis',
            'el_nachweis_nachtrag_schutz': 'el_nachweis',
            'el_taetigkeitsart_version_schutz': 'el_taetigkeitsart_version',
            'el_stufe_vorgang_schutz': 'el_stufe_vorgang', 'el_stundensatz_schutz': 'el_stundensatz',
            'el_bewertung_schutz': 'el_bewertung', 'el_ergebnis_fest_schutz': 'el_ergebnis',
            'el_fundstelle_fest_schutz': 'el_fundstelle', 'el_fundstelle_nachtrag_schutz': 'el_fundstelle',
            'el_ergebnis_vorgang_schutz': 'el_ergebnis_vorgang', 'el_verknuepfung_schutz': 'el_verknuepfung',
            'el_verknuepfung_widerruf_schutz': 'el_verknuepfung_widerruf', 'el_vormerkung_schutz': 'el_vormerkung',
            'el_ergebnis_kette_schutz': 'el_ergebnis_kette', 'el_jahresstand_schutz': 'el_jahresstand',
            'el_anker_schutz': 'el_anker', 'el_anker_versand_schutz': 'el_anker_versand',
            'el_mappe_schutz': 'el_mappe', 'el_blatt_schutz': 'el_blatt',
            'el_veroeffentlichung_schutz': 'el_veroeffentlichung'}

# Kind-Tabellen, die wie Nachweise an einem festen Elternteil haengen: (Elterntabelle, Fremdschluessel, Nachtrag-Spalte,
# Text fest, Text Nachtrag).
_KIND = {
    'el_nachweis': ('el_eintrag', 'eintrag_id', 'nachgereicht', 'Nachweis % gehoert zu einem festgeschriebenen Eintrag',
                    'Nachweis an festgeschriebenen Eintrag nur als Nachtrag (nachgereicht)'),
    'el_fundstelle': ('el_ergebnis', 'ergebnis_id', 'nachgetragen',
                      'Fundstelle % gehoert zu einem festgeschriebenen Ergebnis',
                      'Fundstelle an festgeschriebenem Ergebnis nur als Nachtrag (nachgetragen)'),
}


def _kind_fest(tabelle, alt_neu):
    eltern, fk = _KIND[tabelle][:2]
    # Trigger-DDL: Tabellen-/Spaltennamen nur aus den festen Konstanten oben, nie aus Eingaben
    return f"(SELECT status FROM {eltern} WHERE id = {alt_neu}.{fk}) = 'fest'"  # nosec B608


def _nachtrag_pg(name):
    tabelle = _TABELLE[name]
    spalte, text_ = _KIND[tabelle][2], _KIND[tabelle][4]
    funktion = name.replace('_schutz', '_schuetzen')
    return [f"""CREATE OR REPLACE FUNCTION {funktion}() RETURNS trigger AS $$
BEGIN
  IF {_kind_fest(tabelle, 'NEW')} AND NOT COALESCE(NEW.{spalte}, FALSE) THEN
    RAISE EXCEPTION '{text_}';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
            f"DROP TRIGGER IF EXISTS {name} ON {tabelle}",
            f"""CREATE TRIGGER {name} BEFORE INSERT ON {tabelle}
FOR EACH ROW EXECUTE FUNCTION {funktion}()"""]


def _nachtrag_sqlite(name):
    tabelle = _TABELLE[name]
    spalte, text_ = _KIND[tabelle][2], _KIND[tabelle][4]
    return [f'DROP TRIGGER IF EXISTS {name}',
            f"""CREATE TRIGGER {name} BEFORE INSERT ON {tabelle}
WHEN {_kind_fest(tabelle, 'NEW')} AND NOT COALESCE(NEW.{spalte}, 0)
BEGIN SELECT RAISE(ABORT, '{text_}'); END"""]


_VORMERKUNG_FEST = "(SELECT status FROM el_eintrag WHERE id = NEW.eintrag_id) = 'fest'"
_VORMERKUNG_TEXT = 'Vormerkung nur an Entwuerfen - feste Eintraege werden verknuepft'


def _vormerkung_pg(name):
    return [f"""CREATE OR REPLACE FUNCTION el_vormerkung_schuetzen() RETURNS trigger AS $$
BEGIN
  IF {_VORMERKUNG_FEST} THEN
    RAISE EXCEPTION '{_VORMERKUNG_TEXT}';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
            f"DROP TRIGGER IF EXISTS {name} ON el_vormerkung",
            f"""CREATE TRIGGER {name} BEFORE INSERT OR UPDATE ON el_vormerkung
FOR EACH ROW EXECUTE FUNCTION el_vormerkung_schuetzen()"""]


def _vormerkung_sqlite(name):
    return [f'DROP TRIGGER IF EXISTS {name}', f'DROP TRIGGER IF EXISTS {name}_aendern',
            f"""CREATE TRIGGER {name} BEFORE INSERT ON el_vormerkung WHEN {_VORMERKUNG_FEST}
BEGIN SELECT RAISE(ABORT, '{_VORMERKUNG_TEXT}'); END""",
            f"""CREATE TRIGGER {name}_aendern BEFORE UPDATE ON el_vormerkung WHEN {_VORMERKUNG_FEST}
BEGIN SELECT RAISE(ABORT, '{_VORMERKUNG_TEXT}'); END"""]


def _pg(name):
    tabelle = _TABELLE[name]
    if name == 'el_vormerkung_schutz':
        return _vormerkung_pg(name)
    if name.endswith('_nachtrag_schutz'):
        return _nachtrag_pg(name)
    if name == 'el_eintrag_fest_schutz':
        wann, text_ = "OLD.status = 'fest'", 'Festgeschriebener Eigenleistungs-Eintrag % ist unveraenderbar'
    elif name == 'el_ergebnis_fest_schutz':
        wann, text_ = "OLD.status = 'fest'", 'Festgeschriebenes Ergebnis % ist unveraenderbar'
    elif tabelle in _KIND:
        wann = f"{_kind_fest(tabelle, 'OLD')} OR (TG_OP = 'UPDATE' AND {_kind_fest(tabelle, 'NEW')})"
        text_ = _KIND[tabelle][3]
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
    if name == 'el_vormerkung_schutz':
        return _vormerkung_sqlite(name)
    if name.endswith('_nachtrag_schutz'):
        return _nachtrag_sqlite(name)
    if name == 'el_eintrag_fest_schutz':
        wann, text_ = "OLD.status = 'fest'", 'Festgeschriebener Eigenleistungs-Eintrag ist unveraenderbar'
    elif name == 'el_ergebnis_fest_schutz':
        wann, text_ = "OLD.status = 'fest'", 'Festgeschriebenes Ergebnis ist unveraenderbar'
    elif tabelle in _KIND:
        wann, text_ = _kind_fest(tabelle, 'OLD'), _KIND[tabelle][3].replace(' %', '')
    else:
        wann, text_ = '1', f'{tabelle} ist unveraenderbar'
    wann_update = f"{wann} OR {_kind_fest(tabelle, 'NEW')}" if tabelle in _KIND else wann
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
