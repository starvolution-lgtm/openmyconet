"""Stufe B2 -- Nachweise zu Robbys vier Auflagen vor der Freigabe (03.12.2026).

1. PayPal-IPN: nur echte (von PayPal bestaetigte) Meldungen an UNSER Konto loesen etwas aus. Gefaelschte, fremde,
   unbestaetigte oder Sandbox-Meldungen speichern nichts und buchen nichts.
2. Umsatzgrenze isoliert parallel: siehe test_zahlungseingang_parallel_pg.py::test_umsatzgrenze_isoliert_*.
3. Fremdwaehrung ohne EUR-Betrag: Kontostand ausdruecklich unvollstaendig, keine scheinbare Uebereinstimmung.
4. Freigabe aus: auch die manuelle Klaerung als Sporist-Beitrag schaltet nichts frei und erzeugt keine Rechnung.
"""
import pytest
import requests

from omn import buchhaltung as B
from omn import einstellungen as E
from omn import sporist
from omn import zahlungseingang as Z
from omn.extensions import db, mail
from omn.models import (Buchung, FinNacharbeit, Foerderer, Nutzer, RechnungsZaehler, SporistPlatz, SporistZahlung,
                        Zahlungseingang, ZahlungseingangMeldung)

HEUTE = sporist.heute_berlin()
PP_DATUM = f'12:00:00 {HEUTE.strftime("%b")} {HEUTE.day:02d}, {HEUTE.year} PST'
EMPFAENGER = 'verkaeufer@example.com'


def _eintrag(app, **kw):
    basis = dict(token='tok-auf', status='angenommen', typ='foerderer', firma='Pilzwerk GmbH', beschreibung='B',
                 email='pilzwerk@example.com', betrag=100.0, land='DE', rechnungsanschrift='Weg 1\n63477 Maintal',
                 zahlung_schluessel='zs-auf')
    basis.update(kw)
    with app.app_context():
        f = Foerderer(**basis)
        db.session.add(f)
        db.session.commit()
        return f.id


def _daten(**kw):
    d = {'payment_status': 'Completed', 'receiver_email': EMPFAENGER, 'custom': 'tok-auf', 'txn_id': 'TXN-AUF',
         'mc_gross': '100.00', 'mc_fee': '2.10', 'mc_currency': 'EUR', 'payment_date': PP_DATUM}
    d.update(kw)
    return {k: v for k, v in d.items() if v is not None}


class _PayPal:
    """Ersatz fuer die Rueckfrage bei PayPal: merkt sich URL + Body, antwortet mit `antwort`."""

    def __init__(self, antwort='VERIFIED', fehler=None):
        self.antwort, self.fehler, self.aufrufe = antwort, fehler, []

    def __call__(self, url, data=None, **kw):
        self.aufrufe.append((url, data))
        if self.fehler:
            raise self.fehler
        return type('Antwort', (), {'text': self.antwort})()


def _ipn(client, monkeypatch, paypal, sandbox='false', email=EMPFAENGER, **felder):
    monkeypatch.setattr('omn.foerderer.requests.post', paypal)
    monkeypatch.setenv('PAYPAL_SANDBOX', sandbox)
    if email is None:
        monkeypatch.delenv('PAYPAL_EMAIL', raising=False)
    else:
        monkeypatch.setenv('PAYPAL_EMAIL', email)
    return client.post('/foerderer/ipn', data=_daten(**felder))


def _nichts_passiert(app, fid):
    with app.app_context():
        assert ZahlungseingangMeldung.query.count() == 0 and Zahlungseingang.query.count() == 0
        assert Buchung.query.count() == 0 and SporistZahlung.query.count() == 0
        assert SporistPlatz.query.filter_by(zustand='belegt').count() == 0
        assert db.session.get(Foerderer, fid).status == 'angenommen'


# --- 1. Echtheit der PayPal-Meldungen --------------------------------------------------------------------------

@pytest.mark.parametrize('antwort', ['INVALID', '', 'VERIFIED ', 'verified', '<html>Fehler</html>'])
def test_ipn_ohne_bestaetigung_speichert_und_bucht_nichts(client, app, monkeypatch, zahlungen_frei, antwort):
    """Gefaelschte Meldung: PayPal bestaetigt sie nicht (nur exakt „VERIFIED“ zaehlt) -> 400, nichts gespeichert."""
    fid = _eintrag(app)
    assert _ipn(client, monkeypatch, _PayPal(antwort)).status_code == 400
    _nichts_passiert(app, fid)


