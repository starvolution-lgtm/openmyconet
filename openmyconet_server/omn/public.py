"""Oeffentliche Routen + Sicherheits-Header/CSP-Nonce-Hooks + asset()-Helfer.

Bis 2026-09 stand das alles direkt in app.py auf dem Modul-`app`-Singleton. Mit
der App-Factory (create_app) wandert es hierher: `register(app)` bindet die
Routen/Hooks/Jinja-Globals an die uebergebene App. Bewusst KEIN Blueprint --
so bleibt `url_for('news')` / `url_for('news_detail')` in den Templates bar
(kein `public.`-Praefix noetig).
"""
import logging
import os
import secrets
from datetime import timedelta

import bleach
from flask import Response, current_app, g, redirect, render_template, request, url_for

from omn import adressen, landingpage, zeit
from omn.extensions import db
from omn.models import ContentBlock, Knoten, Messung, News, Nutzer
from omn.registrierung import FEHLER_BEREITS_REGISTRIERT, register_nutzer_core
from omn.seitentexte import Seitentexte
from omn.spam_schutz import ip_erlaubt

NEWS_PRO_SEITE = 12


# --- asset()/live() ---------------------------------------------------------
# asset() haengt einen ?v=<mtime>-Query-Parameter an -- nginx liefert statische
# Dateien mit 30-Tage-Cache, ohne Versionierung bliebe jede Aenderung fuer
# wiederkehrende Besucher bis zu 30 Tage unsichtbar. Der Parameter aendert sich
# automatisch bei jedem Deploy, der die Datei anfasst.
def _asset_version(path):
    try:
        return int(os.path.getmtime(os.path.join(current_app.static_folder, path)))
    except OSError:
        return 0


def _asset_url(path):
    # Assets liegen normal unter www.openmyconet.de (nginx, 30-Tage-Cache).
    # OMN_ASSET_BASE biegt den Ursprung um -- gesetzt vom Frontend-Audit-Job der
    # CI, der die App lokal serviert und die echten Repo-CSS/JS pruefen soll
    # (nicht die bereits deployten). Staging hat eine eigene nginx-Static-Route
    # (deploy/nginx_staging_site.conf) und damit eigene, ggf. noch nicht auf
    # Prod deployte CSS/JS/Bilder -- ohne diese Unterscheidung testete Staging
    # also immer die BEREITS AUF PROD LIVE Assets, nie die eigenen frisch
    # deployten (analog zum live()-Fix fuer die Nav-Links).
    base = (os.getenv('OMN_ASSET_BASE') or adressen.LIVE).rstrip('/') + '/'
    # asset('') wird als Praefix fuer clientseitige String-Verkettung genutzt
    # (OMN_ASSET_BASE in site/base.html) -- dafuer keine Query-Versionierung.
    if not path:
        return base
    return f'{base}{path}?v={_asset_version(path)}'


_log = logging.getLogger(__name__)

# --- Sicherheits-Header ----------------------------------------------------
# style-src + script-src kommen seit 2026-09-06 OHNE 'unsafe-inline' aus
# (Nonce-basiert fuer Inline-<script>, alle .style.-Zuweisungen + on*-Attribute
# migriert). Vorgeschichte siehe git-Historie / CLAUDE.md.
#
# asset()/live() verlinken Assets IMMER absolut auf www.openmyconet.de,
# api_content() laeuft ueber api.openmyconet.de -- fuer Besucher der nackten
# Domain openmyconet.de sind das andere Origins als 'self'. Alle drei Domains
# muessen daher explizit erlaubt werden.
_EIGENE_DOMAINS = ' '.join(adressen.EIGENE_URSPRUENGE)
_CSP = (
    f"default-src 'self' {_EIGENE_DOMAINS}; "
    # __CSP_NONCE__ wird in _sicherheits_header pro Response durch g.csp_nonce
    # ersetzt. Kein 'unsafe-inline' -- Inline-<script> nur mit Nonce.
    f"script-src 'self' 'nonce-__CSP_NONCE__' {_EIGENE_DOMAINS}; "
    f"style-src 'self' {_EIGENE_DOMAINS}; "
    f"font-src 'self' {_EIGENE_DOMAINS}; "
    f"img-src 'self' data: {_EIGENE_DOMAINS} https://*.tile.openstreetmap.org; "
    f"media-src 'self' {_EIGENE_DOMAINS}; "
    # tile.openstreetmap.org auch hier: der Service Worker leitet Ressourcen per
    # fetch() weiter, das prueft der Browser gegen connect-src. Leaflet + Quill
    # liegen seit 09/2026 selbst gehostet unter /vendor/ ('self').
    f"connect-src 'self' {_EIGENE_DOMAINS} https://nominatim.openstreetmap.org https://*.tile.openstreetmap.org; "
    "frame-ancestors 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    # eigene Domains: nach dem Umzug fuehrt das Absenden auf api.openmyconet.de per Weiterleitung zu .org
    f"form-action 'self' {_EIGENE_DOMAINS} https://www.paypal.com https://www.sandbox.paypal.com; "
    # Verstoesse melden (seit 23.10.2026): report-uri fuer aeltere Browser, report-to
    # (Reporting-Endpoints-Header) fuer neuere. Empfang: _csp_bericht().
    "report-uri /api/csp-bericht; "
    "report-to csp"
)
_REPORTING_ENDPOINTS = 'csp="/api/csp-bericht"'   # relativ: Staging meldet an Staging
_CSP_BERICHT_MAX = 8 * 1024   # Berichte sind wenige hundert Byte; alles darueber verwerfen

