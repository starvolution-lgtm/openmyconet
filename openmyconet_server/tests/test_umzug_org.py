"""Umzug auf www.openmyconet.org (omn/adressen.py, omn/umzug.py, 25.12.2026).

adressen.py liest OMN_HAUPTDOMAIN beim Import -- der umgeschaltete Zustand laeuft deshalb in einem eigenen
Python-Prozess (test_umgeschaltet, Pruefungen unten in _UMGESCHALTET).
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

import pytest

from omn import adressen, umzug
from omn.extensions import db
from omn.models import Nutzer

WURZEL = Path(__file__).resolve().parent.parent
ORG = ['openmyconet.org', 'www.openmyconet.org', 'api.openmyconet.org']
ADMIN_PFADE = ['/admin', '/admin/', '/admin/news', '/admin/kontrollzentrum', '/mcc', '/mcc/', '/mcc/kontakte', '/login',
               '/login/', '/login/2fa', '/logout', '//admin', '///mcc/server', '/ADMIN', '/Login', '/%61dmin', '/%6dcc']


@pytest.fixture()
def admin(client):
    with client.session_transaction() as s:
        s['admin_logged_in'] = True
        s['admin_user_id'] = 1
        s['admin_role'] = 'superadmin'
    return client


@pytest.mark.parametrize('host', [*ORG, 'WWW.OpenMycoNet.org', 'www.openmyconet.org:443', 'www.openmyconet.org.'])
def test_admin_auf_org_gesperrt(admin, host):
    for pfad in ADMIN_PFADE:
        for methode in ('GET', 'POST'):
            # PATH_INFO direkt: sonst liest der Test-Client '//admin' als Rechnernamen
            r = admin.open('/', method=methode, headers={'Host': host}, environ_overrides={'PATH_INFO': unquote(pfad)})
            assert r.status_code == 404 and 'Location' not in r.headers, (host, methode, pfad, r.status_code)


def test_jede_admin_route_auf_org_gesperrt(app, admin):
    """Alle Routen der drei Admin-Bereiche -- auch kuenftige."""
    n = 0
    for regel in app.url_map.iter_rules():
        if regel.endpoint.split('.')[0] not in umzug._ADMIN_BLUEPRINTS:
            continue
        pfad = re.sub(r'<(?:(\w+)[^:>]*:)?[^>]+>', lambda m: '1', regel.rule)
        methode = 'GET' if 'GET' in regel.methods else 'POST'
        r = admin.open(pfad, method=methode, headers={'Host': 'www.openmyconet.org'})
        assert r.status_code == 404, (methode, pfad, r.status_code)
        n += 1
    assert n > 200


def test_mitglieder_login_auf_org_erreichbar(client):
    for pfad in ('/dashboard/login', '/', '/kontakt'):
        assert client.get(pfad, headers={'Host': 'www.openmyconet.org'}).status_code == 200, pfad


def test_admin_auf_de_wie_bisher(client):
    assert client.get('/login', headers={'Host': 'api.openmyconet.de'}).status_code == 200
    r = client.get('/login', headers={'Host': 'www.openmyconet.de'})
    assert r.status_code == 308 and r.headers['Location'] == 'https://api.openmyconet.de/login'


def test_vor_dem_umschalten_keine_ueberleitung(client):
    assert not adressen.UMGEZOGEN
    r = client.get('/dashboard/login', headers={'Host': 'api.openmyconet.de'})
    assert r.status_code == 200 and 'www.openmyconet.org' not in r.get_data(as_text=True)


def test_anpassen_laesst_mail_und_api_stehen(monkeypatch):
    monkeypatch.setattr(adressen, 'HAUPTDOMAIN', 'openmyconet.org')
    monkeypatch.setattr(adressen, 'MITGLIEDER', 'https://www.openmyconet.org')
    bleibt = ['kontakt@openmyconet.de', 'mailto:kontakt@openmyconet.de?subject=x', 'https://api.openmyconet.de/admin',
              'https://staging.openmyconet.de/', 'dmarc@openmyconet.de.', 'openmyconet.de.example.com']
    for text in bleibt:
        assert adressen.anpassen(text) == text
    assert adressen.anpassen('https://www.openmyconet.de/a?lang=en') == 'https://www.openmyconet.org/a?lang=en'
    assert adressen.anpassen('Mehr auf https://openmyconet.de. Danke') == 'Mehr auf https://openmyconet.org. Danke'
    assert adressen.anpassen('Bereich auf openmyconet.de.') == 'Bereich auf openmyconet.org.'
    assert adressen.anpassen('https://api.openmyconet.de/foerderer/antrag') == 'https://www.openmyconet.org/foerderer/antrag'


def test_beide_domains_in_csp_und_cors(client):
    r = client.get('/', headers={'Origin': 'https://www.openmyconet.org'})
    csp = r.headers['Content-Security-Policy']
    for ursprung in adressen.EIGENE_URSPRUENGE:
        assert ursprung in csp and ursprung in csp.split('form-action')[1].split(';')[0]
    assert r.headers['Access-Control-Allow-Origin'] == 'https://www.openmyconet.org'
    assert 'Access-Control-Allow-Origin' not in client.get('/', headers={'Origin': 'https://openmyconet.org.example.com'}).headers


def test_keine_festen_adressen_im_code():
    """Neue Links ueber omn/adressen.py bzw. {{ website }} bauen."""
    muster = re.compile(r'https://(www\.|api\.)?openmyconet\.(de|org)')
    funde = []
    for ordner, endung in (('omn', '*.py'), ('app/templates', '*.*')):
        for datei in (WURZEL / ordner).rglob(endung):
            if datei.name in ('adressen.py',) or datei.suffix not in ('.py', '.html', '.xml', '.txt'):
                continue
            for nr, zeile in enumerate(datei.read_text(encoding='utf-8').splitlines(), 1):
                if muster.search(zeile):
                    funde.append(f'{datei.relative_to(WURZEL)}:{nr}')
    assert not funde, funde


def test_abbau_worker_raeumt_auf():
    js = (WURZEL / 'app/static/sw-abbau.js').read_text(encoding='utf-8')
    assert 'caches.delete' in js and 'unregister()' in js
    assert "addEventListener('fetch'" not in js


def test_zwei_meldungen_derselben_zahlung_eine_buchung(app, zahlungen_frei):
    """Auftrag Phase 4: dieselbe Zahlung ueber zwei Wege gemeldet (andere Meldungs-Kennung, gleiche Transaktion)."""
    from omn import zahlungseingang as Z
    from omn.models import Buchung, Zahlungseingang
    form = {'txn_id': 'UMZUG1', 'payment_status': 'Completed', 'payment_date': '10:00:00 Dec 20, 2026 PST',
            'mc_gross': '50.00', 'mc_fee': '1.50', 'mc_currency': 'EUR', 'payer_email': 'a@example.com'}
    e1, neu1 = Z.paypal_meldung_speichern({**form, 'ipn_track_id': 'eins'})
    Z.verarbeiten(e1.id)
    e2, neu2 = Z.paypal_meldung_speichern({**form, 'ipn_track_id': 'zwei'})
    Z.verarbeiten(e2.id)
    assert (neu1, neu2) == (True, False) and e1.id == e2.id
    assert Zahlungseingang.query.count() == 1
    assert Buchung.query.filter(Buchung.vorgang.in_(('einnahme', 'ungeklaert'))).count() == 1


_UMGESCHALTET = r'''
import json, os, re, sys, tempfile
from omn import adressen, create_app
from omn.config import TestConfig
from omn.extensions import db, mail
from omn.models import News, Nutzer
from omn.zeit import utcnow

tmp = tempfile.mkdtemp()
class Cfg(TestConfig):
    SQLALCHEMY_DATABASE_URI = 'sqlite:///' + tmp.replace('\\', '/') + '/t.db'
    SERVER_NAME = None
app = create_app(Cfg, instance_path=tmp)
API, WWW = {'Host': 'api.openmyconet.de'}, {'Host': 'www.openmyconet.org'}
ALT = re.compile(r'(?<![@\w.-])(https://)?(www\.)?openmyconet\.de(?![\w-])|https://api\.openmyconet\.de/(foerderer|dashboard|austausch|themen)')
with app.app_context():
    db.create_all()
    db.session.add(News(titel='Neu', slug='neu', inhalt='<p>x</p>', sprache='de', veroeffentlicht=utcnow()))
    n = Nutzer(name='A', email='a@example.com', token='tok', bestaetigt=True, sprache='de',
               login_token='einmal', login_token_angefordert_am=utcnow())
    db.session.add(n); db.session.commit()
    c = app.test_client()

    # 1. Seiten: nirgends mehr ein Weblink auf die alte Domain (ausser Rechtstext, Freigabe Robby)
    pfade = ['/news', '/news/neu', '/news-sitemap.xml', '/robots.txt', '/sitemap.xml', '/llms.txt', '/llms-full.txt',
             '/dashboard/login', '/.well-known/security.txt']
    sm = c.get('/sitemap.xml', headers=WWW).get_data(as_text=True)
    pfade += sorted({u.split('openmyconet.org', 1)[1] for u in re.findall(r'<loc>([^<]+)</loc>', sm)})
    pfade += [p + '?lang=' + s for p in ('/', '/mitmachen', '/kontakt', '/biocomm', '/dashboard/login') for s in ('en', 'nl', 'fr', 'es')]
    assert len(pfade) > 25
    for p in pfade:
        r = c.get(p, headers=WWW)
        assert r.status_code == 200, (p, r.status_code)
        t = r.get_data(as_text=True)
        if not p.startswith('/datenschutz'):
            m = ALT.search(t)
            assert not m, (p, t[max(0, m.start() - 80):m.end() + 40])
    start = c.get('/', headers=WWW).get_data(as_text=True)
    assert '<link rel="canonical" href="https://www.openmyconet.org/">' in start and 'rel="manifest"' in start
    assert 'https://www.openmyconet.org/news/neu' in c.get('/news/neu', headers=WWW).get_data(as_text=True)
    assert 'neue Adresse' in c.get('/dashboard/login?lang=de', headers=WWW).get_data(as_text=True)

    # 2. alter Anmeldelink: Ueberleitung verbraucht nichts, Sitzung entsteht auf .org
    r = c.get('/dashboard/auth/einmal?weiter=/themen?lang=en', headers=API)
    assert r.status_code == 302 and r.headers['Location'] == 'https://www.openmyconet.org/dashboard/auth/einmal?weiter=/themen?lang=en'
    assert 'no-store' in r.headers['Cache-Control']
    db.session.refresh(n); assert n.login_token == 'einmal'
    r = c.post('/dashboard/auth/einmal', headers=API)      # beim Umschalten noch offene Seite
    assert r.status_code == 303 and r.headers['Location'] == 'https://www.openmyconet.org/dashboard/auth/einmal'
    r = c.post('/austausch/einladung/abc', headers=API)
    assert r.status_code == 303 and r.headers['Location'] == 'https://www.openmyconet.org/austausch/einladung/abc'
    db.session.refresh(n); assert n.login_token == 'einmal'
    assert c.get('/dashboard/auth/einmal', headers=WWW).status_code == 200
    db.session.refresh(n); assert n.login_token == 'einmal'
    r = c.post('/dashboard/auth/einmal', headers=WWW, base_url='https://www.openmyconet.org')
    assert r.status_code == 302 and '__Host-session' in r.headers['Set-Cookie'] and 'Domain=' not in r.headers['Set-Cookie']
    db.session.refresh(n); assert n.login_token is None
    assert c.get('/dashboard/login', headers=API).headers['Location'] == 'https://www.openmyconet.org/dashboard/login'

    # 3. was auf api.openmyconet.de bleibt
    for m, p in (('GET', '/confirm/tok'), ('GET', '/abmelden/tok'), ('GET', '/newsletter/einwilligen/tok'), ('GET', '/api/v1/status'),
                 ('GET', '/foerderer/danke'), ('POST', '/foerderer/ipn'), ('POST', '/dashboard/login'), ('GET', '/login'),
                 ('GET', '/themen-folgen-beenden/x'), ('POST', '/foerderer/kooperation')):
        r = c.open(p, method=m, headers=API)
        assert 'openmyconet.org' not in r.headers.get('Location', ''), (m, p, r.headers.get('Location'))
    assert 'href="https://www.openmyconet.org/dashboard/login"' in c.get('/confirm/tok?lang=de', headers=API).get_data(as_text=True)
    # nichts leitet von .org zurueck auf .de (Schleife), auch nicht auf den anderen Hosts
    for p in ('/', '/dashboard', '/austausch', '/themen', '/foerderer/antrag', '/register', '/index.html', '/login'):
        assert 'openmyconet.de' not in c.get(p, headers=WWW).headers.get('Location', ''), p

    # 4. Mails: Links auf .org, Admin + PayPal auf api.openmyconet.de, Absender/Kontakt unveraendert
    from omn import dashboard, foerderer, registrierung, sporist, themen_mails
    assert adressen.PAYPAL_IPN == 'https://api.openmyconet.de/foerderer/ipn' and adressen.ADMIN == 'https://api.openmyconet.de'
    with app.test_request_context('/', base_url='https://api.openmyconet.de'):
        assert dashboard.anmeldelink_erzeugen(n).startswith('https://www.openmyconet.org/dashboard/auth/')
        with mail.record_messages() as post:
            dashboard._link_anfordern('a@example.com')
        text = post[0].body + post[0].html
        assert 'https://www.openmyconet.org' in text and not ALT.search(text)
        from omn.admin.news import _news_nachrichten_bauen
        msg = _news_nachrichten_bauen(News.query.first(), ['de'])[0]
        assert 'https://www.openmyconet.org/abmelden/tok' in msg.extra_headers['List-Unsubscribe']
        assert 'https://www.openmyconet.org/news/neu' in msg.html and not ALT.search(msg.html + msg.body)
        from omn.mcc.mailbau import mail_bauen
        for s in ('de', 'en'):
            m = mail_bauen('neukontakt', s, '', 'Test')
            assert 'https://openmyconet.org' in m['text'] and not ALT.search(m['text'] + m['html'])
    db.session.remove(); db.engine.dispose()
print('UMGESCHALTET-OK', len(pfade))
'''


def _starten(code, **env):
    umgebung = {k: v for k, v in os.environ.items() if k not in ('OMN_ASSET_BASE', 'DATABASE_URL', 'OMN_HAUPTDOMAIN', 'OMN_ENV')}
    umgebung |= {'PYTHONPATH': str(WURZEL), 'PYTHONIOENCODING': 'utf-8', 'SECRET_KEY': 'test',
                 'OMN_HAUPTDOMAIN': '', 'OMN_ENV': '', **env}
    return subprocess.run([sys.executable, '-c', code], cwd=WURZEL, env=umgebung, capture_output=True,
                          encoding='utf-8', timeout=180)


def test_umgeschaltet():
    r = _starten(_UMGESCHALTET, OMN_HAUPTDOMAIN='openmyconet.org')
    assert 'UMGESCHALTET-OK' in r.stdout, r.stderr[-3000:]


def test_falsche_hauptdomain_startet_nicht():
    r = _starten('import omn.adressen', OMN_HAUPTDOMAIN='openmyconet.com')
    assert r.returncode != 0 and 'OMN_HAUPTDOMAIN' in r.stderr


def test_staging_bleibt_auf_staging():
    r = _starten('from omn import adressen as a; import json; print(json.dumps([a.LIVE, a.MITGLIEDER, a.ADMIN, a.WEBSITE]))',
                 OMN_HAUPTDOMAIN='openmyconet.org', OMN_ENV='staging')
    s = 'https://staging.openmyconet.de'
    assert json.loads(r.stdout) == [s, s, s, 'https://www.openmyconet.org'], r.stderr


def test_registrierung_bestaetigung_mehrfach_unschaedlich(app, client):
    db.session.add(Nutzer(name='B', email='b@example.com', token='tok-b', bestaetigt=False, sprache='de'))
    db.session.commit()
    for _ in range(2):
        assert client.get('/confirm/tok-b').status_code == 200
    assert Nutzer.query.filter_by(email='b@example.com', bestaetigt=True).count() == 1
