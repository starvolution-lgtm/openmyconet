"""Sporist-Ablauf seit 27.11.2026 (Robby): Anfrage ohne Zahlung -> Annahme -> Zahlung (PayPal-IPN oder
Ueberweisung im Admin) -> 12 Monate ab Veroeffentlichung -> Erinnerung 30 Tage vorher -> Ablauf;
unbezahlte Annahme verfaellt nach 30 Tagen; Hyphists nur mit Einverstaendnis in der Liste."""
from datetime import date, timedelta

import pytest
from werkzeug.security import generate_password_hash

from conftest import eingeloggt
from omn import sporist
from omn.extensions import db, mail
from omn.models import AdminUser, Foerderer, Nutzer, SporistZahlung
from omn.zeit import utcnow


pytestmark = pytest.mark.usefixtures('zahlungen_frei')


class _Verified:
    text = 'VERIFIED'


def _eintrag(app, **kw):
    basis = dict(token='tok-s', status='eingereicht', typ='foerderer', firma='Sporist Test GmbH',
                 beschreibung='Beschreibung', email='sporist@example.com', betrag=80.0,
                 rechnungsanschrift='Weg 1\n63477 Maintal')
    basis.update(kw)
    with app.app_context():
        f = Foerderer(**basis)
        db.session.add(f)
        db.session.commit()
        return f.id


def _admin(client, app):
    with app.app_context():
        db.session.add(AdminUser(username='sa', password_hash=generate_password_hash('sehr-geheim-123'),
                                 role='superadmin'))
        db.session.commit()
    eingeloggt(client, 'sa', 'sehr-geheim-123')


def _ipn(client, monkeypatch, token, txn='TXN-S1', betrag='80.00', waehrung='EUR'):
    monkeypatch.setenv('PAYPAL_EMAIL', 'verkaeufer@example.com')
    monkeypatch.setattr('omn.foerderer.requests.post', lambda *a, **kw: _Verified())
    return client.post('/foerderer/ipn', data={
        'payment_status': 'Completed', 'receiver_email': 'verkaeufer@example.com', 'custom': token,
        'txn_id': txn, 'mc_gross': betrag, 'mc_currency': waehrung})


def test_jahr_spaeter_schaltjahr():
    assert sporist.jahr_spaeter(date(2028, 2, 29)) == date(2029, 2, 28)
    assert sporist.jahr_spaeter(date(2026, 11, 27)) == date(2027, 11, 27)


def test_annahme_im_admin_schickt_zahlungslink(client, app):
    fid = _eintrag(app)
    _admin(client, app)
    with mail.record_messages() as ausgehend:
        r = client.post('/admin/foerderer', data={'foerderer_id': fid, 'action': 'annehmen'})
    assert 'angenommen' in r.get_data(as_text=True)
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        assert f.status == 'angenommen' and f.angenommen_am and f.zahlung_schluessel
        schluessel = f.zahlung_schluessel
    mails = [m for m in ausgehend if m.recipients == ['sporist@example.com']]
    assert len(mails) == 1 and f'/foerderer/zahlung/{schluessel}' in mails[0].body


def test_freischalten_ohne_zahlung_nicht_moeglich(client, app):
    fid = _eintrag(app)
    _admin(client, app)
    client.post('/admin/foerderer', data={'foerderer_id': fid, 'action': 'activate'})
    with app.app_context():
        assert db.session.get(Foerderer, fid).status == 'eingereicht'


@pytest.mark.parametrize('status', ['eingereicht', 'rejected', 'verfallen'])
def test_zahlungsseite_nur_wenn_zahlung_erwartet(client, app, status):
    _eintrag(app, status=status, zahlung_schluessel='zs-x')
    assert client.get('/foerderer/zahlung/zs-x').status_code == 404
    assert client.get('/foerderer/zahlung/gibt-es-nicht').status_code == 404


