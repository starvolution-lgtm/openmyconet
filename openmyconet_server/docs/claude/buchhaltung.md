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

## Stufe B3a (freigegeben + live 05.12.2026, Commit a557e02; Bericht `Buchhaltung/Stufe_B3a_Pruefung/`)
B3 ist zweigeteilt (Robby 05.12.): **B3a** = Kontenabgleich (V2.8), Jahresübersicht (B9), Jahresabschluss +
Übertrag (B7); **B3b** = Exporte (CSV/ZIP/internes PDF), Verfahrensdoku (B11), Wiederherstellungstest.
- **Kontenabgleich** `omn/kontenabgleich.py`, Tabelle `fin_abgleich` (nie UPDATE/DELETE, Trigger
  `abgleich_schutz`). Bank/PayPal: Auszug Pflicht (Beleg `kontoauszug`, `beleg.abgleich_id`, `buchung_id` NULL);
  Bargeld: Zählung, Zettel freiwillig. Differenz wird gespeichert, nicht abgewiesen. `gueltig(a)` rechnet neu:
  später erfasste Buchung vor dem Stichtag → „passt nicht mehr“. Konto mit Fremdwährung ohne EUR-Betrag → kein
  Abgleich. Fällig nach 45 Tagen (`TAGE_HINWEIS`); ein Konto mit Bestand, aber ohne Buchungen, ab Jahresbeginn.
  **Ein Abgleich bestätigt genau die Buchungen, die beim Speichern festgeschrieben waren** (`kette_bis` = höchste
  `kette_nr`, Speichern unter `B._sperren`): kommt danach eine Bewegung bis zum Stichtag dazu, ist er ungültig,
  auch wenn der Endbetrag gleich bleibt (`nachtraegliche`, Grund in `ungueltig_grund`). Ausnahme: reine
  Berichtigung (Storno + berichtigte Buchung desselben Originals, Summe 0, gleiches Datum, gemeinsam festgeschrieben).
- **Jahresabschluss** `omn/jahresabschluss.py`, Tabelle `fin_jahresabschluss` (UNIQUE rt+jahr, Trigger
  `jahresabschluss_schutz`, Prüfsumme + JSON-Kennzahlen). Voraussetzungen: Jahr vorbei, Vorjahre zu, kein Entwurf
  mit Zahlungsdatum ≤ 31.12., Prüfung ohne Fehler, jedes Projektkonto (aktiv **oder** mit Bestand **oder** mit
  Buchungen, `abzugleichende_konten`) zum 31.12. abgestimmt, `zahlungen_erledigt` (sperrt: ungeklärte Eingänge bis
  31.12., Fremdwährung ohne EUR, unverarbeitete/fehlerhafte Zahlungseingänge, offene/gescheiterte Rechnungs-
  Nacharbeit, offene Berichtigung; nur Hinweis: PayPal „wartet“); fehlende Belege = Hinweis per Häkchen `kenntnis`, Bestätigung = Jahreszahl tippen. `abschliessen` nimmt **zuerst**
  `B._sperren(rt)` (dieselbe Sperre wie Festschreiben/Storno), prüft dann neu. Kein Zurücknehmen.
- **Nach dem Abschluss:** `B.pruefen` lehnt Zahlungsdatum in abgeschlossenen Jahren ab. Korrekturen + verspätete
  Eingänge: `zahlungsdatum` = Buchungs-/Korrekturdatum heute (bestimmt das Jahr), **`tatsaechlich_am`** = echtes
  Zahlungsdatum, **`betrifft_jahr`** = Ursprungsjahr (beide in der Prüfsumme, nur wenn gesetzt → alte Prüfsummen
  bleiben gültig). `nach_abschluss_buchen` (Storno + Berichtigung, nach der Sperre), `folge_daten` (Klärungen,
  Gebühr, ungeklärt; Klärung erbt vom Eingang). Automatische Eingänge mit altem Datum → **ungeklärt**, nie
  automatisch Umsatz; „Überweisung eingegangen“ mit altem Datum → `EingangFehler`. Jahresübersicht 2027 zeigt sie
  in „Korrekturen und verspätete Eingänge“. Steuerliche Jahreszuordnung offen (Steuerberater, kein Rat).
  `stornierte_ids(rt, bis)` ist stichtagsgebunden. Übertrag A aus dem gespeicherten Abschluss (`uebertrag_fest`).
- **Bestätigte Zahlung** (`K.bestaetigt_durch`: gültiger Abgleich mit Stichtag ≥ Zahlungsdatum und `kette_bis` ≥
  `kette_nr`): „Nur stornieren“ abgelehnt (würde Geldfluss vortäuschen); Berichtigung nur `saldoneutral` (Betrag,
  Konto, Gegenkonto, Zahlungsdatum gleich); echtes Rückgeld = eigene **Rückerstattung** mit echtem Datum. Formular
  „korrigieren“ zeigt die drei Wege.
- **Abgeschlossenes Jahr = eingefroren:** `jahresuebersicht` baut es aus `kennzahlen` (inkl. `anzeige` = Namen von
  Kategorien/Bereichen/Konten zum Abschluss) über `_aus_abschluss`, plus `reproduziert` (Buchungen ergeben heute
  dasselbe). **B3b-Exporte/PDFs eines abgeschlossenen Jahres müssen denselben Schnappschuss nutzen.**
- **Ungültigerklärung eines Abgleichs** (Nachtrag 2):
  - eigene Tabelle `fin_abgleich_widerruf` (UNIQUE je Abgleich, Trigger `abgleich_widerruf_schutz`, timestamptz);
    `K.ungueltig_erklaeren` läuft unter `B._sperren`;
  - nur `abgestimmt`; Grund ≥ `GRUND_MIN` (10) Zeichen; Nachweis freiwillig (Beleg `sonstiges` mit `abgleich_id`,
    nicht in `K.belege`); im abgeschlossenen Jahr Jahreszahl tippen, dann wird `abschluss_jahr` gesetzt;
  - `fin_abgleich` bleibt unverändert, `gueltig` → False;
  - der Abschluss bleibt Byte-gleich (kein Fehler in `J.pruefen`);
  - sichtbar in der Jahresübersicht (`widerrufen`), auf Abgleich-Seite und -Liste und in „Steht an“
    (`widerrufen_nach_abschluss`), bis das Konto einen gültigen Abgleich mit Stichtag ≥ dem widerrufenen hat;
  - Route POST `/admin/buchhaltung/abgleich/<id>/ungueltig`, Audit `abgleich_ungueltig`.
- **Prüfung:** `J.pruefen` = Prüfsumme + Neuberechnung == gespeichert; Integritätspunkt „Jahresabschlüsse
  unverändert“. Schutz-Trigger jetzt **6** (`buchhaltung_schutz.TRIGGER`), SQLite: DROP+CREATE, nach jedem
  batch-Umbau `schutz_anlegen` (Migration `d7e3a5b2c8f4`).
- Offene Steuerfrage (kein Rat): Jahreszuordnung von Korrekturen/verspäteten Eingängen zu abgeschlossenen Jahren
  (gebucht im laufenden Jahr, Ursprung dokumentiert) → Steuerberater.
- Tests:
  - `test_buchhaltung_b3a.py` (32, beide DBs);
  - `test_jahresabschluss_parallel_pg.py` (3, nur PG);
  - `test_kontenabgleich_parallel_pg.py` (2, nur PG): Abgleich speichern ∥ rückdatiertes saldoneutrales Paar
    festschreiben, beide Reihenfolgen; ohne Sperre rot an `kette_bis`.
- **Verbindlich für B3b (Robby 05.12.):**
  - Exporte/PDFs abgeschlossener Jahre aus dem eingefrorenen Stand;
  - tatsächliches Zahlungsdatum, Buchungsdatum und Ursprungsjahr als getrennte Spalten;
  - die steuerliche Jahreszuordnung von Korrekturen bleibt offen;
  - die produktive Zahlungs-/Rechnungsfreigabe bleibt aus.
  Vorschau: launch.json `stufe-b3a-vorschau` (Port 5103, Uhr 15.01.2027).
- `flask finanzen-taeglich` schreibt „Finanzen: übersprungen – …“, wenn nichts eingerichtet ist.

## Stufe B3b (live 05.12.2026, 2e20fb3; betrieblich abgenommen 06.12.2026 – erster Prod-Restore-Test omn-2026-12-06_0320 ok, Stand ohne Finanzdaten; Bericht `Buchhaltung/Stufe_B3b_Pruefung/`)
- **Exporte** `omn/finanz_export.py`: `stand(rt, jahr)` sammelt alles; Arten in `ARTEN` (buchungen/belege/
  kontenabgleiche/uebersicht.csv, bericht.pdf, paket.zip). Route `GET /admin/buchhaltung/jahr/<jahr>/export/<art>`
  (nur Superadmin, Audit `finanz_export`, `no-store`). Kasten „Exporte“ auf der Jahresübersicht.
- **Abgeschlossenes Jahr = eingefroren:** Übersicht über `J.jahresuebersicht` (→ `_aus_abschluss`), Einzelbuchungen
  `kette_nr <= kennzahlen.meta.kette_nr`, Kontonamen aus `kontostaende`, Bereichsnamen aus `anzeige.bereich_name`.
  Spätere Korrekturen (`betrifft_jahr == jahr`, Datum danach) getrennt am Ende mit Hinweis, nicht in den Zahlen.
  **Nie aus heutigen Buchungen/Namen neu rechnen.** Offenes Jahr: `_vorlaeufig`, Entwürfe nur gelistet.