def test_ipn_paypal_nicht_erreichbar_speichert_nichts(client, app, monkeypatch, zahlungen_frei):
    fid = _eintrag(app)
    paypal = _PayPal(fehler=requests.ConnectionError('weg'))
    assert _ipn(client, monkeypatch, paypal).status_code == 400          # PayPal wiederholt spaeter
    _nichts_passiert(app, fid)


def test_ipn_rueckfrage_geht_unveraendert_an_paypal(client, app, monkeypatch, zahlungen_frei):
    """Die Rueckfrage enthaelt genau die empfangenen Bytes und geht an den richtigen PayPal-Server."""
    _eintrag(app)
    paypal = _PayPal()
    monkeypatch.setattr('omn.foerderer.requests.post', paypal)
    monkeypatch.setenv('PAYPAL_EMAIL', EMPFAENGER)
    roh = (f'payment_status=Completed&receiver_email=verkaeufer%40example.com&custom=tok-auf&txn_id=TXN-AUF'
           f'&mc_gross=100.00&mc_fee=2.10&mc_currency=EUR&first_name=J%FCrgen&payment_date='
           f'{requests.utils.quote(PP_DATUM)}').encode()
    for sandbox, url in (('false', 'https://ipnpb.paypal.com/cgi-bin/webscr'),
                         ('true', 'https://ipnpb.sandbox.paypal.com/cgi-bin/webscr')):
        monkeypatch.setenv('PAYPAL_SANDBOX', sandbox)
        client.post('/foerderer/ipn', data=roh, content_type='application/x-www-form-urlencoded')
        assert paypal.aufrufe[-1] == (url, b'cmd=_notify-validate&' + roh)
    with app.app_context():
        assert Zahlungseingang.query.one().zustand == 'verarbeitet'          # echt -> genau einmal verbucht


def test_ipn_an_fremdes_konto_wird_ignoriert(client, app, monkeypatch, zahlungen_frei):
    """PayPal bestaetigt auch echte Zahlungen an FREMDE Konten -- die duerfen bei uns nichts ausloesen."""
    fid = _eintrag(app)
    for falsch in ('falsche-adresse@example.com', '', None, 'verkaeufer@example.com.boese.example'):
        assert _ipn(client, monkeypatch, _PayPal(), receiver_email=falsch).status_code == 200
    _nichts_passiert(app, fid)
    # Gegenprobe: dieselbe Adresse in anderer Schreibweise ist UNSER Konto
    assert _ipn(client, monkeypatch, _PayPal(), receiver_email=' Verkaeufer@Example.COM ').status_code == 200
    with app.app_context():
        assert Zahlungseingang.query.one().zustand == 'verarbeitet'


def test_ipn_ohne_konfigurierten_empfaenger_nimmt_nichts_an(client, app, monkeypatch, zahlungen_frei):
    """PAYPAL_EMAIL fehlt: nichts annehmen (auch nicht „leer == leer“), 503 -> PayPal wiederholt, Ampel ist rot."""
    fid = _eintrag(app)
    paypal = _PayPal()
    for email in (None, '', '   '):
        r = _ipn(client, monkeypatch, paypal, email=email, receiver_email='')
        assert r.status_code == 503
    assert paypal.aufrufe == []                                          # nicht einmal eine Rueckfrage
    _nichts_passiert(app, fid)


def test_ipn_sandbox_meldung_im_live_betrieb_wird_ignoriert(client, app, monkeypatch, zahlungen_frei):
    fid = _eintrag(app)
    assert _ipn(client, monkeypatch, _PayPal(), sandbox='false', test_ipn='1').status_code == 200
    _nichts_passiert(app, fid)
    # Gegenprobe: im Sandbox-Betrieb (Staging/Test) ist test_ipn=1 normal
    assert _ipn(client, monkeypatch, _PayPal(), sandbox='true', test_ipn='1').status_code == 200
    with app.app_context():
        assert Zahlungseingang.query.count() == 1


