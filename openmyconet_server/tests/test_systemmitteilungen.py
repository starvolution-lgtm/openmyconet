"""Systemmitteilungen im Stil der Website (30.11.2026): Bestätigung, Abmelden, Einwilligung, alte
Registrierungsseite in 5 Sprachen; Bestätigungsmail in der Sprache der Registrierung; Mail-Vorlage hell."""
import re
import uuid

from omn.extensions import db, mail
from omn.models import Nutzer


def _nutzer(app, **mehr):
    token = uuid.uuid4().hex
    with app.app_context():
        db.session.add(Nutzer(name='Anna', email=f'{token[:8]}@example.com', token=token, **mehr))
        db.session.commit()
    return token


def test_bestaetigung_als_seite_in_der_sprache_des_kontos(client, app):
    token = _nutzer(app, sprache='en')
    html = client.get(f'/confirm/{token}').get_data(as_text=True)
    assert 'class="stil-kombi' in html and '<html lang="en"' in html
    assert 'Welcome to OpenMycoNet, Anna' in html and 'Mycelist' in html
    assert 'href="/dashboard/login?lang=en"' in html
    nochmal = client.get(f'/confirm/{token}?lang=de').get_data(as_text=True)
    assert 'Bereits bestätigt' in nochmal
    falsch = client.get('/confirm/gibt-es-nicht')
    assert falsch.status_code == 404 and 'Link ungültig' in falsch.get_data(as_text=True)
    assert not re.search(r"<[^>]+\sstyle=", html)          # CSP: keine style-Attribute


def test_abmelden_und_einwilligen_im_website_stil(client, app):
    token = _nutzer(app, sprache='fr', bestaetigt=True)
    frage = client.get(f'/abmelden/{token}').get_data(as_text=True)
    assert 'class="stil-kombi' in frage and 'Oui, me désabonner' in frage and 'method="post"' in frage
    fertig = client.post(f'/abmelden/{token}').get_data(as_text=True)
    assert 'Désabonnement effectué' in fertig
    with app.app_context():
        assert Nutzer.query.filter_by(token=token).one().keine_mails is True
    assert 'Les actualités par e-mail' in client.get(f'/newsletter/einwilligen/{token}').get_data(as_text=True)
    assert 'Merci, Anna' in client.post(f'/newsletter/einwilligen/{token}').get_data(as_text=True)


def test_bestaetigungsmail_in_der_sprache_der_registrierung_und_hell(client, app):
    with app.app_context(), mail.record_messages() as ausgehend:
        client.post('/api/register', data={'name': 'Joep', 'email': 'joep@example.com', 'lang': 'nl'})
    m = ausgehend[0]
    assert m.subject == 'OpenMycoNet – bevestig je registratie'
    assert 'Hallo Joep,' in m.body and '/confirm/' in m.body and '?lang=nl' in m.body
    assert 'E-mail bevestigen' in m.html and 'background:#f5f0e4' in m.html and '#024530' not in m.html


def test_alle_mitteilungstexte_fuenfsprachig():
    import json
    from pathlib import Path
    texte = json.loads(Path('omn/daten/seiten/mitteilungen.json').read_text(encoding='utf-8'))['texte']
    for key, werte in texte.items():
        assert set(werte) == {'de', 'en', 'nl', 'fr', 'es'}, key
