# Finanzverwaltung + Sporist-Regeln (seit 03.12.2026)

Verbindlich: Spezifikation V2 im Kontrollzentrum `03_Website_Backend/Buchhaltung/Spezifikation_Sporist_Buchhaltung_2026-12-03.md`
(Abschnitte 0, A, B, V2, V2.15; bei Widerspruch gilt V2). Stufen A → B4, nach jeder Stufe Prüfung durch Robby
(Vorschau + Bilder, Push erst nach OK). Prüf-Vorschau Stufe A: `Buchhaltung/Stufe_A_Pruefung/` (`vorschau_server.py`,
Ports 5098/5099, `bilder_machen.py`).

## Stufe A (umgesetzt + live 03.12.2026, Commit a3f2136)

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
- `ungeklaert_cent()` zählt seit B2 die noch ungeklärten Eingänge des Zahlungsjahres vorsorglich mit (V2.15 Nr. 1).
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

## Stufe B1 (freigegeben + live 03.12.2026, Commit 3dca686)

**Oberfläche** `/admin/buchhaltung` (`omn/admin/buchhaltung.py`, Vorlagen `buchhaltung_*.html`, Stil `admin-finanzen.css`),
nur Superadmin, Leiste „💶 Finanzen“ (Zähler = Entwürfe + fehlende Berichtigungen). Reiter: Übersicht · Buchungen ·
+ Neue Buchung (7 Vorgänge) · Sammelerfassung · Belege · Prüfung · Kategorien & Konten. Jede Änderung im Audit-Log
(`buchung_entwurf`, `buchung_festgeschrieben`, `buchung_storniert`, `buchung_entwurf_geloescht`, `beleg_*`,
`kategorie_geaendert`, `konto_geaendert`, `bereich_geaendert`, `buchhaltung_eingerichtet`).

**Logik** `omn/buchhaltung.py`. Tabellen `rechtstraeger`, `fin_konto`, `fin_kategorie` + `fin_kategorie_version`,
`fin_bereich`, `buchung`, `beleg`, `erstattung_zuordnung` (Migration `8b5301a1be32`). Grunddaten (Rechtsträger
„Robert Jank – Projekt OpenMycoNet (privat)“, Konten Bank/PayPal/Bargeld/Privat, 14 Kategorien in 5 Sprachen,
7 Bereiche) legt `grunddaten_sicherstellen()` beim ersten Aufruf an.
- Beträge in Cent, immer positiv; die Wirkung ergibt sich aus dem Vorgang (`wirkung` = Kontostände, `beitrag` =
  Gegenüberstellung). **Nur festgeschriebene Buchungen zählen** (V2.2).
- Festschreiben: Rechtsträger-Zeile `FOR UPDATE` → Nummer `B-JJJJ-NNNN` (Jahr des Zahlungsdatums, lückenlos),
  `kette_nr` + `pruefsumme` (SHA-256 über Inhalt + vorige Prüfsumme, Festschreib-Reihenfolge). `status='fest'`
  wird **zuletzt** gesetzt (danach lehnt der Trigger jedes UPDATE ab – auch das eigene).
- Schutz-Trigger `omn/buchhaltung_schutz.py` (PG + SQLite, auch bei `create_all` über `after_create`).
  **Falle:** ein Alembic-`batch_alter_table` auf `buchung`/`beleg`/`erstattung_zuordnung` baut die Tabelle unter
  SQLite neu und verliert die Trigger → danach `schutz_anlegen(op.get_bind())` aufrufen. Die Prüfseite meldet
  fehlende Trigger.
- Korrektur (V2.15 Nr. 6): `stornieren(original, grund, von, berichtigung=neu)` schreibt Storno + berichtigte Buchung
  in einer Transaktion fest (aufeinanderfolgende Nummern). Storno trägt Datum und Jahr der Ursprungsbuchung (hebt sie
  im selben Jahr auf; mit dem Jahresabschluss in B3 ändert sich das für abgeschlossene Jahre). „Nur stornieren“ mit
  „Berichtigung folgt“ → Hinweis unter „Steht an“, bis eine Buchung mit `ersetzt_id` existiert.
- Erstattung: `erstattung_zuordnung` (auch teilweise, auch Vorjahre); leer = älteste zuerst. Mehr als offen geht
  nicht. Auslagen mit Erstattung oder Ursprünge mit Rückerstattung sind erst nach deren Korrektur korrigierbar.
- Gegenüberstellung `gegenueberstellung(rt, jahr)`: Übertrag (= Geldbestand 31.12. Vorjahr, live bis zum
  Jahresabschluss in B3) + B + C1 + C2 − D + E = Geldbestand; `stimmt` ist zugleich eine Prüfung.
