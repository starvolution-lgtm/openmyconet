# Fachlicher Austausch mit eingeladenen Fachkontakten (seit 25.10.2026)

Pläne: `docs/austausch_phase1_plan.md` (umgesetzt), `docs/austausch_phase2_plan.md`
(Themenräume 2a + Übersetzung 2b freigegeben).

## Wozu
Gespräche, die z. B. auf LinkedIn oder per Mail begonnen haben, in einem geschützten
Bereich fortführen. Kostenlos, ohne jeden Bezug zu Förderung/Zahlung, **keine
Mitgliedsstufe**: „Fachkontakt“ ist nur die interne Lesart „hat einen Austausch“, kein
Feld an `Nutzer`, nirgends für Nutzer sichtbar.

## Aufbau
- Tabelle `austausch` (Modell `Austausch`, timestamptz, Migration `ea38adc43e8d`).
  **Bewusst nicht `foerderer`**: aktive Förderer-Zeilen erscheinen öffentlich
  (`site_live._aktive_foerderer`) und ihre Freigabe setzt Hyphist. Status
  `vorbereitet → eingeladen → aktiv → beendet/gesperrt`, nie `active`.
- Dritter Kontext des Kollaborationsbereichs: `aufgabe.austausch_id`,
  `kommentar.austausch_id` (CASCADE). Logik in `omn/kollaboration.py`.
- Zugriff **nur** über `kollaboration.austausch_bereiche_von(nutzer)` /
  `darf_austausch_sehen(nutzer, a)`: `nutzer_id` + Status `aktiv`, **kein E-Mail-Fallback**
  (anders als `kooperationen_von`). Phase 4 (mehrere Teilnehmer) ändert nur diese zwei.
- `omn/austausch.py`: Helfer (Zeit, Fristen, Löschen inkl. Dateien), Einladung, Code,
  Blueprint `austausch_bp` (`/austausch/einladung/<token>`, `/austausch`).
- `omn/admin/austausch.py`: `/admin/austausch` (Liste, Vorbereiten/Bearbeiten,
  Detail mit Arbeitsbereich, Einladen, Sperren/Beenden/Wieder öffnen, Geprüft,
  Löschsperre, Sofort löschen). Alles POST + `protokollieren`, in
  `test_csrf.AENDERNDE_ADMIN_ROUTEN`.
- **Anhänge bis 20 MB pro Datei** (seit 24.11.2026, `MAX_ANHANG_BYTES_AUSTAUSCH`; Kooperation,
  Knoten und Themenräume bleiben bei 5 MB). Request-Grenze 25 MB nur für `/austausch` und
  `/admin/austausch/<id>` (`kollaboration.upload_grenze_setzen`, App-`before_request` vor der
  CSRF-Prüfung), sonst `MAX_CONTENT_LENGTH` 12 MB. nginx lässt 26M durch
  (`deploy/root_nginx_upload_grenze.sh`, als root). Hinweistext: `austausch_anhang_hinweis_bereich`
  (Themenräume weiter `austausch_anhang_hinweis`).
- **Kein Doppelt-Senden** (seit 25.11.2026): `/austausch` und `/admin/austausch/<id>` leiten nach
  jedem POST um (Post/Redirect/Get, Meldung per `flash`), Neu laden schickt also nichts erneut.
  Zusätzlich verwirft `kollaboration._ist_wiederholung` einen Kommentar ohne Anhang, dessen Text
  gleich dem letzten Kommentar derselben Seite im selben Kontext ist (< 24 h) — gilt für alle Kontexte.
- Admin-Ansicht zeigt bei Beiträgen der eingeladenen Person `austausch.name` statt „Fachkontakt“
  (Autor ist nur `team`/`partner` — bei mehreren Teilnehmenden braucht es einen Autor je Beitrag).

