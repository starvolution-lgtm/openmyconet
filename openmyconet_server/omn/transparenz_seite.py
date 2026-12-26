"""transparenz_seite.py -- oeffentliche Adressen von „Finanzen & Transparenz“ (Stufe B4b/EL4b, 12.12.2026).

  /finanzen-und-transparenz                                  neuester Stand je Jahr + Verlauf
  /finanzen-und-transparenz/<jahr>/stand-<nr>                ein Finanz-Stand
  /finanzen-und-transparenz/eigenleistung/<jahr>/stand-<nr>  ein Eigenleistungs-Stand
  .../bericht-<sprache>.pdf und .../daten.json               die gespeicherten Dateien, unveraendert
  /sitemap.xml                                               statische Datei + Eintrag der Seite, nur wenn sichtbar

Schalter aus, kein Stand, unbekannte Adresse: 404. Zurueckgezogen oder automatisch gesperrt: 410 ohne jede Zahl -- fuer
Seite, PDF und JSON gleich (P3/P9). Jede Antwort traegt `Cache-Control: no-store`: kein Browser, kein Zwischenspeicher
liefert einen zurueckgezogenen Stand weiter aus (dazu Ausschluss im Service Worker, app/static/sw.js). Feste Adressen
und Dateien sind fuer Suchmaschinen gesperrt, die Hauptseite darf gefunden, aber nicht archiviert werden.
"""
import logging
import os

from flask import Blueprint, Response, abort, current_app, g, render_template, request
from sqlalchemy.exc import SQLAlchemyError

from omn import adressen, landingpage, presse_seite
from omn import transparenz as TR
from omn import veroeffentlichung as V
from omn.extensions import db

transparenz_bp = Blueprint('transparenz', __name__)
logger = logging.getLogger(__name__)
WEBSITE = adressen.WEBSITE


@transparenz_bp.after_request
def _kopfzeilen(antwort):
    if request.path.startswith(TR.PFAD):
        antwort.headers['Cache-Control'] = 'no-store'
        antwort.headers['X-Robots-Tag'] = 'noarchive' if request.path == TR.PFAD and antwort.status_code == 200 \
            else 'noindex, noarchive'
    return antwort


def _sprache():
    return getattr(g, 'lang', 'de')


@transparenz_bp.route(TR.PFAD)
def uebersicht():
    if not TR.eingeschaltet():
        abort(404)
    s = TR.seite(_sprache())
    if s is None:
        abort(404)
    return render_template('site/finanzen.html', current_page='finanzen', s=s, einzeln=None, vorschau=False)


def _stand_pruefen(bereich, jahr, nr):
    """Gueltiger Stand oder fertige 410-Antwort: (stand, None) | (None, antwort)."""
    if not TR.eingeschaltet():
        abort(404)
    if not (2000 <= jahr <= 2200 and nr <= 10000):      # ausserhalb kann es keinen Stand geben (PG-Integer)
        abort(404)
    stand = TR.stand_finden(bereich, jahr, nr)
    if stand is None:
        abort(404)
    zust = TR.zustand(bereich, stand)
    if zust[0] == TR.GUELTIG:
        return stand, None
    return None, (render_template('site/finanzen_weg.html', current_page='finanzen',
                                  satz=TR.weg_satz(bereich, stand, zust, _sprache())), 410)


def _bereich(eigen):
    return 'el' if eigen else 'fin'


@transparenz_bp.route(f'{TR.PFAD}/<int:jahr>/stand-<int:nr>', defaults={'eigen': False})
@transparenz_bp.route(f'{TR.PFAD}/eigenleistung/<int:jahr>/stand-<int:nr>', defaults={'eigen': True})
def einzelstand(jahr, nr, eigen):
    bereich = _bereich(eigen)
    stand, weg = _stand_pruefen(bereich, jahr, nr)
    if weg:
        return weg
    a = TR.stand_ansicht(bereich, stand, _sprache(), TR.ersetzt_durch(bereich, stand))
    return render_template('site/finanzen.html', current_page='finanzen', s=None, einzeln=a, vorschau=False)


