"""
i18n.py — Phase 4 Schritt 2: einheitlicher i18n-Mechanismus fuer die Jinja-
Templates unter app/templates/site/.

Einzige Datenquelle ist app/static/translations.json (konvertiert aus dem
bisherigen translations.js der statischen Website -- siehe
scratchpad/convert_translations.py fuer das Konvertierungsskript). Dieselbe
Datei wird vom Client per fetch() genutzt, damit das bestehende Instant-
Sprachumschalten (Flaggen-Klick, kein Reload) unveraendert weiterfunktioniert
-- serverseitiges Rendering bestimmt nur die Sprache des ERSTEN Ladens
(loest das hreflang/Duplicate-Content-Thema aus Phase 1).

Einbinden in app.py:
    from omn.i18n import init_i18n
    init_i18n(app)
"""
import json
import os

from flask import g, request, jsonify

from omn import adressen

LANGS = ['de', 'en', 'nl', 'fr', 'es']
COOKIE_NAME = 'omn_lang'

# Flaggen als SVG (20 x 14), einzige Quelle fuer die Sprachumschaltung der
# Website (site/base.html, per JS) und des Datenlabors (serverseitig).
FLAGGEN = {
    'de': '<svg width="20" height="14" viewBox="0 0 20 14"><rect width="20" height="14" fill="#000"/><rect y="4.67" width="20" height="4.67" fill="#D00"/><rect y="9.33" width="20" height="4.67" fill="#FFCE00"/></svg>',
    'en': '<svg width="20" height="14" viewBox="0 0 20 14"><rect width="20" height="14" fill="#012169"/><path d="M0,0 L20,14 M20,0 L0,14" stroke="#fff" stroke-width="2.8"/><path d="M0,0 L20,14 M20,0 L0,14" stroke="#C8102E" stroke-width="1.6"/><path d="M10,0 V14 M0,7 H20" stroke="#fff" stroke-width="4"/><path d="M10,0 V14 M0,7 H20" stroke="#C8102E" stroke-width="2.4"/></svg>',
    'nl': '<svg width="20" height="14" viewBox="0 0 20 14"><rect width="20" height="14" fill="#fff"/><rect width="20" height="4.67" fill="#AE1C28"/><rect y="9.33" width="20" height="4.67" fill="#21468B"/></svg>',
    'fr': '<svg width="20" height="14" viewBox="0 0 20 14"><rect width="20" height="14" fill="#fff"/><rect width="6.67" height="14" fill="#002395"/><rect x="13.33" width="6.67" height="14" fill="#ED2939"/></svg>',
    'es': '<svg width="20" height="14" viewBox="0 0 20 14"><rect width="20" height="14" fill="#AA151B"/><rect y="3.5" width="20" height="7" fill="#F1BF00"/></svg>',
}
SPRACHNAMEN = {'de': 'Deutsch', 'en': 'English', 'nl': 'Nederlands', 'fr': 'Français', 'es': 'Español'}

# omn/i18n.py -> Repo-Root -> app/static/
_TRANSLATIONS_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app', 'static', 'translations.json')
with open(_TRANSLATIONS_PATH, encoding='utf-8') as _f:
    TRANSLATIONS = adressen.anpassen_alle(json.load(_f))


def resolve_lang():
    """Prioritaet: expliziter ?lang=-Parameter -> gespeicherte Praeferenz (hier:
    Cookie statt localStorage, serverseitig gibt es kein localStorage) -> 'de'.

    Bewusst KEIN Accept-Language-Fallback mehr (SEO-Fix 09/2026): die kanonische
    URL ohne ?lang= ist das hreflang="de"/x-default-Ziel und muss Crawlern
    deterministisch dieselbe (deutsche) Fassung liefern -- sonst sieht Googlebot
    je nach Crawl-Durchlauf (unterschiedlicher Accept-Language-Header) mal
    Deutsch, mal Englisch unter derselben kanonischen URL, was Canonical/
    hreflang-Konsistenz untergraebt. Die Browsersprache wird weiterhin
    verwendet -- aber rein clientseitig (getLang() in base.html), das direkt
    nach dem ersten Rendern instant umschaltet, ohne Reload."""
    p = request.args.get('lang')
    if p in LANGS:
        return p
    cookie_lang = request.cookies.get(COOKIE_NAME)
    if cookie_lang in LANGS:
        return cookie_lang
    return 'de'


def t(key, lang=None):
    """lang=None: Sprache der laufenden Anfrage (Website-Sprachwahl). Mit lang
    ausdruecklich, z. B. fuer Mails, die keine Anfrage-Sprache kennen (Austausch:
    Nutzer.sprache bzw. Sprache der Einladung)."""
    if lang is None:
        lang = getattr(g, 'lang', 'de')
    block = TRANSLATIONS.get(lang) or TRANSLATIONS['de']
    return block.get(key, TRANSLATIONS['de'].get(key, ''))


def init_i18n(app):
    @app.before_request
    def _set_lang():
        g.lang = resolve_lang()

    @app.after_request
    def _persist_lang_cookie(response):
        # Nur setzen, wenn die Sprache explizit per URL gewaehlt wurde -- sonst
        # wuerde jeder Request (auch mit nur Browser-Spracherkennung) einen
        # Cookie schreiben, den der Nutzer nie bewusst gewaehlt hat.
        if request.args.get('lang') in LANGS:
            response.set_cookie(COOKIE_NAME, request.args.get('lang'), max_age=60 * 60 * 24 * 365, samesite='Lax')
        return response

    @app.route('/i18n/<lang>.json')
    def i18n_json(lang):
        """Ein einzelner Sprachblock aus translations.json. Der Client laedt nur
        noch die aktuelle Sprache (+ 'de' als Fallback) statt aller fuenf --
        translations.json ist ~416 KB, ein Block davon ~85 KB. Weitere Sprachen
        werden beim Flaggen-Klick nachgeladen (base.html, omnEnsureLang)."""
        if lang not in LANGS:
            return jsonify({}), 404
        response = jsonify(TRANSLATIONS.get(lang, {}))
        # Moderat cachen: kurz genug, dass Textredaktionen zeitnah durchschlagen,
        # lang genug, dass Sprachwechsel innerhalb einer Sitzung nicht neu laden.
        response.headers['Cache-Control'] = 'public, max-age=300'
        return response

    app.jinja_env.globals['t'] = t
    app.jinja_env.globals['current_lang'] = lambda: getattr(g, 'lang', 'de')
    # Fuer Array-/Objekt-Werte (z.B. leih_specs, leih_how), bei denen t() als
    # reine String-Lookup-Funktion nicht reicht -- direkter Zugriff im Template
    # via translations[current_lang()]['key'].
    app.jinja_env.globals['translations'] = TRANSLATIONS
    app.jinja_env.globals['FLAGGEN'] = FLAGGEN
    app.jinja_env.globals['SPRACHNAMEN'] = SPRACHNAMEN
    # Gemeinsames Quellenverzeichnis (omn/daten/quellen.json) fuer die Quellenseite
    from omn import quellen
    app.jinja_env.globals['Q'] = quellen