def test_ipn_haendler_id_wird_geprueft_wenn_gesetzt(client, app, monkeypatch, zahlungen_frei):
    fid = _eintrag(app)
    monkeypatch.setenv('PAYPAL_RECEIVER_ID', 'HAENDLER123')
    assert _ipn(client, monkeypatch, _PayPal(), receiver_id='FREMD999').status_code == 200
    assert _ipn(client, monkeypatch, _PayPal(), receiver_id=None).status_code == 200
    _nichts_passiert(app, fid)
    assert _ipn(client, monkeypatch, _PayPal(), receiver_id='HAENDLER123').status_code == 200
    with app.app_context():
        assert Zahlungseingang.query.count() == 1


# --- 3. Fremdwaehrung ohne EUR-Betrag: Kontostand unvollstaendig -------------------------------------------------

def _chf(app, status='Completed'):
    with app.app_context():
        e, _ = Z.paypal_meldung_speichern({'payment_status': status, 'txn_id': 'TXN-CHF', 'mc_gross': '120.00',
                                           'mc_fee': '3.00', 'mc_currency': 'CHF', 'payment_date': PP_DATUM})
        Z.verarbeiten(e.id)
        return e.id


def test_fremdwaehrung_ohne_eur_kennzeichnet_konto_unvollstaendig(client, app, superadmin):
    from conftest import eingeloggt
    eid = _chf(app)
    with app.app_context():
        rt = B.rechtstraeger()
        paypal = next(k for k in B.konten(rt) if k.art == 'paypal')
        assert list(B.unbewertet_je_konto(rt)) == [paypal.id]
        g = B.gegenueberstellung(rt, HEUTE.year)
        assert g['rechnerisch_gleich'] and not g['stimmt']                 # keine scheinbare Uebereinstimmung
        assert g['unbewertet'] == ['120,00 CHF ohne EUR-Bewertung (TXN-CHF)']
        integritaet = B.pruefung(rt)[0][2]
        punkt = next(p for p in integritaet if p[0].startswith('Gegenüberstellung'))
        assert punkt[1] == 'hinweis' and 'Kontostand PayPal unvollständig' in punkt[2][0]
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get('/admin/buchhaltung').get_data(as_text=True)
    assert '⚠ unvollständig:' in html and 'nicht belastbar' in html and '✓ stimmt' not in html
    assert 'Nicht belastbar: Kontostand PayPal' in client.get('/admin/buchhaltung/pruefung').get_data(as_text=True)
    # nach dem Eintragen des EUR-Betrags ist alles bewertet und stimmt wieder
    with app.app_context():
        Z.eur_betrag_eintragen(db.session.get(Zahlungseingang, eid), 12400, 'robby')
        rt = B.rechtstraeger()
        assert B.unbewertet_je_konto(rt) == {} and B.gegenueberstellung(rt, HEUTE.year)['stimmt']
    assert '✓ stimmt' in client.get('/admin/buchhaltung').get_data(as_text=True)


def test_fremdwaehrung_ausstehend_ist_noch_kein_geld(app):
    """PayPal „ausstehend“ (z. B. Waehrung noch nicht angenommen): kein Geld da -> Kontostand nicht unvollstaendig."""
    _chf(app, status='Pending')
    with app.app_context():
        rt = B.rechtstraeger()
        assert B.unbewertet_je_konto(rt) == {} and B.gegenueberstellung(rt, HEUTE.year)['stimmt']


# --- 4. Freigabe aus: keine Freischaltung, keine Rechnung -----------------------------------------------------

def _ungeklaert_bei_gesperrter_freigabe(app):
    """Passende Sporist-Zahlung bei ausgeschalteter Freigabe -> ungeklaert (Grund: gesperrt)."""
    fid = _eintrag(app)
    with app.app_context():
        assert not E.zahlungen_freigegeben()
        e, _ = Z.paypal_meldung_speichern(_daten())
        Z.verarbeiten(e.id)
        e = db.session.get(Zahlungseingang, e.id)
        assert e.zustand == 'ungeklaert' and e.grund == sporist.PlatzFehler.TEXTE['gesperrt']
        return fid, e.id


