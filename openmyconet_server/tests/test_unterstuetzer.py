"""Unsere Sporists / Unsere Hyphists, Startseiten-Block und Zeile „Gefördert von“ (28.11.2026, omn/unterstuetzer.py)."""
import uuid
from collections import Counter

import pytest

from omn import unterstuetzer
from omn.extensions import db
from omn.models import Foerderer


def _eintrag(app, firma, typ='foerderer', status='active', **mehr):
    with app.app_context():
        f = Foerderer(token=uuid.uuid4().hex, firma=firma, typ=typ, status=status, beschreibung='Beschreibung ' + firma,
                      email=f'{firma.lower().replace(" ", "")}@example.com', **mehr)
        db.session.add(f)
        db.session.commit()


def test_auswahl_nur_aktive_und_genannte(app):
    _eintrag(app, 'Aktiv GmbH')
    _eintrag(app, 'Wartet GmbH', status='angenommen')
    _eintrag(app, 'Koop offen', typ='kooperation')
    _eintrag(app, 'Koop still', typ='kooperation', oeffentlich_nennen=False)
    with app.app_context():
        assert [f.firma for f in unterstuetzer.sporists()] == ['Aktiv GmbH']
        assert [f.firma for f in unterstuetzer.hyphists()] == ['Koop offen']


def test_zufall_gleichverteilt():
    """Jeder Eintrag wird gleich oft gezogen (keine Gewichtung)."""
    eintraege = list('abcdef')
    zaehler = Counter(x for _ in range(6000) for x in unterstuetzer.zufall(eintraege, 3))
    assert set(zaehler) == set(eintraege)
    assert all(2700 < n < 3300 for n in zaehler.values()), zaehler   # Erwartung je 3000
    assert sorted(unterstuetzer.zufall(eintraege)) == eintraege        # ohne Anzahl: alle, gemischt
    assert unterstuetzer.zufall(eintraege, 10) and len(unterstuetzer.zufall(eintraege, 10)) == 6


@pytest.mark.parametrize('ein, aus', [
    ('https://beispiel.de', 'https://beispiel.de'),
    ('www.beispiel.de/seite', 'https://www.beispiel.de/seite'),
    ('javascript:alert(1)', ''),
    ('data:text/html,x', ''),
    ('ftp://beispiel.de', ''),
    ('', ''),
    (None, ''),
])
def test_sichere_url(ein, aus):
    assert unterstuetzer.sichere_url(ein) == aus


def test_anzeige_url():
    assert unterstuetzer.anzeige_url('https://www.beispiel.de/') == 'beispiel.de'


@pytest.mark.parametrize('pfad, leer, knopf', [('/unsere-sporists', 'Noch ist diese Liste leer', '/sporist-werden'),
                                               ('/unsere-hyphists', 'Noch nennen wir hier niemanden', '/foerderer/kooperation')])
def test_seiten_leer_mit_einladung(client, pfad, leer, knopf):
    html = client.get(pfad).get_data(as_text=True)
    assert leer in html and f'class="mm-knopf" href="{knopf}"' in html


def test_sporist_seite_mit_eintraegen(app, client):
    _eintrag(app, 'Pilz AG', website='https://pilz.example')
    _eintrag(app, 'Böse AG', website='javascript:alert(1)')
    html = client.get('/unsere-sporists').get_data(as_text=True)
    assert 'Pilz AG' in html and 'Böse AG' in html
    assert '<a href="https://pilz.example" rel="sponsored noopener">pilz.example</a>' in html
    assert 'javascript:' not in html
    assert 'Möchte dein Unternehmen OpenMycoNet ebenfalls unterstützen?' in html   # kurze Liste -> Einladung


def test_hyphist_seite_nur_mit_einverstaendnis(app, client):
    _eintrag(app, 'Labor Nord', typ='kooperation', website='https://labor.example')
    _eintrag(app, 'Labor Still', typ='kooperation', oeffentlich_nennen=False)
    _eintrag(app, 'Sporist GmbH')
    html = client.get('/unsere-hyphists?lang=en').get_data(as_text=True)
    assert '<h2>Labor Nord</h2>' in html and '<a href="https://labor.example" rel="noopener">labor.example</a>' in html
    assert 'Labor Still' not in html and 'Sporist GmbH' not in html.split('<main')[1].split('</main>')[0]


