"""Landingpage „Entdeckungsreise“ mit Schalter OMN_LANDINGPAGE (omn/landingpage.py, 26.12.2026).

Vorgabe Robby: auch bei AUSGESCHALTETER Landingpage müssen Logo, Navigation und Hauptadresse (canonical) stimmen --
keine doppelten Inhalte, keine Verweise ins Leere.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from omn import adressen
from omn.extensions import db
from omn.landingpage import NEWS
from omn.models import News

WURZEL = Path(__file__).resolve().parent.parent
SPRACHEN = ('de', 'en', 'nl', 'fr', 'es')
TEXTE = json.loads((WURZEL / 'omn/daten/seiten/landing.json').read_text(encoding='utf-8'))['texte']
VORLAGE = (WURZEL / 'app/templates/site/landing.html').read_text(encoding='utf-8')
SKRIPT = (WURZEL / 'app/static/landing/landing.js').read_text(encoding='utf-8')
STIL = (WURZEL / 'app/static/landing/landing.css').read_text(encoding='utf-8')
CANONICAL = re.compile(r'<link(?: id="canonical")? rel="canonical" href="([^"]+)"')
ALTERNATE = re.compile(r'<link rel="alternate" hreflang="([\w-]+)" href="([^"]+)"')
LOGO = re.compile(r'<a class="logo" href="([^"]+)"')


@pytest.fixture()
def an(app):
    app.config['LANDINGPAGE_AKTIV'] = True
    return app


def _hole(app, pfad, **kw):
    """Eigener Client je Aufruf, sonst wirkt das Sprach-Cookie des vorigen nach."""
    return app.test_client().get(pfad, **kw)


def _html(app, pfad):
    r = _hole(app, pfad)
    assert r.status_code == 200, pfad
    return r.get_data(as_text=True)


def _adresse(pfad, s):
    return adressen.WEBSITE + pfad + ('' if s == 'de' else f'?lang={s}')


# ---------------------------------------------------------------- Schalter aus

def test_standard_ist_aus():
    env = {k: v for k, v in os.environ.items() if k != 'OMN_LANDINGPAGE'}
    for wert, soll in ((None, 'False'), ('0', 'False'), ('', 'False'), ('1', 'True')):
        e = {**env, 'SECRET_KEY': 'test'} | ({} if wert is None else {'OMN_LANDINGPAGE': wert})
        r = subprocess.run([sys.executable, '-c', 'from omn.config import Config; print(Config.LANDINGPAGE_AKTIV)'],
                           cwd=WURZEL, env=e, capture_output=True, text=True, check=True)
        assert r.stdout.strip() == soll, wert


@pytest.mark.parametrize('s', SPRACHEN)
def test_aus_startseite_wie_bisher(app, s):
    html = _html(app, '/' + ('' if s == 'de' else f'?lang={s}'))
    assert 'zone-einstieg' in html and 'landing/landing.css' not in html
    assert CANONICAL.findall(html) == [_adresse('/', s)]
    assert dict(ALTERNATE.findall(html)) == {**{x: _adresse('/', x) for x in SPRACHEN}, 'x-default': _adresse('/', 'de')}
    assert LOGO.findall(html) == ['/']


def test_aus_startseite_leitet_voruebergehend_weiter(app):
    """302, nicht 301: ein gemerktes 301 führte nach dem Einschalten auf die Landingpage."""
    for pfad, ziel in (('/startseite', '/'), ('/startseite?lang=fr', '/?lang=fr'), ('/startseite?lang=xx', '/')):
        r = _hole(app, pfad)
        assert (r.status_code, r.headers['Location']) == (302, ziel), pfad


def test_aus_kein_verweis_auf_startseite(app):
    for pfad in ('/', '/mitmachen', '/news', '/kontakt', '/impressum.html', '/dashboard/login', '/medien.html', '/sitemap.xml',
                 '/llms.txt', '/llms-full.txt', '/gibt-es-nicht'):
        text = _hole(app, pfad).get_data(as_text=True)
        assert '/startseite"' not in text and '/startseite<' not in text and '/startseite)' not in text, pfad
        assert '/startseite?' not in text and '/startseite#' not in text, pfad
        assert 'Entdeckungsreise' not in text, pfad


# ---------------------------------------------------------------- Schalter an

@pytest.mark.parametrize('s', SPRACHEN)
def test_an_beide_seiten(an, s):
    zusatz = '' if s == 'de' else f'?lang={s}'
    neu, fach = _html(an, '/' + zusatz), _html(an, '/startseite' + zusatz)
    assert 'landing/landing.css' in neu and 'zone-einstieg' not in neu
    assert 'zone-einstieg' in fach and 'landing/landing.css' not in fach
    for html, pfad in ((neu, '/'), (fach, '/startseite')):
        assert f'<html lang="{s}"' in html
        assert CANONICAL.findall(html) == [_adresse(pfad, s)]
        assert dict(ALTERNATE.findall(html)) == {**{x: _adresse(pfad, x) for x in SPRACHEN},
                                                 'x-default': _adresse(pfad, 'de')}
        assert f'<meta property="og:url" content="{_adresse(pfad, s)}">' in html
        assert html.count('<main') == 1 and 'index, follow' in html


def test_an_logo_und_menue(an):
    for pfad in ('/startseite', '/mitmachen', '/news', '/kontakt', '/medien.html'):
        html = _html(an, pfad)
        assert LOGO.findall(html) == ['/startseite'], pfad
        assert '<a href="/">Entdeckungsreise</a>' in html, pfad
    assert 'href="/startseite"' in _html(an, '/impressum.html')


def test_an_ausfuehrliche_website_fuehrt_nie_zur_landingpage(an):
    """Auf der Landingpage zeigt kein Link auf / (die Seite selbst), alle „Zur Website“ auf /startseite."""
    html = _html(an, '/')
    assert not re.findall(r'<a [^>]*href="/"', html)
    assert len(re.findall(r'<a [^>]*href="/startseite"', html)) >= 6
    assert 'bisherigen Webseite' not in html and 'neuen Startseite' not in html


def test_an_sitemap_und_llms(an):
    karte = _html(an, '/sitemap.xml')
    assert karte.count(f'<loc>{adressen.WEBSITE}/startseite</loc>') == 1
    assert karte.count(f'<loc>{adressen.WEBSITE}/</loc>') == 1
    text = _html(an, '/llms.txt')
    assert f'({adressen.WEBSITE}/startseite)' in text and f'({adressen.WEBSITE}/)' in text


def test_an_staging_nie_indexieren(an):
    an.config['OMN_ENV'] = 'staging'
    for pfad in ('/', '/startseite'):
        assert _hole(an, pfad).headers['X-Robots-Tag'] == 'noindex, nofollow'


def test_interne_links_erreichbar(an):
    """Alle Links der Landingpage: intern ohne Rechnernamen und erreichbar, Sprungmarken vorhanden, extern nur DOI."""
    html = _html(an, '/')
    ids = set(re.findall(r'\bid="([^"]+)"', html)) | {f'reise{i}' for i in range(1, 8)} | {'start', 'projekt'}
    for ziel in set(re.findall(r'<a [^>]*href="([^"]+)"', html)):
        if ziel.startswith('#'):
            assert ziel[1:] in ids, ziel
        elif ziel.startswith('http'):
            assert ziel.startswith('https://doi.org/'), ziel
        elif not ziel.startswith('?lang='):
            assert _hole(an, ziel).status_code == 200, ziel


def test_assets_vorhanden():
    namen = re.findall(r"asset\('([^']+)'\)", VORLAGE)
    assert len([n for n in namen if n.endswith('.webp')]) >= 7
    for name in {*namen, *('landing/' + n for n in re.findall(r'url\(([^)#]+)\)', STIL))}:
        assert any((WURZEL / 'app' / o / name).is_file() for o in ('static', 'static/uploads')), name


# ---------------------------------------------------------------- Vorlage, Sicherheit, Texte

def test_csp_und_adressen():
    for text in (VORLAGE, SKRIPT):
        assert not re.search(r'\sstyle=', text)
        assert 'openmyconet.de' not in text and 'openmyconet.org' not in text
    assert not re.search(r'\son(click|load|error)=', VORLAGE)
    assert '<script>' not in VORLAGE and 'data:image' not in VORLAGE + STIL


def test_texte_vollstaendig_und_gleich_ausgezeichnet():
    benutzt = set(re.findall(r"\bT\('([\w-]+)'\)", VORLAGE)) - {'js_'}
    assert benutzt <= set(TEXTE)
    assert set(TEXTE) - benutzt == {k for k in TEXTE if k.startswith('js_')}, 'unbenutzte Texte'
    for key, werte in TEXTE.items():
        assert set(werte) == set(SPRACHEN) and all(w.strip() for w in werte.values()), key
        marken = [re.findall(r'<[^>]+>|\{\w+\}', werte[s]) for s in SPRACHEN]
        assert all(m == marken[0] for m in marken), key
        zahlen = [sorted(re.findall(r'\d+', werte[s])) for s in SPRACHEN]
        assert all(z == zahlen[0] for z in zahlen), key


def test_skripttexte_vorhanden():
    fest = set(re.findall(r'\bT\.([a-z]\w*)', SKRIPT))
    assert fest and all('js_' + k in TEXTE for k in fest), fest


def test_wissenschaftliche_kennzeichnung():
    """Erfundene Kurven und KI-Bilder bleiben gekennzeichnet (Auftrag Robby)."""
    alle = ' '.join(w['de'] for w in TEXTE.values())
    for pflicht in ('keine Pilzmessung', 'Keine realen Messdaten', 'frei erfunden', 'Anwendungen noch nicht nachgewiesen',
                    'KI-generierte Illustration'):
        assert pflicht.lower() in alle.lower(), pflicht
    assert 'Windenergie' not in alle


# ---------------------------------------------------------------- News-Verweise

def test_news_in_seitensprache_sonst_gekennzeichnet(an):
    db.session.add_all([
        News(titel='Messjahr', slug=NEWS['messjahr'], inhalt='x', sprache='de', uebersetzung_gruppe='g1'),
        News(titel='Year', slug='simulated-year', inhalt='x', sprache='en', uebersetzung_gruppe='g1'),
        News(titel='Pflanze', slug=NEWS['pflanze'], inhalt='x', sprache='de'),
    ])
    db.session.commit()
    de, en, fr = (_html(an, '/' + z) for z in ('', '?lang=en', '?lang=fr'))
    assert f'/news/{NEWS["messjahr"]}"' in de and '(auf Deutsch)' not in de
    assert '/news/simulated-year"' in en and NEWS['messjahr'] not in en
    assert f'/news/{NEWS["pflanze"]}"' in en and '(in German)' in en
    assert f'/news/{NEWS["messjahr"]}"' in fr and '(en allemand)' in fr
    assert NEWS['bodenproben'] not in de and 'href="/news"' in de      # Artikel fehlt: News-Übersicht


# ---------------------------------------------------------------- Umzug auf .org

def test_nach_umzug_auf_org():
    code = ('import json; from omn import create_app; from omn.config import TestConfig; from omn.extensions import db\n'
            'a = create_app(TestConfig); a.config["LANDINGPAGE_AKTIV"] = True\n'
            'with a.app_context(): db.create_all()\n'
            'h = {"Host": "www.openmyconet.org"}\n'
            'print("ERG" + json.dumps([a.test_client().get(p, headers=h).get_data(as_text=True) for p in ("/", "/startseite")]))')
    r = subprocess.run([sys.executable, '-c', code], cwd=WURZEL, capture_output=True, text=True, encoding='utf-8',
                       env={**os.environ, 'OMN_HAUPTDOMAIN': 'openmyconet.org', 'SECRET_KEY': 'test',
                            'PYTHONIOENCODING': 'utf-8'})
    zeile = [z for z in r.stdout.splitlines() if z.startswith('ERG')]
    assert zeile, r.stderr[-2000:]
    neu, fach = json.loads(zeile[0][3:])
    assert CANONICAL.findall(neu) == ['https://www.openmyconet.org/']
    assert CANONICAL.findall(fach) == ['https://www.openmyconet.org/startseite']
    assert 'www.openmyconet.de' not in neu


def test_skript_funde_nody_runde_2():
    """K19: Knöpfe mit wechselnder Beschriftung tragen kein aria-pressed; K20: Startbild ruht, wenn es verdeckt ist."""
    assert "motion.setAttribute('aria-pressed'" not in SKRIPT
    assert "control.setAttribute('aria-pressed'" not in SKRIPT
    assert 'if(paused||!cv.clientHeight)return' in SKRIPT


def test_hinweise_mindestens_12px():
    """M5: Die letzten Regeln der CSS-Datei heben alle Hinweise auf 12px an."""
    ende = STIL[STIL.index('nie unter 12px (Nody M5)'):]
    for klasse in ('.hero-bild-hinweis', '.compare-caption', '.plot-head small', '.plot-foot', '.field-caption small',
                   '.vision-tag', '.vision-caption small', '.visual-caption', '.visual-label', '.data-top small',
                   '.data-top span', '.data-foot', '.year-stage-top small', '.year-stage-top span'):
        assert klasse in ende, klasse
    assert min(float(g) for g in re.findall(r'font-size:([\d.]+)px', ende)) >= 12


def test_messpunkte_erst_nach_dem_platzieren_sichtbar():
    """K23: Solange das Foto in Kapitel 3 lädt, bleiben die Marken unsichtbar."""
    assert '#chapter3 .electrode-tag{visibility:hidden}' in STIL
    assert "tag.style.visibility='visible'" in SKRIPT