def _datei(eigen, jahr, nr, art, sprache):
    bereich = _bereich(eigen)
    stand, weg = _stand_pruefen(bereich, jahr, nr)
    if weg:
        return weg
    d = TR.datei(bereich, stand, art, sprache)
    if d is None:
        abort(404)
    return datei_antwort(art, d.name, d.inhalt)


def datei_antwort(art, name, inhalt):
    """Genau die gespeicherten Bytes (auch fuer die Admin-Vorschau)."""
    r = Response(inhalt, mimetype='application/pdf' if art == 'pdf' else 'application/json')
    r.headers['Content-Disposition'] = f'inline; filename="{name}"'
    return r


@transparenz_bp.route(f'{TR.PFAD}/<int:jahr>/stand-<int:nr>/daten.json', defaults={'eigen': False})
@transparenz_bp.route(f'{TR.PFAD}/eigenleistung/<int:jahr>/stand-<int:nr>/daten.json', defaults={'eigen': True})
def daten_json(jahr, nr, eigen):
    return _datei(eigen, jahr, nr, 'json', '--')


@transparenz_bp.route(f'{TR.PFAD}/<int:jahr>/stand-<int:nr>/bericht-<sprache>.pdf', defaults={'eigen': False})
@transparenz_bp.route(f'{TR.PFAD}/eigenleistung/<int:jahr>/stand-<int:nr>/bericht-<sprache>.pdf',
                      defaults={'eigen': True})
def bericht_pdf(jahr, nr, eigen, sprache):
    if sprache not in V.SPRACHEN:
        abort(404)
    return _datei(eigen, jahr, nr, 'pdf', sprache)


@transparenz_bp.route('/sitemap.xml')
def sitemap():
    """app/static/sitemap.xml, dazu die Transparenzseite nur solange sie sichtbar ist (P6)
    und die oeffentlichen Pressemitteilungen/-bilder (omn/presse_seite.py)."""
    with open(os.path.join(current_app.static_folder, 'sitemap.xml'), encoding='utf-8') as f:
        xml = adressen.anpassen(f.read())
    if TR.verlinkt():
        url = WEBSITE + TR.PFAD
        sprachen = ''.join(f'    <xhtml:link rel="alternate" hreflang="{s}" href="{url}'
                           f'{"" if s == "de" else "?lang=" + s}"/>\n' for s in V.SPRACHEN)
        eintrag = (f'  <url>\n    <loc>{url}</loc>\n    <lastmod>{TR.letzte_aenderung().isoformat()}</lastmod>\n'
                   f'    <changefreq>monthly</changefreq>\n    <priority>0.6</priority>\n{sprachen}'
                   f'    <xhtml:link rel="alternate" hreflang="x-default" href="{url}"/>\n  </url>\n')
        xml = xml.replace('</urlset>', eintrag + '</urlset>')
    xml = xml.replace('</urlset>', landingpage.sitemap_eintrag() + presse_seite.sitemap_eintraege() + '</urlset>')
    r = Response(xml, mimetype='application/xml')
    r.headers['Cache-Control'] = 'no-cache'
    return r


def _verlinkt():
    """TR.verlinkt() einmal je Anfrage (Menue, Fusszeile, „Ueber OpenMycoNet“). Ohne Datenbank fehlt nur der Link --
    Textseiten, Systemstatus und Fehlerseiten muessen dann trotzdem erscheinen."""
    merker = 'omn.transparenz_verlinkt'
    if merker not in request.environ:
        try:
            request.environ[merker] = TR.verlinkt()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception('Transparenz: Sichtbarkeit nicht lesbar, Menueeintrag weggelassen')
            request.environ[merker] = False
    return request.environ[merker]


def register(app):
    app.register_blueprint(transparenz_bp)
    app.jinja_env.globals['transparenz_verlinkt'] = _verlinkt