def test_zahlungsseite_zeigt_bank_nur_mit_konfiguration(client, app, monkeypatch):
    _eintrag(app, status='angenommen', zahlung_schluessel='zs-b')
    monkeypatch.delenv('BANK_IBAN', raising=False)
    html = client.get('/foerderer/zahlung/zs-b').get_data(as_text=True)
    assert 'PayPal' in html and 'IBAN' not in html
    monkeypatch.setenv('BANK_IBAN', 'DE00 TEST')
    monkeypatch.setenv('BANK_INHABER', 'Test Inhaber')
    html = client.get('/foerderer/zahlung/zs-b').get_data(as_text=True)
    assert 'DE00 TEST' in html and 'OMN-S-' in html


def test_paypal_zahlung_veroeffentlicht_mit_rechnung(client, app, monkeypatch):
    fid = _eintrag(app, status='angenommen', zahlung_schluessel='zs-p', angenommen_am=utcnow())
    with mail.record_messages() as ausgehend:
        assert _ipn(client, monkeypatch, 'tok-s').status_code == 200
    heute = utcnow().date()
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        assert f.status == 'active' and f.aktiviert_am is not None
        assert f.laeuft_ab_am == sporist.jahr_spaeter(heute) - timedelta(days=1)
        z = SporistZahlung.query.filter_by(foerderer_id=fid).one()
        assert z.art == 'paypal' and z.paypal_txn_id == 'TXN-S1' and z.rechnung_nr and z.rechnung_token
        assert Nutzer.query.filter_by(email='sporist@example.com').one().ist_sporist
        token = z.rechnung_token
    assert any('online' in m.subject and m.recipients == ['sporist@example.com'] for m in ausgehend)
    # Liste zeigt den Eintrag, Rechnung laesst sich laden
    assert 'Sporist Test GmbH' in client.get('/sporist-werden').get_data(as_text=True)   # seit Etappe 4 statt /foerderer.html
    r = client.get(f'/foerderer/rechnung?t={token}', follow_redirects=True)
    assert r.status_code == 200 and r.mimetype == 'application/pdf'
    # Dieselbe IPN noch einmal: keine zweite Zahlung
    _ipn(client, monkeypatch, 'tok-s')
    with app.app_context():
        assert SporistZahlung.query.count() == 1


@pytest.mark.parametrize('betrag,waehrung', [('10.00', 'EUR'), ('80.00', 'USD')])
def test_paypal_falscher_betrag_wird_nicht_verbucht(client, app, monkeypatch, betrag, waehrung):
    fid = _eintrag(app, status='angenommen', zahlung_schluessel='zs-f')
    _ipn(client, monkeypatch, 'tok-s', betrag=betrag, waehrung=waehrung)
    with app.app_context():
        assert db.session.get(Foerderer, fid).status == 'angenommen'
        assert SporistZahlung.query.count() == 0


def test_ueberweisung_im_admin(client, app):
    fid = _eintrag(app, status='angenommen', zahlung_schluessel='zs-u')
    _admin(client, app)
    r = client.post('/admin/foerderer', data={'foerderer_id': fid, 'action': 'ueberweisung', 'betrag': '120'})
    assert 'Überweisung über 120.00 € verbucht' in r.get_data(as_text=True)
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        z = SporistZahlung.query.filter_by(foerderer_id=fid).one()
        assert f.status == 'active' and z.art == 'ueberweisung' and z.paypal_txn_id is None
        assert z.betrag == 120 and z.rechnung_nr


def test_verlaengerung_schliesst_nahtlos_an(client, app, monkeypatch):
    ende = utcnow().date() + timedelta(days=20)
    fid = _eintrag(app, status='active', zahlung_schluessel='zs-v', laeuft_ab_am=ende,
                   aktiviert_am=utcnow(), erinnert_am=utcnow())
    # Verlaengerung: Betrag waehlbar ab 50 Euro
    assert client.post('/foerderer/zahlung/zs-v', data={'betrag': '20'}).status_code == 200
    r = client.post('/foerderer/zahlung/zs-v', data={'betrag': '150'})
    assert r.status_code == 302 and 'amount=150.00' in r.headers['Location']
    _ipn(client, monkeypatch, 'tok-s', txn='TXN-V', betrag='150.00')
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        z = SporistZahlung.query.filter_by(foerderer_id=fid).one()
        assert z.zeitraum_von == ende + timedelta(days=1)
        assert f.laeuft_ab_am == sporist.jahr_spaeter(ende + timedelta(days=1)) - timedelta(days=1)
        assert f.erinnert_am is None