- Drei Daten als eigene Spalten (Buchungsdatum / Tatsächliches Zahlungsdatum / Betrifft Jahr); steuerliche
  Zuordnung bleibt offen (`STEUER_HINWEIS`). Widerrufene Abgleiche: eigene Spalten, Abgleich + Widerruf bleiben.
- CSV: `;`, UTF-8-BOM, deutsche Dezimalzahl, Formelschutz (`'` vor `= + - @`). ZIP: Beleg nur bei passendem SHA-256,
  `pruefsummen.sha256`, `lies_mich.txt`, Bericht + Verfahrensdoku. PDF über fpdf2 (Kernschrift, nur Latin-1 →
  `pdf_text`).
- **Verfahrensdoku (B11):** `omn/daten/verfahrensdokumentation.md` (Quelle, Änderungshistorie in Abschnitt 11
  pflegen!), PDF `omn/verfahrensdoku.py`, Route `/admin/buchhaltung/verfahrensdokumentation.pdf`. Kopie im
  Kontrollzentrum `Buchhaltung/Verfahrensdokumentation.md/.pdf` bei Änderungen mitziehen.
- **Wiederherstellungstest:** `omn/finanz_wiederherstellung.py` (`kennzahlen`, `pruefen`, `letztes_ergebnis`),
  `flask finanzen-kennzahlen DATEI`, Werkzeug `tools/buchhaltung_wiederherstellen_pruefen.py` (setzt
  `DATABASE_URL` vor dem Import), eingebunden in `backup_storagebox.sh` + `restore_check_storagebox.sh` (Schritt 5),
  Ergebnis `instance/finanzen_wiederherstellung.json`, Ampel `check_finanzen_wiederherstellung` (9 Tage). Details
  `deploy/BACKUP.md`.
- **Auflagen zur Freigabe (05.12.2026):**
  - einheitlicher Sicherungsstand: `kennzahlen_schreiben` liest auf PG in EINER Transaktion `REPEATABLE READ`,
    `READ ONLY`. Begründung im Modul-Docstring von `finanz_wiederherstellung.py`: Reihenfolge, Kettensperre,
    Datei vor Zeile. Einzige Lücke: Beleg mit abgelaufener Frist zwischen Dump und borg gelöscht → Hinweis;
  - Ampel: noch kein Ergebnis → auf Prod **gelb** `warnung` „Erstprüfung ausstehend“ (einziger Check mit
    `warnung`; lokal/Staging keine Kachel). `ampel_kurz` zählt `warnung`, MCC-Start zeigt gelb;
  - CSV: Formelschutz nur auf `text`-Spalten, Beträge/Daten/Nummern (`roh`) bleiben unverändert, auch negative;
  - `/admin` hängt zusätzlich am Client-Zertifikat (nginx `omn_admin_mtls.conf`, geprüft 05.12.) → in der
    Verfahrensdoku Abschnitt 9.
- Tests `test_buchhaltung_b3b.py` (20; Werkzeug-Ende-zu-Ende nur SQLite, Schnappschuss-Test nur PG).
  Gegenproben G1–G18 im Bericht. Vorschau: launch.json
  `stufe-b3b-vorschau` (Port 5104, Uhr 20.01.2027).

## Eigenleistungsdokumentation Stufe EL1a (freigegeben 06.12.2026, Bericht `Buchhaltung/Arbeitsleistung/Stufe_EL1a_Pruefung/`)
Kalkulatorisch, **nie** in `buchung`/Finanzzahlen; Wortwahl „Dokumentation der Eigenleistung“, nie Anspruch/Forderung.
- Code: `omn/eigenleistung.py` (Logik), `omn/eigenleistung_schutz.py` (Trigger, wie `buchhaltung_schutz`, ueber den
  after_create-Listener in `models.py`), `omn/admin/eigenleistung.py` (`/admin/eigenleistung`, eigener Menüpunkt,
  nur Superadmin), Templates `eigenleistung_*`. Migration `ef7a0b27a2b0` (idempotent wegen Legacy-Adoption).
- Tabellen `el_rahmen` (Projektbeginn, ohne Vorgabewert), `el_person` (intern = Robby automatisch, Dritte beim
  Erfassen, Veröffentlichung Standard nein), `el_taetigkeitsart` + `_version` (Änderung = neue Version),
  `el_eintrag`, `el_nachweis`, `el_stufe_vorgang`. Zeitpunkte timestamptz.
- Festschreiben: `EL-JJJJ-NNNN` lückenlos je Jahr, **eigene** Prüfsummen-Kette (`kette_nr`, getrennt von der
  Buchungskette), Trigger auf Eintrag/Nachweis (fest), Taetigkeitsart-Version + Stufen-Vorgang (nie änderbar). Sperre
  per `B._sperren(rt)` (gleiche Sperre wie Finanzen). Jahresteile nach Kalendertagen, Rest an den letzten Teil.
  Nachgereichte Nachweise gehen nicht in die Prüfsumme ein.
  Trotzdem gesperrt (Trigger): Ändern/Löschen/Umhängen nachgereichter Nachweise, Einfügen an festen Eintrag nur mit
  `nachgereicht = wahr` (`el_nachweis_nachtrag_schutz`), Stufen-Vorgänge nur anhängen.
- Dritte: neuer Name legt **immer** eine neue Person an (nie Zusammenführung nach Namen, Robby 06.12.); Auswahl zeigt
  Gleichnamige mit Nr. + Anlagedatum. Mit Uhrzeiten: Dauer ≤ Spanne, kürzer (Pausen) erlaubt.
- Doppelzählung (Spez. 4.4/16.2): Sperre (gleicher Eintrag, Uhrzeit-Überschneidung, > 24 h tagesgenau), Rückfrage mit
  Pflicht-Begründung (gleicher Nachweis, grob/fein), Hinweis (Grenzen `el_grenze_*` in Einstellungen). Rechnerische
  Verteilung von Woche/Monat ist **nie** eine Sperre.
- Minuten: Viertelstunden als Eingabehilfe; minutengenau (z. B. 1:07) nur bei „zeitlich dokumentiert“ (Robby 06.12.).
- Auswertungen trennen immer eigene Arbeitsleistung / eigene KI-unterstützte / Beiträge Dritter; Dritte erhöhen die
  Eigenleistung nie, KI-Ausführungszeiten sind keine Arbeitszeit (Robby 06.12., gilt auch für EL1b und Exporte).
- Korrektur nur Storno/Berichtigung mit Grund (Berichtigung storniert in derselben Transaktion).
- Tests `test_eigenleistung_el1a.py` (40), `test_eigenleistung_parallel_pg.py` (5, nur PG). Gegenproben G01–G25 im
  Bericht. Vorschau: launch.json `stufe-el1a-vorschau` (5105) / `-leer` (5106).

## Eigenleistung Stufe EL1b (freigegeben 06.12.2026 – damit EL1 komplett; Bericht `Arbeitsleistung/Stufe_EL1b_Pruefung/`)
- Code: `omn/eigenleistung_bewertung.py` (Sätze, BW-n, Wert, Auswertungen), `omn/admin/eigenleistung_bewertung.py`
  (`/admin/eigenleistung/bewertung`, `/stundensatz` POST, `/bewertung/neu` POST, `/bewertung/vergleich`, `/jahr[/<j>]`,
  `/seit-projektbeginn`; `?bw=n` wählt eine frühere BW). Migration `a4c81e5f2d93` (idempotent).
- `el_stundensatz` (Satzversion: gültig ab, Cent/h, Begründung, optional je Tätigkeitsart) und `el_bewertung`
  (BW-n: Schnappschuss **aller** Satzversionen als JSON, Grund, eigene Prüfsummen-Kette über `nr`) – beide per Trigger
  nie änderbar. Kein Vorgabewert. Neue Satzversion wirkt erst mit neuer BW; unveränderte BW wird abgelehnt.
  BW-Anlage sperrt den Rechtsträger (`B._sperren`).
- Wert = Eintrag × BW-n, **nie gespeichert**. Nur eigene + KI-unterstützte Arbeitszeit; Beiträge Dritter nie
  bewertet. Stichtag = erster Tag des Eintrags bzw. Jahresteils (keine Aufteilung bei Satzwechsel); Satz je
  Tätigkeitsart vor einheitlichem; Cent je Eintrag/Teil kaufmännisch gerundet.
- Monatsverlauf: „im Monat erfasst“ (ganzer Eintrag in einem Monat) und „rechnerisch angenommen“ (über Monate, nach
  Kalendertagen; Jahresteile zählen als rechnerisch) – nie zusammengezählt.
- Finanz-Jahresübersicht: nachrichtlicher Kasten `#el-nachrichtlich` **unter** der Gegenüberstellung (nur wenn
  `el_rahmen` existiert); C2 heißt auf der Oberfläche „(private Geldleistung)“ – die Exporte behalten den alten Text.
- Pflichttest `test_pflicht_viel_eigenleistung_finanzen_byte_gleich`: ~270 Einträge + 3 BW → Kennzahlen,
  Gegenüberstellungen, Exporte, Kette, A–E-Tabelle und jede Nicht-`el_`-Tabelle byte-gleich.
- Tests `test_eigenleistung_el1b.py` (15) + `test_parallel_bewertungsversionen_lueckenlos` (PG). Gegenproben H01–H19.
  Vorschau: launch.json `stufe-el1b-vorschau` (5107) / `-ohne-bw` (5108).