def test_startseite_bloecke(app, client):
    html = client.get('/').get_data(as_text=True)
    assert 'Wer uns heute schon unterstützt' in html
    assert 'Noch kein Unternehmen – vielleicht deins?' in html and 'Noch niemand genannt – vielleicht du?' in html
    for i in range(5):
        _eintrag(app, f'Firma {i}')
    html = client.get('/').get_data(as_text=True)
    assert html.count('rel="sponsored noopener"') <= 3 and 'Firma' in html
    assert 'href="/unsere-sporists">Alle Sporists' in html
    assert 'class="gefoerdert"' not in html          # auf der Startseite keine Fußzeile


def test_fusszeile_nur_mit_sporists(app, client):
    assert 'class="gefoerdert"' not in client.get('/mitmachen').get_data(as_text=True)
    _eintrag(app, 'Fuß GmbH', website='https://fuss.example')
    html = client.get('/mitmachen?lang=nl').get_data(as_text=True)
    assert 'class="gefoerdert"' in html and 'Gesteund door' in html
    assert '<a href="https://fuss.example" rel="sponsored noopener"><span>Fuß GmbH</span></a>' in html


def test_menue_und_sporist_werden_verweis(client):
    html = client.get('/sporist-werden').get_data(as_text=True)
    assert 'href="/unsere-sporists"' in html and 'href="/unsere-hyphists"' in html
    assert 'eigenen Seite vor' in html


def test_hyphist_eintrag_mit_logo_und_fachgebiet(app, client):
    """29.11.2026 (Robby): Hyphists wie Sporists mit Logo + Fachgebiet + Beschreibung + Link."""
    _eintrag(app, 'KleingartenLAN', typ='kooperation', website='kleingartenlan.example', kategorie='Technologie & Software',
             logo_datei='logo-test.png')
    _eintrag(app, 'Verein Sonst', typ='kooperation', kategorie='Sonstiges')
    html = client.get('/unsere-hyphists?lang=fr').get_data(as_text=True)
    assert '<p class="us-fach">Technologie &amp; logiciels</p>' in html and '<h2>KleingartenLAN</h2>' in html
    assert 'logo-test.png' in html and 'alt="KleingartenLAN"' in html
    assert '<p>Beschreibung KleingartenLAN</p>' in html   # erklärt, warum unterstützt wird (Robby 29.11.)
    assert 'Sonstiges' not in html                     # Fachgebiet „Sonstiges“ wird nicht angezeigt


def test_alle_fachgebiete_uebersetzt():
    import json

    from omn.foerderer import KATEGORIEN
    from pathlib import Path
    texte = json.loads(Path('omn/daten/seiten/unterstuetzer.json').read_text(encoding='utf-8'))['texte']
    for k in KATEGORIEN:
        if k != 'Sonstiges':
            assert set(texte['kat_' + k]) == {'de', 'en', 'nl', 'fr', 'es'}, k


def test_startseite_und_leiste_zeigen_sporists_und_hyphists_gemeinsam(app, client):
    """30.11.2026 (Robby): ein gemeinsamer Logo-Block „Unterstützt von“; rel="sponsored" nur bei Sporists."""
    _eintrag(app, 'Sporist GmbH', website='https://sp.example', logo_datei='logo-sp.svg')
    _eintrag(app, 'Garten LAN', typ='kooperation', website='https://hy.example', logo_datei='logo-hy.png')
    start = client.get('/').get_data(as_text=True)
    block = start.split('id="unterstuetzer"')[1].split('</div>')[0]
    assert 'Sporist GmbH' in block and 'Garten LAN' in block
    assert '<a href="https://sp.example" rel="sponsored noopener">' in block
    assert '<a href="https://hy.example" rel="noopener">' in block
    leiste = client.get('/mitmachen').get_data(as_text=True)
    assert 'Unterstützt von' in leiste and 'Gefördert von' not in leiste
    assert 'alt="Sporist GmbH"' in leiste and 'alt="Garten LAN"' in leiste
    assert 'href="/unsere-hyphists">Alle Hyphists</a>' in leiste