## Einladung (Sicherheit)
Token nur als SHA-256 (`einladung_token_hash`), 14 Tage, neuer Versand macht den alten
Link ungültig. **GET der Einladungsseite ändert nichts** (Mail-Scanner). „Annehmen“
schickt einen 6-stelligen Code an die **gespeicherte** Adresse (HMAC mit SECRET_KEY,
15 min, 5 Fehlversuche, 3 je Stunde, nur in derselben Browser-Session). Erst der
richtige Code löst **atomar** ein (bedingtes UPDATE), legt ein Konto an (bestätigt,
`keine_mails=True`, keine Rolle) bzw. verknüpft das bestehende **ohne** Rollen-/
Einstellungsänderung (nur `bestaetigt` wird gesetzt) und loggt ein.

## Sprache und Anrede
5 Sprachen über `translations.json` (Schlüssel `austausch_*`), Anrede je Kontakt
(`austausch.anrede` formell/informell, Standard formell: Sie/u/vous/usted):
Schlüssel mit Anrede-Unterschied als `…_formell`/`…_informell`, abgerufen über
`kollaboration.ta()` bzw. `austausch.txa()`. Mails: `t(key, lang)` mit ausdrücklicher
Sprache (Einladung: `austausch.sprache`, danach `Nutzer.sprache`). Seiten: Website-
Sprachwahl. Community-Oberfläche (`dashboard_base`, Login) bleibt beim „du“.

## Fristen (`omn/aufbewahrung.py`)
F1 nicht angenommen → 2 Jahre nach der (letzten) Einladung, ganzer Austausch (dieselbe
Frist wie MCC-Kontakte, damit für eine Person nur **eine** Frist gilt – Robby 25.10.);
F1a nur vorbereitet, nie eingeladen → 1 Monat (Art. 14 Abs. 3 lit. a), nach 3 Wochen
einmal Admin-Mail (`austausch.vorbereitet_erinnern`, im Cron von `flask aufbewahrung-
bereinigen`, Spalte `vorbereitet_erinnert_am`);
F3 Profil-Link, Gesprächsbeginn, Vorgeschichte → 24 Monate nach `letzte_aktivitaet`
geleert; F4 beendet/gesperrt → 6 Monate nach `status_geaendert_am`, ganzer Austausch;
F2 Inaktivität 12 Monate → **nur** Markierung im Admin. Aktive Löschsperre (Grund +
Datum, Admin) setzt F1–F4 aus. Ganze Austausche über `AUSTAUSCH_LOESCHEN` (ORM-Löschen
+ Dateien nach dem Commit), **nie** über `FRISTEN` (Massen-DELETE ließe Dateien liegen).
Kontolöschung im Admin sperrt den Austausch (→ F4); Löschwunsch = „Endgültig löschen“.
Datenschutzerklärung Abschnitt `austausch` (9.) nennt genau diese Fristen.

## Immer gültig
- Nichts, was ein Fachkontakt sieht (Seiten, Mails, URLs), enthält Förder-/Zahlungs-
  begriffe oder „Fachkontakt“/„Kooperation“/„Hyphist“ (`test_austausch.VERBOTEN`).
- Admin-only Felder (LinkedIn, Notiz, Gesprächsbeginn, Kontaktdaten) werden dem
  Arbeitsbereich-Template **gar nicht** übergeben.
- Ein Austausch vergibt nie eine Rolle (`roles.py` wird nicht aufgerufen).
- Neue Texte: alle 5 Sprachen und, wenn Anrede vorkommt, beide Fassungen.
- Rechtlich geprüft und freigegeben von Robby am 25.10.2026 (`docs/austausch_rechtspruefung.md`,
  Interessenabwägung + VVT-Eintrag im Kontrollzentrum `03_Website_Backend`). Änderungen an
  Datenarten, Fristen oder Texten → Datenschutzerklärung Abschnitt 9 + Interessenabwägung nachziehen.

