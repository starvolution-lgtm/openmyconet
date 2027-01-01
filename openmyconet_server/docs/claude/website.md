# Öffentliche Website: Frontend-Audit, llms.txt, Songtexte, Rechtstexte, Startseite

> Ausgelagert aus `openmyconet_server/CLAUDE.md` am 14.10.2026 (wörtlich übernommen).
> Vor Änderungen in diesem Bereich lesen; neue Erkenntnisse hier eintragen, nicht in CLAUDE.md.

### Frontend-Audit (`frontend-audit`-Job)
Startet die App per gunicorn gegen eine leere SQLite (`db.create_all()`, kein
Seed — die SSR-Seiten rendern ohne Daten) und prüft die 14 öffentlichen
`site/*.html`-Seiten mit **Lighthouse CI** (`lighthouserc.json`: performance,
accessibility, best-practices, seo) + **axe-core via pa11y-ci** (`.pa11yci.json`,
WCAG2AA). Der Job serviert die App mit `OMN_ASSET_BASE=/` → Lighthouse/pa11y
prüfen die **Repo**-CSS/JS, nicht die schon deployten. Reports als CI-Artifact
`frontend-audit`. **Lighthouse ist der harte Gate:** `accessibility` ≥ 0.95,
`best-practices` ≥ 0.90 (`/medien` = 96: der CI-Lauf hat die serververwalteten
mp3s nicht, der Player loggt einen 404), `seo` ≥ 0.98 (Ist-Score-Ratsche, Stand
2026-09 — bei stabiler Verbesserung hochziehen), `performance` nur `warn`
(Headless-CI-Score zu verrauscht). Der **axe/pa11y-Schritt blockiert ebenfalls**
(WCAG2AA über alle URLs = 0 Verstöße). Nur `color-contrast` ist in `.pa11yci.json`
per `ignore` aus (axe kann Kontrast über Hintergrundbildern/Verläufen nicht
berechnen → ~225 Falsch-Positive; den echten Kontrast prüft Lighthouse).
`audio-caption` ist **harter Gate** (seit den Songtexten, s. u.). Lokal:
Dev-Server mit `OMN_ASSET_BASE=/ SECRET_KEY=x python wsgi.py` starten, dann
`npx @lhci/cli autorun` bzw. `npx pa11y-ci`.

### Textfassung für KI-Assistenten (`/llms.txt`, seit 28.09.2026)
`omn/llms.py` erzeugt `/llms.txt` (Kurzbeschreibung, Einordnung „kein
Wirkungsnachweis“, Seitenliste DE+EN), `/llms-full.txt` (alle Texte Deutsch) und
`/llms-full-en.txt` (beide mit YAML-Frontmatter, `stand` = Dateidatum von `translations.json` = Commit-Zeit des Deploys) — zur Laufzeit aus `translations.json`, Themengruppen aus
`omn/wissensbasis.py` (gemeinsam mit `build_rag_index.py`, also dieselben wie beim
Chatbot). Header `X-Robots-Tag: noindex` + canonical auf die Startseite, Links immer
auf www. Neue öffentliche Seite → in `SEITEN_GRUPPEN` (und ggf. `GRUPPEN_SEITE`) nachtragen.
`/llms.txt` hat einen Block „Projekt-Eckdaten“ (`ECKDATEN`, nur Text-Keys, nichts frei
formuliert) plus Angaben aus dem **Impressum** (`app/static/impressum.html`, nur deutsch,
zur Laufzeit geparst: Anbieter ohne Straße/Telefon, E-Mail, Schutzrechte, Lizenz der
Messdaten CC BY 4.0). Impressum umgebaut → `test_impressum_angaben` schlägt an.
Tests `tests/test_llms.py` (prüfen auch, dass alle Keys und Seiten existieren).