# Permissions-Policy: schaltet Browser-Features ab, die die Seite nirgends nutzt
# (geprueft: kein geolocation/mediaDevices/PaymentRequest/usb/... im Frontend).
# Reine Defense-in-Depth gegen ein spaeter kompromittiertes Drittskript.
_PERMISSIONS_POLICY = (
    "geolocation=(), camera=(), microphone=(), payment=(), usb=(), "
    "bluetooth=(), serial=(), hid=(), midi=(), magnetometer=(), gyroscope=(), "
    "accelerometer=(), autoplay=(self), fullscreen=(self)"
)
# interest-cohort (FLoC) am 29.11.2026 entfernt: Google hat FLoC eingestellt, Browser melden das Feld
# als unbekannt („Error with Permissions-Policy header: Unrecognized feature“).


def _csp_nonce_erzeugen():
    """Pro Response ein frischer CSP-Nonce. Jeder Inline-<script>-Block traegt
    ihn als nonce="{{ csp_nonce }}"; _sicherheits_header setzt denselben Wert in
    die script-src-Direktive ein."""
    g.csp_nonce = secrets.token_urlsafe(16)
    g.pop('csp_override', None)  # Ausnahme gilt nur fuer die Antwort, die sie setzt


def _csp_nonce_bereitstellen():
    return {'csp_nonce': g.get('csp_nonce', '')}


def _sicherheits_header(response):
    nonce = g.get('csp_nonce') or secrets.token_urlsafe(16)
    # Einzelne Antworten duerfen eine eigene, engere Policy setzen (g.csp_override),
    # z. B. die Mail-Vorschau im Server-MCC: Inline-Styles ja, Skripte gar nicht.
    response.headers['Content-Security-Policy'] = (g.get('csp_override')
                                                   or _CSP.replace('__CSP_NONCE__', nonce))
    response.headers['Reporting-Endpoints'] = _REPORTING_ENDPOINTS
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    # HSTS: erzwingt HTTPS im Browser fuer 1 Jahr. Ohne 'preload' -- das erst
    # nach laengerer stabiler Laufzeit + bewusster Anmeldung bei hstspreload.org.
    response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    response.headers['Permissions-Policy'] = _PERMISSIONS_POLICY
    # Isoliert cross-origin geoeffnete Fenster (Spectre-artige Side-Channels).
    response.headers['Cross-Origin-Opener-Policy'] = 'same-origin'
    # Fremde Seiten duerfen unsere (von Flask erzeugten) Antworten nicht per <img>/
    # <script> einbetten und so auslesen; www/api/Apex sind same-site (seit 23.10.2026).
    # Statische Dateien liefert nginx direkt aus -- die betrifft das nicht.
    response.headers['Cross-Origin-Resource-Policy'] = 'same-site'
    umgebung = current_app.config.get('OMN_ENV', 'prod')
    if umgebung != 'prod':
        response.headers['X-OMN-Env'] = umgebung
        response.headers['X-Robots-Tag'] = 'noindex, nofollow'   # Staging nie in Suchmaschinen (nginx sagt es auch)
    return response