def _nichts_freigeschaltet(app, fid, eid):
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        assert f.status == 'angenommen' and f.aktiviert_am is None and f.laeuft_ab_am is None
        assert SporistZahlung.query.count() == 0 and SporistPlatz.query.filter_by(zustand='belegt').count() == 0
        assert RechnungsZaehler.query.count() == 0 or RechnungsZaehler.query.one().zaehler == 0
        assert FinNacharbeit.query.filter(FinNacharbeit.art.in_(('rechnung', 'mail_sporist', 'konto'))).count() == 0
        assert Buchung.query.filter_by(vorgang='klaerung').count() == 0
        assert db.session.get(Zahlungseingang, eid).zustand == 'ungeklaert'
        assert Nutzer.query.filter_by(email='pilzwerk@example.com', ist_sporist=True).count() == 0


def test_klaerung_als_sporist_bei_freigabe_aus_ueber_formular(client, app, superadmin):
    from conftest import eingeloggt
    fid, eid = _ungeklaert_bei_gesperrter_freigabe(app)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get(f'/admin/buchhaltung/eingang/{eid}').get_data(as_text=True)
    assert 'Nicht möglich:' in html                                     # Knopf zeigt den Grund statt der Aktion
    r = client.post(f'/admin/buchhaltung/eingang/{eid}/sporist', data={'grund': 'Betrag mit Sporist abgestimmt'})
    assert r.status_code == 302                                         # direkt abgeschickt: abgelehnt
    _nichts_freigeschaltet(app, fid, eid)


def test_klaerung_als_sporist_bei_freigabe_aus_auch_ohne_vorpruefung(app, monkeypatch):
    """Gegenprobe Verteidigung in der Tiefe: selbst wenn die Vorpruefung umgangen wird, bucht sporist_buchen nicht."""
    fid, eid = _ungeklaert_bei_gesperrter_freigabe(app)
    with app.app_context():
        eintrag = db.session.get(Foerderer, fid)
        monkeypatch.setattr(Z, 'klaeren_sporist_moeglich', lambda e: (True, eintrag))
        with pytest.raises(Z.EingangFehler, match='freigegeben'):
            Z.klaeren_sporist(db.session.get(Zahlungseingang, eid), 'Betrag mit Sporist abgestimmt', 'robby')
        db.session.rollback()
        with pytest.raises(sporist.PlatzFehler):
            e = db.session.get(Zahlungseingang, eid)
            Z.sporist_buchen(e, B.rechtstraeger(), eintrag, 10000)
        db.session.rollback()
        with pytest.raises(Z.RechnungGesperrt):
            Z.rechnung_nr_vergeben()
        db.session.rollback()
    _nichts_freigeschaltet(app, fid, eid)


def test_offene_rechnung_wartet_wenn_freigabe_ausgeschaltet_wird(app, monkeypatch):
    """Zahlung mit Freigabe gebucht, Rechnung noch offen, dann Freigabe aus: keine Nummer, kein Fehlversuch,
    keine Fehler-Mail -- nach dem Wiedereinschalten wird die Rechnung erstellt."""
    _eintrag(app)
    with app.app_context():
        E.setzen('zahlungen_freigegeben', True, 'test')
        db.session.commit()
    monkeypatch.setattr(Z, 'nacharbeit_ausfuehren', lambda ids=None: (0, 0))
    with app.app_context():
        e, _ = Z.paypal_meldung_speichern(_daten())
        Z.verarbeiten(e.id)
        assert SporistZahlung.query.one().rechnung_nr is None
    monkeypatch.undo()
    with app.app_context(), mail.record_messages() as post:
        E.setzen('zahlungen_freigegeben', False, 'test')
        db.session.commit()
        for _ in range(4):
            Z.nacharbeit_ausfuehren()
        for art in ('rechnung', 'mail_sporist'):
            n = FinNacharbeit.query.filter_by(art=art).one()
            assert (n.zustand, n.versuche, n.letzter_fehler) == ('offen', 0, Z.FREIGABE_WARTET)
        assert SporistZahlung.query.one().rechnung_nr is None
        assert not any('Nacharbeit scheitert' in m.subject for m in post)
        E.setzen('zahlungen_freigegeben', True, 'test')
        db.session.commit()
        Z.nacharbeit_ausfuehren()
        assert SporistZahlung.query.one().rechnung_nr == f'OMN-{HEUTE.year}-0001'
        assert FinNacharbeit.query.filter_by(art='rechnung').one().zustand == 'erledigt'