### Songtexte / Musik-Player (WCAG 1.2.1)
Der Player (`<audio id="omn-audio">` in `site/base.html`, Track-Manifest
`OMN_TRACKS`, 6 Suno-Songs; seit 15.10.2026 „When the Data Flows“; Cover 1024 px WebP
+ 64-px-`-mini`) hat eine WebVTT-Songtextspur je Track
(`app/static/lyrics/*.vtt`, git-getrackt, klein). `<track kind="captions">` wird
von `loadTrack()` pro Track umgeschaltet und speist die Follow-along-Zeile
(`#omn-now-line`, `cuechange`, nur im grossen Player, `aria-hidden`). Die
barrierefreie Volltext-Fassung steht als `<details>`-Liste unter dem Player auf
`/medien.html` (`#songtexte`, i18n-Keys `musik_texte_label`/`musik_texte_hint`;
die Texte selbst bleiben englisches Original). `mimetypes.add_type('text/vtt',
'.vtt')` in `omn/__init__.py` sichert den MIME-Typ (Flask serviert die `.vtt`,
nicht nginx). Die Liedlängen stehen fest in `OMN_TRACKS` (`dauer`, Sekunden, seit 29.09.2026 — vorher wurden dafür beim Aufruf alle MP3s angeladen); neues Lied → `dauer` mitpflegen. Neue/korrigierte Zeilen: `.srt` → `.vtt` (`WEBVTT`-Header, `,`→`.`
im Zeitstempel) + den `<details>`-Block auf `medien.html` nachziehen.

### Musikvideos auf /medien.html (seit 30.12.2026)
Liste `MUSIKVIDEOS` in `omn/site_live.py`; je Video `video-<name>.mp4` (**serververwaltet**, nicht im Git, vor dem
Deploy per scp hochladen; ohne Datei erscheint das Video nicht), `video-<name>.webp` (Standbild, Git) und
`lyrics/<name>.vtt` (Git; Untertitelspur + Songtext unter dem Video). `preload="none"`, Service Worker lässt `.mp4`
aus. Video starten pausiert den Musik-Player und umgekehrt. Web-Fassung: ffmpeg `-crf 25 -maxrate 2500k +faststart`.
Statische Dateien liegen unter `/<datei>`, **nicht** `/static/<datei>` (`static_url_path=''`).

## Impressum + Datenschutz, Sprachwahl (seit 28.09.2026)
`/impressum.html` und `/datenschutz.html` sind SSR-Seiten (`site/rechtstext.html`, Routen
in `omn/site_live.py`), Texte in **`omn/rechtstexte.json`** fünfsprachig (bewusst nicht in
`translations.json`), geladen über `omn/rechtstexte.py`. **Rechtlich maßgeblich ist `de`**
(von Robby freigegeben 28.09.2026, Entwurf + Begründungen im Kontrollzentrum
`03_Website_Backend/Rechtstexte_Entwurf_2026-09.md`); en/nl/fr/es tragen oben den
Hinweis „nur zur Information“. Änderung am deutschen Text → Übersetzungen + `stand`
nachziehen; die Datenschutzerklärung nennt die Löschfristen (s. u.), Hosting (Hetzner
Helsinki), Mail (ALL-INKL), Chatbot (Anthropic, SCC; TIA im Kontrollzentrum) — bei
Änderungen daran den Text mitziehen. `fakten` (Name, Anschrift, Telefon, E-Mail) liest
auch `omn/llms.py`. Sprachwechsel auf diesen Seiten per Neuladen (`setLang` im Template).
**Sprachwahl einheitlich:** Flaggen-Klick (`omnSetLang` in `site/base.html`) schreibt
Cookie `omn_lang` **und** localStorage, `getLang()` liest Cookie vor localStorage; das
Datenlabor hat dieselben Flaggen (SVGs einmal in `omn/i18n.py` `FLAGGEN`). Footer per
`t()` (`footer_*`). Tests `tests/test_rechtstexte.py`.