# security.txt (RFC 9116). Als Route statt statischer Datei, weil nginx
# /.well-known/ je nach Config ausblendet. 'Expires' beim Start auf ~13 Monate
# in die Zukunft -- solange die App regelmaessig neu deployt wird, laeuft die
# Datei nie ab.
_SECURITY_EXPIRES = (zeit.utcnow() + timedelta(days=395)).strftime('%Y-%m-%dT00:00:00.000Z')
_SECURITY_TXT = (
    "Contact: mailto:kontakt@openmyconet.de\n"
    f"Expires: {_SECURITY_EXPIRES}\n"
    "Preferred-Languages: de, en\n"
    "Policy: https://github.com/starvolution-lgtm/openmyconet/blob/main/SECURITY.md\n"
    f"Canonical: {adressen.WEBSITE}/.well-known/security.txt\n"
)


def _csp_bericht():
    """Empfang fuer CSP-Verstossberichte der Browser (report-uri/report-to).
    Nur ins Log (Journal), nicht in die DB: knapp, ohne IP, je IP begrenzt.
    Antwortet immer 204 -- ein Browser wertet die Antwort nicht aus."""
    if (request.content_length or 0) > _CSP_BERICHT_MAX:
        return '', 204
    if not ip_erlaubt(request.remote_addr, 'csp_bericht', limit=30, window=3600):
        return '', 204
    daten = request.get_json(force=True, silent=True)
    berichte = []
    if isinstance(daten, dict) and isinstance(daten.get('csp-report'), dict):   # report-uri
        berichte = [daten['csp-report']]
    elif isinstance(daten, list):                                               # report-to
        berichte = [b.get('body') for b in daten if isinstance(b, dict) and isinstance(b.get('body'), dict)]
    for b in berichte[:10]:
        direktive = b.get('violated-directive') or b.get('effectiveDirective') or '?'
        blockiert = b.get('blocked-uri') or b.get('blockedURL') or '?'
        seite = b.get('document-uri') or b.get('documentURL') or '?'
        _log.warning('CSP-Verstoss: %s blockiert %s auf %s',
                     str(direktive)[:80], str(blockiert)[:200], str(seite)[:200])
    return '', 204


def _security_txt():
    return _SECURITY_TXT, 200, {'Content-Type': 'text/plain; charset=utf-8'}


def _zu_gross(_e):
    """Werkzeugs nackte 'Request Entity Too Large'-Seite durch eine
    verstaendliche ersetzen (MAX_CONTENT_LENGTH ueberschritten). Kein Inline-JS
    -- die CSP der Seite verbietet 'unsafe-inline'/javascript:-Links."""
    mb = (request.max_content_length or current_app.config['MAX_CONTENT_LENGTH']) // (1024 * 1024)
    zurueck = request.path if request.path.startswith('/admin') else '/'
    return (
        f'<!doctype html><html lang=de><meta charset=utf-8>'
        f'<title>Datei zu gross</title>'
        f'<h1>Datei zu gross</h1>'
        f'<p>Der Upload ueberschreitet {mb}&nbsp;MB. Bitte das Bild verkleinern '
        f'(z.&nbsp;B. am Handy die Bildgroesse reduzieren) und erneut versuchen.</p>'
        f'<p><a href="{zurueck}">&larr; zurueck</a></p>',
        413,
        {'Content-Type': 'text/html; charset=utf-8'},
    )


# --- Oeffentliche Routen -------------------------------------------------
# '/' + die Hauptseiten-Routen liegen in site_live.py.

def _mitteilung_sprache(nutzer=None):
    """?lang= hat Vorrang, sonst die Sprache des Kontos (Link kommt aus dessen Mail), sonst Website-Sprache."""
    from omn.i18n import LANGS
    wahl = request.args.get('lang')
    if wahl in LANGS:
        return wahl
    if nutzer is not None and nutzer.sprache in LANGS:
        return nutzer.sprache
    return getattr(g, 'lang', 'de')


def _mitteilung(lang, status=200, **kontext):
    """Systemmitteilung im Stil der Website (site/mitteilung.html, 30.11.2026)."""
    g.lang = lang
    return render_template('site/mitteilung.html', **kontext), status, {'X-Robots-Tag': 'noindex, nofollow'}