- Belege: Original unverändert unter `instance/belege/<kurz>/<jahr>/<sha256>.<endung>`, 0444, Vorschau
  `….vorschau.jpg` (Pillow, nur JPG/PNG/WebP). Typ wird am Dateikopf geprüft (PDF/JPG/PNG/WebP/HEIC, ≤ 20 MB).
  Frist je Belegart (`beleg_frist_<art>` in den Einstellungen, Start 10 Jahre ab Ende des Belegjahres). Löschen nur
  nach Fristablauf per Knopf (Zeile bleibt, Vermerk). Sicherung: `deploy/BACKUP.md`.
- Kategorien versioniert: Namen/Finanzierungsart/Umsatz/Balken/EÜR → neue Version; „öffentlich“/„aktiv“ ohne Version.
  Übersetzung per Knopf nur über `omn/uebersetzung.py`.

**Tests**: `tests/test_buchhaltung_b1.py` (SQLite + PG), `tests/test_buchhaltung_parallel_pg.py` (8 gleichzeitige
Festschreibungen → Nummern 1–8, Kette intakt; Gegenprobe ohne Sperre scheitert am UNIQUE-Schlüssel).

**Noch nicht in B1** (kommt mit B2/B3): automatische Sporist-/PayPal-Buchungen, ungeklärte Eingänge, täglicher
Prüflauf + Server-Ampel, Kettenanker, Kontenabgleich, Jahresübersicht/-abschluss, Exporte, Verfahrensdokumentation.

**Nachtrag nach Robbys Prüfung (03.12.2026):**
- **Zahlungsdatum = tatsächlich gezahlt.** Kein stiller Rückfall mehr auf das Belegdatum: leer = noch nicht bezahlt →
  nur Entwurf (Badge „unbezahlt“, „Steht an“, Prüfung/Vollständigkeit). `pruefen(zum_festschreiben=True)` lehnt ohne
  Zahlungsdatum ab („Noch nicht bezahlt …“) -- gilt für Formular, Listen-Festschreiben und Kernfunktion. Die
  Sammelerfassung hat eine eigene Spalte „Bezahlt am“. Nummernjahr = Jahr des Zahlungsdatums.
- **Sammelerfassung behält alles:** Felder über das Formular, ausgewählte Dateien über die Zwischenablage
  `instance/belege_zwischen/<32 hex>` (+ `.json` mit Originalname; `B.zwischen_ablegen/_laden/_entfernen`, nur
  Schlüssel `[0-9a-f]{32}`, Dateien älter als 1 Tag werden beim nächsten Ablegen entfernt, nach Erfolg sofort).
  „+ 10 Zeilen“ ist ein Absende-Knopf (`aktion=mehr`), der nichts speichert, aber alles mitnimmt.
- **Doppelte Belege:** `B.beleg_doppelt(beleg)` → nach dem Commit ein Hinweis (gleiche SHA-256 schon an anderer
  Buchung), **keine Sperre** (Sammelrechnungen sind legitim).
- **Prüfung in zwei Gruppen:** *Integrität* (Kette, Nummern, vorhandene Belegdateien unverändert, Trigger,
  Gegenüberstellung, Bargeld ≥ 0 -- ✗ = Fehler in den Daten) und *Vollständigkeit* (Buchungen ohne Beleg,
  unbezahlte Entwürfe -- ⚠ = offener Punkt). `pruefung(rt)` liefert `[(gruppe, erklärung, [(titel, 'ok'|'fehler'|'hinweis', meldungen)])]`.
- **Sperre `FOR NO KEY UPDATE`** statt `FOR UPDATE` auf `rechtstraeger`: neue Buchungen setzen über ihren FK
  `FOR KEY SHARE` auf dieselbe Zeile; mit `FOR UPDATE` gab es einen Deadlock, sobald zwei Vorgänge vor dem Sperren
  schon eingefügt hatten (Korrektur!). NO KEY UPDATE serialisiert Festschreibungen untereinander trotzdem.
- **Nach der Sperre neu prüfen:** `_festschreiben_eine` liest den Status aus der DB (Doppelklick/zweiter Tab →
  „bereits festgeschrieben“ statt Trigger-Fehler), `stornieren` prüft `ist_storniert` erneut (zwei gleichzeitige
  Korrekturen → genau ein Storno). Nachweis: `tests/test_buchhaltung_parallel_pg.py` (4 Tests, ohne Sperre alle rot).
- **Offene Erstattungen zum Stichtag:** `offene_auslagen/offen_summe/erstattet_je_auslage(rt, bis=…)`;
  `gegenueberstellung` für abgeschlossene Jahre rechnet „offen“ und „frei“ zum 31.12. (vorher 0 → „frei“ zu hoch).