## Eigenleistung Stufe EL2a (freigegeben + live 06.12.2026, Commit d341062 + 7028f21, inkl. der 5 Festlegungen aus Bericht 1b; Plan `Arbeitsleistung/EL2_Umsetzungsplan.md`, Bericht `Arbeitsleistung/Stufe_EL2a_Pruefung/`)
- Code: `omn/eigenleistung_ergebnisse.py` (Logik), `omn/admin/eigenleistung_ergebnisse.py` (Reiter „Ergebnisse“:
  `/admin/eigenleistung/ergebnisse`, `/ergebnisse/neu`, `/ergebnis/<id>` + `/bearbeiten`, `/loeschen`, `/festschreiben`,
  `/fundstelle`, `/fundstelle/<id>/entfernen|zurueckziehen`, `/lizenz`, `/stufe`, `/schutzrecht`, `/korrigieren`).
  Migration `c7d2e9a4b1f6` (idempotent, Trigger über `eigenleistung_schutz.schutz_anlegen`).
- Tabellen: `el_ergebnis` (ER-JJJJ-NNNN, Jahr = **Datum des Ergebnisses**, lückenlos je Jahr; Typ, Version, Vorgänger
  (Versionskette, Verzweigung erlaubt), Lizenz SPDX/keine/offen/andere, Stufe, Schutzrecht-Angaben), `el_fundstelle`
  (commit/tag/release/doi/link/datei ≤ 20 MB gespeichert unter `instance/eigenleistung/<kurz>/ergebnisse/<sha>.<ext>`,
  0444; datei_extern = nur Name + SHA-256; ZIP erlaubt), `el_ergebnis_vorgang` (datierte Änderungen mit `gueltig_ab`
  + Grund: lizenz, stufe, sr_*, fundstelle_hinzu/_zurueck, storniert), `el_ergebnis_kette` (eigene SHA-256-Kette über
  **jedes** Ereignis), `el_verknuepfung` + `el_verknuepfung_widerruf` (Logik EL2b, s. u.). Alle per
  Trigger nach dem Festschreiben unveränderbar; Fundstelle an festes Ergebnis nur als Nachtrag mit Vorgang.
- `stand(er, stichtag, erfasst_bis, bis_glied)` rekonstruiert die Angaben zu jedem Zeitpunkt (Anfangswerte +
  Vorgänge nach `gueltig_ab`, dann Anlage); `bis_glied` exakt je Kettenglied (Grundlage Jahresstände EL3).
- Korrektur: Storno = Vorgang `storniert` (keine eigene Nummer); Berichtigung = neues Ergebnis (`ersetzt_id`) mit dem
  **heutigen** Stand als Anfangswerten, Storno des alten in derselben Transaktion beim Festschreiben. Storniertes
  Ergebnis: keine weiteren Vorgänge, nicht als Vorgänger wählbar. Ergebnisse vor Projektbeginn erlaubt (Hinweis).
- Jedes Ändern sperrt den Rechtsträger (`B._sperren`) und prüft danach Storno erneut. Prüfung: Abschnitt
  „Ergebnisse und Schutzrechte“ (Kette, Nummern, Versionsketten kreisfrei, Angaben stimmig, Dateien + SHA-256,
  Hinweise, alte Entwürfe). Nur Tatsachen – keine Fristen, keine Rechtsbewertung.
- Tests `test_eigenleistung_el2a.py` (23, inkl. Pflichttest: Finanzen **und** alle EL1-Daten byte-gleich) +
  2 PG-Paralleltests. Gegenproben G01–G24. Vorschau: launch.json `stufe-el2a-vorschau` (5109).
- PG-Falle: Entwurf löschen braucht `flush()` nach dem Löschen der Fundstellen, sonst FK-Fehler (SQLite merkt es nicht).

## Eigenleistung Stufe EL2b (freigegeben 06.12.2026 nach zwei Anpassungen, live 06.12.2026 (4fb70d7, Staging + Prod lesend geprüft); Plan `Arbeitsleistung/EL2b_Umsetzungsplan.md`, Bericht `Arbeitsleistung/Stufe_EL2b_Pruefung/`)
- Code: `omn/eigenleistung_verknuepfung.py` (Logik, Modul `VK`), `omn/admin/eigenleistung_verknuepfung.py` (nur POST:
  `/admin/eigenleistung/<id>/verknuepfen`, `/admin/eigenleistung/ergebnis/<id>/verknuepfen` (Eintrag per Nummer),
  `/admin/eigenleistung/<id>/verknuepfung/<ergebnis_id>/widerrufen`), Template `_eigenleistung_ergebnis_auswertung.html`.
  Migration `e3b5d8f0a2c4` (idempotent): `el_verknuepfung.herkunft` (erfassung | nachtraeglich | uebernahme) +
  `uebernommen_von_id`, neue Tabelle `el_vormerkung` (Entwurf → Ergebnis; Trigger `el_vormerkung_schutz`: nur an
  Entwürfen).
- Vormerken nur im Einzelformular (Abschnitt 6) und nachträglich; Sammelerfassung erst bei Bedarf. Beim
  Festschreiben wird jede Vormerkung zur Verknüpfung (je Jahresteil eine Zeile, je Zeile ein Glied der
  Ergebnis-Kette), danach entfällt die Vormerkung. Verknüpfen/Widerrufen immer für **alle** Jahresteile, Grund Pflicht,
  sperrt den Rechtsträger.
- Berichtigung eines **Eintrags**: aktive Verknüpfungen des Originals werden übernommen – in der Festschreib-Vorschau
  ausdrücklich gezeigt, vorausgewählt, abwählbar (`uebernahme` / `uebernahme_angeboten`, Schlüssel
  `<entwurf_id>:<ergebnis_id>`). Berichtigung eines **Ergebnisses**: Übertragung = neue Verknüpfung + Widerruf der
  alten mit Verweis, in derselben Transaktion, vorausgewählt/abwählbar (`uebertragen`, Schlüssel Wurzel-ID).
  **Storno widerruft nie still**: Verknüpfung bleibt stehen, Zustand „Eintrag storniert“ bzw. „Ergebnis storniert“.
- Gesamtzahlen kommen weiter **nur** aus EL1 (`EL.aktive`/`summen`/`bewertung_summe`); Zahlen je Ergebnis sind
  Sichten (Eintrag zählt bei jedem Ergebnis voll) und werden nie über Ergebnisse addiert. Jahresübersicht „nach
  Ergebnis“ ohne Summenzeile; „mit Ergebnis“ (jeder Eintrag einmal) + „ohne Ergebnis“ = Jahreszahl (auch Prüfpunkt).
- Historischer Stand (`?stand=JJJJ-MM-TT&bw=n` auf der Ergebnis-Seite): **ein** Zeitpunkt für
  Einträge, Storni, Verknüpfungen, Widerrufe und Angaben des Ergebnisses; BW immer ausdrücklich genannt (ohne Wahl:
  die zum Stichtag geltende; später angelegte BW erlaubt, mit Hinweis „nachträgliche Bewertung“). Unbekannter Umfang
  wird als „Umfang unbekannt“ ausgewiesen (gezählt je **Eintrag**, nicht je Jahresteil), nie als 0 h; Beiträge
  Dritter getrennt, nie bewertet. Beteiligte: Spalten „Einträge“ und „Jahresteile“ getrennt (Robby 06.12.2026).
- **„Stand am“ = Tagesende Europe/Berlin (Robby 06.12.2026, gilt auch für EL3):** `VK.stichtag_grenze(tag)` =
  Beginn des nächsten lokalen Kalendertags (zoneinfo, Sommer-/Winterzeit + Jahreswechsel), als UTC; **exklusive**
  Obergrenze, alle Vergleiche `zeitstempel < grenze` (`VK._vor`, `ER.stand(..., erfasst_vor=grenze)`). Gespeichert
  wird weiter UTC. Nie `<=` auf das Tagesende, nie Mitternacht UTC.
- Prüfung Teil 2 (im Abschnitt „Ergebnisse und Schutzrechte“): Paare fest ↔ fest, höchstens eine aktive Verknüpfung
  je Paar, Jahresteile gemeinsam, Übernahmen/Übertragungen nachvollziehbar, keine Vormerkung an festen Einträgen,
  mit + ohne = gesamt, Hinweise (Verknüpfung am stornierten Ergebnis). `kette_pruefen` zählt je Verknüpfung und
  Widerruf genau ein Glied.
- Tests `test_eigenleistung_el2b.py` (25, inkl. Pflichttest Mehrfachverknüpfungen → Finanzen, EL1-Tabellen, BW-
  und Jahreszahlen byte-gleich) + 3 PG-Paralleltests (prüfen auch: saubere Ablehnung statt DB-Fehler). Gegenproben
  G01–G30. Vorschau: launch.json `stufe-el2b-vorschau` (5110).

## Eigenleistung Stufe EL3a (freigegeben + live 07.12.2026, 3f7bc57; Plan `Arbeitsleistung/EL3_Umsetzungsplan.md`, Bericht `Arbeitsleistung/Stufe_EL3a_Pruefung/`)
- Code: `omn/eigenleistung_jahresstand.py` (Modul `JS`), `omn/eigenleistung_anker.py` (`EA`),
  `omn/eigenleistung_wiederherstellung.py` (`EW`), `omn/anker_ausgabe.py` (`flask anker-ausgeben`),
  Admin `omn/admin/eigenleistung_jahresstand.py` (`/admin/eigenleistung/jahresstaende`,
  `/jahresstand/<jahr>/vorschau`, POST `/jahresstand/<jahr>/einfrieren`, `/jahresstand/<id>`). Migration
  `f1c6a9d3e7b2` (idempotent): `el_jahresstand`, `el_anker`, `el_anker_versand` – alle drei mit
  Nie-UPDATE/DELETE-Trigger (`el_*_schutz`, zusammen 18 el-Trigger). Neue Tabellen → `timestamptz`.