def _ersetzen(text, nutzer):
    return text.replace('{name}', nutzer.name or '').replace('{email}', nutzer.email or '')


def _zur_website(lang, T):
    return ('/' + ('' if lang == 'de' else f'?lang={lang}'), T('zur_website'))


def neuen_nutzer_registrieren():
    # GET: Anmeldung steht seit der Website-Neuordnung (Etappe 4, 28.11.2026) auf /mitmachen#mycelist.
    # POST bleibt fuer alte Formulare; Antwort seit 30.11.2026 als Systemmitteilung im Stil der Website.
    if request.method == 'GET':
        return redirect(url_for('site_live.mitmachen', **request.args) + '#mycelist', code=301)
    lang = _mitteilung_sprache()
    T = Seitentexte('mitteilungen', lang)
    kontext = dict(marke=T('marke_konto'), titel=T('register_titel'), links=[_zur_website(lang, T)])
    # Sicherheitspruefung 30.11.2026: hier fehlten Honigtopf und IP-Grenze -> beliebig viele
    # Bestaetigungsmails an fremde Adressen moeglich. Jetzt wie /api/register (gemeinsames Limit).
    if request.form.get('website'):
        return _mitteilung(lang, absaetze=[T('register_danke')], art='ok', **kontext)
    if not ip_erlaubt(request.remote_addr, 'register'):
        return _mitteilung(lang, 429, absaetze=[T('register_fehler')], art='fehler', **kontext)
    name = request.form.get('name', '').strip()
    email = request.form.get('email', '').strip().lower()
    sprache = request.form.get('sprache', lang)
    land = request.form.get('land', '').strip()
    gruppe = request.form.get('gruppe', 'allgemein')
    nutzer, fehler = register_nutzer_core(name, email, sprache, land, gruppe, ip=request.remote_addr)
    if nutzer or fehler == FEHLER_BEREITS_REGISTRIERT:
        # Keine Auskunft, ob die Adresse schon existiert (siehe api_register).
        return _mitteilung(lang, absaetze=[T('register_danke')], art='ok', **kontext)
    return _mitteilung(lang, 400, absaetze=[T('register_fehler')], art='fehler', **kontext)


def confirm(token):
    """Bestaetigungslink aus der Registrierungsmail. Seit 30.11.2026 eine Seite im Stil der Website
    (vorher nackter deutscher Text), Sprache des Kontos, mit Weg in den Mitgliederbereich."""
    nutzer = Nutzer.query.filter_by(token=token).first()
    lang = _mitteilung_sprache(nutzer)
    T = Seitentexte('mitteilungen', lang)
    mit_lang = '' if lang == 'de' else f'?lang={lang}'
    if not nutzer:
        return _mitteilung(lang, 404, marke=T('marke_konto'), titel=T('ungueltig_titel'),
                           absaetze=[T('ungueltig_bestaetigung')], art='fehler',
                           links=[('/mitmachen' + mit_lang + '#mycelist', T('zur_registrierung')),
                                  _zur_website(lang, T)])
    links = [('/dashboard/login' + mit_lang, T('zum_mitgliederbereich')), _zur_website(lang, T)]
    if nutzer.bestaetigt:
        return _mitteilung(lang, marke=T('marke_konto'), titel=T('schon_titel'), absaetze=[T('schon_text')],
                           art='ok', links=links)
    nutzer.bestaetigt = True
    db.session.commit()
    return _mitteilung(lang, marke=T('marke_konto'), titel=_ersetzen(T('bestaetigt_titel'), nutzer),
                       absaetze=[T('bestaetigt_text'), T('bestaetigt_anmelden')], art='ok', links=links)


