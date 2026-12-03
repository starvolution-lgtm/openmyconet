# Finanzverwaltung + Sporist-Regeln (seit 03.12.2026)

Verbindlich: Spezifikation V2 im Kontrollzentrum `03_Website_Backend/Buchhaltung/Spezifikation_Sporist_Buchhaltung_2026-12-03.md`
(Abschnitte 0, A, B, V2, V2.15; bei Widerspruch gilt V2). Stufen A → B4, nach jeder Stufe Prüfung durch Robby
(Vorschau + Bilder, Push erst nach OK). Prüf-Vorschau Stufe A: `Buchhaltung/Stufe_A_Pruefung/` (`vorschau_server.py`,
Ports 5098/5099, `bilder_machen.py`).

## Stufe A (umgesetzt 03.12.2026)

**Einstellungen** `omn/einstellungen.py` (Tabelle `einstellung`, JSON-Werte, fehlende Zeile = Startwert),
Seite `/admin/einstellungen` (`omn/admin/einstellungen.py`, nur Superadmin, jede Änderung `einstellung_geaendert`
mit alt → neu im Audit-Log). Interne Merker beginnen mit `_` (z. B. `_umsatz_gewarnt_<jahr>`).
- `zahlungen_freigegeben` **Start AUS** – bis zur steuerlichen Klärung. Einschalten nur mit „Grundlage“ (Pflichtfeld,
  landet im Audit-Log). Aus = Annehmen gesperrt, Zahlungsseite 503 „gesperrt“, Überweisung/IPN werden nicht verbucht
  (IPN → `mail_zahlung_ungeklaert` an Robby), Verlängerungs-Erinnerung ohne Link.
- Jede Einstellung wirkt für sich: eine Steuernummer in der `.env` hebt **keine** Grenze auf.
- Beitrag min/max (50/250), Plätze je Kalenderjahr (250), Reservierung (30 Tage), Ausland (vormerken/zulassen/
  ablehnen), Umsatzgrenze (25.000 €), Warnschwellen (70/90 %), bei 100 % sperren/warnen, Rechnungshinweis
  (§ 19 / eigener Text / keiner, Probe-Rechnung unter `/admin/einstellungen/probe-rechnung`).
- Steuernummer-Warnung im Förderer-Admin nur noch, wenn max > 250 € (darunter Kleinbetragsrechnung).

**Plätze + Umsatz** (`omn/sporist.py`): Tabellen `sporist_kontingent` (Sperrzeile je Jahr) und `sporist_platz`
(UNIQUE `jahr, nr`; `zustand` reserviert/belegt; `zahlungsjahr` + `betrag_cent`). `platz_sichern()` sperrt die
Jahre aufsteigend (`SELECT … FOR UPDATE`, unter SQLite wirkungslos – SQLite serialisiert Schreiber), ersetzt eigene
Reservierungen, räumt abgelaufene ab, prüft Plätze (Laufzeitjahr) **und** Umsatz (Zahlungsjahr: bezahlt +
reserviert + ungeklärt + neu), committet **nicht**. Jahre in `Europe/Berlin` (`heute_berlin`, `jahr_von`).
- Annahme reserviert bis heute + Frist; Zahlung belegt (Platz im Jahr des Laufzeitbeginns, Umsatz im Zahlungsjahr).
- Verlängerung: Erinnerung 30 Tage vorher reserviert den Platz im Jahr des neuen Laufzeitbeginns (Dez → Jan!).
- `ungeklaert_cent()` liefert bis Stufe B2 immer 0 (Haken für ungeklärte Eingänge).
- Fehler → `PlatzFehler(grund)` mit `gesperrt | voll | umsatz | gleichzeitig`; Aufrufer zeigen den Text.

