"""Sicherheitspruefung 30.11.2026: Eingabepruefung der oeffentlichen Formulare (Bewerbung, Registrierung,
alte /register-Adresse), maskierter Name in Rund-Mails, uebersetzte Logo-Meldung."""
import uuid

import pytest

from omn.extensions import db, mail
from omn.models import Bewerbung, Nutzer
from omn.spam_schutz import email_gueltig, kuerzen


@pytest.fixture(autouse=True)
def _keine_ip_grenze(monkeypatch):
    monkeypatch.setattr('omn.bewerbung.ip_erlaubt', lambda *a, **kw: True)


def _bewerbung(client, **mehr):
    daten = {'name': 'Ida', 'email': 'ida@example.com', 'node_substrat': 'Waldboden', 'motivation': 'Neugier', 'lang': 'de'}
    daten.update(mehr)
    return client.post('/api/bewerbung', data=daten)


@pytest.mark.parametrize('adresse, ok', [
    ('ida@example.com', True), ('a.b+c@sub.example.org', True),
    ('', False), ('ida', False), ('ida@example', False), ('ida @example.com', False), ('a@b@c.de', False),
    ('x' * 140 + '@example.com', False),
])
def test_email_gueltig(adresse, ok):
    assert email_gueltig(adresse) is ok


def test_kuerzen():
    assert kuerzen('  a\nb\r\n c  ', 10) == 'a b c'
    assert kuerzen('x' * 500, 100) == 'x' * 100
    assert kuerzen(None, 5) == ''


def test_bewerbung_lehnt_ungueltige_adresse_und_zu_langen_text_ab(client, app):
    assert _bewerbung(client, email='keine-adresse').status_code == 400
    assert _bewerbung(client, motivation='x' * 5001).status_code == 400
    with app.app_context():
        assert Bewerbung.query.count() == 0


def test_bewerbung_kuerzt_felder_und_prueft_koordinaten(client, app):
    antwort = _bewerbung(client, name='N' * 300, profession='P' * 999, adresse='A' * 999, rolle='R' * 99,
                         lat='nan', lon='999', lang='xx')
    assert antwort.status_code == 200
    with app.app_context():
        b = Bewerbung.query.one()
        assert len(b.name) == 100 and len(b.profession) == 200 and len(b.adresse) == 300 and len(b.rolle) == 50
        assert b.lat is None and b.lon is None and b.sprache == 'de'


def test_bewerbung_mit_adresse_eines_bestehenden_kontos_benachrichtigt_den_inhaber(client, app):
    with app.app_context():
        db.session.add(Nutzer(name='Mara', email='mara@example.com', bestaetigt=True, sprache='en',
                              token=uuid.uuid4().hex))
        db.session.commit()
        with mail.record_messages() as ausgehend:
            assert _bewerbung(client, email='mara@example.com').status_code == 200
        an_mara = [m for m in ausgehend if m.recipients == ['mara@example.com']]
        assert len(an_mara) == 1 and 'application for a measuring station' in an_mara[0].subject
        assert 'reply to this email' in an_mara[0].body


def test_registrierung_prueft_adresse_und_begrenzt_felder(client, app):
    assert client.post('/api/register', data={'name': 'X', 'email': 'kaputt'}).status_code == 400
    antwort = client.post('/api/register', data={'name': 'Y', 'email': 'y@example.com', 'lang': 'zz' * 20,
                                                 'land': 'L' * 300, 'gruppe': 'G' * 300})
    assert antwort.status_code == 200
    with app.app_context():
        n = Nutzer.query.filter_by(email='y@example.com').one()
        assert n.sprache == 'de' and len(n.land) == 100 and len(n.gruppe) == 50


def test_alte_register_adresse_hat_honigtopf_und_ip_grenze(client, app, monkeypatch):
    with app.app_context():
        with mail.record_messages() as ausgehend:
            client.post('/register', data={'name': 'Bot', 'email': 'opfer@example.com', 'website': 'spam'})
        assert not ausgehend and not Nutzer.query.filter_by(email='opfer@example.com').first()
    monkeypatch.setattr('omn.public.ip_erlaubt', lambda *a, **kw: False)
    assert client.post('/register', data={'name': 'Z', 'email': 'z@example.com'}).status_code == 429


def test_rundmail_maskiert_den_namen(app):
    from markupsafe import escape

    from omn.admin.news import _newsletter_html
    name = '<a href="https://boese.example">Klick</a>'
    html = _newsletter_html('Hallo {name},'.replace('{name}', str(escape(name))))
    assert '<a href' not in html and '&lt;a href' in html


def test_logo_aufloesung_meldung_uebersetzt():
    import json
    from pathlib import Path
    texte = json.loads(Path('omn/daten/seiten/formulare.json').read_text(encoding='utf-8'))['texte']
    assert set(texte['fehler_logo_aufloesung']) == {'de', 'en', 'nl', 'fr', 'es'}
    assert all('{max}' in t for t in texte['fehler_logo_aufloesung'].values())
