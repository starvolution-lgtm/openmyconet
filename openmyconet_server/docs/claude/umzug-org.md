# Umzug auf www.openmyconet.org (Phase 2a, 25.12.2026)

> Vor Änderungen an Links, Hosts, Mails oder Admin-Schutz lesen. Auftrag, Plan und Berichte liegen im
> Kontrollzentrum unter `03_Website_Backend/Umstellung_org/`.

**Stand 28.12.2026:** Umgeschaltet (F3 freigegeben von Robby). Hauptadresse ist www.openmyconet.org, .de leitet per 302 dorthin. Dauerhaft (301) erst nach Freigabe F4, frühestens 04.01.2027. Bis dahin Rückweg mit `deploy/root_umschalten_org.sh zurueck`.

## Umschalten
- `.env`: `OMN_HAUPTDOMAIN=openmyconet.org`, danach `systemctl --user restart omn`. Ohne die Zeile gilt .de.
  Ein anderer Wert verhindert den Start. Rückweg: Zeile entfernen, neu starten.
- `BASE_URL` wird nicht mehr gelesen (steht noch in der Prod-`.env`, wirkungslos; alter Code bräuchte sie).
- Staging (`OMN_ENV=staging`) bleibt immer bei `staging.openmyconet.de`, Canonical folgt der Hauptdomain.

## Adressen: nur über `omn/adressen.py`
- `WEBSITE` (Canonical, Mails, PDFs), `LIVE` (Umgebung), `MITGLIEDER` (Links in Mitglieder-Mails), `ADMIN`,
  `PAYPAL_IPN`. In Vorlagen `{{ website }}` / `{{ website_text }}`. Keine festen Adressen im Code
  (`test_umzug_org.py::test_keine_festen_adressen_im_code`).
- Texte (`translations.json`, Seitentexte, `sitemap.xml`, `robots.txt`, MCC-Vorlagen) bleiben mit .de in den Dateien
  und werden beim Laden mit `anpassen()` umgestellt. E-Mail-Adressen, `api.` und `staging.` fasst es nie an.
- Bleibt auf `api.openmyconet.de`: Admin, Server-MCC, PayPal-IPN. E-Mail bleibt auf .de.
- Neue öffentliche Seite: `SEO.sprachen('/pfad', current_lang())` aus `site/_seo.html` in `{% block hreflang %}`, dazu der
  Eintrag in `app/static/sitemap.xml`. Jede Sprachfassung nennt sich selbst als Canonical (`tests/test_seo_kopf.py`).
- Staging sendet `X-Robots-Tag: noindex, nofollow` aus der App und aus nginx, dazu der Passwortschutz.
- Datenbankinhalte bleiben unverändert (alte Links laufen über die Weiterleitung).

## Regeln in `omn/umzug.py`
- **Admin-Sperre:** `/admin`, `/mcc`, `/login`, `/logout` auf jeder .org-Adresse 404, nie Weiterleitung. Gilt immer.
- **Alte Mitglieder-Links** auf `api.openmyconet.de`: nach dem Umschalten GET/HEAD per 302 auf dieselbe Seite unter .org.
  POST auf Anmeldelink/Einladung per 303, ohne einzulösen. `/api/`, IPN, `/confirm`, `/abmelden`, `/newsletter`,
  `/foerderer/danke`, `/foerderer/rechnung` bleiben dort.

## Für nginx (Phase 2b/3)
- `www.openmyconet.de`: nur GET/HEAD umleiten; **nicht** umleiten: `/api/`, `/sw.js`, `/admin`, `/mcc`, `/login`, `/logout`
  (die App schickt diese vier per 308 zu `api.openmyconet.de`; über .org endeten sie auf 404).
- `/sw.js` auf `www.openmyconet.de` nach dem Umschalten aus `sw-abbau.js` ausliefern.
- `.org`: Admin-Pfade zusätzlich sperren. Admin-Seiten auf api.openmyconet.de laden CSS/Schriften nach dem Umschalten von
  www.openmyconet.org: CORS-Header für Schriften und kein `Cross-Origin-Resource-Policy: same-site` auf statischen Dateien.
- `/robots.txt` und `/sitemap.xml` müssen aus Flask kommen, nicht von der Platte.

## Am Umschalttag außerdem
`.github/workflows/erreichbarkeit.yml`, `_App/adressen.py` im Kontrollzentrum (`HAUPTDOMAIN`), Datenschutz Abschnitt 3
(nach Robbys Freigabe des Textes).

## Landingpage
Seit 26.12.2026 auf Prod eingeschaltet (`OMN_LANDINGPAGE=1`), also vor dem Umzug (Entscheidung Robby). Beide Schalter sind unabhängig.

## Zertifikat und Webserver für .org (Phase 2b, ab 27.12.2026)
- Umgeschaltet am 28.12.2026 (F3, Commit `420a002`), 301 frühestens 04.01.2027 (F4).
- Zertifikat `openmyconet.org`, `www`, `api` (webroot `/var/www/html`, Selbsterneuerung geprüft 27.12.2026). Port 80 muss
  `/.well-known/acme-challenge/` für .org immer direkt ausliefern.
- **Nie** `_acme-challenge.www` oder `.api` anlegen, solange `www`/`api` nur über den Sammeleintrag `*` laufen: Der Name
  existiert dann im DNS, `*` gilt nicht mehr für ihn und die Adresse fällt aus.
- `deploy/root_umzug_org.sh` (root): `probe` ändert nichts, `einrichten` erst nach F2, `zertifikat`, `zurueck`.
- `deploy/root_umschalten_org.sh` (root): `probe` ändert nichts, `umschalten` erst nach F3 (DB-Sicherung, nginx, `.env`,
  Neustart, Prüfungen, bei Fehlern automatisch zurück), `zurueck` gilt nur im 302-Betrieb. `nginx_de_umgezogen.conf` muss
  bis auf die Zeilen mit `#umzug` der laufenden Datei entsprechen, sonst bricht das Skript ab.