def test_laufzeit_erinnerung_ablauf_verfall(app):
    heute = date(2027, 6, 1)
    erinnern = _eintrag(app, token='t1', firma='Bald', status='active', laeuft_ab_am=heute + timedelta(days=30))
    nicht_jetzt = _eintrag(app, token='t2', firma='Spaeter', status='active',
                           laeuft_ab_am=heute + timedelta(days=31))
    abgelaufen = _eintrag(app, token='t3', firma='Vorbei', status='active', laeuft_ab_am=heute - timedelta(days=1))
    verfaellt = _eintrag(app, token='t4', firma='Unbezahlt', status='angenommen',
                         angenommen_am=utcnow().replace(year=2027, month=4, day=30))
    with app.app_context():
        with mail.record_messages() as ausgehend:
            z = sporist.laufzeit_pruefen(heute)
        assert z == {'erinnert': 1, 'abgelaufen': 1, 'verfallen': 1, 'vormerk_erinnert': 0}
        assert db.session.get(Foerderer, erinnern).erinnert_am is not None
        assert db.session.get(Foerderer, erinnern).zahlung_schluessel
        assert db.session.get(Foerderer, nicht_jetzt).erinnert_am is None
        assert db.session.get(Foerderer, abgelaufen).status == 'abgelaufen'
        assert db.session.get(Foerderer, verfaellt).status == 'verfallen'
        assert any('endet bald' in m.subject for m in ausgehend)
        # zweiter Lauf am selben Tag: keine zweite Erinnerung
        assert sporist.laufzeit_pruefen(heute)['erinnert'] == 0


def test_kooperation_nur_mit_einverstaendnis_in_der_liste(client, app):
    _eintrag(app, token='k1', typ='kooperation', status='active', firma='Genannt e.V.', oeffentlich_nennen=True)
    _eintrag(app, token='k2', typ='kooperation', status='active', firma='Still e.V.', oeffentlich_nennen=False)
    # Seit 28.11.2026 stehen genannte Kooperationspartner auf /unsere-hyphists (omn/unterstuetzer.py).
    html = client.get('/unsere-hyphists').get_data(as_text=True)
    assert 'Genannt e.V.' in html and 'Still e.V.' not in html
    # /sporist-werden zeigt im Inhalt nur fördernde Unternehmen, keine Kooperationen (die Leiste „Unterstützt von“
    # über dem Fuß zeigt seit 30.11.2026 beide)
    html = client.get('/sporist-werden').get_data(as_text=True)
    assert 'Genannt e.V.' not in html.split('<main')[1].split('</main>')[0]


def test_kooperationsformular_uebernimmt_einverstaendnis(client, app):
    daten = {'action': 'submit', 'firma': 'Labor Test', 'ansprechpartner': 'A. B.',
             'beschreibung': 'Eine ausreichend lange Beschreibung der Kooperation.', 'email': 'labor@example.com',
             'kategorie': 'Sonstiges', 'logo_datei': ''}
    client.post('/foerderer/kooperation', data=daten)
    client.post('/foerderer/kooperation', data={**daten, 'firma': 'Labor Zwei', 'oeffentlich_nennen': '1'})
    with app.app_context():
        assert Foerderer.query.filter_by(firma='Labor Test').one().oeffentlich_nennen is False
        assert Foerderer.query.filter_by(firma='Labor Zwei').one().oeffentlich_nennen is True