- Nachweise je Prüfthema: `tests/test_buchhaltung_b1_nachweise.py`; Bericht im Kontrollzentrum
  `Buchhaltung/Stufe_B1_Pruefung/Testbericht_Stufe_B1.md`.

## Stufe B2 (freigegeben 03.12.2026 inkl. vier Auflagen, Bericht `Buchhaltung/Stufe_B2_Pruefung/`)
Kern: `omn/zahlungseingang.py` (Kopf-Docstring = Kurzfassung). Migration `c4d2e8f1a9b3`, neue Tabellen (timestamptz):
`zahlungseingang` (je PayPal-Transaktion bzw. erfasster Überweisung), `zahlungseingang_meldung` (jede IPN roh),
`fin_nacharbeit`, `fin_kettenanker`, `fin_prueflauf`; `buchung` bekommt `quelle`/`quelle_ref` (UNIQUE) + Bezüge.
- **Erst speichern, dann buchen:** IPN (`/foerderer/ipn`) → `paypal_meldung_speichern` (commit) → `verarbeiten`.
  Speicherfehler → 500 (PayPal wiederholt), Buchungsfehler → 200, Eingang `fehler`, eine Mail, täglich neu versucht.
  **Echtheit (Auflage Robby 03.12.):** `PAYPAL_EMAIL` leer → 503, nichts angenommen (nie „leer == leer“); Rückfrage
  mit den unveränderten Bytes, nur exakt `VERIFIED` → sonst 400; danach `ipn_empfaenger_pruefen`: `receiver_email`
  (Groß/klein egal), optional `PAYPAL_RECEIVER_ID` (Prod: nicht gesetzt), `test_ipn=1` im Live-Betrieb → 200 +
  ignoriert, nichts gespeichert. PayPal bestätigt auch echte Zahlungen an FREMDE Konten → Empfängerprüfung ist Pflicht. Überweisung im Förderer-Admin (`ueberweisung_erfassen`, mit Datum)
  läuft über denselben Weg; `sporist.zahlung_verbuchen` ist nur noch ein Wrapper.
- **Doppelschutz** über `UNIQUE(quelle, quelle_ref)`: `sporist_zahlung` (SporistZahlung.id), `paypal`/`ueberweisung`
  (ungeklärt), `paypal-gebuehr`, `paypal-rueck`, `paypal-gebuehr-rueck`, `paypal-wieder`. Verarbeiten spielt alle
  Meldungen nach PayPal-Zeit nach und überspringt Vorhandenes → beliebig oft wiederholbar.
- **Sporist oder ungeklärt** (`sporist_grund`): passt Token + Status + (nur PayPal) Betrag + Freigabe + Platz/Umsatz
  → Platz + Sporist-Zahlung + Einnahme (Kategorie sporist) + Gebühr als eigene Ausgabe. Sonst Vorgang `ungeklaert`
  (Geld auf dem Konto, nicht Projektmittel, nicht Umsatz, zählt aber vorsorglich zur Umsatzgrenze). Mycelist-
  Zuwendungen ohne Token → ungeklärt + 1 Klick „Zuordnen“ (Robby, 03.12.). Fremdwährung: mit `settle_amount` →
  EUR laut PayPal, sonst ungebucht bis „EUR-Betrag eintragen“.
- **Klären** (Admin `/admin/buchhaltung/eingaenge` + `/eingang/<id>`): Zuordnen (Vorgang `klaerung`, keine
  Kontobewegung, Einnahme-Kategorie außer sporist, auch teilweise), Als Sporist-Beitrag (gleiche Wirkung wie eine
  normale Zahlung), Zurückgezahlt (nur Überweisung; PayPal-Erstattung kommt per IPN), Klärung zurücknehmen
  (Storno), Abhaken (nur bei unklarer Abfolge ohne offenen Betrag). Jede Aktion mit Begründung + Audit.
- **Rückerstattung/Rückbuchung:** `Refunded`/`Reversed` → Rückerstattung (zuerst gegen Ungeklärtes, dann gegen die
  Einnahme) + anteilige Gebührenerstattung; `Canceled_Reversal` → Wiedereingang. Zu einer Sporist-Rechnung bietet die
  Detailseite „Stornorechnung“ an (eigene Nummer, Nacharbeit).
- **Nacharbeit** (`fin_nacharbeit`, Arten konto/rechnung/mail_sporist/mail_admin/stornorechnung): läuft NACH dem
  Buchungs-Commit; scheitert sie, steht die Buchung trotzdem. Rechnungsnummer wird sofort committet und nie neu
  vergeben (`rechnung_nr_vergeben`, Zählerzeile FOR UPDATE). Nach 3 Fehlschlägen eine Mail + „Steht an“. Das
  Nutzerkonto wird als Nacharbeit angelegt (`register_nutzer_core` committet selbst!).