## Austausch = vertrauliche Nachrichten, Start-Themenraum, eigene Knöpfe (seit 26.10.2026)
Robby: Aufgaben wirkten wie der Messknoten-Bereich. Seitdem:
- **Aufgaben je Austausch nur auf Wunsch** (`austausch.aufgaben_aktiv`, Standard aus, Admin → Bearbeiten).
  Aus → Seite zeigt nur „Vertrauliche Nachrichten“ + Dateien, `post_verarbeiten` lehnt Aufgaben-Aktionen
  ab (keine Mail über Unsichtbares); vorhandene Aufgaben bleiben gespeichert. Abschnitt 9 der
  Datenschutzerklärung bleibt richtig (Aufgaben sind weiter möglich).
- **Start-Themenraum** (`start_gebiet_id` / `start_diskussion_id`, bewusst **ohne FK** – die Themenräume
  kennen den Austausch nicht): Ziel nach dem Annehmen und beim Login (`austausch.ziel_nach_login`,
  `start_themenraum`); ausgeblendet/gelöscht → Gebiet, sonst Themenraum-Übersicht, ohne Themenzugang → Austausch.
- **Reihenfolge nach Login** (`dashboard.home`): Messknoten → Kooperation (Hyphist) → Fachkontakt → Bewerber.
  Jeder Bereich hat einen eigenen Knopf in der Leiste (`dashboard_base.html`: Messknoten, Kooperation,
  Fachlicher Austausch, Themenräume). Daten bleiben je Kontext getrennt (`kontext_filter`).

## Phase 2a: Wissenschaftliche Themenräume (seit 25.10.2026)
Gemeinsamer Bereich `/themen` (Blueprint `omn/themen.py`), Moderation `/admin/themen`
(`omn/admin/themen.py`). Themengebiet → Diskussion → Beitrag (eine Ebene Antworten, optionale
Evidenz-Art, Anhänge unter `instance/uploads/themen/`), `themen_teilnahme` (frei wählbarer
Anzeigename, Zustimmung zur Regelfassung `REGELN_FASSUNG`, „Originale zuerst“), `uebersetzung`
(an den Hash des Originals gebunden; 2a nur Handübersetzungen der 6 Startgebiete, Migration
`8be9ab181351`). Ähnliche Themen beim Anlegen: Wortvergleich ohne KI (`themen.aehnliche`).
- **Schalter `THEMEN_FREIGEGEBEN`** (Config): seit Robbys Freigabe am 25.10.2026 standardmäßig an
  (`docs/themen_rechtspruefung.md`); `THEMEN_FREIGEGEBEN=0` in der `.env` schließt die Themenräume
  wieder (alle `/themen`-Routen 404, kein Link).
- **Kreis `THEMEN_KREIS`**: `fachkontakte` (aktiver Austausch) | `alle` (bestätigte Nutzer). Nur über
  `themen.darf_themenraeume_nutzen` prüfen – nie Rolle/Förderung. **Öffnung (freigegeben 14.11.2026,
  `docs/themen_oeffnung_rechtspruefung.md`):** ab `THEMEN_OEFFNUNG_AM` (Standard `2026-11-21`, Ortsdatum
  Europe/Berlin) gilt automatisch `alle` (`themen.themen_kreis()`); leer in der `.env` = keine automatische
  Öffnung. Das Datum steht wörtlich in Nutzungsregeln (`themen_regeln_text`), `themen_kein_zugang` und
  Datenschutz Abschnitt 10 → bei Änderung alle drei in 5 Sprachen nachziehen. Neue Gebiete 7 „Bodenleben &
  Bodengesundheit“ und 8 „Fragen aus der Praxis“ (Migration `f3b7d91a2c64`, 8 bis zur Öffnung ausgeblendet).
  Nutzungsregeln 2026-11-14: keine Pilzbestimmung zum Verzehr, keine persönliche medizinische Beratung,
  Gesundheitsthemen erlaubt.
- **Fotos ohne Standort (Ö4, 14.11.2026):** `kollaboration.datei_ablegen` speichert png/jpg/jpeg/webp über
  `metadaten_entfernen` neu (EXIF/XMP weg, Ausrichtung angewendet, Farbprofil bleibt); nicht lesbare
  Bilder werden abgelehnt. Gilt für Themenräume und Austausch.