def abmelden(token):
    """Tokengesicherter E-Mail-Abmelde-Link aus jeder Rundmail. GET zeigt eine
    Bestaetigungsseite (kein Auto-Opt-out durch Mail-Client-/Scanner-Prefetch,
    die machen GET); erst POST setzt `keine_mails`. Kein CSRF-Schutz (wie die
    anderen public-Routen) -- der geheime Token in der URL ist die Autorisierung.
    Seit 30.11.2026 im Stil der Website, Sprache des Kontos."""
    nutzer = Nutzer.query.filter_by(token=token).first()
    lang = _mitteilung_sprache(nutzer)
    T = Seitentexte('mitteilungen', lang)
    website = _zur_website(lang, T)
    if not nutzer:
        return _mitteilung(lang, 404, marke=T('marke_mails'), titel=T('ungueltig_titel'),
                           absaetze=[T('abmelden_ungueltig')], art='fehler', links=[website])
    if request.method == 'POST':
        nutzer.keine_mails = True
        db.session.commit()
        return _mitteilung(lang, marke=T('marke_mails'), titel=T('abmelden_fertig_titel'), art='ok',
                           absaetze=[_ersetzen(T('abmelden_fertig_text'), nutzer), T('abmelden_fertig_text2')],
                           links=[website])
    return _mitteilung(lang, marke=T('marke_mails'), titel=T('abmelden_titel'),
                       absaetze=[_ersetzen(T('abmelden_frage'), nutzer)],
                       formular={'aktion': url_for('abmelden', token=token), 'knopf': T('abmelden_knopf')},
                       links=[(website[0], T('abmelden_nein'))])


def newsletter_einwilligen(token):
    """Einwilligungslink in Rund-Mails (aus der Mail bei erneuter Registrierung
    mit Haekchen bzw. der einmaligen Nachfrage an Bestandsnutzer). Wie
    `abmelden`: GET fragt nur (Prefetch-sicher), erst POST willigt ein und
    speichert den Zeitpunkt als Nachweis. Der Klick beweist zugleich, dass die
    Adresse der Person gehoert -> auch `bestaetigt`. Seit 30.11.2026 im Stil der Website."""
    nutzer = Nutzer.query.filter_by(token=token).first()
    lang = _mitteilung_sprache(nutzer)
    T = Seitentexte('mitteilungen', lang)
    website = _zur_website(lang, T)
    if not nutzer:
        return _mitteilung(lang, 404, marke=T('marke_mails'), titel=T('ungueltig_titel'),
                           absaetze=[T('einwilligen_ungueltig')], art='fehler', links=[website])
    if request.method == 'POST':
        nutzer.keine_mails = False
        nutzer.bestaetigt = True
        nutzer.newsletter_einwilligung_am = zeit.utcnow()
        db.session.commit()
        return _mitteilung(lang, marke=T('marke_mails'), titel=_ersetzen(T('einwilligen_fertig_titel'), nutzer),
                           art='ok', links=[website],
                           absaetze=[_ersetzen(T('einwilligen_fertig_text'), nutzer), T('einwilligen_fertig_text2')])
    return _mitteilung(lang, marke=T('marke_mails'), titel=T('einwilligen_titel'),
                       absaetze=[_ersetzen(T('einwilligen_frage'), nutzer)],
                       formular={'aktion': url_for('newsletter_einwilligen', token=token),
                                 'knopf': T('einwilligen_knopf')},
                       links=[(website[0], T('einwilligen_nein'))])


def news_exzerpt(inhalt, laenge=200):
    text = bleach.clean(inhalt, tags=[], strip=True).strip()
    text = ' '.join(text.split())
    if len(text) <= laenge:
        return text
    return text[:laenge].rsplit(' ', 1)[0] + '…'


def _tag_treffer(spalte, tag):
    """Exaktes Tag-Match in der Komma-Liste News.tags (kein eigenes Tag-Modell) --
    ein reines LIKE '%tag%' wuerde z.B. 'myco' auch in 'mycology' finden. Deckt die
    vier moeglichen Positionen ab; LIKE-Sonderzeichen im Tag werden escaped."""
    escaped = tag.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return db.or_(
        spalte == tag,
        spalte.like(f'{escaped},%', escape='\\'),
        spalte.like(f'%,{escaped}', escape='\\'),
        spalte.like(f'%,{escaped},%', escape='\\'),
    )


def news():
    # Kein ?sprache= im Request (erster Aufruf ueber die Navigation) -> Default
    # auf die aktuelle Seitensprache (g.lang); 'alle' ist der explizite Opt-out
    # dafuer (Auswahl "Alle" im Formular), keine weitere Bedeutung.
    if 'sprache' in request.args:
        filter_sprache = request.args.get('sprache', '').strip()
    else:
        filter_sprache = g.lang
    filter_tag = request.args.get('tag', '').strip()
    page = request.args.get('page', 1, type=int)

    query = News.query
    if filter_sprache and filter_sprache != 'alle':
        query = query.filter_by(sprache=filter_sprache)
    if filter_tag:
        query = query.filter(_tag_treffer(News.tags, filter_tag))

    pagination = query.order_by(News.reihenfolge.desc(), News.veroeffentlicht.desc()).paginate(
        page=page, per_page=NEWS_PRO_SEITE, error_out=False
    )
    for n in pagination.items:
        n.exzerpt = news_exzerpt(n.inhalt)
    return render_template('news.html', pagination=pagination, filter_sprache=filter_sprache,
                           filter_tag=filter_tag, current_page='news')