- **Freigabe aus (Auflage):** `sporist_buchen` wirft selbst `PlatzFehler('gesperrt')` (einzige verbindliche Stelle,
  auch für Klärung als Sporist), `rechnung_nr_vergeben` wirft `RechnungGesperrt`; offene Rechnungs-/Sporist-Mail-
  Nacharbeit bleibt dann `offen` mit `FREIGABE_WARTET`, zählt nicht als Fehlversuch, keine Mail.
- **Fremdwährung ohne EUR-Betrag (Auflage):** `B.unbewertete_eingaenge/unbewertet_je_konto` (Geld da, Betrag
  unbekannt, nicht „wartet“). `gegenueberstellung`: `stimmt` nur, wenn rechnerisch gleich **und** nichts unbewertet
  (`rechnerisch_gleich`, `unbewertet` extra); Übersicht markiert Konto + „Frei verfügbar“ als unvollständig, Prüfung
  zeigt ⚠ „nicht belastbar“ statt ✓.
- **Täglich** `flask finanzen-taeglich` (in `deploy/aufbewahrung.sh`): nachbuchen (liegengebliebene Eingänge +
  Nacharbeit), Prüfung → `fin_prueflauf` (Server-Ampel `check_finanzen`: rot bei Fehler oder Lauf älter als 50 h),
  Kettenanker (letzte Nummer + Prüfsumme) täglich speichern, alle 7 Tage per Mail an Robby.
- **Prüfung** zusätzlich: Kette passt zu Ankern, Rechnungsnummern lückenlos, jede Sporist-Zahlung genau eine
  Einnahme (Integrität); Eingänge verbucht + geklärt, Nacharbeit erledigt, Gebühren gebucht (Vollständigkeit).
- **Sperr-Reihenfolge:** Zahlungseingang → sporist_kontingent (aufsteigend) → Rechtsträger. Grunddaten-Anlage
  (`rt_sicherstellen`) fängt den gleichzeitigen ersten Insert per Savepoint ab.
- **Tests:** `tests/test_buchhaltung_b2.py` (25, beide DBs), `tests/test_b2_freigabe_auflagen.py` (16, Robbys vier
  Auflagen), `tests/test_zahlungseingang_parallel_pg.py` (6, nur PG; `…umsatzgrenze_isoliert…`: Verlängerung ab 01.01.
  + neue Anfrage = verschiedene Laufzeitjahre, nur der Umsatz verbindet; Lesen des Umsatzes künstlich verzögert,
  ohne `sporist_kontingent`-Sperre werden sonst beide Umsatz).
  Gegenprobe ohne Zeilensperren: 3 von 5 rot, die anderen 2 fängt UNIQUE ab. Paralleltests müssen Grunddaten +
  `sporist_kontingent`-Zeile **vorher** anlegen, sonst serialisiert deren gleichzeitige Anlage (UNIQUE-Wartezeit) und
  die Gegenprobe bleibt grün.
  Bericht + Bilder: Kontrollzentrum `Buchhaltung/Stufe_B2_Pruefung/`. Vorschau: launch.json `stufe-b2-vorschau`.
- **Verhaltensänderung ggü. Stufe A:** Solange `zahlungen_freigegeben` aus ist, wird jede PayPal-Zahlung als
  ungeklärter Eingang gebucht (vorher: Mail „Zahlung ohne Freigabe“ und nichts gebucht).
- Fallen: Felder wie `beschreibung` vor dem Festschreiben setzen (Trigger + Prüfsumme); Zeiten in der Oberfläche
  immer über `Z.berlin_zeit`.

## Offen
- B3 (Kontenabgleich, Jahresübersicht/-abschluss, Exporte, Verfahrensdoku) beginnt erst Sa 05.12.2026 ab 15:01.
- Staging hat kein `PAYPAL_EMAIL` → IPNs dort werden seit B2 mit 503 abgewiesen (gewollt). Für Sandbox-Tests auf
  Staging die Sandbox-Händleradresse in `/home/omn/app-staging/.env` eintragen (Robby, Secrets nie durch den Chat).
- Freiwillige Zuwendungen (Mycelists) kommen **nur über PayPal** (Robby, 03.12.2026) – keine Überweisung, kein
  Bargeld. Für B1: Zuwendungen als eigene Einnahmeart aus PayPal-Eingängen, getrennt von Sporist-Beiträgen
  (keine Rechnung, kein Platz, kein Gegenwert).