- **Jahresstand** = Schnappschuss (kanonisches JSON, `sort_keys`) aus `daten` (rekonstruierbar: Einträge mit Stufe
  und Nachweisen *damals*, Kennzahlen, Ergebnisse zum 31.12. wie bis Glied y bekannt, Verknüpfungen, BW) und
  `anzeige` (Namen von Bereichen/Personen zum Zeitpunkt). Ein Zeitpunkt = Kettenpositionen (`eintrag_kette_bis`,
  `ergebnis_kette_bis`, `bw_nr`, `nachweis_bis`, `stufe_bis`), alles unter der Rechtsträger-Sperre gelesen.
  Stand 1 erst ab 01.01. des Folgejahres (`EL.heute()` = Berlin), Folgestand nur mit Grund (≥ 5 Zeichen) und nur,
  wenn sich etwas geändert hat; `veraenderung` gespeichert (hinzu/weg je Erfassungsart, umgestuft, nachgereicht,
  Verknüpfungen, Ergebnisse, BW, Wert). Eigene Kette (`kette_nr` über alle Jahre, `pruefsumme` über Vorgänger).
- Prüfung: `JS.kette_pruefen` (SHA des Schnappschusses + Kette) **und** `JS.rekonstruktion_pruefen` (jeder Stand
  wird aus den unveränderbaren Vorgängen bis zu seinen Positionen neu gebaut und muss byte-gleich sein – erkennt
  auch einen konsistent neu gerechneten, gefälschten Stand).
- **Kettenanker** täglich in `taeglich()` (Schritt `el_anker`, Fehler dort stoppt die Finanzen nicht), einer je
  Kalendertag (Berlin), sobald es Daten gibt: Ende der vier Ketten (Einträge, Ergebnis-Kette, BW, Jahresstände) + je eine Listen-Prüfsumme
  über **nachgereichte Nachweise** (inkl. Zuordnung zum Eintrag) und **Stufen-Vorgänge**, begrenzt per ID.
  Nachreichen und Umstufen sperren deshalb jetzt den Rechtsträger (`EL._listen_sperre`). Wochenmail: **eine** Mail
  „Kettenanker Finanzverwaltung + Eigenleistung“, Takt nach dem letzten Versand beider Bereiche; Versand in
  `el_anker_versand` (der Anker selbst bleibt unveränderbar).
- **Restore-Check**: Kennzahl-Datei hat Abschnitt `eigenleistung` (Positionen, Jahresstände, zuletzt versandter Anker,
  SHA-256 aller Nachweis- und Fundstellendateien; `datei_extern` nur gezählt). `pruefen(..., el_wurzel=…)`:
  Präfix-Vergleich, alle Ketten + Rekonstruktion + Anker, jede Datei der wiederhergestellten Kopie (Vorhandensein +
  SHA-256). `restore_check_storagebox.sh` gibt `--eigenleistung <Archiv>/home/omn/app/instance/eigenleistung` mit.
  Fehler stehen mit Präfix „Eigenleistung:“ in `finanzen_wiederherstellung.json`; Prüfseite der Eigenleistung zeigt
  sie in der Gruppe „Jahresstände und Kettenanker“.
- **Nachtrag nach Robbys Durchsicht (07.12.2026, Punkte 1–6)**:
  - **Zwischenstände** (`art='zwischenstand'`, Spalten `art` + `stichtag`, UNIQUE `(rt, jahr, art, nr)`): nur im
    laufenden Jahr (`JS.zwischenstand_moeglich`), Stichtag = Tag des Einfrierens (Berlin), eigene Nummern + eigene
    Vorgänger-Kette je Jahr, Anlass freiwillig, inhaltsgleich zum letzten Zwischenstand → abgelehnt. Nie Vorgänger
    eines Jahresstands, nie in `letzter_stand`/`hinweise`/„Neuester Jahresstand“ (keine Doppelzählung).
    `JS.stand_text` → „2026 · Zwischenstand 1 (Stand TT.MM.JJJJ)“, Schlüssel der Kennzahl-Datei `2026/Z1`.
    Admin: `/jahresstand/<jahr>/vorschau?art=zwischenstand`, POST-Feld `art`. Art + Stichtag in Prüfsumme und `daten`.
  - **Später entstandene Ergebnisse** (`er.datum > stichtag`, jahresübergreifend verknüpft): `nach_stichtag: True`,
    Angaben zum Entstehungstag (`angaben_zum`), Anzeige „◇ entstanden am … – nach dem Stichtag“. `angaben_zum` ist
    sonst `None` (nie den Stichtag wiederholen – sonst wären Zwischenstände verschiedener Tage nie inhaltsgleich).
  - **Ohne Bewertungsversion einfrieren** ausdrücklich erlaubt; Bewertung später per Folgestand (`bw: [None, n]`).
  - **Namen** von Personen/Bereichen nur in `anzeige`, nie in `daten` → Umbenennung stört keine Rekonstruktion
    (Test `test_punkt4_…`). Es gibt derzeit keine Umbenennen-Funktion; der Test ändert die Namen direkt.
  - **Anker-Prüfpunkte** getrennt: „Interne Prüfung“ (ohne Anker gelb, nie grün) und „Externe Verankerung“ (ohne
    versandten Anker „Erstverankerung ausstehend“, älter als 8 Tage gelb). Ein Anker je Tag, auch ohne Änderung.
  - **„im Wiederherstellungstest geprüft“** nur, wenn ID **und** SHA-256 der Datei im `geprueft`-Abschnitt des
    letzten Restore-Ergebnisses stehen (`EW.gepruefte_dateien`, `EW.ist_geprueft`); sonst „noch nicht geprüft“.
- **MCC**: `deploy/mcc_lage.sh` → Zeile `anker=` (JSON beider Bereiche + Server-Prüfung). Lokal
  `_App/anker_ablage.py`: legt neue Anker unter `03_Website_Backend/Buchhaltung/Anker/<bereich>_<kurz>.jsonl` ab (nur
  anhängen), rot bei abweichendem/fehlendem Anker, Server-Prüffehler oder unlesbarer Ablage.
- Tests `test_eigenleistung_el3a.py` (inkl. Pflichttest Finanzen + alle bisherigen el_-Tabellen byte-gleich,
  Werkzeug Ende-zu-Ende) + 4 PG-Paralleltests; `_App/tests/test_anker_ablage.py`.

## Eigenleistung Stufe EL3b (umgesetzt 07.12.2026, nach Nachbesserung 1–5 von Robby endgültig technisch freigegeben + live 07.12.2026, 304c133; Plan `Arbeitsleistung/EL3_Umsetzungsplan.md` 3.3, Bericht `Arbeitsleistung/Stufe_EL3b_Pruefung/`)
- **Jahres- und Gesamtexport** (`omn/eigenleistung_export.py`, Admin `omn/admin/eigenleistung_export.py`, Seiten
  `/admin/eigenleistung/exporte` und `/export/uebersicht?umfang=jahr|gesamt&jahr=&quelle=stand-<id>|aktuell`, POST
  `/export/erzeugen`). Jahresexport = **genau ein** eingefrorener Stand (auch Zwischenstand) oder ausdrücklich
  „aktueller Stand, noch nicht eingefroren“ (überall so beschriftet, Dateiname `…_aktuell_<tag>.zip`). Gesamtexport
  = je Jahr der neueste **Jahresstand** (nie Zwischenstand); „Gesamtsumme der eingefrorenen Jahresstände“ (nie
  „Summe seit Projektbeginn“), Änderungen seit dem letzten Stand und nicht eingefrorene Jahre als eigene Zeilen
  **außerhalb** der Gesamtsumme.
- **Summen-Modus** (`summen`, Spalte `el_mappe.summen`): **`gefiltert` = Voreinstellung** (Oberfläche + Server) –
  JEDE Summen-, Änderungs-, Aufschlüsselungs- und Ergebnis-Sicht-Zeile nur aus enthaltenen Einträgen (`alle_zeilen`
  = Summen-Basis; Änderungszeile über `_gefiltert(daten, rein)` von Stand und heutigem Bestand, d. h. ohne seit dem
  Stand neue Einträge). `vollstaendig` nur ausdrücklich (Radio) und mit `WARNUNG_VOLLSTAENDIG` (Differenzbildung) in
  Oberfläche, PDF (roter Kasten), `lies_mich`, JSON: Summen = eingefrorene Kennzahlen, Änderungen voll,
  Aufschlüsselungen über alle Einträge, Kategorien nur bei Ausgeschlossenen als Sammelzeile `NUR_AUSGESCHLOSSEN`.
  Eingefrorene Stände bleiben in beiden Fällen unverändert. Überschrift `summen_ueberschrift()` nennt eingefroren /
  nicht eingefroren und den Modus. Test: genau ein ausgeschlossener vertraulicher Eintrag (435 min) – weder seine
  Zahlen noch eine volle Summe in irgendeiner Schreibweise im gefilterten Paket.
- **Ablauf:** `grundlage()` (ein Satz Kettenpositionen, A6) → `uebersicht()` (jede Eintragsgruppe = Wurzel-Nummer mit
  Jahresteilen, jeder Nachweis, jedes Ergebnis mit Stufe damals/heute; Prüfsumme `sha`) → `auswahl()` (öffentlich
  immer; intern nur mit Haken, in der Oberfläche vorbelegt; vertraulich nur einzeln angehakt + Zweck ≥ 10 Zeichen +
  Bestätigung; Nachweis nur mit seinem Eintrag) → `inhalt()` (**die eine** gefilterte Quelle) → `paket()` (alle
  Dateien daraus, feste Namen, `pruefsummen.sha256`). `erzeugen()` baut alles neu und lehnt ab, wenn die
  Übersichts-Prüfsumme nicht mehr stimmt (Haken von „damals intern“ nehmen sonst ein inzwischen vertrauliches Stück
  mit, Gegenprobe G13). **Konsistenz:** `erzeugen()` sperrt ZUERST den Rechtsträger (`B._sperren`, dieselbe Sperre
  wie Stufenänderungen, Nachreichen, Festschreiben) – Prüfung, heutige Stufen und Datenauswahl auf einem Stand
  (PG-Paralleltest `test_eigenleistung_el3b_parallel_pg.py`, beide Reihenfolgen; Gegenprobe G25).