def news_detail(slug):
    artikel = News.query.filter_by(slug=slug).first_or_404()
    beschreibung = artikel.untertitel or news_exzerpt(artikel.inhalt, 160)
    bild_url = None
    if artikel.bild_dateiname:
        bild_url = adressen.LIVE + url_for('static', filename='uploads/news/' + artikel.bild_dateiname)
    return render_template('news_detail.html', artikel=artikel, beschreibung=beschreibung,
                           bild_url=bild_url, current_page='news')


def news_sitemap():
    alle_news = News.query.order_by(News.reihenfolge.desc(), News.veroeffentlicht.desc()).all()
    xml = render_template('news_sitemap.xml', news_liste=alle_news)
    return Response(xml, mimetype='application/xml')


def robots_txt():
    """app/static/robots.txt mit der Hauptdomain (/sitemap.xml: omn/transparenz_seite.py)."""
    with open(os.path.join(current_app.static_folder, 'robots.txt'), encoding='utf-8') as f:
        return Response(adressen.anpassen(f.read()), mimetype='text/plain')


def api_messung():
    """Abgeschaltet seit 23.10.2026 (Sicherheitsdurchsicht Paket 2): die alte
    PROTOTYP-Schnittstelle fuer einzelne Messwerte (Knoten.api_key, Tabelle messung).
    Alle Knoten dieses Wegs waren Knoten.prototyp; das echte Messnetz nutzt
    POST /api/v2/biocomm/paket (omn/eingang). 410 statt 404, damit ein altes Geraet
    eine eindeutige Antwort bekommt. Bestehende Messungen bleiben lesbar."""
    return {'fehler': 'Diese Schnittstelle ist abgeschaltet. Bitte /api/v2/biocomm/paket verwenden.'}, 410


def api_status():
    # Seit 29.09.2026 ohne Prototyp-/Testknoten: vorher meldete die Schnittstelle den
    # Prototyp als "knoten": 1, obwohl es noch kein Messnetz gibt.
    echte = Knoten.query.filter_by(prototyp=False, aktiv=True)
    return {
        'status': 'online',
        'knoten': echte.count(),
        'messungen': Messung.query.join(Knoten).filter(Knoten.prototyp.is_(False)).count(),
        'hinweis': 'Messnetz im Aufbau; Prototyp- und Testknoten werden nicht mitgezaehlt.',
    }


def api_spenden():
    """Abgeschaltet (P10, Robby 12.12.2026): liefert unabhaengig von der Balkenquelle nie einen Betrag, bis ueber eine
    oeffentliche Anzeige ausdruecklich entschieden ist. Liest deshalb weder Spende noch Veroeffentlichungsstaende."""
    return {'sichtbar': False}


def api_content(schluessel):
    sprache = request.args.get('sprache', 'de')
    block = ContentBlock.query.filter_by(schluessel=schluessel, sprache=sprache).first()
    if not block:
        return {'fehler': 'Nicht gefunden'}, 404
    return {'schluessel': block.schluessel, 'sprache': block.sprache, 'inhalt': block.inhalt}


def api_content_bulk():
    # Namensraum-Konvention: schluessel ist "<seite>_<key>" (z.B. "index_about_p1").
    seite = request.args.get('seite', '').strip()
    sprache = request.args.get('sprache', 'de')
    query = ContentBlock.query.filter_by(sprache=sprache)
    if seite:
        query = query.filter(ContentBlock.schluessel.like(f'{seite}_%'))
    bloecke = query.all()
    return {block.schluessel: block.inhalt for block in bloecke}


def _zentrale_ablagen_bereitstellen():
    """Forschungsfragen + Projektstand in allen Vorlagen: ``forschungsfragen(sprache)``, ``projektstand(sprache)``."""
    from omn.forschungsfragen import forschungsfragen
    from omn.projektstand import projektstand
    from omn.seitentexte import seitentexte
    return {"forschungsfragen": forschungsfragen, "projektstand": projektstand, "seitentexte": seitentexte}