def test_verfallene_anfrage_nach_6_monaten_geloescht_mit_logo(app, tmp_path):
    """Datenschutz Abschnitt 11 (Robby 27.11.2026): unbezahlt verfallene Sporist-Anfragen 6 Monate nach
    dem Verfall loeschen, mit Logo; abgelehnte und aktive Eintraege bleiben."""
    import os
    from datetime import datetime
    from omn.aufbewahrung import bereinigen
    jetzt = datetime(2027, 12, 1)
    with app.app_context():
        ordner = os.path.join(app.config['UPLOAD_ROOT'], 'foerderer')
        os.makedirs(ordner, exist_ok=True)
        for name in ('prev_alt.png', 'prev_alt-logo.webp', 'prev_neu.png'):
            open(os.path.join(ordner, name), 'wb').close()
    alt = _eintrag(app, token='v1', status='verfallen', logo_datei='prev_alt.png',
                   status_geaendert_am=datetime(2027, 5, 1))
    neu = _eintrag(app, token='v2', status='verfallen', logo_datei='prev_neu.png',
                   status_geaendert_am=datetime(2027, 7, 1))
    abgelehnt = _eintrag(app, token='v3', status='rejected', status_geaendert_am=datetime(2027, 1, 1))
    # bleiben: Alt-Weg bezahlt + abgelehnt (Beleg), Kooperationen
    erstattet = _eintrag(app, token='v4', status='rejected', paypal_txn_id='TXN-ALT',
                         status_geaendert_am=datetime(2026, 1, 1))
    koop = _eintrag(app, token='v5', typ='kooperation', status='rejected', status_geaendert_am=datetime(2026, 1, 1))
    with app.app_context():
        assert bereinigen(jetzt)['abgelehnte/verfallene Sporist-Anfragen'] == 2
        assert db.session.get(Foerderer, alt) is None and db.session.get(Foerderer, abgelehnt) is None
        for bleibt in (neu, erstattet, koop):
            assert db.session.get(Foerderer, bleibt) is not None
        assert not os.path.exists(os.path.join(ordner, 'prev_alt.png'))
        assert not os.path.exists(os.path.join(ordner, 'prev_alt-logo.webp'))
        assert os.path.exists(os.path.join(ordner, 'prev_neu.png'))


def test_aufraeumen_behaelt_logos_eingereichter_antraege(tmp_path):
    """Seit 27.11.2026 speichert ein eingereichter Antrag den prev_-Namen; das Aufräumen darf ihn nicht löschen."""
    import os
    import time
    import cleanup_foerderer_previews as c
    alt = time.time() - 3 * 24 * 3600
    for name in ('prev_aaa.png', 'prev_aaa-logo.webp', 'prev_bbb.png', 'logo_fest.png'):
        p = tmp_path / name
        p.write_bytes(b'x')
        os.utime(p, (alt, alt))
    geloescht = c.aufraeumen(str(tmp_path), {'prev_aaa.png', 'prev_aaa-logo.webp'})
    assert geloescht == ['prev_bbb.png']
    assert sorted(os.listdir(tmp_path)) == ['logo_fest.png', 'prev_aaa-logo.webp', 'prev_aaa.png']


def test_sporist_mails_in_der_sprache_des_kontos(app):
    """30.11.2026 (Robby): Sporists können auch aus dem Ausland kommen -> Mails in der Sprache des Kontos."""
    with app.app_context():
        e = _eintrag(app, status='angenommen', email='firma@example.nl')
        db.session.add(Nutzer(name='Firma', email='firma@example.nl', sprache='nl', bestaetigt=True, token='tok-nl'))
        db.session.commit()
        eintrag = db.session.get(Foerderer, e) if isinstance(e, int) else Foerderer.query.filter_by(token='tok-s').one()
        with mail.record_messages() as ausgehend:
            sporist._mail_annahme(eintrag)
        assert ausgehend[0].subject == 'Je Sporist-aanvraag is aangenomen'
        assert 'Met vriendelijke groet' in ausgehend[0].body and 'binnen 30 dagen' in ausgehend[0].body
        assert 'lang="nl"' in ausgehend[0].html