**Sitz + Vormerkung**: Feld `land` (ISO-2, `omn/laender.py`, XX = anderes Land). DE → „Land auf der Rechnung:
Deutschland“ (PDF hängt „Deutschland“ an). Nicht DE + „vormerken“ → Status `vorgemerkt` (`vormerk_grund` ausland);
Plätze voll → vorgemerkt fürs Folgejahr (kontingent). Vormerkung 2 Jahre, Erinnerung ~30 Tage vorher mit Link
`/foerderer/vormerkung/<vormerk_schluessel>` (GET zeigt nur den Knopf, POST verlängert +2 Jahre), sonst Löschung
mit Logo in `omn/aufbewahrung.py`. Admin: Reiter „Vorgemerkt“, „Vormerkung löschen“ (Audit
`sporist_vormerkung_geloescht`).

**Datenschutz** Abschnitt 11 (`omn/rechtstexte.json`, freigegeben 03.12.2026): Sitz, Vormerkung, Buchführung +
freiwillige Zuwendungen, Rechtsgrundlagen. Die „30 Tage“ dort hängen an `sporist_reservierung_tage` und an der
Vormerk-Erinnerung (`VORMERK_ERINNERUNG`) – bei Änderung den Text nachziehen.

**Texte**: `formulare.json` (feld_sitz, vormerk_*, voll_text, vorgemerkt_*, zahl_gesperrt_*, vm_*),
`mitteilungen.json` (mail_sp_vorgemerkt_*, mail_sp_vormerk_erinnerung_*, mail_sp_erinnerung_2_ohne),
`mitmachen.json` (jahresbeitrag_hoehe mit {min}/{max} über das Jinja-Global `beitrag_grenzen()`).

**Tests**: `tests/test_sporist_stufe_a.py`; Fixture `zahlungen_frei` (conftest) schaltet die Freigabe für Tests ein,
die Zahlungen brauchen.

**Nachtrag Robby 03.12.2026** (Oberflächen sonst freigegeben):
- Vormerk-Hinweis (Ausland/Plätze voll) steht direkt unter der Länderauswahl.
- Rechnungsanschrift ist bei einer Vormerkung freiwillig (`foerderer.wird_vorgemerkt`, gleiche Regel wie beim
  Absenden; wenn angegeben, muss sie vollständig sein). **Annehmen setzt immer eine Rechnungsanschrift voraus**
  (`annehmen_moeglich`).
- Folgejahr-Vormerkung (`kontingent`, `vorgemerkt_fuer_jahr`) wird nie dem laufenden Jahr zugeordnet: Annehmen erst
  ab 01.01. des vorgemerkten Jahres (Knopf gesperrt mit Begründung; `annehmen` wirft sonst `PlatzFehler('folgejahr')`).
- Ungeklärte Zahlungseingänge bleiben verbindlicher Teil von **Stufe B2**; bis dahin bleibt die Zahlungsfreigabe aus.

**Parallelität auf PostgreSQL**: `tests/test_sporist_parallel_pg.py` (nur mit `DATABASE_URL=postgres…`, läuft im
CI-Job `backend-postgres`). Lokal: PG 18 unter `C:/Users/wechs/OMN_Lasttest_PG18` (`pgsql/bin/pg_ctl.exe -D data
start`, Port 55432, trust), Test-DB `omn_test_stufe_a`. Gegenprobe ohne Sperre (`_sperren` als No-op) macht 5 von 7
Tests rot. Bei gleichzeitigem Überschreiten einer Warnschwelle fängt `umsatz_warnungen_pruefen` den
Doppel-Insert des Merkers ab (nur eine Mail).

## Offen
- Stufe B (Buchhaltung, Belege, Konten, Transparenzseite) – B1 als Nächstes nach Robbys technischer Prüfung.
- Freiwillige Zuwendungen (Mycelists) kommen **nur über PayPal** (Robby, 03.12.2026) – keine Überweisung, kein
  Bargeld. Für B1: Zuwendungen als eigene Einnahmeart aus PayPal-Eingängen, getrennt von Sporist-Beiträgen
  (keine Rechnung, kein Platz, kein Gegenwert).
