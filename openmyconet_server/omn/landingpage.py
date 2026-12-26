"""Neue Landingpage „Entdeckungsreise“ (Auftrag Robby 26.12.2026) mit Schalter.

Schalter: ``OMN_LANDINGPAGE=1`` in der .env, danach ``systemctl --user restart omn``. Ohne die Zeile ist sie aus.

              Schalter aus (Standard)              Schalter an
  /           bisherige Startseite                 Landingpage
  /startseite 302 auf /                            bisherige Startseite
  Logo        /                                    /startseite
  Menü        ohne „Entdeckungsreise“              „Entdeckungsreise“ -> /
  Canonical   bisherige Startseite nennt /         nennt /startseite, Landingpage nennt /
  Sitemap     ohne /startseite                     mit /startseite

302 statt 301: eine dauerhafte Weiterleitung merkt sich der Browser, sie würde nach dem Einschalten von
/startseite auf die Landingpage führen. Jeder Verweis auf die bisherige Startseite geht über ``fachstart()``.
"""
from flask import current_app, g, has_app_context

from omn.adressen import WEBSITE
from omn.i18n import LANGS

PFAD_FACHSEITE = '/startseite'

# Artikel, auf die die Landingpage verweist: Name in der Vorlage -> Slug der deutschen Fassung
NEWS = {
    'messjahr': 'das-datenlabor-ein-simuliertes-messjahr-und-ein-werkzeugkasten-gegen-stoersignale-2',
    'pflanze': 'was-waere-wenn-eine-pflanze-hilfe-braucht-bevor-wir-es-ihr-ansehen',
    'bodenproben': 'was-waere-wenn-wir-zwischen-zwei-bodenproben-sehen-koennten-was-im-boden-passiert',
    'myzelnetz': 'was-waere-wenn-ein-myzelnetz-veraenderungen-seiner-umwelt-elektrisch-widerspiegelt',
}


def aktiv():
    return has_app_context() and bool(current_app.config.get('LANDINGPAGE_AKTIV', False))


def fachstart():
    """Pfad der bisherigen, ausführlichen Startseite."""
    return PFAD_FACHSEITE if aktiv() else '/'


def news_ziele(sprache):
    """{name: {'url', 'nur_deutsch'}}: Artikel in der Seitensprache, sonst der deutsche mit Kennzeichnung.
    Gibt es den Artikel in dieser Datenbank nicht (lokal, Staging, CI), führt der Link zur News-Übersicht."""
    from omn.models import News
    artikel = {n.slug: n for n in News.query.filter(News.slug.in_(NEWS.values())).all()}
    gruppen = [n.uebersetzung_gruppe for n in artikel.values() if n.uebersetzung_gruppe]
    uebersetzt = {}
    if sprache != 'de' and gruppen:
        uebersetzt = {n.uebersetzung_gruppe: n.slug for n in
                      News.query.filter(News.uebersetzung_gruppe.in_(gruppen), News.sprache == sprache).all() if n.slug}
    ziele = {}
    for name, slug in NEWS.items():
        n = artikel.get(slug)
        if n is None:
            ziele[name] = {'url': '/news', 'nur_deutsch': False}
            continue
        anderer = uebersetzt.get(n.uebersetzung_gruppe) if n.uebersetzung_gruppe else None
        ziele[name] = {'url': f'/news/{anderer or slug}', 'nur_deutsch': sprache != 'de' and not anderer}
    return ziele


def js_texte():
    """Texte für landing.js (Schlüssel js_…) in der Sprache der Anfrage."""
    from omn.seitentexte import Seitentexte
    T = Seitentexte('landing', getattr(g, 'lang', 'de'))
    return {k[3:]: T(k) for k in T.texte if k.startswith('js_')}


def sitemap_eintrag():
    """Eintrag für /startseite, nur solange die Landingpage unter / steht."""
    if not aktiv():
        return ''
    url = WEBSITE + PFAD_FACHSEITE
    sprachen = ''.join(f'    <xhtml:link rel="alternate" hreflang="{s}" href="{url}{"" if s == "de" else "?lang=" + s}"/>\n'
                       for s in LANGS)
    return (f'  <url>\n    <loc>{url}</loc>\n    <changefreq>weekly</changefreq>\n    <priority>0.9</priority>\n{sprachen}'
            f'    <xhtml:link rel="alternate" hreflang="x-default" href="{url}"/>\n  </url>\n')


def register(app):
    app.jinja_env.globals['landingpage_aktiv'] = aktiv
    app.jinja_env.globals['fachstart'] = fachstart