- **Stufe heute (A3/A10):** Nachweis = letzter Stufen-Vorgang bis `stufe_bis` der aktuellen Positionen; Eintragsgruppe
  = strengste heutige Stufe **aller** ihrer Nachweise (auch nach dem Stand nachgereichte), mindestens intern;
  Ergebnis = `ER.stand(er, stichtag=heute, bis_glied=…)['stufe']`. Schnappschüsse bleiben byte-gleich (Test).
- **Paketweit (A9):** Ausgeschlossenes nur als Platzhalter P1, P2 … mit **nur** Art, heutiger Stufe und Hinweis –
  **keine** Datei-, Inhalts- oder Ketten-Prüfsumme (erratbar), ein Platzhalter je Eintragsgruppe, **kein** Platzhalter
  für Nachweise nicht enthaltener Einträge (indirekter Verweis). Übergeordnete Prüfsummen (Kettenanker,
  Stand-Prüfsummen) bleiben. Keine Nummer, kein Name, keine Verknüpfung, keine Versionsbeziehung zu Ausgeschlossenem;
  keine DB-IDs; Grund/Veränderungsliste der Stände nie im Paket; Nachweisdateien nie im Paket (nur SHA-256 der
  enthaltenen). Personen Dritter nur mit Einwilligung namentlich. Zweck steht nur im Protokoll, nicht im Paket.
- **A5/A11/A12** im Paket: `datei_extern` = „externe Datei – nur Prüfsumme hinterlegt, Inhalt nicht geprüft“, eigene
  Zählung; Grenzen-Absatz (`EX.GRENZEN`); **drei** Prüfaussagen ausdrücklich getrennt (`EX.PRUEFAUSSAGEN`, in PDF,
  `lies_mich`, JSON): 1. Manifestprüfung (nur unverändert seit dem Manifest; jeder kann eins neu berechnen),
  2. externer Ankervergleich (nur die Ankerwerte echt), 3. kryptografischer Nachweis der Verbindung konkreter
  Exportinhalte zum Anker – in EL3b **nicht** erbracht („Ein unveränderter Anker zusammen mit einem neu berechneten
  Manifest beweist nicht die Unverändertheit der exportierten Inhalte“), kommt mit EL3c. Jahresexport: Anker des Jahres + der erste Anker mit `stand_nr ≥
  kette_nr` des Stands; Gesamtexport: alle.
- **Protokoll** `el_mappe` (Migration `a7d2e9c4b1f8`, timestamptz, Trigger `el_mappe_schutz`: nie UPDATE/DELETE;
  EL3c nutzt dieselbe Tabelle mit art 'mappe'): Auswahl, Übersicht mit Stufen, Datei-Prüfsummen, Manifest- und
  Paket-SHA, Zweck, Anzahl vertraulich/Platzhalter. Dazu Audit `eigenleistung_export`. Das Paket wird nicht gespeichert.
- Tests `test_eigenleistung_el3b.py` (35, SQLite + PG) + `test_eigenleistung_el3b_parallel_pg.py` (2, nur PG),
  Gegenproben G01–G36 im Bericht (G25 nur PG).

## Eigenleistung Stufe EL3c1 – Mappen-Wurzel (freigegeben + live 07.12.2026, 2a0c9de; Plan `Arbeitsleistung/EL3c_Umsetzungsplan.md` (freigegeben 07.12.2026, Variante A, P1–P5, Verfahren in Abschnitt 8), Bericht `Arbeitsleistung/Stufe_EL3c1_Pruefung/`)
- **Spezifikation 16.6 ersetzt** (Robby 07.12.2026): statt Vorgänger-Prüfsumme + „Nummer + Prüfsumme“ der übrigen
  Glieder (verletzte V1/V3/V4) ein **gesalzener Hash-Baum** je Rechtsträger; Wurzel in jedem neuen Anker
  (`el_anker.blatt_anzahl`, `wurzel`, `wurzel_verfahren`). Lineare Ketten bleiben unverändert.
- `omn/mappen_baum.py` = **Verfahren 1**, NUR Standardbibliothek (hashlib, json; Test erzwingt das – EL3c2 legt
  genau diesen Code in `pruefen.py`): Blatt `SHA-256(0x00‖Salz‖kanonisch({v,art,schluessel,inhalt}))`, Knoten
  `SHA-256(0x01‖l‖r)`, Baum RFC 6962 (leer = SHA-256(''), ungerade ohne Verdoppeln), Pfad RFC 6962 / Prüfung
  RFC 9162. **Nie ändern** – sonst neues Verfahren für neue Anker; Testvektoren in `test_eigenleistung_el3c1.py`.
- `omn/eigenleistung_blatt.py`: Tabelle `el_blatt` (Migration `b4e8c2f6a9d1`, Trigger `el_blatt_schutz`: nie
  UPDATE/DELETE; timestamptz), ein Blatt je unveränderlichem Baustein: `stundensatz`, `bewertung`, `eintrag`,
  `rueckfrage`, `nachweis`, `stufe`, `glied` (Ergebnis-Kette), `fundstelle`, `jahresstand`, `jahresstand_intern`
  (Reihenfolge `ARTEN` = Teil des Verfahrens). Blätter entstehen **nur** in `EA.anker_speichern` unter
  `B._sperren` (Positionen lückenlos in Commit-Reihenfolge). **Blattinhalte ohne DB-IDs** (fachliche Schlüssel
  `EL-…`, `…/N1`, `…/N1/S1`, `ER-…/F1`, `G7`, `SV-1`, `BW-1`, `2025/1`), **ohne Admin-Benutzernamen**, **ohne
  Personen-/Bereichsnamen** (EL3a Punkt 4: umbenennbar). Begründungen, jeder Nachweis/Stufen-Vorgang/jede Fundstelle
  und der interne Stand-Teil (Grund, Veränderung, ID-Positionen) sind eigene Blätter (P2). Nur festgeschriebene
  Einträge/Ergebnisse und ihre Kinder.
- **Prüfen aus Ursprungsdaten + Salz** (P5): `BL.pruefen(rt)` rechnet jedes Blatt neu (nicht aus `el_blatt.blatt`);
  `EA.anker_pruefen` prüft damit die Wurzel **jedes** Ankers (Memo für volle Teilbäume). Abweichung = rot.
  Restore-Check: Kennzahl-Datei hat `blatt_anzahl` + `blatt_wurzel`, Vergleich nach Neuberechnung.
- **Alte Anker byte-gleich** fürs MCC: `EA.ausgabe` gibt die drei Wurzel-Felder **nur** bei Ankern mit Wurzel aus
  (das MCC vergleicht Ablage-Zeilen exakt; MCC-Test `test_el3c1_wurzel_…` im Kontrollzentrum). Mail-Zeile
  „Mappen-Wurzel (Verfahren 1, n Bausteine): …“.
- **Verankerungsstatus (P4)** `BL.status`/`BL.verankerung`: nicht verankert / serverseitig / in versandter Wurzel;
  „unabhängig extern bestätigt“ sagt **nur** das Prüfprogramm bzw. das MCC (Abgleich mit Ankerkopie), nie der Server.
  „Seit“ = erster Anker, dessen Wurzel den Baustein enthält – **keine Rückdatierung** (auch nicht für Einträge
  vor EL3c1). Prüfseite: dritter Punkt „Mappen-Wurzel“ (gelb, solange es keine gibt / Bausteine fehlen).
- **Integritätsregeln über die Anker-Folge** (Robbys Rückfrage 07.12.2026, `EA._wurzel_folge_pruefen`):
  (1) ab dem ersten Anker mit Wurzel **und** ab dem Zeitpunkt des ersten Blatts muss jeder Anker alle drei
  Wurzelfelder tragen – leere Felder sind dann kein „Anker von vor EL3c1“, sondern rot; (2) die Blattzahl sinkt nie;
  (3) **Abdeckung** `BL.abgedeckt(q, a)`: jeder Baustein, den es beim Anker nachweislich schon gab – abgeleitet nur
  aus den linearen Ankerfeldern (Ketten-Enden, `nachweis_bis` für Nachgereichte, `stufe_bis`, BW-Nr. samt ihrer
  Sätze; Fundstellen über das Glied ihres Ergebnisses bzw. ihres Vorgangs `fundstelle_hinzu`), nie aus Zeitstempeln –
  muss ein Blatt mit Position < `blatt_anzahl` haben, sonst rot („beim Verankern ausgelassen“); (4) Blätter ohne
  jeden Anker mit Wurzel = rot. Später Entstandenes ist „noch nicht verankert“, kein Fehler.
- Tests `test_eigenleistung_el3c1.py` (52, SQLite + PG) + `test_eigenleistung_el3c1_parallel_pg.py` (3, nur PG);
  Gegenproben K01–K26 im Bericht. EL3c2 (Mappe, `pruefen.py`, Fundstellen-Dateien einzeln wählbar) kommt erst
  nach Freigabe von EL3c1 **und** dem ersten Anker mit Wurzel auf Prod.

