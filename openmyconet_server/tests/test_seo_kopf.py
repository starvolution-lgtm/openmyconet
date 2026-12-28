"""Hauptadresse (canonical) + hreflang jeder Seite der Sitemap, in allen fuenf Sprachen (25.12.2026).

Der umgeschaltete Zustand (.org) steht in test_umzug_org.py.
"""
import re

import pytest

from omn import adressen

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