- **Wissen bleibt** (Robby 25.10.): Beiträge CC BY 4.0; Kontolöschung → Beiträge bleiben ohne Namen
  („ehemaliges Mitglied“, `autor_nutzer_id` NULL, `von_team` False); eigene Beiträge entfernen = Text
  leer + `entfernt_am`, Platzhalter bleibt. Ausgeblendete Beiträge (`ausgeblendet_am`) nach 6 Monaten
  gelöscht (`aufbewahrung.py`). Datenschutzerklärung Abschnitt `themenraeume` (10.).
- Texte ohne direkte Anrede (`themen_*` in `translations.json`, 5 Sprachen).
- **Getrennt vom Austausch:** keine FKs zu aufgabe/kommentar/austausch (Test), eigene Download-Route.
- Ändert sich die Regelfassung, `REGELN_FASSUNG` erhöhen (alle stimmen neu zu).

## Phase 2b: Automatische Übersetzung der Themenräume (freigegeben 26.10.2026)
`omn/uebersetzung.py` (Anbieter `claude` über `ki.MODELL`, austauschbar per `UEBERSETZUNG_ANBIETER`),
Glossar `omn/uebersetzung_glossar.json` (`fest` = nie übersetzen, `begriffe` je Sprache; nur passende
Einträge gehen in den Prompt). Prüfunterlage `docs/themen_uebersetzung_rechtspruefung.md`.
- **Schalter `UEBERSETZUNG_AKTIV`**: seit Robbys Freigabe am 26.10.2026 überall an; `UEBERSETZUNG_AKTIV=0` in
  der `.env` schaltet ab. Aus → kein Aufruf,
  kein Platzhalter, kein Hinweis beim Schreiben; vorhandene Übersetzungen werden weiter angezeigt.
- **Nur bei Bedarf, je Fassung + Sprache einmal:** Seiten rufen die API nie selbst. `themen.anzeige()`
  setzt `nachladen`, die Makros (`_themen_makros.html`) geben einen Platzhalter `.th-ue` mit
  `data-typ/id/feld` aus, `nachlade_skript()` holt per `POST /themen/uebersetzung` (CSRF-Header,
  gleiche Sichtbarkeit wie die Seiten, Feld gegen `uebersetzung.FELDER`) die fertige, escapte Anzeige
  desselben Makros. „Originale zuerst“ → erst beim Aufklappen.
- **Kostenbremse:** `UEBERSETZUNG_TAGESLIMIT` (100, Robby 26.10.) automatische Übersetzungen je Tag (UTC),
  Handübersetzungen (`anbieter='manuell'`) zählen nicht; Route 300/h je Nutzer.
- **Prüfung:** `inhalt_erhalten()` verwirft Übersetzungen, in denen Zahlen, Links, DOIs oder E-Mails nicht
  mit dem Original übereinstimmen. Text im Prompt in `<text>` abgegrenzt, keine Werkzeuge.
- **Tests rufen nie die echte API:** conftest ersetzt `uebersetzung.ANBIETER['claude']` durch eine
  Funktion, die `UebersetzungFehler` wirft; Tests setzen selbst eine Attrappe.
- Admin: Zähler auf `/admin/themen`, Liste + Einzellöschen `/admin/themen/uebersetzungen` (Audit).
- Datenschutzerklärung Abschnitt 10, Absatz „Automatische Übersetzung“ – freigegeben 26.10.2026
  (vermerkt im `_hinweis` von `omn/rechtstexte.json`).
- **Widerspruch (E1, Robby 26.10.):** Einstellung „Eigene Texte nicht automatisch übersetzen“
  (`themen_teilnahme.nicht_uebersetzen`), wirkt über die Spalte `uebersetzen` je Gebiet/Diskussion/Beitrag
  (`themen.uebersetzung_widerspruch_setzen`; neue Inhalte erben sie; bleibt nach Kontolöschung). Neue
  Inhaltsarten, die übersetzt werden, brauchen diese Spalte ebenfalls.