## Eigenleistung Stufe EL3c2 – Nachweismappe mit Prüfprogramm (technisch freigegeben 08.12.2026 nach Nachbesserung Freitexte/Stufen-Vorgänge/Aussagekraft – damit **EL3 komplett freigegeben**; Plan `Arbeitsleistung/EL3c_Umsetzungsplan.md` Abschnitte 3/4/8 + Auflagen 8.5, Bericht `Arbeitsleistung/Stufe_EL3c2_Pruefung/`)
- Admin `/admin/eigenleistung/mappen` (Unterseite „Nachweismappe“): Anker mit Wurzel wählen → Grundlage (Jahr: Stand
  ≤ Anker oder „Stand zum Anker“; Gesamt) → optional einschränken (Zeitraum der Arbeit, Herkünfte, Ergebnisse ± Vorgängerkette;
  Außerhalb der Auswahl = weder Inhalt noch Platzhalter) → Inhaltsübersicht (GET) → POST `/admin/eigenleistung/mappe/erzeugen`
  (CSRF, `protokollieren('eigenleistung_mappe', …)`, Zeile `el_mappe` art `mappe`). **Zweck bei jeder Mappe Pflicht**
  (≥ 10 Zeichen, nur im Protokoll). Fundstellen-Dateien einzeln anhakbar (nur zu enthaltenen Ergebnissen).
- Logik `omn/eigenleistung_mappe.py`: Mappe zu den **Positionen des gewählten Ankers**, hinein darf nur, was die
  **heutige** Stufe erlaubt (EL3b-Regeln). Vor dem Erzeugen `BL.pruefen` + `EA.anker_pruefen_einzeln` – Fehler = keine
  Mappe; `Offenlegung.baum()` prüft Wurzel und jedes offengelegte Blatt noch einmal.
- **Offenlegung (P2, Auflage 8.5.1)**: Kandidaten = Bausteine enthaltener Inhalte. Ein Baustein wird nur offengelegt,
  wenn **jeder** Verweis (strukturell + jede `EL-/ER-…`-Nummer im Text) auf etwas zeigt, das in der Mappe steht
  (Schlüssel der Kandidaten + Teilnummern enthaltener Gruppen + enthaltene Ergebnisse); Verweis auf eine Buchung
  (`B-…`, `buchung`) nie. Sonst: Zeile als Text; in `baum.json` unter `nicht_offengelegt` nur Art + Schlüssel
  + Grund (generisch, nennt das Ausgeschlossene nicht). Berichtigungen ohne Original sind nicht nachweisbar;
  Rückfrage-Begründungen mit Bezug auf Ausgeschlossenes fehlen ganz.
- **Status-Spalte dreistufig** (Nachbesserung Robby 08.12.2026, Punkt 3): „bestätigt: …“ (`PR.VOLL`, Baustein über
  die Wurzel + Ableitungen nachgerechnet), „teilweise bestätigt: …, nicht nachrechenbar, weil <Grund>“ (`PR.TEIL`,
  eigener Baustein offengelegt, ein abhängiger nicht), „nicht bestätigt: <Grund>“ (`PR.NICHT`). Nie „vollständig“.
  Einheitliche Aussagekraft-Sätze `PR.AUSSAGEKRAFT` (kryptografisch bestätigt / rechnerisch geprüft / Vollständigkeit
  der Auswahl NICHT nachweisbar / Exit 0 = nur die durchgeführten Prüfungen bestanden, beweist weder Vollständigkeit
  noch sachliche Richtigkeit) in `pruefen.py`-Ausgabe, CSV-Spaltentitel, PDF, Prüfanleitung, `lies_mich.txt` (Test).
- **Freitexte (Punkt 1)**: `_freitexte` ersetzt jeden Text, der eine nicht enthaltene `EL-/ER-`-Nummer oder eine
  Buchung nennt, im **ganzen Paket** (Inhalt, CSV, PDF, Blätter der Offenlegung) vollständig durch
  `MP.FREITEXT_NEUTRAL`; die Originaldaten bleiben unverändert; Anzahl in `auswahl.freitexte_ersetzt`. Gegenprobe:
  Freitext mit Nummer **und** Beschreibung eines ausgeschlossenen vertraulichen Eintrags.
- **Stufen-Vorgänge (Punkt 2)**: Begründungen nie automatisch. Nur einzeln angehakte Vorgänge (`stufe`-Formularfeld,
  nur zu enthaltenen Nachweisen, sonst `MappeFehler`) werden Kandidaten – und auch dann nur, wenn ihr Text nichts
  Ausgeschlossenes nennt. Nicht gewählte → `baum.json nicht_offengelegt` mit `GRUND_STUFE_BAUM`, Nachweis-Zeile
  „teilweise bestätigt“ (`GRUND_STUFE`), `pruefen.py` rechnet die Stufe dann nicht nach (Vertraulichkeit vor
  Nachweisbarkeit). `MP.DATEI_HINWEIS` (Inhalt + eingebettete Metadaten beigelegter Originaldateien selbst prüfen)
  auf der Übersichtsseite direkt vor dem Erzeugen (richtet sich an den Ersteller, gehört nicht ins Paket).
- **`omn/nachweismappe_pruefen.py` = `pruefen.py` in der Mappe** (byte-gleich kopiert), nur Standardbibliothek,
  Merkle-Code identisch mit `mappen_baum.py` (Test). Drei getrennte Prüfungen: 1 Manifest, 2 Inhalt ↔ Wurzel (Blätter,
  Pfade, jede CSV-Zelle gegen Blatt oder Ableitung – Satz/Wert, Abstand in deutscher Zeit ohne tzdata, Ergebnis-Angaben aus
  Vorgängen, Verknüpfungszustand, Nachweis-Stufe, Summen –, beigelegte Dateien gegen SHA-256), 3 Wurzel ↔ unabhängige
  Ankerkopie (`--anker` JSON/JSONL der MCC-Ablage/Mailtext, oder `--wurzel` + `--blattzahl`). Exit 0 = alle drei,
  2 = Prüfung 3 nicht gemacht („NICHT GEPRÜFT“, nie bestanden), 1 = Fehler. `--manifest` vergleicht eine getrennt
  erhaltene Manifest-SHA, `--blatt` rechnet einen Baustein Schritt für Schritt vor. **P4:** kein Text sagt „extern
  bestätigt“. Grenze (Entscheidung 8, kein Merkle-Ausbau): ein Hash-Baum beweist nicht, dass es **keine** weiteren
  Bausteine gibt; die Liste `nicht_offengelegt` ist manipulierbar und trägt nie eine Vollständigkeitsaussage.
- **8.5.2**: Personen-/Bereichsnamen + Benutzernamen sind „Anzeigeangabe – nicht über die Mappen-Wurzel nachweisbar“
  (Spaltentitel, `lies_mich.txt`, `pruefanleitung.txt`, PDF).
- Tests `test_eigenleistung_el3c2.py` (alle Gegenproben über das echte Prüfprogramm, teils als `python -I` im leeren
  Ordner): 19 Manipulationen (u. a. CSV-Feld bei neu gerechnetem Manifest = P3), Vertraulichkeit paketweit (Salze
  ausgeschlossener Blätter nie; ihr gesalzener Blattwert darf als Pfadknoten erscheinen), jede Verweisart einzeln,
  Zweck, Fundstellen-Dateien, Filter, Gesamt/eingefrorener Stand/vollständige Summen, Admin-Routen + Audit;
  Nachbesserung: Freitext-Unterdrückung (+ Gegenprobe mit enthaltenem Eintrag), Stufen-Vorgänge ohne/mit Auswahl,
  gefälschtes „bestätigt“, Aussagekraft einheitlich in allen Dateien (76 Tests).

## Stufe B4a/EL4a – Veröffentlichungsstände „Finanzen & Transparenz“, intern (umgesetzt 08.12.2026, **freigegeben + live 08.12.2026**, 26180dd, Staging + Prod lesend geprüft: Migration c5f1a8e3d2b7 head, vier Trigger, Ankerspalten, Admin-Seiten 200, **0 Stände**, Zahlungen aus; inkl. der sechs Entscheidungen und der gemeinsamen Alt-Prüfung; Plan `Buchhaltung/B4_EL4_Umsetzungsplan.md` Abschnitt 10 mit Antworten 1–9 + P1–P6, Bericht `Buchhaltung/Stufe_B4a_EL4a_Pruefung/`)
- **Nichts wird öffentlich.** Keine öffentliche Route/Datei. `V.freigeben()` verlangt JSON + PDF in 5 Sprachen
  (`V.DATEIEN_SOLL`); die Erzeuger-Registry `V.DATEI_ERZEUGER` ist bis B4b/EL4b **leer** → jede Freigabe wird
  abgelehnt (P5). Tests setzen einen Ersatz-Erzeuger per `monkeypatch.setitem`. Nie einen Teilstand anlegen.
- Tabellen (Migration `c5f1a8e3d2b7`, timestamptz, Trigger gegen UPDATE/DELETE): `fin_veroeffentlichung`,
  `el_veroeffentlichung`, `veroeffentlichung_datei`, `veroeffentlichung_rueckzug`; Ankerfelder in beiden Kettenankern.
- Module: `omn/veroeffentlichung.py` (Prüfkern, Freigabe, Rückzug, Kette, Anker, Restore-Kennzahlen),
  `veroeffentlichung_fin.py` (Zahlen aus der Buchungskette + Gegenprüfung gegen Buchhaltung/Jahresabschluss),
  `veroeffentlichung_el.py` (Quelle = eingefrorener Jahres-/Zwischenstand), Admin `omn/admin/veroeffentlichung.py`.