## Startseite: Status-Badge + Mini-Dashboard (seit 29.09.2026)
Kein „aktiver Knoten“ mehr (die „1“ stand fest im HTML): Badge `status_badge_1..3`
(„Datenplattform steht · Hardware in Entwicklung · erste Messstandorte gesucht“, der letzte
Teil öffnet die Knoten-Bewerbung). Statt der Netzwerk-Animation ein **Mini-Dashboard mit
simulierten Daten**: Zeitraffer eines Tages (60 s) aus dem Sandbox-Szenario `baseline`
(nie Stimulation/Vergleich), Bio als Minutenmittel, Bodentemperatur/-feuchte stündlich.
Daten = **`app/static/startseite_vorschau.json`** (vorberechnet, keine DB-Abfrage pro
Aufruf; `is_simulated: true`, Szenario-/Generator-/Modellversion) aus `flask sandbox-vorschau
[--tag 2025-07-15 --standort SBX-DE-01]` (`omn/sandbox/vorschau.py`, nur PG mit Sandbox —
lokal mit der Testdatenbank auf Port 55432, der Generator ist deterministisch = Prod-Werte).
**Neue Szenario-/Generatorversion → Datei neu erzeugen**, `test_startseite_vorschau.py`
schlägt sonst an. Zeichnen: `app/static/startseite-vorschau.js` (SVG, keine Bibliothek, keine
style-Attribute), Wasserzeichen `vorschau_wasserzeichen` steht **im SVG, in jedem der drei
Felder**, Zeit = simulierte
Uhrzeit, `prefers-reduced-motion` → statischer Tag, läuft nur sichtbar (IntersectionObserver).
Badge: Punkt gold (grün las sich als „online“); eine Zeile je Aussage bei ≤ 900 px und immer
für FR/ES (`html:lang(...)`, `<html lang>` folgt dem Sprachumschalter), sonst hing ein „·“ am Zeilenende.
**Prototyp-Knoten:** `Knoten.prototyp` (Migration `2b6f1c9e7a30`, alle Zeilen des alten
Messwegs = TRUE); `/api/v1/status` zählt nur `prototyp=False`, `/api/v1/messung` (alte
Prototyp-Schnittstelle) ist seit 23.10.2026 abgeschaltet (410, keine API-Keys mehr); echtes Messnetz = BioComm-Dateneingang.

## Förderer: Zahlung, Freigabe, Rechnung (seit 23.10.2026)
PayPal-IPN setzt nur `zahlung_eingegangen` + `bezahlt_am` und schickt eine Eingangsbestätigung
**ohne** Rechnung. Rechnungsnummer, `rechnung_token`, PDF und Rechnungsmail entstehen erst bei
der Admin-Freigabe (`omn/foerderer.py::rechnung_ausstellen`, aufgerufen von `activate` in
`omn/admin/foerderer.py`) — Robby, 23.10.2026: abgelehnte Förderungen bekommen keine
Rechnung, sondern eine Erstattung in PayPal (Admin-Meldung erinnert daran). Kein Token in
URLs: Danke-Seite über die Session, Rechnungslink `?t=` wird sofort in die Session übernommen
und weggeleitet; Rechnungsnummer kommt aus der DB. Texte: `pay_note` in
`site/foerderer_antrag.html`, `f_form_note` in `translations.json`.

## Statusseite + OSM-Einwilligung (seit 23.10.2026)
`/status` (`omn/status_oeffentlich.py`, `site/status.html`): Website, Datenbank, Mailversand,
Datensicherung als ok/gestört/unbekannt, eigene billige Prüfungen mit 60-s-Cache — bewusst
**nicht** die Server-Ampel (die fragt PayPal/Mailserver ab und zeigt Interna). „unbekannt“
zählt nicht als Störung. Footer-Link in `site/base.html`, in `llms.txt` + Audit-Listen.
Bewerbungsformular (`site/index.html`): Karte + Nominatim-Adresssuche erst nach Klick auf
„Karte und Adresssuche aktivieren (OpenStreetMap)“ (`nodeOsmErlaubt`, gilt nur für den
Seitenaufruf); ohne Klick geht keine Anfrage an OSM, auch nicht beim Absenden.
Datenschutzerklärung Abschnitt `karte`: Einwilligung, Art. 6 Abs. 1 lit. a.