- Nutzungsregeln Fassung `2026-10-26` nennen die Übersetzung (E2). Ändert sich der Ablauf der Übersetzung,
  Datenschutztext + Nutzungsregeln (neue Fassung) nachziehen.

## Benachrichtigungen aus den Themenräumen (freigegeben 28.10.2026)
`omn/themen_mails.py`, Tabelle `themen_abo` (folgt, gesehen_am, benachrichtigt_am; timestamptz),
`themen_teilnahme.benachrichtigungen`. Unterlage `docs/themen_benachrichtigung_rechtspruefung.md`.
- **Folgen:** automatisch beim Anlegen/Schreiben (`folgen`), Knopf `POST /themen/diskussion/<id>/folgen`.
  Ansehen der Diskussion setzt `gesehen_am`.
- **Drosselung:** Mail nur, wenn `benachrichtigt_am` leer oder `gesehen_am >= benachrichtigt_am`.
- **Ohne Beitragstext**, Sprache der Empfängerin, neutrale Anrede, Versand über die Mail-Queue.
- **Abbestellen ohne Login:** `/themen-folgen-beenden/<token>` (in `public.register`, itsdangerous-signiert,
  GET fragt, POST beendet; dazu `List-Unsubscribe` + One-Click-Header).
- **Admin-Mail** bei neuem Gebiet/Diskussion/Beitrag von Teilnehmenden: immer, unabhängig vom Schalter.
- **Schalter `THEMEN_BENACHRICHTIGUNG`:** seit der Freigabe am 28.10.2026 überall an, `=0` in der `.env` schaltet ab.

## Persönliches Vorwort des Initiators (freigegeben 29.10.2026)
`omn/vorwort.py`, Seite `/ueber-den-initiator` (`site_live`, `site/initiator.html`, Texte `vorwort_*` in
`translations.json`, 5 Sprachen, Porträt + Unterschrift als kleine Bilder in `app/static/`), Plan
`docs/vorwort_plan.md`, Texte `docs/vorwort_texte.md` (Deutsch maßgeblich).
- **Eine Seite, zwei Zugänge:** öffentlich (Footer „Über den Initiator“) ohne Kenntnisnahme; im Austausch Link
  „Ein paar persönliche Worte“.
- **Eingangs-Prüfung** `vorwort.pruefen()` in `themen.zugang` und `austausch.bereich`: offene Kenntnisnahme der
  aktuellen `VORWORT_FASSUNG` → Redirect auf `?kenntnisnahme=1&weiter=…`. Gespeichert (`vorwort_kenntnis`,
  timestamptz) nur per `POST /dashboard/vorwort` (CSRF), nie durch Aufrufen. Ziele nur `/themen`, `/austausch`,
  `/dashboard`.
- **Kein Haken:** Knopf „Gelesen – weiter“, der Klick ist die Kenntnisnahme (Robby 29.10.2026).
- **Neue Fassung** nur bei wesentlicher Textänderung (`VORWORT_FASSUNG` erhöhen) → alle bestätigen einmal neu.
- **Schalter `VORWORT_AKTIV`:** seit der Freigabe überall an, `=0` in der `.env` schaltet ab; in Tests aus
  (`test_vorwort.py` schaltet an).

## Suche + Projekte/Themen (gebaut 13.12.2026)
`omn/suche.py` (Textlogik, Austausch-Suche), `omn/schlagworte.py` (Liste, Filter), Themenraum-Suche
`themen.suchen()` / `/themen/suche`, Bausteine `_such_makros.html` + `suche.css`, Verwaltung
`/admin/schlagworte` (`omn/admin/schlagworte.py`). Tabellen `schlagwort`, `kommentar_schlagwort`,
`diskussion_schlagwort` (Migration `e4b8c2d7a913`, 4 Start-Themen). Tests `tests/test_suche.py` +
`tests/test_suche_schutz.py` (Rechte), Testbericht `docs/suche_testbericht.md`.
- **Berechtigung liegt beim Aufrufer:** `austausch_suchen(bereiche, …)` durchsucht nur die uebergebenen
  Austausche (Nutzer: `austausch_bereiche_von`, Admin: alle). `themen.suchen()` nimmt nur Sichtbares (Gebiet,
  Diskussion, Beitrag; nicht Entferntes). Es gibt bewusst **keine** gemeinsame Suche ueber beide Bereiche.
