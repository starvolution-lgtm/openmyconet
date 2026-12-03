"""Stufe A der Finanzverwaltung (Spezifikation 03.12.2026, Kontrollzentrum 03_Website_Backend/Buchhaltung):
Einstellungen, Freigabe-Schalter, Beitragsgrenzen, Sitz des Unternehmens + Vormerkung, Plaetze je Jahr,
Umsatzgrenze, Reservierung (auch Verlaengerung + Jahreswechsel), Vormerkung verlaengern, Loeschung."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from conftest import eingeloggt
from omn import einstellungen as E
from omn import sporist
from omn.aufbewahrung import bereinigen
from omn.extensions import db, mail
from omn.models import AdminAudit, Buchung, Foerderer, SporistPlatz, SporistZahlung
from omn.zeit import utcnow

ANTRAG = {
    'action': 'submit', 'firma': 'Waldboden GmbH', 'beschreibung': 'Bodenanalytik für Gartenbaubetriebe hier.',
    'kategorie': 'Sonstiges', 'email': 'waldboden@example.com', 'betrag': '100', 'land': 'DE',
    'rechnungsanschrift': 'Waldstraße 5\n63477 Maintal',
}


def _setzen(app, **werte):
    with app.app_context():
        for k, v in werte.items():
            E.setzen(k, v, 'test')
        db.session.commit()


def _eintrag(app, **kw):
    basis = dict(token=f'tok-{kw.get("firma", "x")}', status='eingereicht', typ='foerderer', firma='Firma',
                 beschreibung='Beschreibung', email='f@example.com', betrag=100.0, land='DE',
                 rechnungsanschrift='Weg 1\n63477 Maintal')
    basis.update(kw)
    with app.app_context():
        f = Foerderer(**basis)
        db.session.add(f)
        db.session.commit()
        return f.id


# --- Einstellungen ---------------------------------------------------------------------------

def test_startwerte_und_freigabe_aus(app):
    with app.app_context():
        assert E.zahlungen_freigegeben() is False
        assert E.beitrag_grenzen() == (50, 250)
        assert E.wert('sporist_plaetze') == 250 and E.wert('umsatz_grenze') == 25000
        assert E.wert('umsatz_warnschwellen') == [70, 90]
        assert E.rechnung_hinweis() == E.RECHNUNG_HINWEIS_P19


def test_eingabe_lesen_prueft(app):
    with app.app_context():
        assert E.eingabe_lesen('sporist_beitrag_max', '1.000 €') == 1000
        assert E.eingabe_lesen('umsatz_warnschwellen', '90 %, 70') == [70, 90]
        for schluessel, roh in [('sporist_plaetze', 'viele'), ('sporist_reservierung_tage', '0'),
                                ('sporist_ausland', 'egal'), ('umsatz_warnschwellen', '120')]:
            with pytest.raises(ValueError):
                E.eingabe_lesen(schluessel, roh)


def test_steuernummer_hebt_keine_grenze_auf(app, monkeypatch):
    monkeypatch.setenv('RECHNUNG_STEUERNUMMER', '012/345/67890')
    with app.app_context():
        assert E.beitrag_grenzen() == (50, 250) and E.wert('umsatz_grenze') == 25000
        assert E.zahlungen_freigegeben() is False


def _formular(**ueber):
    daten = {s: E.anzeige(s) for s in E.EINSTELLUNGEN}
    daten['zahlungen_freigegeben'] = ''
    daten.update(ueber)
    return {k: v for k, v in daten.items() if v is not None}


def test_einstellungsseite_aendern_mit_audit(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.get('/admin/einstellungen').status_code == 200
    with app.app_context():
        daten = _formular(sporist_beitrag_max='500', sporist_plaetze='100')
    r = client.post('/admin/einstellungen', data=daten)
    assert r.status_code == 302
    with app.app_context():
        assert E.beitrag_grenzen() == (50, 500) and E.wert('sporist_plaetze') == 100
        ziele = [a.ziel for a in AdminAudit.query.filter_by(aktion='einstellung_geaendert')]
        assert 'sporist_beitrag_max: 250 → 500' in ziele and 'sporist_plaetze: 250 → 100' in ziele


def test_einschalten_nur_mit_grundlage(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    with app.app_context():
        ohne = _formular(zahlungen_freigegeben='1', zahlungen_grundlage='')
        mit = _formular(zahlungen_freigegeben='1', zahlungen_grundlage='Auskunft Finanzamt vom 10.01.2027')
    assert client.post('/admin/einstellungen', data=ohne).status_code == 400
    with app.app_context():
        assert E.zahlungen_freigegeben() is False
    assert client.post('/admin/einstellungen', data=mit).status_code == 302
    with app.app_context():
        assert E.zahlungen_freigegeben() is True
        assert any('Grundlage: Auskunft Finanzamt' in a.ziel
                   for a in AdminAudit.query.filter_by(aktion='einstellung_geaendert'))


def test_min_groesser_max_abgelehnt(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    with app.app_context():
        daten = _formular(sporist_beitrag_min='300', sporist_beitrag_max='200')
    assert client.post('/admin/einstellungen', data=daten).status_code == 400


def test_einstellungen_nur_superadmin(client, app, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    assert client.get('/admin/einstellungen').status_code in (302, 403)


def test_probe_rechnung(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    r = client.get('/admin/einstellungen/probe-rechnung')
    assert r.status_code == 200 and r.mimetype == 'application/pdf'


# --- Freigabe aus ----------------------------------------------------------------------------

def test_freigabe_aus_sperrt_annehmen_zahlung_und_ipn(client, app, superadmin, monkeypatch):
    fid = _eintrag(app, firma='Gesperrt')
    angenommen = _eintrag(app, firma='Alt', status='angenommen', zahlung_schluessel='zs-alt', token='tok-alt')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get('/admin/foerderer').get_data(as_text=True)
    assert 'gesperrt' in html and 'disabled' in html
    r = client.post('/admin/foerderer', data={'foerderer_id': fid, 'action': 'annehmen'})
    assert 'nicht angenommen' in r.get_data(as_text=True)
    assert client.get('/foerderer/zahlung/zs-alt').status_code == 503
    # Geld kommt trotzdem (alter Link): nicht freischalten, Mail an Robby
    monkeypatch.setenv('PAYPAL_EMAIL', 'verkaeufer@example.com')
    monkeypatch.setattr('omn.foerderer.requests.post', lambda *a, **kw: type('V', (), {'text': 'VERIFIED'})())
    with mail.record_messages() as ausgehend:
        client.post('/foerderer/ipn', data={'payment_status': 'Completed', 'receiver_email': 'verkaeufer@example.com',
                                            'custom': 'tok-alt', 'txn_id': 'TX1', 'mc_gross': '100.00',
                                            'mc_currency': 'EUR'})
    # Stufe B2: das Geld wird als ungeklaerter Eingang gebucht (Kontostand stimmt), Mail an Robby
    assert any('Ungeklärter Zahlungseingang' in m.subject for m in ausgehend)
    with app.app_context():
        assert db.session.get(Foerderer, fid).status == 'eingereicht'
        assert db.session.get(Foerderer, angenommen).status == 'angenommen'
        assert SporistZahlung.query.count() == 0
        b = Buchung.query.filter_by(vorgang='ungeklaert').one()
        assert b.betrag_cent == 10000 and 'nicht freigegeben' in b.beschreibung


# --- Formular: Grenzen + Sitz ----------------------------------------------------------------

def test_beitrag_ueber_obergrenze_abgelehnt_bis_einstellung(client, app):
    r = client.post('/foerderer/antrag', data={**ANTRAG, 'action': 'preview', 'betrag': '300'})
    assert 'zwischen 50 € und 250 €' in r.get_data(as_text=True)
    _setzen(app, sporist_beitrag_max=500)
    r = client.post('/foerderer/antrag', data={**ANTRAG, 'action': 'preview', 'betrag': '300'})
    assert 'zwischen' not in r.get_data(as_text=True)


def test_sitz_pflicht(client):
    r = client.post('/foerderer/antrag', data={**ANTRAG, 'action': 'preview', 'land': ''})
    assert 'Sitz des Unternehmens aus' in r.get_data(as_text=True)


def test_ausland_wird_vorgemerkt(client, app):
    with mail.record_messages() as ausgehend:
        r = client.post('/foerderer/antrag', data={**ANTRAG, 'land': 'NL', 'firma': 'Mycelium Labs B.V.'})
    assert 'vorgemerkt' in r.get_data(as_text=True)
    with app.app_context():
        f = Foerderer.query.filter_by(firma='Mycelium Labs B.V.').one()
        assert f.status == 'vorgemerkt' and f.vormerk_grund == 'ausland' and f.land == 'NL'
        assert f.vormerk_schluessel and f.vorgemerkt_bis == sporist.jahr_spaeter(sporist.jahr_spaeter(utcnow().date()))
    assert any('vorgemerkt' in m.subject for m in ausgehend)


def test_ausland_ablehnen_und_zulassen(client, app):
    _setzen(app, sporist_ausland='ablehnen')
    r = client.post('/foerderer/antrag', data={**ANTRAG, 'action': 'preview', 'land': 'AT'})
    assert 'nur Unternehmen mit Sitz in Deutschland' in r.get_data(as_text=True)
    _setzen(app, sporist_ausland='zulassen')
    client.post('/foerderer/antrag', data={**ANTRAG, 'land': 'AT', 'firma': 'Wien GmbH'})
    with app.app_context():
        assert Foerderer.query.filter_by(firma='Wien GmbH').one().status == 'eingereicht'


def test_plaetze_voll_vormerkung_fuers_folgejahr(client, app):
    _setzen(app, sporist_plaetze=0)
    client.post('/foerderer/antrag', data=ANTRAG)
    with app.app_context():
        f = Foerderer.query.filter_by(firma='Waldboden GmbH').one()
        assert f.status == 'vorgemerkt' and f.vormerk_grund == 'kontingent'
        assert f.vorgemerkt_fuer_jahr == sporist.heute_berlin().year + 1


# --- Plaetze + Umsatz ------------------------------------------------------------------------

@pytest.mark.usefixtures('zahlungen_frei')
def test_letzter_platz_nur_einmal_und_reservierung_verfaellt(app):
    _setzen(app, sporist_plaetze=1)
    a, b = _eintrag(app, firma='A'), _eintrag(app, firma='B')
    with app.app_context():
        sporist.annehmen(db.session.get(Foerderer, a))
        with pytest.raises(sporist.PlatzFehler) as fehler:
            sporist.annehmen(db.session.get(Foerderer, b))
        assert fehler.value.grund == 'voll'
        assert db.session.get(Foerderer, b).status == 'eingereicht'
        # Reservierung von A abgelaufen -> B bekommt den Platz
        heute = sporist.heute_berlin()
        SporistPlatz.query.filter_by(foerderer_id=a).update({'reserviert_bis': heute - timedelta(days=1)})
        db.session.commit()
        sporist.annehmen(db.session.get(Foerderer, b))
        assert SporistPlatz.query.filter_by(foerderer_id=b, zustand='reserviert').count() == 1


def test_platznummer_eindeutig(app):
    fid = _eintrag(app)
    with app.app_context():
        db.session.add(SporistPlatz(jahr=2027, nr=1, foerderer_id=fid, zustand='belegt', art='erstzahlung', zahlungsjahr=2027,
                                    betrag_cent=0))
        db.session.commit()
        db.session.add(SporistPlatz(jahr=2027, nr=1, foerderer_id=fid, zustand='belegt', art='erstzahlung', zahlungsjahr=2027,
                                    betrag_cent=0))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


@pytest.mark.usefixtures('zahlungen_frei')
def test_umsatzgrenze_sperrt_annahme(app):
    _setzen(app, umsatz_grenze=140)
    a, b = _eintrag(app, firma='A', betrag=100.0), _eintrag(app, firma='B', betrag=100.0)
    with app.app_context():
        with mail.record_messages() as ausgehend:
            sporist.annehmen(db.session.get(Foerderer, a))       # 100 von 140 reserviert -> Warnung 70 %
        assert any('Sporist-Umsatz' in m.subject for m in ausgehend)
        with pytest.raises(sporist.PlatzFehler) as fehler:
            sporist.annehmen(db.session.get(Foerderer, b))
        assert fehler.value.grund == 'umsatz'
        E.setzen('umsatz_bei_100', 'warnen')
        db.session.commit()
        sporist.annehmen(db.session.get(Foerderer, b))
        assert db.session.get(Foerderer, b).status == 'angenommen'


@pytest.mark.usefixtures('zahlungen_frei')
def test_zahlung_belegt_reservierten_platz_ohne_doppelzaehlung(app):
    fid = _eintrag(app, betrag=120.0)
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        sporist.annehmen(f)
        jahr = sporist.heute_berlin().year
        assert sporist.umsatz_stand(jahr)['reserviert'] == 12000
        sporist.zahlung_verbuchen(f, 120, 'ueberweisung')
        stand = sporist.umsatz_stand(jahr)
        assert stand['umsatz'] == 12000 and stand['reserviert'] == 0
        assert sporist.plaetze_stand(jahr)['belegt'] == 1 and sporist.plaetze_stand(jahr)['reserviert'] == 0


def test_jahr_von_silvester_in_berlin():
    assert sporist.jahr_von(datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)) == 2027
    assert sporist.jahr_von(datetime(2026, 12, 31, 22, 30)) == 2026      # naiv = UTC


@pytest.mark.usefixtures('zahlungen_frei')
def test_verlaengerung_im_dezember_reserviert_platz_im_folgejahr(app):
    """Laufzeit endet am 20.01.2027 -> Erinnerung im Dezember 2026 reserviert den Platz 2027
    (Laufzeitbeginn), der Umsatz zaehlt im Jahr der Reservierung (Zahlungsjahr)."""
    fid = _eintrag(app, firma='Verl', status='active', laeuft_ab_am=date(2027, 1, 20), zahlung_schluessel='zs-v',
                   aktiviert_am=utcnow())
    with app.app_context():
        with mail.record_messages() as ausgehend:
            sporist.laufzeit_pruefen(date(2026, 12, 22))
        p = SporistPlatz.query.filter_by(foerderer_id=fid).one()
        assert (p.jahr, p.zustand, p.art, p.reserviert_bis) == (2027, 'reserviert', 'verlaengerung', date(2027, 1, 20))
        assert any('zs-v' in (m.html or '') for m in ausgehend)


def test_verlaengerung_ohne_freigabe_ohne_link(app):
    fid = _eintrag(app, firma='Verl2', status='active', laeuft_ab_am=date(2027, 1, 20), zahlung_schluessel='zs-w',
                   aktiviert_am=utcnow())
    with app.app_context():
        with mail.record_messages() as ausgehend:
            sporist.laufzeit_pruefen(date(2026, 12, 22))
        assert SporistPlatz.query.filter_by(foerderer_id=fid).count() == 0
        assert ausgehend and not any('zs-w' in (m.html or '') for m in ausgehend)


@pytest.mark.usefixtures('zahlungen_frei')
def test_ipn_falscher_betrag_wird_nicht_verbucht(client, app, monkeypatch):
    _eintrag(app, firma='IPN', status='angenommen', token='tok-ipn', betrag=100.0)
    monkeypatch.setenv('PAYPAL_EMAIL', 'verkaeufer@example.com')
    monkeypatch.setattr('omn.foerderer.requests.post', lambda *a, **kw: type('V', (), {'text': 'VERIFIED'})())
    with mail.record_messages() as ausgehend:
        client.post('/foerderer/ipn', data={'payment_status': 'Completed', 'receiver_email': 'verkaeufer@example.com',
                                            'custom': 'tok-ipn', 'txn_id': 'TX2', 'mc_gross': '90.00',
                                            'mc_currency': 'EUR'})
    assert any('Ungeklärter Zahlungseingang' in m.subject and 'statt vereinbarter' in (m.html or '')
               for m in ausgehend)
    with app.app_context():
        assert SporistZahlung.query.count() == 0
        assert Buchung.query.filter_by(vorgang='ungeklaert').one().betrag_cent == 9000


# --- Vormerkung verlaengern + Loeschung ------------------------------------------------------

def test_vormerkung_link_get_aendert_nichts_post_verlaengert(client, app):
    bis = utcnow().date() + timedelta(days=10)
    fid = _eintrag(app, firma='Vorgemerkt', status='vorgemerkt', vormerk_grund='ausland', land='NL',
                   vorgemerkt_bis=bis, vormerk_schluessel='vm-1')
    assert client.get('/foerderer/vormerkung/vm-1').status_code == 200
    with app.app_context():
        assert db.session.get(Foerderer, fid).vorgemerkt_bis == bis
    assert client.post('/foerderer/vormerkung/vm-1').status_code == 200
    with app.app_context():
        assert db.session.get(Foerderer, fid).vorgemerkt_bis == sporist.jahr_spaeter(sporist.jahr_spaeter(bis))
    assert client.get('/foerderer/vormerkung/falsch').status_code == 404


def test_vormerk_erinnerung_einmal(app):
    _eintrag(app, firma='Erinnern', status='vorgemerkt', vormerk_grund='ausland', vormerk_schluessel='vm-2',
             vorgemerkt_bis=date(2027, 1, 20))
    with app.app_context():
        with mail.record_messages() as ausgehend:
            assert sporist.laufzeit_pruefen(date(2026, 12, 22))['vormerk_erinnert'] == 1
            assert sporist.laufzeit_pruefen(date(2026, 12, 23))['vormerk_erinnert'] == 0
        assert len([m for m in ausgehend if '/foerderer/vormerkung/vm-2' in (m.html or '')]) == 1


def test_abgelaufene_vormerkung_wird_geloescht(app):
    alt = _eintrag(app, firma='Alt', status='vorgemerkt', vorgemerkt_bis=utcnow().date() - timedelta(days=1))
    neu = _eintrag(app, firma='Neu', status='vorgemerkt', vorgemerkt_bis=utcnow().date() + timedelta(days=1))
    with app.app_context():
        assert bereinigen()['abgelaufene Sporist-Vormerkungen'] == 1
        assert db.session.get(Foerderer, alt) is None and db.session.get(Foerderer, neu) is not None


def test_admin_reiter_und_vormerkung_loeschen(client, app, superadmin):
    fid = _eintrag(app, firma='Weg damit', status='vorgemerkt', vormerk_grund='ausland', land='NL',
                   vorgemerkt_bis=date(2028, 12, 3))
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get('/admin/foerderer?ansicht=vorgemerkt').get_data(as_text=True)
    assert 'Weg damit' in html and 'Niederlande' in html and 'bis 03.12.2028' in html
    client.post('/admin/foerderer?ansicht=vorgemerkt', data={'foerderer_id': fid, 'action': 'vormerkung_loeschen'})
    with app.app_context():
        assert db.session.get(Foerderer, fid) is None
        assert AdminAudit.query.filter_by(aktion='sporist_vormerkung_geloescht').count() == 1


# --- Nachtrag Robby 03.12.2026 -----------------------------------------------------------------

def test_vormerk_hinweis_direkt_unter_der_laenderauswahl(client):
    html = client.get('/foerderer/antrag').get_data(as_text=True)
    auswahl = html.index('name="land"')
    kasten = html.index('class="fo-vormerk"')
    assert auswahl < kasten < html.index('name="ansprechpartner"')


def test_anschrift_bei_vormerkung_freiwillig(client, app):
    ohne = {**ANTRAG, 'rechnungsanschrift': ''}
    # Deutschland, Plaetze frei: Pflicht
    r = client.post('/foerderer/antrag', data={**ohne, 'action': 'preview'})
    assert 'vollständige Rechnungsanschrift' in r.get_data(as_text=True)
    # Ausland (vormerken): freiwillig
    client.post('/foerderer/antrag', data={**ohne, 'land': 'NL', 'firma': 'Ohne Anschrift B.V.'})
    # Plaetze voll: freiwillig
    _setzen(app, sporist_plaetze=0)
    client.post('/foerderer/antrag', data={**ohne, 'firma': 'Voll GmbH'})
    # wenn angegeben, dann vollstaendig
    r = client.post('/foerderer/antrag', data={**ANTRAG, 'action': 'preview', 'rechnungsanschrift': 'x'})
    assert 'vollständige Rechnungsanschrift' in r.get_data(as_text=True)
    with app.app_context():
        assert Foerderer.query.filter_by(firma='Ohne Anschrift B.V.').one().status == 'vorgemerkt'
        assert Foerderer.query.filter_by(firma='Voll GmbH').one().vormerk_grund == 'kontingent'


@pytest.mark.usefixtures('zahlungen_frei')
def test_annahme_braucht_rechnungsanschrift(app):
    fid = _eintrag(app, firma='Ohne', status='vorgemerkt', vormerk_grund='ausland', land='NL',
                   rechnungsanschrift=None)
    _setzen(app, sporist_ausland='zulassen')
    with app.app_context():
        ok, grund = sporist.annehmen_moeglich(db.session.get(Foerderer, fid))
        assert not ok and 'Rechnungsanschrift' in grund


@pytest.mark.usefixtures('zahlungen_frei')
def test_folgejahr_vormerkung_nie_im_laufenden_jahr(app, monkeypatch):
    heute = date(2026, 12, 20)
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: heute)
    fid = _eintrag(app, firma='Taunus', status='vorgemerkt', vormerk_grund='kontingent', vorgemerkt_fuer_jahr=2027,
                   vorgemerkt_bis=date(2028, 12, 20))
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        ok, grund = sporist.annehmen_moeglich(f)
        assert not ok and 'ab 01.01.2027' in grund
        with pytest.raises(sporist.PlatzFehler) as fehler:
            sporist.annehmen(f)
        assert fehler.value.grund == 'folgejahr'
        assert SporistPlatz.query.count() == 0 and f.status == 'vorgemerkt'
    # am 2. Januar: Platz im Jahr 2027
    heute = date(2027, 1, 2)
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        sporist.annehmen(f)
        p = SporistPlatz.query.filter_by(foerderer_id=fid).one()
        assert (p.jahr, p.zahlungsjahr, p.zustand) == (2027, 2027, 'reserviert')