## Über den Initiator (seit 29.10.2026)
`/ueber-den-initiator` (`site/initiator.html`, `page-initiator.css`): Robbys persönliches Vorwort mit Porträt
und Unterschrift, Footer-Link „Über den Initiator“, in `llms.txt` + Audit-Listen. Dieselbe Seite dient im
wissenschaftlichen Austausch der Kenntnisnahme (Details `docs/claude/austausch.md`). Bilder klein halten:
Unterschrift absichtlich nur 300 px (nicht druckfähig), Originalscan nie auf den Server.

## Stand nach der Neuordnung (29./30.11.2026)
- **Alle öffentlichen Seiten** laufen auf `site/kombi_base.html`; das alte `site/base.html` und `register.css`
  sind gelöscht. Kleine Seiten (Kontakt, Status, Persönliche Worte, Presse) nutzen `kl-rahmen` aus
  `seiten/klein_seiten.css` – Inhalt an der gemeinsamen linken Kante (1180er-Raster), Textspalte 760 px.
- **Kästen**: zwei feste Innenabstände für alle Unterseiten (`kombi-rahmen.css`, Block „Einheitliche
  Innenabstände“): Hinweiskästen 18/22 px, große Einschübe 26/32 px. Neue Kastenklassen dort ergänzen.
- **Presse & Medien** `/presse`: seit 13.12.2026 Hauptbereich mit Unterseiten, siehe „Öffentlicher Pressebereich“ unten.
- **Unterstützer**: Startseite + Leiste „Unterstützt von“ zeigen Sporists **und** Hyphists gemeinsam
  (`zufalls_unterstuetzer`), `rel="sponsored"` nur bei Sporists; Hyphists mit Logo, Fachgebiet (`kat_*` in
  `unterstuetzer.json`), Beschreibung und Link. Logos in festem Feld (SVG ohne eigene Breite wurde 0 px).
- **Systemmitteilungen + Fehlerseiten**: `site/mitteilung.html` (Kontext marke/titel/absaetze/art/formular/
  links), Texte `omn/daten/seiten/mitteilungen.json`. Bestätigung, Abmelden, Einwilligung, „Diskussion nicht
  mehr folgen“, alte `/register`-Antwort, 400/403/404/405/429/500 (`omn/errors.py`; `/api`, `/admin`, `/mcc`
  behalten die schlichte Antwort; 500 fällt auf `fehler_500.html` zurück, wenn selbst das Rendern scheitert).
- **Sprache**: Server bleibt deterministisch (?lang → Cookie → de, kein Accept-Language). Seit 30.11.2026
  zeigt `kombi-rahmen.js` beim ersten Besuch einen **Sprachhinweis** in der Browsersprache (Texte
  `sprachhinweis_*` in `rahmen.json`), bewusst **kein** automatisches Umschalten (Google-Zuordnung,
  Lesesprache ≠ Browsersprache; Entscheidung Robby).
- **Handy-Menü** scrollt selbst (`max-height` + `overflow-y`), sonst waren untere Einträge unerreichbar.
- **Mitgliederbereich** (`dashboard_base.html` + `mitglieder.css`): Kopf/Fuß wie die Website, Reiter,
  Texte `omn/daten/seiten/mitglieder.json`; Datenlabor im selben Rahmen. Login-Link: GET zeigt nur
  „Jetzt anmelden“ (`dashboard_anmelden.html`), erst POST löst ein (Link-Scanner).

## „Finanzen & Transparenz“ (`/finanzen-und-transparenz`, Stufe B4b, 12.12.2026)
Nur sichtbar mit Schalter `transparenz_sichtbar` **und** gültigem Stand, sonst 404 (Details `buchhaltung.md`). Deshalb steht die
Seite **nicht** in `SEITEN_GRUPPEN` und nicht in der statischen `sitemap.xml`: `/sitemap.xml` und `/llms.txt` ergänzen sie zur
Laufzeit. `/sitemap.xml` ist seither eine Flask-Route, Grundlage bleibt `app/static/sitemap.xml`. Für Lighthouse/pa11y legt die
CI vorher erfundene Stände an (`tools/transparenz_testdaten.py`). Datenschutz: `ui.stand` und das Datum im letzten Abschnitt
müssen gleich `RECHTSTEXTE['stand']` sein (Test).

