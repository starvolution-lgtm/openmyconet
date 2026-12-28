"""Hauptadresse (canonical) + hreflang jeder Seite der Sitemap, in allen fuenf Sprachen (25.12.2026).

Der umgeschaltete Zustand (.org) steht in test_umzug_org.py.
"""
import json
import re

import pytest

from omn import adressen
from omn.extensions import db
from omn.models import News

SPRACHEN = ('de', 'en', 'nl', 'fr', 'es')
ALTERNATE = re.compile(r'<(?:xhtml:)?link rel="alternate" hreflang="([\w-]+)" href="([^"]+)"')
OG_URL = re.compile(r'<meta property="og:url" content="([^"]+)"')
CANONICAL = re.compile(r'<link(?: id="canonical")? rel="canonical" href="([^"]+)"')


def _sitemap(client):
    """{adresse: {sprache: adresse}} aus /sitemap.xml"""
    xml = client.get('/sitemap.xml').get_data(as_text=True)
    return {re.search('<loc>([^<]+)</loc>', u).group(1): dict(ALTERNATE.findall(u)) for u in xml.split('<url>')[1:]}


def test_kopf_passt_zur_sitemap(app, client):
    eintraege = _sitemap(client)
    assert len(eintraege) >= 23
    mehrsprachig = 0
    for url, soll in eintraege.items():
        assert url.startswith(adressen.WEBSITE + '/')
        pfad = url[len(adressen.WEBSITE):]
        for s in SPRACHEN if soll else ('de',):
            # eigener Client: sonst wirkt das Sprach-Cookie des vorigen Aufrufs nach
            r = app.test_client().get(pfad + ('' if s == 'de' else f'?lang={s}'))
            html = r.get_data(as_text=True)
            assert r.status_code == 200, (pfad, s)
            assert CANONICAL.findall(html) == [soll.get(s, url)], (pfad, s)
            assert dict(ALTERNATE.findall(html)) == soll, (pfad, s)
            # geteilte Links: Vorschau in der geteilten Sprache (nicht jede Seite hat eine)
            assert OG_URL.findall(html) in ([], [soll.get(s, url)]), (pfad, s)
            assert '<meta name="robots" content="index, follow' in html, (pfad, s)
        if soll:
            mehrsprachig += 1
            assert set(soll) == {*SPRACHEN, 'x-default'} and soll['x-default'] == soll['de'] == url, pfad
            assert all(soll[s] == f'{url}?lang={s}' for s in SPRACHEN[1:]), pfad
    assert mehrsprachig >= 22


@pytest.mark.parametrize('pfad', ['/foerderer/antrag', '/foerderer/kooperation', '/gibt-es-nicht'])
def test_seiten_ohne_suchtreffer_ohne_canonical(client, pfad):
    html = client.get(pfad).get_data(as_text=True)
    assert 'noindex' in html and not CANONICAL.findall(html)


def test_staging_nie_indexieren(app, client):
    app.config['OMN_ENV'] = 'staging'
    for pfad in ('/', '/mitmachen', '/sitemap.xml', '/news'):
        assert client.get(pfad).headers['X-Robots-Tag'] == 'noindex, nofollow', pfad
    app.config['OMN_ENV'] = 'prod'
    assert 'X-Robots-Tag' not in client.get('/mitmachen').headers


def _strukturierte_daten(html):
    return [json.loads(b) for b in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S)]


def test_strukturierte_daten_sind_gueltiges_json(app, client):
    """Meldung der Google Search Console vom 28.12.2026: in jedem News-Artikel war der Block unlesbar."""
    for url in _sitemap(client):
        html = client.get(url[len(adressen.WEBSITE):]).get_data(as_text=True)
        assert _strukturierte_daten(html), url
    with app.app_context():
        db.session.add(News(titel='Pilze & "Strom"', untertitel='Anführung „hier“ </script>', slug='pilze-strom',
                            inhalt='<p>Text</p>', sprache='de'))
        db.session.commit()
    html = client.get('/news/pilze-strom').get_data(as_text=True)
    artikel = next(d for d in _strukturierte_daten(html) if d.get('@type') == 'NewsArticle')
    assert artikel['mainEntityOfPage']['@id'] == adressen.WEBSITE + '/news/pilze-strom'
    assert artikel['headline'] == 'Pilze & "Strom"'