- **Schutz vor Rückrechnung (P1):** jede Zahl = Summe von Bausteinen (Buchungen/Einträge, Koeffizienten als Fraction).
  Geprüft wird das Gleichungssystem aus allen Zahlen dieses Stands und **aller** früheren Stände (auch
  zurückgezogener, über Jahre). Nicht trennbare Spalten bilden „Atome“; jedes braucht ≥ `oeffentlich_min_buchungen`
  Bausteine und (Geld/Arbeit Dritter) ≥ `oeffentlich_min_unterstuetzer` Parteien. Das System fasst zusammen, blendet
  aus oder stellt zurück (`aufloesen`); **keine Bestätigung übergeht das**. „Strenger machen“ blendet nur zusätzlich
  aus. Rundung (Euro, 10 h, 100 €) und Mindestabstand (30 Tage, vorläufige Stände) sind nur Zusatzmaßnahmen.
- **Parteien (P2):** Zahlungseingang/Förderer → Sporist-Zahlung → Gegenpartei → sonst alle zusammen „unbekannt“ (eine
  Partei). Namen per `name_normal` + Präfix-Vereinigung. Gebühren gehören zum Zahler. Privat bezahlt/Einlage =
  „eigen“, nur mit Haken „eigene Angaben freigeben“.
- Ausnahme „alt“: Ein kleines Atom, das nur aus früheren Ständen stammt und dessen Summe nachweislich **nicht**
  ableitbar ist (exakter Rangtest), blockiert nicht, sondern erscheint als „Rückzug prüfen“. Zusätzlich werden
  alle solchen Atome **gemeinsam** geprüft (Robby 08.12.2026, `alt_kombination_neu`): Wird durch den neuen Stand
  irgendeine Kombination von ihnen neu errechenbar – Vergleich von dim(Zeilenraum ∩ span(Atome)) vorher/nachher,
  **nicht** des Gesamtrangs –, gilt die Ausnahme für keines davon.
- EL: vertraulich **immer** ausgeschlossen, Dritte nur als Summe ohne Namen, Wert gesperrt bis Einstellung
  `el_wert_oeffentlich` mit Grundlage (`E.GRUNDLAGE`). Später vertraulich/storniert → `VE.rueckzug_hinweise` in der
  Jahresstandprüfung (P3).
- Interne Prüfsumme (alle Felder + Datei-SHAs + Vorgänger) getrennt von Datei-Prüfsummen; Zusammensetzung +
  Prüfbericht nie öffentlich (P4). `/api/v1/spenden` liest nie die Buchhaltung (seit B4c ganz stumm); Service Worker cacht kein `/admin/` (P6).
- Tests `test_veroeffentlichung_b4a.py` (60, davon 3 zur gemeinsamen Alt-Prüfung, unabhängige Gauß-Elimination `_erkennbar` + Gegenrichtung
  `_ohne_schutz`) und `test_veroeffentlichung_parallel_pg.py` (nur PG: zwei gleichzeitige Freigaben → genau ein Stand;
  Buchung während der Freigabe wartet auf `B._sperren`).
- **Verbindlich für die weitere Entwicklung (Robby 08.12.2026):**
  1. Der Schutz vor Rückrechnung gilt für die **Kombination der systemseitig veröffentlichten Informationen**.
     Externes Zusatzwissen kann nicht vollständig berücksichtigt werden → nirgends (Seite, PDF, JSON,
     Datenschutzerklärung, Mails) ein **absolutes Anonymitätsversprechen** formulieren.
  2. Vor einer Freischaltung der **monetären Bewertung** der Eigenleistung (`el_wert_oeffentlich`) prüfen, ob eine
     **gemeinsame Rückrechnungsprüfung** der Bereiche Finanzen und Eigenleistung nötig wird (heute getrennte Prüfung;
     Bausteine verschiedener Bereiche überschneiden sich nicht, ein Euro-Wert der EL könnte aber mit Finanzzahlen
     kombiniert werden).
- **Verbindlich für B4b/EL4b:** öffentliche Rückzüge, sämtliche öffentlichen Zugangswege (P6), fünfsprachige Dateien,
  Datenschutzerklärung. B4b/EL4b zuerst als **Umsetzungsplan inkl. Datenschutzerklärung** vorlegen.

## Stufe B4b/EL4b – öffentliche Seite „Finanzen & Transparenz“ (freigegeben + live 12.12.2026, fd1ecd6, Staging + Prod lesend geprüft, Schalter aus; Plan `Buchhaltung/B4b_EL4b_Umsetzungsplan.md` Abschnitt 12 mit Antworten 1–5 + P7–P9, Bericht `Buchhaltung/Stufe_B4b_EL4b_Pruefung/`)

**Module:** `omn/transparenz.py` (Ansicht + Zustand eines Stands), `omn/transparenz_seite.py` (Adressen, `/sitemap.xml`),
`omn/veroeffentlichung_dateien.py` (JSON + 5 PDF), `omn/veroeffentlichung_hinweis.py` (P7), Texte
`omn/daten/seiten/finanzen.json`, Vorlagen `site/finanzen.html` + `site/finanzen_weg.html`, Admin
`_veroeffentlichung_freigabe.html`. Tests `tests/test_transparenz_b4b.py`.

- **Eine Quelle:** Seite, feste Adresse und PDF entstehen aus der JSON-Datei des Stands (`TR.ansicht`). Die öffentlichen
  Wege lesen nie Buchungen oder Einträge. Neue öffentliche Angabe = erst ins JSON, dann in `ansicht()`.
- **Schalter `transparenz_sichtbar` startet AUS** (alles 404, nirgends verlinkt). Einschalten nur mit Grundlage und ≥ 1
  gültigem Stand. **Robby schaltet erst nach rechtlicher Klärung der Datenschutzerklärung ein**
  (`Buchhaltung/Datenschutz_Entwurf_Finanzen_Transparenz.md`, nur Entwurf, nicht live).
- **Vorschau = Freigabe, bytegenau (P8):** `V.fertigstellen` erzeugt Nr., Freigabedatum, Hinweis und alle sechs Dateien
  schon in der Vorschau; `vorschau_sha` umfasst deren SHA-256. PDF: Erstellungsdatum = Freigabedatum 0 Uhr UTC,
  Dokument-ID = SHA der JSON-Datei + Sprache. Nie Uhrzeit, Zufall oder Reihenfolge ungeordneter Mengen einbauen.
  Vorschau von gestern und ein Stichtag nach dem Freigabedatum werden abgelehnt. Zeichen außerhalb Latin-1 lehnen die Freigabe ab statt „?“ zu drucken.
- **Rückzug:** 410 auf Seite, JSON und allen PDFs; öffentlich nur Standnummer + Datum, nie Anlass/Grund/Zahl. Es rückt
  **kein** älterer Stand nach. Alles `no-store`; Service Worker schließt den Pfad aus (Cache v36).
- **Automatische Sperre (P9), nur Eigenleistung:** `VE.sperre_von` leitet sie aus der unveränderlichen Ergebnis-Kette ab
  (Wechsel weg von „öffentlich“ nach dem Stand, auch über Berichtigungen). Erneuter Stufenwechsel hebt nichts auf;
  nur `VE.wiederfreigeben` (Grund, alle Ergebnisse wieder öffentlich, Tabelle `veroeffentlichung_wiederfreigabe`,
  Trigger, Audit, Restore-Kennzahl). Zurückgezogen ist endgültig.
- **Hinweise (P7):** Prüfung aller fünf Fassungen bei jeder Vorschau und bei der Freigabe; Deutsch VOR der Übermittlung.
  **Grenzen:** erkennt nur Namen aus dem System (Schreibweise ä/ae gleich, aber „Muller“ statt „Müller“ nicht),
  keine Umschreibungen, Spitznamen oder vage Mengen. Steht so auch in der Vorschau (`H.GRENZEN`).
- **Kein Anonymitätsversprechen**, keine Zusage dauerhafter Abrufbarkeit. Fehlende Zahlen werden nie benannt.
- **Menüeintrag** (`transparenz_verlinkt()`) fragt die DB auf jeder Seite, einmal je Anfrage; bei DB-Fehler fehlt nur der
  Link, sonst rissen Statusseite und Fehlerseiten mit aus.
- **Offen, nicht in B4b:** Löschbarkeit personenbezogener Angaben externer Mitwirkender (festgeschriebene Einträge sind
  unlöschbar). **Bis zur Klärung keine externen Personen erfassen.** EL-Wert bleibt gesperrt; vor dessen Freigabe prüfen,
  ob Finanzen + Eigenleistung eine gemeinsame Rückrechnungsprüfung brauchen. EL5 zurückgestellt.
- Die Seite braucht in der CI Beispieldaten: `tools/transparenz_testdaten.py` (nur CI oder `--erfunden`, nur SQLite).

## Stufe B4c – Unterstützungsbalken + Abschluss (freigegeben + live 12.12.2026, 2f2150b, Staging + Prod lesend geprüft; Plan `Buchhaltung/B4c_Umsetzungsplan.md`, Bericht `Buchhaltung/Stufe_B4c_Pruefung/`)

- `omn/balken.py`, Seite `/admin/spenden` (heißt „Unterstützungsbalken“), Tests `tests/test_balken_b4c.py`. Keine Migration:
  Quelle + Jahr liegen als interne Merker `_balken_quelle` / `_balken_jahr` in `einstellung`, Ziel + Handwert in `spende`.