## Eigene Pressemitteilungen (Stufe P1, 13.12.2026)
Konzept + Freigabe im Kontrollzentrum `03_Website_Backend/Presse_Ausbau/`, Umsetzung in Stufen P1–P4. **P1 = Admin-Teil**
(`/admin/presse/mitteilungen`). Regeln in `omn/presse.py`, Routen in
`omn/admin/pressemitteilungen.py`, Tests `tests/test_pressemitteilungen.py`.
- Tabellen `pressemitteilung`, `pressemitteilung_fassung` (je Sprache, eigener Status entwurf/veroeffentlicht/archiviert),
  `pressemitteilung_link` (Portale wie openPR). Strikt getrennt von `presseeintrag` (Berichte Dritter).
- **Zwei Textstände je Fassung:** `titel/untertitel/teaser/inhalt` = Arbeitsfassung, `oeff_*` = öffentlicher Text.
  **Öffentliche Ausgaben lesen nur `oeff_*` und nur bei `presse.sichtbar(fassung)`** (Seite, PDF, Open Graph, Sitemap,
  llms.txt). Nur `veroeffentlichen()`/`uebernehmen()` kopieren, immer mit `stand` = genau der angesehene Text.
- Übersetzung (`uebersetzungsentwurf`) über `uebersetzung.ANBIETER`, sachlicher Ton, immer nur Entwurf; Quelle ist der
  öffentliche Text des Originals, sobald es veröffentlicht ist. Veröffentlichen verlangt den Haken „geprüft“.
- `slug` entsteht bei der ersten Veröffentlichung, bleibt für immer vergeben (auch nach Rücknahme; dann in P3: 410).
- Rechte: Entwürfe jeder Admin-Zugang, alles Öffentliche nur Superadmin. Löschen nur nie veröffentlichter Entwürfe.
- Quill 2 liefert Punktlisten als `<ol><li data-list="bullet">`; `_quill_listen` wandelt sie vor dem Bereinigen um.
- **Vor P3:** Was im Admin schon „Veröffentlicht“ ist, wird mit P3 sofort öffentlich → vorher durchsehen.

## Pressebilder (Stufe P2, 13.12.2026)
Admin-Teil (`/admin/presse/bilder`), Regeln + Dateien `omn/presse_bilder.py`, Routen `omn/admin/pressebilder.py`, Tests
`tests/test_pressebilder.py`. Tabellen `pressebild`, `pressebild_text` (je Sprache); `pressemitteilung_fassung.bild_id` =
Arbeitsstand, `oeff_bild_id` = öffentlich.
- Ablage `instance/uploads/presse/<zufall>/` (in der Sicherung enthalten). `quelle` + `vorschau` nur für den Admin;
  `download`, `web-480/960/1600`, `og` entstehen erst bei der **Freigabe** und werden bei der **Rücknahme gelöscht**.
- **Öffentlich nur über** `presse.oeffentliches_bild(fassung)` (Seite, PDF, Open Graph, strukturierte Daten) und
  `presse_bilder.oeffentliche_datei(bild, name)` (Auslieferung). Adressen **ohne Dateiendung** und `no-cache`
  (nginx hält `.jpg` 30 Tage); `/presse` ist in `sw.js` ausgenommen.
- Hochladen entfernt alle versteckten Angaben; Freigabe schreibt Urheber, Nachweis, Nutzung, KI-Quelle (EXIF + XMP) hinein.
- **Bildart** (`art`) und **Entwicklungsstand** sind getrennt; beide stehen immer sichtbar am Bild (`pb_art_*`, `pb_stand_*`
  in `presse.json`). Freigegebene Bilder sind gesperrt, nur Texte weiterer Sprachen lassen sich ergänzen (Superadmin).