def register(app):
    """Bindet alle oeffentlichen Routen/Hooks/Jinja-Globals an die App.
    Wird von create_app als LETZTER Schritt gerufen -- damit _sicherheits_header
    (after_request) vor init_errors' Handler laeuft (Flask: reverse Reihenfolge)."""
    app.before_request(_csp_nonce_erzeugen)
    app.context_processor(_csp_nonce_bereitstellen)
    app.context_processor(_zentrale_ablagen_bereitstellen)
    app.after_request(_sicherheits_header)
    app.register_error_handler(413, _zu_gross)

    app.add_url_rule('/api/csp-bericht', 'csp_bericht', _csp_bericht, methods=['POST'])
    app.add_url_rule('/.well-known/security.txt', 'security_txt_wellknown', _security_txt)
    app.add_url_rule('/security.txt', 'security_txt', _security_txt)
    app.add_url_rule('/register', 'register', neuen_nutzer_registrieren, methods=['GET', 'POST'])
    app.add_url_rule('/confirm/<token>', 'confirm', confirm)
    app.add_url_rule('/abmelden/<token>', 'abmelden', abmelden, methods=['GET', 'POST'])
    from omn.themen_mails import folgen_beenden
    app.add_url_rule('/themen-folgen-beenden/<token>', 'themen_folgen_beenden', folgen_beenden,
                     methods=['GET', 'POST'])
    app.add_url_rule('/newsletter/einwilligen/<token>', 'newsletter_einwilligen', newsletter_einwilligen,
                     methods=['GET', 'POST'])
    app.add_url_rule('/news', 'news', news)
    app.add_url_rule('/news/<slug>', 'news_detail', news_detail)
    app.add_url_rule('/news-sitemap.xml', 'news_sitemap', news_sitemap)
    app.add_url_rule('/robots.txt', 'robots_txt', robots_txt)
    app.add_url_rule('/api/v1/messung', 'api_messung', api_messung, methods=['POST'])
    app.add_url_rule('/api/v1/status', 'api_status', api_status)
    app.add_url_rule('/api/v1/spenden', 'api_spenden', api_spenden)
    app.add_url_rule('/api/v1/content/<schluessel>', 'api_content', api_content)
    app.add_url_rule('/api/v1/content', 'api_content_bulk', api_content_bulk)

    app.jinja_env.globals['asset'] = _asset_url
    # live(): interne Nav-Links (Header/Footer/Mobile-Menue) zeigen bewusst auf
    # eine feste Domain statt auf request.host -- Zweck ist, dass /preview/*-
    # Seiten (site_preview.py, is_preview=True) zur echten Live-Seite statt zu
    # einer nicht existierenden Preview-Route verlinken. Ohne Env-Unterscheidung
    # fuehrte das auf Staging dazu, dass JEDER Nav-Link von staging.openmyconet.de
    # zurueck nach www.openmyconet.de sprang -- Staging war so nie eigenstaendig
    # durchklickbar. Live-Ziel folgt also der laufenden Umgebung.
    _live_host = adressen.LIVE + '/'
    app.jinja_env.globals['live'] = lambda path: _live_host + path
    from omn.seitentexte import mitq, platz, verlinke
    app.jinja_env.filters['mitq'] = mitq
    app.jinja_env.filters['platz'] = platz
    app.jinja_env.filters['verlinke'] = verlinke
    landingpage.register(app)
    app.jinja_env.globals['umgebung'] = lambda: app.config.get('OMN_ENV', 'prod')
    # Sporist-Jahresbeitrag (Einstellung, Stufe A 03.12.2026) fuer die Texte auf Mitmachen/Sporist werden
    def _beitrag_grenzen():
        from omn import einstellungen
        unten, oben = einstellungen.beitrag_grenzen()
        return {'min': unten, 'max': oben}
    app.jinja_env.globals['beitrag_grenzen'] = _beitrag_grenzen
    # translations.json liegt lokal in app/static/ -- bewusst NICHT ueber asset()
    # (die alte translations.js dort hat ein anderes Format).
    app.jinja_env.globals['translations_json_url'] = lambda: '/translations.json'
