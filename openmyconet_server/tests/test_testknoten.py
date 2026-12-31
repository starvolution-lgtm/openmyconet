"""Messknotenübersicht, Schritt 1 (omn/testknoten.py): nur Superadmin und eingetragene Testkonten."""
import re
import uuid
from pathlib import Path

import pytest

from conftest import eingeloggt
from omn.extensions import db
from omn.models import AdminUser, Nutzer

SEITE = '/dashboard/knotenbetreiber/testknoten'
DATEN = [f'{SEITE}/daten/{n}' for n in ('wetter', 'satellit', 'bilder')]
WURZEL = Path(__file__).resolve().parent.parent


@pytest.fixture()
def dateien(app, tmp_path, monkeypatch):
    """Erfundene Dateien; die echten liegen nur auf dem Server, nicht im öffentlichen Repository."""
    monkeypatch.setattr(app, 'instance_path', str(tmp_path))
    ordner = tmp_path / 'testknoten'
    ordner.mkdir()
    (ordner / 'daten.json').write_text('[]', encoding='utf-8')
    (ordner / 'sat.json').write_text('{"tage":[],"bilder":[]}', encoding='utf-8')
    (ordner / 'sat.webp').write_bytes(b'RIFF')
    (tmp_path / 'geheim.txt').write_text('geheim', encoding='utf-8')


def _mitglied(app, client, bestaetigt=True):
    with app.app_context():
        n = Nutzer(name='Mara Beispiel', email=f'{uuid.uuid4().hex[:8]}@example.com', bestaetigt=bestaetigt,
                   token=uuid.uuid4().hex)
        db.session.add(n)
        db.session.commit()
        nid = n.id
    with client.session_transaction() as s:
        s['nutzer_logged_in'] = True
        s['nutzer_id'] = nid
    return nid


def _alles_zu(client):
    return [client.get(a).status_code for a in DATEN] == [404] * 3


def test_abgemeldet_nur_login_keine_daten(client, dateien):
    r = client.get(SEITE)
    assert r.status_code == 302 and '/dashboard/login' in r.headers['Location']
    assert 'testknoten' in r.headers['Location']
    assert _alles_zu(client)


def test_normales_mitglied_sieht_nichts(app, client, dateien):
    _mitglied(app, client)
    assert client.get(SEITE).status_code == 404
    assert _alles_zu(client)
    assert 'testknoten' not in client.get('/dashboard/basis').get_data(as_text=True)


def test_testkonto_sieht_seite_und_dateien(app, client, dateien, monkeypatch):
    monkeypatch.setitem(app.config, 'TESTKNOTEN_NUTZER', frozenset({_mitglied(app, client)}))
    r = client.get(SEITE)
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert 'no-cache' in r.headers['Cache-Control'] and 'noindex' in r.headers['X-Robots-Tag']
    assert 'aria-current="page">Testknoten' in html
    for a in DATEN:
        d = client.get(a)
        assert d.status_code == 200 and a in html
        assert 'private' in d.headers['Cache-Control'] and 'public' not in d.headers['Cache-Control']
        # Gemerkte Datei: nach dem Entzug des Zugangs kommt kein 304 mehr
        with monkeypatch.context() as m:
            m.setitem(app.config, 'TESTKNOTEN_NUTZER', frozenset())
            assert client.get(a, headers={'If-None-Match': d.headers['ETag']}).status_code == 404
    assert client.get(f'{SEITE}/daten/geheim.txt').status_code == 404
    assert client.get(f'{SEITE}/daten/..%2Fgeheim.txt').status_code == 404


def test_unbestaetigtes_testkonto_bleibt_draussen(app, client, dateien, monkeypatch):
    monkeypatch.setitem(app.config, 'TESTKNOTEN_NUTZER', frozenset({_mitglied(app, client, bestaetigt=False)}))
    assert client.get(SEITE).status_code == 404
    assert _alles_zu(client)


def test_superadmin_ja_editor_nein(app, client, superadmin, editor, dateien):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    assert client.get(SEITE).status_code == 302 and _alles_zu(client)
    client.get('/logout')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.get(SEITE).status_code == 200
    assert [client.get(a).status_code for a in DATEN] == [200] * 3


def test_superadmin_wird_gegen_datenbank_geprueft(app, client, superadmin, dateien, monkeypatch):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    monkeypatch.setitem(app.config, 'ADMIN_2FA_ERZWINGEN', True)      # ohne 2FA kein Zugang
    assert client.get(SEITE).status_code == 302 and _alles_zu(client)
    monkeypatch.setitem(app.config, 'ADMIN_2FA_ERZWINGEN', False)
    db.session.get(AdminUser, superadmin.id).role = 'editor'          # Rolle entzogen, Cookie noch alt
    db.session.commit()
    assert client.get(SEITE).status_code == 302 and _alles_zu(client)


def test_fehlende_dateien_ergeben_404(app, client, superadmin, tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'instance_path', str(tmp_path))
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.get(SEITE).status_code == 200
    assert _alles_zu(client)


def test_kennzeichen_quellen_und_csp(client, superadmin, dateien):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get(SEITE).get_data(as_text=True)
    assert 'TESTKNOTEN ohne Messgerät: Wetter, Bodentemperatur und Satellitenbilder sind echt.' in html
    assert html.count('class="ku-m echt">echt<') == 2 and html.count('class="ku-m simu">Beispiel<') == 2
    assert 'Quelle der echten Daten: Deutscher Wetterdienst (DWD), Climate Data Center' in html
    assert 'https://creativecommons.org/licenses/by/4.0/deed.de' in html
    assert 'Enthält veränderte Copernicus-Sentinel-Daten 2026 (Sentinel-2, Stufe L2A)' in html
    skript = (WURZEL / 'app/static/dashboard-testknoten.js').read_text(encoding='utf-8')
    for text in (html, skript):       # CSP: keine style-Attribute, auch nicht in erzeugtem HTML
        assert not re.search(r'<[^>]+\sstyle=', text)
    assert '% der nutzbaren Feldkapazität' in html and '% der nutzbaren Feldkapazität' in skript   # sonst wirken 128 % unmöglich
    assert "'Modell'" in skript and 'claude' not in skript.lower() and 'fonts.googleapis' not in html


def test_daten_nicht_im_oeffentlichen_bereich():
    assert not [p for p in (WURZEL / 'app').rglob('sat.webp')] + [p for p in (WURZEL / 'omn').rglob('sat.webp')]