- Wert bei Quelle „Veröffentlichung“ = **genau** die Zeile `einnahmen:zuwendung` des neuesten Finanz-Stands im Kalenderjahr.
  Sonst „Kein Wert“ mit Grund: nie 0, nie ein älterer Stand, nie aus anderen Zeilen gerechnet, nie live.
- **P10:** `/api/v1/spenden` antwortet bei jeder Quelle `{"sichtbar": false}`; `Spende.sichtbar` ist ohne Wirkung. Eine
  öffentliche Anzeige braucht Robbys ausdrückliche Entscheidung.
- **P11:** Eignung nach den Kategorie-Versionen der Buchungen **des Stands** (bis `kette_bis`), nicht nach der aktuellen
  Version. Kategorie-Versionen deshalb nie ändern, nur anhängen.
- Andere Rollen sehen bei Quelle „Veröffentlichung“ keinen Betrag (Stände können noch unveröffentlicht sein).
- Vor dem Einschalten der Transparenzseite: `Buchhaltung/Einschalt_Checkliste_Transparenz.md`.

## Versions- und Deploymentstand (konsolidiert 12.12.2026)

Vereinbarter Umfang = Stufen A bis B4c und EL1 bis EL4. **Alle Entwicklungsaufgaben darin sind umgesetzt**; EL5 ist
zurückgestellt und gehört nicht dazu. „Live“ heißt: auf Staging und Prod deployt und danach lesend geprüft.

| Stufe | Commit | Migration | live |
|---|---|---|---|
| A – Einstellungen, Plätze, Umsatz | a3f2136 | b7e2a4c91d35 | 03.12.2026 |
| B1 – Buchen, Festschreiben, Belege | 3dca686 | 8b5301a1be32 | 03.12.2026 |
| B2 – Zahlungseingänge, Prüflauf | ea1288a | c4d2e8f1a9b3 | 03.12.2026 |
| B3a – Abgleich, Jahresabschluss | a557e02 | d7e3a5b2c8f4 | 05.12.2026 |
| B3b – Exporte, Restore-Test | 827489f (live als 2e20fb3) | – | 05.12.2026 |
| EL1a – Erfassung | 56505ed (live als 7013618) | ef7a0b27a2b0 | 06.12.2026 |
| EL1b – Bewertung, Übersichten | 8e9b8a1 | a4c81e5f2d93 | 06.12.2026 |
| EL2a – Ergebnisse, Schutzrechte | d341062 (live als 7028f21) | c7d2e9a4b1f6 | 06.12.2026 |
| EL2b – Verknüpfungen | 4fb70d7 | e3b5d8f0a2c4 | 06.12.2026 |
| EL3a – Jahresstände, Anker | 3f7bc57 | f1c6a9d3e7b2 | 07.12.2026 |
| EL3b – Exporte | 81283ee (live als 304c133) | a7d2e9c4b1f8 | 07.12.2026 |
| EL3c1 – Mappen-Wurzel | 2a0c9de | b4e8c2f6a9d1 | 07.12.2026 |
| EL3c2 – Nachweismappe | dc49eae | – | mit 26180dd, 08.12.2026 |
| B4a/EL4a – Veröffentlichungsstände | 26180dd | c5f1a8e3d2b7 | 08.12.2026 |
| B4b/EL4b – öffentliche Seite (Schalter aus) | fd1ecd6 | d7a2b9f4c6e1 | 12.12.2026 |
| B4c – Balken, Verfahrensdoku 1.3 | 2f2150b | – | 12.12.2026 |

**Endgültig technisch freigegeben am 12.12.2026 (Robby); Entwicklung im vereinbarten Umfang abgeschlossen.** Prod und Staging
laufen auf `2f2150b` (lesend geprüft). Migrations-Head auf beiden: `d7a2b9f4c6e1`. Verfahrensdokumentation: Version 1.3. Produktivdaten am 12.12.2026:
keine Buchungen, keine Eigenleistung, keine Veröffentlichungsstände.

**Freigabesperren, alle aktiv:** `zahlungen_freigegeben` · `transparenz_sichtbar` · `el_wert_oeffentlich` ·
`/api/v1/spenden` stumm (P10) · keine externen Mitwirkenden erfassen · EL5 zurückgestellt.

## Offen

Nur betriebliche, rechtliche und steuerliche Punkte, keine Entwicklungsaufgaben.

**Betrieblich**
- **Erweiterter Restore-Check (EL3a):** erster planmäßiger Lauf an einer regulären Sicherung am 08.12.2026 ohne Fehler
  (`omn-2026-12-08_0316`, 137 Tabellen, Finanzverwaltung + Eigenleistung „ok“), aber **ohne Daten** (überall 0). Offen:
  Robbys betriebliche Abnahme und die Sichtung des ersten Laufs mit echten Einträgen und Nachweisdateien. Die
  Veröffentlichungstabellen (B4) prüft erst der nächste Lauf, dienstags.
- **Erste produktive Mappen-Wurzel (EL3c1):** Blattzahl, Wurzel und Prüfseite prüfen, dazu der unabhängige Ankerabgleich und
  die lokale Ankerablage im MCC, sobald Prod Eigenleistungsdaten hat.
- **Erster echter Veröffentlichungsstand** und erster Hinweis mit der echten Übersetzung: genau durchsehen.
- **PayPal auf Staging:** ohne `PAYPAL_EMAIL` werden IPNs dort seit B2 mit 503 abgewiesen (gewollt). Für Sandbox-Tests die
  Sandbox-Händleradresse in `/home/omn/app-staging/.env` eintragen (Robby, Secrets nie durch den Chat).

**Rechtlich**
- **Datenschutzerklärung** klären und in fünf Sprachen aktualisieren, bevor `transparenz_sichtbar` eingeschaltet wird.
  Entwurf `Datenschutz_Entwurf_Finanzen_Transparenz.md`, Reihenfolge `Einschalt_Checkliste_Transparenz.md`.
- **Löschbarkeit externer Mitwirkender:** festgeschriebene Einträge sind unlöschbar. Klären, bevor externe Personen erfasst
  werden.
- **Veröffentlichung kalkulatorischer Werte** der Eigenleistung: klären, bevor `el_wert_oeffentlich` eingeschaltet wird.
  Vorher auch prüfen, ob Finanzen und Eigenleistung eine gemeinsame Rückrechnungsprüfung brauchen.

**Steuerlich**
- Grundlage für `zahlungen_freigegeben` (nur Robby schaltet, mit Grundlage).
- Jahreszuordnung von Korrekturen nach einem Jahresabschluss (Verfahrensdokumentation Abschnitt 5).

## Dauerhafte Vorgaben (umgesetzt, bei jeder Änderung einhalten)

Auflagen aus den Freigaben vom 03. bis 08.12.2026; frühere Fassung dieses Abschnitts mit Wortlaut: Git-Stand fd1ecd6.

- **Begriffe (Robby 12.12.2026):** Geld aus eigener Tasche (Einlagen, privat bezahlt ohne Erstattung) heißt in allen Masken,
  Berichten, Exporten und Texten „private Geldleistung“. „Eigenleistung“ meint nur menschliche Arbeitsleistung. Die
  Feldnamen `eigenleistung` (Summe C2, Jahresabschluss-JSON) bleiben, sie stecken in eingefrorenen Daten und Prüfsummen.
- **Zuwendungen (Mycelists)** kommen nur über PayPal: keine Überweisung, kein Bargeld. Getrennt von Sporist-Beiträgen, ohne
  Rechnung, Platz oder Gegenwert.
- **Verknüpfungen (EL2):** Mehrfachverknüpfungen erhöhen nie die Gesamtarbeitsleistung oder deren kalkulatorischen Wert. Bei
  Storno oder Berichtigung bleiben Zuordnungen und Versionsbeziehungen nachvollziehbar.
- **Ein Zeitpunkt:** Historische Auswertungen führen Arbeitsleistung, Ergebnisse, Verknüpfungen und Widerrufe auf einem
  Zeitpunkt zusammen und nennen die Bewertungsversion (`VK.stichtag_grenze` = Tagesende Europe/Berlin, exklusive Grenze;
  `VK.bewertung_waehlen`, `VK.auswertung(er, bw, zeitpunkt)`). Unbekannter Umfang ist nie 0 h.
- **Vertraulichkeit gilt paketweit** (JSON, CSV, PDF, Manifest, Versionsbeziehungen, Dateinamen, Metadaten). Historische
  Exporte nutzen die **aktuelle** Stufe, eingefrorene Daten bleiben unverändert. Gefilterte Summen sind Voreinstellung, keine
  einzelnen Prüfsummen ausgeschlossener Inhalte, auch keine Querverweise darauf.
- **Ehrliche Aussagen zur Prüfbarkeit:** interne Integrität, Übereinstimmung mit einem externen Anker und Verbindung
  Inhalt↔Anker getrennt ausweisen; Grenzen des Teilketten-Nachweises benennen; nicht nachweisbare Personenzuordnungen
  kennzeichnen. Die Nachweismappe ist ohne Serverzugriff prüfbar.
- **Externe Fundstellen** (nur SHA-256, `datei_extern`) überall von vorhandenen und geprüften Dateien unterscheiden.
- **Anker und Restore-Check umfassen alles:** Ketten beider Bereiche, Jahresstände, nachgereichte Nachweise, Stufen-Vorgänge,
  Veröffentlichungen; Dateien per Vorhandensein **und** SHA-256. „Liegt im Borg-Backup“ genügt nicht. Das MCC holt Anker nur
  lesend (`Buchhaltung/Anker/`, nur anhängen, Abweichung rot).
- **Jahresstand:** Stand 1 erst ab 01.01. des Folgejahres (deutsche Zeit), Folgestände jederzeit. Nachweismappe nur Deutsch.