## Kopfzeile: Schwellen (13.12.2026)
„Menü“-Knopf bis **1120 px** (`kombi.css` + `kombi-rahmen.css`, gleiche Schwelle), 1121–1280 px engere Abstände, der übrige
Seitenaufbau schaltet weiter bei 980 px um. Vorher lief der Kopf bis ~1160 px rechts über den Rand (FR/ES am breitesten).
Neuer oder längerer Menüpunkt → in allen 5 Sprachen bei 1121 px nachmessen (`scrollWidth` ≤ `clientWidth`, einzeilig).

## Roman „Das letzte Korn“ / „The Last Grain“ (14.12.2026)
`/medien.html#buch` bietet immer beide Ausgaben an: `Das_letzte_Korn_DE.pdf`, `The_Last_Grain_EN.pdf` (serververwaltet, nicht
im Git, **vor** dem Deploy nach `app/static/` auf Staging + Prod laden). Neue Fassung = Datei gleichen Namens überschreiben.
Die alte Adresse `Das letzte Korn_Komplett_down.pdf` leitet auf die deutsche Ausgabe um.

## Öffentlicher Pressebereich (Stufe P3, 13.12.2026)
Routen + Daten `omn/presse_seite.py` (Blueprint `presse_seite`), PDF `omn/presse_pdf.py`, Vorlagen `site/presse*.html`,
`site/pressemitteilung.html`, `site/_presse_makros.html`, Texte `omn/daten/seiten/presse.json`, Tests `tests/test_presse_seite.py`.
- `/presse` (Übersicht), `/presse/mitteilungen/<slug>` + `/pdf`, `/presse/bilder` + `/presse/bilder/<id>/<name>`,
  `/presse/themenberichte` (Berichte Dritter über Mykorrhiza allgemein; 404 ohne Einträge). Menüpunkt „Presse & Medien“
  zeigt auf `/presse`, `/medien.html` hat seit 14.12.2026 wieder einen eigenen Menüpunkt „Medien“ (dazu Fußzeile).
- `presseeintrag.bezug`: `thema` (Themenberichte) oder `openmyconet` (Abschnitt „OpenMycoNet in den Medien“, erscheint nur mit
  veröffentlichten Einträgen); `art` = Artikel/Interview/Podcast/Video.
- Eine Mitteilungsseite ist komplett in der Sprache ihrer Fassung, Sprachwahl und hreflang zeigen nur sichtbare Fassungen
  (`sprach_ziele` in `kombi_base.html`). Entwurf/unbekannt 404, zurückgenommen 410 ohne Inhalt (auch PDF), archiviert bleibt.
- Das PDF wird bei jedem Abruf aus `oeff_*` erzeugt, nie gespeichert; Schrift Roboto (`omn/daten/schriften/`, Apache 2.0).
  SVG-Logos fehlen im PDF und als Vorschaubild für soziale Netzwerke. Admin: „PDF (Entwurf)“ mit Aufdruck.
  Seitenumbruch: Bild wird nur verkleinert (`BILDHOEHEN`), wenn dadurch eine Seite wegfällt; Zwischenüberschriften stehen nie
  allein am Seitenende; „Über OpenMycoNet“ und Pressekontakt bleiben je für sich zusammen.
- Pressekontakt kommt aus `RECHTSTEXTE['fakten']`. **Presse-Adresse: einzige Stelle `PRESSE_MAIL` in `omn/presse_seite.py`**
  (None = kontakt@); `presse@openmyconet.de` erst eintragen, wenn das Postfach eingerichtet und getestet ist (Test anpassen). Textbaustein „Über OpenMycoNet“ = `ueber_1`/`ueber_2` (an Projektstand anpassen!).