- **Wo:** Nutzerseite `/austausch` oben ueber dem Verlauf (Ergebnis statt Verlauf); Admin in der Liste (alle Austausche)
  und seit 15.12.2026 direkt im Verlauf der Detailseite (Karte `#nachrichten`, nur Nachrichten dieses Austauschs).
- **Durchsucht:** Austausch = Titel/Themenueberblick, Nachrichten, Dateinamen, Aufgaben (nur wenn eingeschaltet);
  Themenraeume = Titel/Beschreibung, Beitraege, Dateinamen, dazu die **vorhandene** Uebersetzung der
  Seitensprache. Die Suche loest nie eine neue Uebersetzung aus. Dateiinhalte werden nicht durchsucht.
- **Vergleich in Python** (SQLite/PostgreSQL falten Umlaute verschieden): alle Woerter muessen vorkommen,
  ae = ä, Akzente egal.
- **Leistung, Entscheidung Robby 13.12.2026:** Suche bleibt so, **keine** PostgreSQL-Volltextsuche. Ab etwa
  **5.000 Beitraegen oder regelmaessig > 0,5 s je Suche** die Leistung auf dem Prod-Server neu messen. Bevorzugte
  spaetere Optimierung ist dann ein **Trigramm-Index** (`pg_trgm`, GIN) als Vorauswahl, nicht die Volltextsuche;
  Python-Vergleich und Rechtefilter bleiben. Der Index muss dieselbe Faltung kennen (ae = ä, Akzente), sonst
  gehen Treffer verloren. Sortierung nach Relevanz erst bei erkennbarem Bedarf.
  Grund: Volltext findet mit `sonde` nicht „Bodensonden“, mit `platine` nicht `Platine_Rev4.csv` und fuehrt
  messen/Messung/gemessen nicht zusammen (PG 18, Konfiguration `german`); geschaetzt 8–12 Tage statt 2–3.
  Messung Themenraum-Suche (Entwicklungs-PC, PG 18.6, erfundene Beitraege mit ~110 Woertern): 500 = 0,05 s,
  2.000 = 0,12–0,16 s, 10.000 = 0,6–0,8 s, 30.000 = 1,8–2,4 s. Prod nicht gemessen.
- **Zuordnung:** je Nachricht (Austausch, beide Seiten duerfen aendern) bzw. je Diskussion (Verfasser oder Admin).
  Aendern verschickt keine Mail und setzt `letzte_aktivitaet` **nicht** (verlaengert keine Frist).
- **Gemeinsam sind nur die Bezeichnungen** – alle Teilnehmenden sehen sie, also keine Personen- oder vertraulichen
  Firmennamen. Keine FK-Verbindung zwischen Austausch und Themenraeumen. Stillgelegt = nicht neu waehlbar,
  bestehende Zuordnungen bleiben.
- Suchwoerter stehen in der Adresse (GET) und damit 14 Tage im Server-Log (Datenschutzerklaerung Abschnitt 2);
  in der Datenbank werden sie nicht gespeichert.
- **Offline-Speicher (seit 16.12.2026):** `app/static/sw.js` speichert `/austausch*`, `/themen*`, `/login/*` und die
  persoenlichen Mail-Links (`/confirm/`, `/abmelden/`, `/newsletter/`) nie auf dem Geraet. Neue geschuetzte
  Adresse ausserhalb dieser Pfade und `/dashboard` → dort ergaenzen und `CACHE` hochzaehlen.
