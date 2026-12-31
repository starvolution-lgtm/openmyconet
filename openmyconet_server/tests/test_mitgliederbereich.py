"""Mitgliederbereich im Stil der Website (Gestaltungsentwurf 1, 29.11.2026): gemeinsamer Kopf/Fuß,
Übersicht in 5 Sprachen statt der alten Seiten „Basis-Nutzer“ / Bewerbungsstatus mit „Warteliste“."""
import json
import re
import uuid
from pathlib import Path

from omn.extensions import db
from omn.models import Bewerbung, Knoten, Nutzer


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
        if key == 'willkommen':
            assert all(w.endswith('{name}') for w in werte.values()), key   # Name wird hinten kursiv angefügt


def test_messknoten_seite_fuenfsprachig_mit_uebersetzten_meldungen(app, client):
    from omn.models import Knoten
    nid = _nutzer(app)
    with app.app_context():
        k = Knoten(knoten_id='OMN-T-1', nutzer_id=nid, substrat='Laubwald')
        db.session.add(k)
        db.session.commit()
        kpk = k.id
    _einloggen(client, nid)
    html = client.get('/dashboard/knotenbetreiber?lang=nl').get_data(as_text=True)
    assert '<html lang="nl">' in html and 'Je meetknooppunten' in html and 'Knooppunt OMN-T-1 – werking &amp; techniek' in html
    assert 'Willkommen' not in html and 'Nachricht senden' not in html
    antwort = client.post('/dashboard/knotenbetreiber?lang=en', data={'knoten_pk': kpk, 'action': 'aufgabe_neu', 'titel': ''})
    assert 'The task needs a title.' in antwort.get_data(as_text=True)
    # Reiter „Übersicht“ führt zur Übersicht, nicht per Rollen-Umleitung zurück zum Messknoten
    assert 'href="/dashboard/basis"' in html


def test_kooperationsseite_fuenfsprachig(app, client):
    from omn.models import Foerderer
    nid = _nutzer(app, ist_hyphist=True)
    with app.app_context():
        n = db.session.get(Nutzer, nid)
        db.session.add(Foerderer(token=uuid.uuid4().hex, firma='Labor Nord', typ='kooperation', status='active',
                                 email=n.email, nutzer_id=nid, beschreibung='Wir bringen Bodenproben ein.',
                                 gegenleistung_erwartet='Austausch', website='labor.example'))
        db.session.commit()
    _einloggen(client, nid)
    html = client.get('/dashboard/hyphist?lang=fr').get_data(as_text=True)
    assert '<html lang="fr">' in html and 'Coopération' in html and 'Vos attentes : Austausch' not in html
    assert 'Vos attentes: Austausch' in html and 'href="https://labor.example"' in html
    assert 'Kooperationsbereich' not in html and 'Ansprechpartner' not in html


def test_sprachwahl_im_kopf_des_mitgliederbereichs(client):
    """30.11.2026: Sprachwahl im Kopf, auch auf der Login-Seite; die aktive Sprache ist markiert."""
    html = client.get('/dashboard/login?lang=es').get_data(as_text=True)
    assert 'class="mg-sprachen"' in html
    assert 'href="?lang=es" hreflang="es" lang="es" title="Español" data-sprache aria-current="true">ES</a>' in html
    assert html.count('data-sprache') == 5


def test_prototyp_knoten_heisst_nicht_aktiv(app, client):
    """DE-001 ist ein Prototyp und kein laufender Messknoten (Robby 31.12.2026)."""
    nid = _nutzer(app)
    with app.app_context():
        k = Knoten(knoten_id='DE-T01', substrat='Erde', nutzer_id=nid, aktiv=True, prototyp=True)
        db.session.add(k)
        db.session.commit()
        kid = k.id

    def status(lang='de'):
        html = client.get(f'/dashboard/knotenbetreiber?lang={lang}').get_data(as_text=True)
        return re.search(r'class="br-status (br-status-\w+)">● ([^<]+)<', html).groups()

    def setzen(**werte):
        with app.app_context():
            for feld, wert in werte.items():
                setattr(db.session.get(Knoten, kid), feld, wert)
            db.session.commit()

    _einloggen(client, nid)
    assert status() == ('br-status-aus', 'Prototyp/Test')
    assert status('es') == ('br-status-aus', 'Prototipo/prueba')
    setzen(aktiv=False)
    assert status() == ('br-status-aus', 'Inaktiv')
    setzen(aktiv=True, prototyp=False)
    assert status() == ('br-status-an', 'Aktiv')
