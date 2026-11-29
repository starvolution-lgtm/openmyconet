"""Mitgliederbereich im Stil der Website (Gestaltungsentwurf 1, 29.11.2026): gemeinsamer Kopf/Fuß,
Übersicht in 5 Sprachen statt der alten Seiten „Basis-Nutzer“ / Bewerbungsstatus mit „Warteliste“."""
import json
import re
import uuid
from pathlib import Path

from omn.extensions import db
from omn.models import Bewerbung, Nutzer


def _nutzer(app, **mehr):
    with app.app_context():
        n = Nutzer(name='Mara Beispiel', email=f'{uuid.uuid4().hex[:8]}@example.com', bestaetigt=True,
                   token=uuid.uuid4().hex, **mehr)
        db.session.add(n)
        db.session.commit()
        return n.id


def _einloggen(client, nid):
    with client.session_transaction() as s:
        s['nutzer_logged_in'] = True
        s['nutzer_id'] = nid


def test_uebersicht_rahmen_und_kacheln(app, client):
    _einloggen(client, _nutzer(app))
    html = client.get('/dashboard/basis').get_data(as_text=True)
    assert 'class="mg-kopf"' in html and 'class="mg-fuss"' in html and 'class="mg-reiter"' in html
    assert 'Willkommen, <em>Mara Beispiel</em>' in html and 'Mycelist' in html
    assert 'Zum Datenlabor' in html and 'Eigene Messstation' in html and '/mitmachen#messstation' in html
    assert 'Basis-Nutzer' not in html and 'Knoten betreiben' not in html
    assert 'aria-current="page">Übersicht' in html
    assert not re.search(r"<[^>]+\sstyle=", html)          # CSP: keine style-Attribute


def test_bewerbungsstatus_uebersetzt_ohne_warteliste_wort(app, client):
    nid = _nutzer(app)
    with app.app_context():
        db.session.add(Bewerbung(name='Mara', email='m@example.com', status='warteliste', nutzer_id=nid))
        db.session.commit()
    _einloggen(client, nid)
    html = client.get('/dashboard/bewerber?lang=en').get_data(as_text=True)
    assert 'Your application for a measuring station' in html and 'Noted.' in html
    assert 'Eigene Messstation' not in html and 'Your own measuring station' not in html
    assert 'arteliste' not in html and 'waiting list' not in html


def test_login_seite_im_neuen_rahmen(client):
    html = client.get('/dashboard/login').get_data(as_text=True)
    assert 'class="mg-kopf"' in html and 'class="mg-reiter"' not in html and 'Abmelden' not in html


def test_alle_mitglieder_texte_fuenfsprachig():
    texte = json.loads(Path('omn/daten/seiten/mitglieder.json').read_text(encoding='utf-8'))['texte']
    for key, werte in texte.items():
        assert set(werte) == {'de', 'en', 'nl', 'fr', 'es'}, key
        if '{name}' in werte['de']:
            assert all(w.endswith('{name}') for w in werte.values()), key   # Name wird hinten kursiv angefügt
