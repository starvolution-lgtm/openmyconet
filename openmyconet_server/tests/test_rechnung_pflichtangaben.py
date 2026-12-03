"""Rechnungs-Pflichtangaben (Robby 02.12.2026): volle Absenderanschrift, Steuernummer/USt-IdNr. aus der .env,
Rechnungsanschrift des Sporists (Pflichtfeld im Antrag, im Admin nachtragbar)."""
import fpdf
import pytest
from werkzeug.security import generate_password_hash

from conftest import eingeloggt
from omn import sporist
from omn.extensions import db
from omn.foerderer import _anschrift, _rechnung_pdf_pfad
from omn.models import AdminUser, Foerderer, SporistZahlung

ANTRAG = {
    'action': 'preview', 'firma': 'Anschrift GmbH', 'beschreibung': 'Eine ausreichend lange Beschreibung hier.',
    'kategorie': 'Sonstiges', 'email': 'rechnung@example.com', 'betrag': '60',
    'land': 'DE',
}


pytestmark = pytest.mark.usefixtures('zahlungen_frei')

_GESCHRIEBEN = []


@pytest.fixture(autouse=True)
def _pdf_mitschnitt(monkeypatch):
    """Schneidet den Text mit, den die Rechnung in das PDF schreibt (fpdf komprimiert die Seiten, und ein
    PDF-Leser waere eine zusaetzliche Abhaengigkeit nur fuer diesen Test)."""
    _GESCHRIEBEN.clear()
    for name in ('cell', 'multi_cell'):
        original = getattr(fpdf.FPDF, name)

        def mitschreiben(self, w=None, h=None, text='', *a, _original=original, **kw):
            _GESCHRIEBEN.append(str(kw.get('txt', text) or ''))
            return _original(self, w, h, text, *a, **kw)
        monkeypatch.setattr(fpdf.FPDF, name, mitschreiben)


def _pdf_text(pfad):
    assert pfad.endswith('.pdf')
    return '\n'.join(_GESCHRIEBEN)


def test_antrag_ohne_rechnungsanschrift_abgelehnt(client):
    html = client.post('/foerderer/antrag', data=ANTRAG).get_data(as_text=True)
    assert 'vollständige Rechnungsanschrift' in html
    html = client.post('/foerderer/antrag?lang=en', data={**ANTRAG, 'rechnungsanschrift': 'irgendwo'}).get_data(as_text=True)
    assert 'complete billing address' in html


def test_antrag_speichert_rechnungsanschrift(client, app):
    daten = {**ANTRAG, 'action': 'submit', 'rechnungsanschrift': '  Hauptstraße 1 \r\n\r\n60311 Frankfurt  '}
    client.post('/foerderer/antrag', data=daten)
    with app.app_context():
        assert Foerderer.query.filter_by(firma='Anschrift GmbH').one().rechnungsanschrift == \
            'Hauptstraße 1\n60311 Frankfurt'


def test_anschrift_begrenzt():
    assert _anschrift('\n'.join(f'Zeile {i}' for i in range(10))).count('\n') == 5
    assert len(_anschrift('x' * 1000)) == 300


def test_rechnung_enthaelt_pflichtangaben(app, monkeypatch):
    monkeypatch.setenv('RECHNUNG_STEUERNUMMER', '035 812 00000')
    monkeypatch.setenv('RECHNUNG_UST_IDNR', 'DE000000000')
    with app.app_context():
        f = Foerderer(token='tok-r', status='angenommen', typ='foerderer', firma='Łódź Sensorik GmbH',
                      ansprechpartner='Erika Muster', beschreibung='Beschreibung', email='r@example.com',
                      rechnungsanschrift='Hauptstraße 1\n60311 Frankfurt am Main', betrag=60.0)
        db.session.add(f)
        db.session.commit()
        z = sporist.zahlung_verbuchen(f, 60, 'ueberweisung')
        text = _pdf_text(_rechnung_pdf_pfad(z.rechnung_nr))
    assert 'Backesweg 32a, 63477 Maintal' in text
    assert 'Steuernummer: 035 812 00000' in text and 'USt-IdNr.: DE000000000' in text
    assert 'Hauptstraße 1' in text and '60311 Frankfurt am Main' in text and 'z. Hd. Erika Muster' in text
    assert '?ód? Sensorik GmbH' in text          # Nicht-Latin-1-Zeichen brechen das PDF nicht


def test_rechnung_ohne_steuernummer_und_admin_warnung(client, app, monkeypatch):
    monkeypatch.delenv('RECHNUNG_STEUERNUMMER', raising=False)
    monkeypatch.delenv('RECHNUNG_UST_IDNR', raising=False)
    with app.app_context():
        db.session.add(AdminUser(username='sa', password_hash=generate_password_hash('sehr-geheim-123'),
                                 role='superadmin'))
        f = Foerderer(token='tok-a', status='eingereicht', typ='foerderer', firma='Ohne Anschrift AG',
                      beschreibung='Beschreibung', email='a@example.com', betrag=50.0)
        db.session.add(f)
        db.session.commit()
        fid = f.id
    eingeloggt(client, 'sa', 'sehr-geheim-123')
    # Steuernummer-Hinweis erst, wenn Beitraege ueber 250 EUR erlaubt sind (Stufe A, 03.12.2026)
    html = client.get('/admin/foerderer').get_data(as_text=True)
    assert 'RECHNUNG_STEUERNUMMER' not in html and 'bitte vor der Zahlung nachtragen' in html
    from omn import einstellungen
    with app.app_context():
        einstellungen.setzen('sporist_beitrag_max', 500, 'test')
        db.session.commit()
    assert 'RECHNUNG_STEUERNUMMER' in client.get('/admin/foerderer').get_data(as_text=True)
    r = client.post('/admin/foerderer', data={'foerderer_id': fid, 'action': 'anschrift',
                                              'rechnungsanschrift': 'Weg 2\n63477 Maintal'})
    assert 'Rechnungsanschrift von' in r.get_data(as_text=True)
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        assert f.rechnungsanschrift == 'Weg 2\n63477 Maintal'
        f.status = 'angenommen'
        db.session.commit()
        z = sporist.zahlung_verbuchen(f, 50, 'ueberweisung')
        text = _pdf_text(_rechnung_pdf_pfad(z.rechnung_nr))
        assert SporistZahlung.query.count() == 1
    assert 'Steuernummer' not in text and '63477 Maintal' in text