- Sitemap + `/llms.txt` nehmen sichtbare Mitteilungen automatisch auf. Audit: `tools/presse_testdaten.py` (nur CI/lokal,
  in `deploy-exclude.txt` ausgeschlossen). Steckbrief-Knöpfe erscheinen nur, wenn die PDFs auf dem Server liegen.

## Landingpage „Entdeckungsreise“ (26.12.2026, Schalter `OMN_LANDINGPAGE`)
- **Schalter** in der `.env`: `OMN_LANDINGPAGE=1` + `systemctl --user restart omn` (`omn-staging`). Ohne die Zeile steht unter
  `/` die bisherige Startseite, `/startseite` leitet mit 302 dorthin (nie 301, der Browser merkt es sich). An: Landingpage
  unter `/`, bisherige Startseite unter `/startseite`. Tabelle im Kopf von `omn/landingpage.py`.
- **Verweise auf die bisherige Startseite immer über `fachstart()`** (Jinja + Python), nie fest `/` oder `/startseite`. Daran
  hängen Logo, Canonical/hreflang, Sitemap und llms.txt; beide Zustände prüft `tests/test_landingpage.py`.
- Vorlage `site/landing.html` ist eigenständig (nicht `kombi_base.html`): ohne Player, Chatbot, FAQ. Gestaltung und Skript in
  `app/static/landing/`, Texte in `omn/daten/seiten/landing.json` (`js_…` = Texte für `landing.js`). Alle Texte stehen im
  HTML, `landing.js` blendet nach Adresse (`#reise1` … `#reise7`, `#projekt`, `#wege`, `#themen`) um.
- Karte „Ich kenne die Grundlagen“ führt seit 01.01.2027 nach `/was-wir-herausfinden` (Robby), nicht mehr nach `#projekt`. Der
  Projektüberblick `#projekt` bleibt über „Verstehen“ im Menü und in den Kapiteln.
- Alte Sprungmarken der Startseite (`/#fragen` …) leitet `landing.js` (`FACH_MARKEN`) nach `/startseite` weiter.
- Schrift in `landing.css` nie unter 12px (Hinweise auf Simulation/KI-Bilder, Nody M5); Regeln am Dateiende, Test
  `test_hinweise_mindestens_12px`. Nach Textänderungen Kapitel 3 + 4 bei 320px in allen Sprachen ansehen.
- News-Verweise über Slugs in `landingpage.NEWS`: Artikel in der Seitensprache, sonst der deutsche mit „(auf Deutsch)“.
- Alle Kurven sind erfunden, alle Bilder KI-generiert: Kennzeichnung nie entfernen (Test). CI prüft mit Schalter an.
- Diagramme und Knöpfe bei Textänderungen auch bei 320/390 px ansehen (lange Übersetzungen).

## Messknotenübersicht, Schritt 1: Testknoten Hoherodskopf (31.12.2026)
- `/dashboard/knotenbetreiber/testknoten` (`omn/testknoten.py`, `dashboard_testknoten.html`, `dashboard-testknoten.css/.js`),
  nur Deutsch. Muster für die spätere Übersicht eines Messknotens; dort steht kein Messgerät. Gelbes Band, Kennzeichen
  echt/Modell/Beispiel und Quellenangaben (DWD, Copernicus) nie entfernen (Test).
- **Zugang nur Superadmin + Mitgliedskonten aus `TESTKNOTEN_NUTZER`** (`.env`, Kontonummern mit Komma, danach Neustart), geprüft bei
  Seite und jeder Datendatei. Auf Prod gilt die Admin-Sitzung auf .org nicht: dort nur über ein eingetragenes Mitgliedskonto.
- **Daten nicht im Git** (Repository öffentlich): `daten.json`, `sat.json`, `sat.webp` liegen in `instance/testknoten/` und werden
  je Umgebung von Hand kopiert. Fehlen sie, zeigt die Seite einen Hinweis. Kein Abruf bei DWD/Copernicus, keine Tabelle.
- Prod erst nach Robbys ausdrücklicher Freigabe: bis dahin dort weder Daten noch `TESTKNOTEN_NUTZER`.
