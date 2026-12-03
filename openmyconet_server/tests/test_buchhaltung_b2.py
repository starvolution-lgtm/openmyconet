"""Finanzverwaltung Stufe B2 (03.12.2026): Zahlungseingaenge, ungeklaerte Eingaenge, Klaeren, Rueckbuchungen,
Nacharbeit (Rechnung/Mail), Umsatz aus der Buchhaltung, taeglicher Lauf + Kettenanker.

Jeder Ablauf hat eine Gegenprobe: Doppelte Meldung, falsche Reihenfolge, Fehler mitten im Verbuchen, gescheiterte
Mail/PDF, manipulierte Kette, Nummernluecke. Paralleltests gegen PostgreSQL: test_zahlungseingang_parallel_pg.py.
"""
import json
from datetime import date, datetime, timezone

import pytest

from omn import buchhaltung as B
from omn import einstellungen as E
from omn import sporist
from omn import zahlungseingang as Z
from omn.extensions import db, mail
from omn.models import (Beleg, Buchung, FinKategorie, FinKettenanker, FinNacharbeit, FinPrueflauf, Foerderer, RechnungsZaehler,
                        SporistPlatz, SporistZahlung, Zahlungseingang, ZahlungseingangMeldung)

pytestmark = pytest.mark.usefixtures('zahlungen_frei')

HEUTE = sporist.heute_berlin()
PP_DATUM = f'12:00:00 {HEUTE.strftime("%b")} {HEUTE.day:02d}, {HEUTE.year} PST'


def _eintrag(app, **kw):
    basis = dict(token='tok-b2', status='angenommen', typ='foerderer', firma='Pilzwerk GmbH', beschreibung='B',
                 email='pilzwerk@example.com', betrag=100.0, land='DE', rechnungsanschrift='Weg 1\n63477 Maintal',
                 zahlung_schluessel='zs-b2')
    basis.update(kw)
    with app.app_context():
        f = Foerderer(**basis)
        db.session.add(f)
        db.session.commit()
        return f.id


def _meldung(app, **felder):
    """PayPal-Meldung speichern + verarbeiten wie /foerderer/ipn (nach der VERIFIED-Pruefung)."""
    form = {'payment_status': 'Completed', 'txn_id': 'TXN-1', 'mc_gross': '100.00', 'mc_fee': '2.10',
            'mc_currency': 'EUR', 'custom': 'tok-b2', 'payment_date': PP_DATUM, 'first_name': 'Erika',
            'last_name': 'Muster', 'payer_email': 'erika@example.com'}
    form.update(felder)
    form = {k: v for k, v in form.items() if v is not None}
    with app.app_context():
        e, neu = Z.paypal_meldung_speichern(form)
        if neu:
            Z.verarbeiten(e.id)
        return e.id


def _rt():
    return B.rechtstraeger()


def _stand(konto_art):
    rt = _rt()
    k = next(k for k in B.konten(rt, nur_aktiv=False) if k.art == konto_art)
    return B.kontostaende(rt)[k.id]


# --- Sporist-Zahlung per PayPal ---------------------------------------------------------------

def test_paypal_sporist_wird_verbucht_mit_gebuehr_rechnung_und_mail(app):
    fid = _eintrag(app)
    with app.app_context(), mail.record_messages() as post:
        eid = _meldung(app)
        e = db.session.get(Zahlungseingang, eid)
        assert e.zustand == 'verarbeitet' and e.betrag_eur_cent == 10000 and e.gebuehr_cent == 210
        z = SporistZahlung.query.one()
        einnahme = Buchung.query.filter_by(quelle='sporist_zahlung').one()
        assert einnahme.status == 'fest' and einnahme.betrag_cent == 10000 and einnahme.zahlungseingang_id == eid
        assert einnahme.quelle_ref == str(z.id)
        assert B.kategorie_name(db.session.get(FinKategorie, einnahme.kategorie_id)) == 'Sporist-Beiträge'
        gebuehr = Buchung.query.filter_by(quelle='paypal-gebuehr').one()
        assert gebuehr.vorgang == 'ausgabe' and gebuehr.betrag_cent == 210
        assert _stand('paypal') == 10000 - 210                     # Einnahme brutto, Gebuehr eigene Ausgabe
        assert z.rechnung_nr and z.rechnung_nr.startswith(f'OMN-{HEUTE.year}-')
        beleg = Beleg.query.filter_by(buchung_id=einnahme.id).one()
        assert beleg.belegart == 'ausgangsrechnung' and beleg.original_name == f'Rechnung_{z.rechnung_nr}.pdf'
        assert db.session.get(Foerderer, fid).status == 'active'
        assert sporist.umsatz_cent(HEUTE.year) == 10000
        assert all(n.zustand == 'erledigt' for n in FinNacharbeit.query.all())
        assert any(z.rechnung_nr in m.subject and 'pilzwerk@example.com' in m.recipients for m in post)
        assert any('Sporist-Zahlung' in m.subject for m in post)
        assert B.kette_pruefen(_rt()) == [] and Z.rechnungsnummern_pruefen() == []


def test_doppelte_meldung_bucht_nicht_doppelt(app):
    _eintrag(app)
    _meldung(app)
    _meldung(app)                                                   # PayPal wiederholt die IPN
    with app.app_context():
        e = Zahlungseingang.query.one()
        assert e.versuche == 1
        assert ZahlungseingangMeldung.query.count() == 1
        assert SporistZahlung.query.count() == 1 and Buchung.query.count() == 2
        Z.verarbeiten(e.id)                                         # auch erneutes Verarbeiten: nichts doppelt
        assert SporistZahlung.query.count() == 1 and Buchung.query.count() == 2
        assert RechnungsZaehler.query.get(HEUTE.year).zaehler == 1


def test_ipn_ende_zu_ende(client, app, monkeypatch):
    """Durch die echte Route: Meldung wird roh gespeichert (Rohdaten), dann verbucht."""
    _eintrag(app)
    monkeypatch.setenv('PAYPAL_EMAIL', 'verkaeufer@example.com')
    monkeypatch.setattr('omn.foerderer.requests.post', lambda *a, **kw: type('V', (), {'text': 'VERIFIED'})())
    r = client.post('/foerderer/ipn', data={'payment_status': 'Completed', 'receiver_email': 'verkaeufer@example.com',
                                            'custom': 'tok-b2', 'txn_id': 'TXN-E2E', 'mc_gross': '100.00',
                                            'mc_fee': '2.10', 'mc_currency': 'EUR', 'payment_date': PP_DATUM})
    assert r.status_code == 200
    with app.app_context():
        m = ZahlungseingangMeldung.query.one()
        assert json.loads(m.rohdaten)['txn_id'] == 'TXN-E2E'
        assert Zahlungseingang.query.one().zustand == 'verarbeitet'


def test_fehler_beim_verbuchen_laesst_nichts_halbes_zurueck(app, monkeypatch):
    """Gegenprobe Atomaritaet: Absturz nach Platz + Zahlung, vor der Buchung -> alles zurueck, Eingang bleibt
    gespeichert (Zustand fehler, Mail), erneutes Verarbeiten bucht vollstaendig."""
    fid = _eintrag(app)
    echt = B.festschreiben
    monkeypatch.setattr(B, 'festschreiben', lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('Stromausfall')))
    with mail.record_messages() as post:
        eid = _meldung(app)
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        assert e.zustand == 'fehler' and 'Stromausfall' in e.letzter_fehler
        assert SporistZahlung.query.count() == 0 and Buchung.query.count() == 0
        assert SporistPlatz.query.filter_by(zustand='belegt').count() == 0
        assert db.session.get(Foerderer, fid).status == 'angenommen'
        assert any('NICHT verarbeitet' in m.subject for m in post)
        monkeypatch.setattr(B, 'festschreiben', echt)
        assert Z.verarbeiten(eid) == 'verarbeitet'
        assert SporistZahlung.query.count() == 1 and Buchung.query.count() == 2


# --- Ungeklaerte Eingaenge ----------------------------------------------------------------------

def test_zuwendung_ohne_token_wird_ungeklaert_gebucht(app):
    with mail.record_messages() as post:
        eid = _meldung(app, custom=None, txn_id='TXN-MYC', mc_gross='25.00', mc_fee='0.85')
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        u = Z.haupt_buchung(e)
        assert e.zustand == 'ungeklaert' and u.vorgang == 'ungeklaert' and u.betrag_cent == 2500
        assert u.gegenpartei == 'Erika Muster <erika@example.com>'
        assert _stand('paypal') == 2500 - 85                       # Kontostand stimmt sofort
        rt = _rt()
        g = B.gegenueberstellung(rt, HEUTE.year)
        assert g['ungeklaert'] == 2500 and g['stimmt']
        assert sporist.umsatz_cent(HEUTE.year) == 0 and sporist.ungeklaert_cent(HEUTE.year) == 2500
        assert B.steht_an(rt)[0][0] == '❓'                         # ganz oben unter „Steht an“
        assert any('Ungeklärter Zahlungseingang' in m.subject for m in post)


def test_klaeren_als_zuwendung_teilweise_und_zuruecknehmen(app):
    eid = _meldung(app, custom=None, txn_id='TXN-MYC', mc_gross='25.00', mc_fee='0')
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        zuw = next(k for k in B.kategorien('einnahme') if k.schluessel == 'zuwendung')
        with pytest.raises(Z.EingangFehler):                        # Gegenprobe: mehr als ungeklaert
            Z.klaeren_zuordnen(e, zuw.id, 2501, 'Zuwendung laut Mail', 'robby')
        with pytest.raises(Z.EingangFehler):                        # Gegenprobe: ohne Begruendung
            Z.klaeren_zuordnen(e, zuw.id, 1000, '', 'robby')
        k1 = Z.klaeren_zuordnen(e, zuw.id, 1000, 'Zuwendung laut Mail', 'robby')
        assert k1.status == 'fest' and k1.vorgang == 'klaerung'
        assert db.session.get(Zahlungseingang, eid).zustand == 'ungeklaert'
        assert B.ungeklaert_summe(_rt()) == 1500
        Z.klaeren_zuordnen(db.session.get(Zahlungseingang, eid), zuw.id, 1500, 'Rest ebenfalls Zuwendung', 'robby')
        e = db.session.get(Zahlungseingang, eid)
        assert e.zustand == 'verarbeitet' and B.ungeklaert_summe(_rt()) == 0
        g = B.gegenueberstellung(_rt(), HEUTE.year)
        assert g['stimmt'] and sporist.umsatz_cent(HEUTE.year) == 0      # Zuwendung zaehlt nicht zum Umsatz
        assert _stand('paypal') == 2500                                  # Klaerung bewegt kein Konto
        Z.klaerung_zuruecknehmen(k1, 'falsch zugeordnet', 'robby')
        assert B.ist_storniert(k1) and B.ungeklaert_summe(_rt()) == 1000
        assert db.session.get(Zahlungseingang, eid).zustand == 'ungeklaert'
        assert B.gegenueberstellung(_rt(), HEUTE.year)['stimmt'] and B.kette_pruefen(_rt()) == []


def test_klaeren_als_sporist_zaehlt_nicht_doppelt_zur_grenze(app):
    """Betrag weicht ab -> ungeklaert; Robby ordnet als Sporist-Beitrag zu: Platz + Rechnung, Umsatz einmal."""
    fid = _eintrag(app)
    eid = _meldung(app, mc_gross='120.00', mc_fee='0')
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        assert e.zustand == 'ungeklaert' and 'statt vereinbarter' in e.grund
        E.setzen('umsatz_grenze', 120, 'test')                      # genau 120 EUR: nur ohne Doppelzaehlung moeglich
        db.session.commit()
        z = Z.klaeren_sporist(e, 'Betrag mit Sporist abgestimmt', 'robby')
        assert z.betrag == 120 and z.rechnung_nr
        assert db.session.get(Foerderer, fid).status == 'active'
        assert sporist.umsatz_cent(HEUTE.year) == 12000 and sporist.ungeklaert_cent(HEUTE.year) == 0
        k = Buchung.query.filter_by(vorgang='klaerung').one()
        assert k.quelle == 'sporist_zahlung' and Beleg.query.filter_by(buchung_id=k.id).count() == 1
        assert B.korrigierbar(k, klaerung_erlaubt=True)[0] is False      # Sporist-Zuordnung nicht zuruecknehmbar
        assert Z.pruefung_b2(_rt())[0][2][1] == 'ok'                     # genau eine Buchung je Sporist-Zahlung


def test_ueberweisung_zurueckgezahlt(app):
    fid = _eintrag(app, token='tok-u', betrag=100.0)
    with app.app_context():
        f = db.session.get(Foerderer, fid)
        e = Z.ueberweisung_erfassen(f, 50000, HEUTE, 'robby')             # ueber der Obergrenze -> ungeklaert
        assert e.zustand == 'ungeklaert' and 'Beitragsgrenzen' in e.grund
        with pytest.raises(Z.EingangFehler):                               # Gegenprobe: dieselbe noch einmal
            Z.ueberweisung_erfassen(f, 50000, HEUTE, 'robby')
        b = Z.klaeren_zurueck(e, 50000, HEUTE, 'zu viel überwiesen, zurück', 'robby')
        assert b.vorgang == 'rueckerstattung' and _stand('bank') == 0
        assert db.session.get(Zahlungseingang, e.id).zustand == 'verarbeitet'


# --- PayPal-Statusfolgen (V2.15 Nr. 3) -------------------------------------------------------

def test_pending_dann_completed(app):
    _eintrag(app)
    eid = _meldung(app, payment_status='Pending', payment_date=f'11:00:00 {PP_DATUM[9:]}')
    with app.app_context():
        assert db.session.get(Zahlungseingang, eid).zustand == 'wartet' and Buchung.query.count() == 0
    _meldung(app)
    with app.app_context():
        assert db.session.get(Zahlungseingang, eid).zustand == 'verarbeitet'
        assert SporistZahlung.query.count() == 1


def test_teilerstattung_mit_gebuehr_und_stornorechnung(app):
    _eintrag(app)
    _meldung(app)
    with mail.record_messages() as post:
        _meldung(app, payment_status='Refunded', txn_id='TXN-R1', parent_txn_id='TXN-1', mc_gross='-40.00',
                 mc_fee='-0.80', payment_date=f'13:00:00 {PP_DATUM[9:]}')
    with app.app_context():
        r = Buchung.query.filter_by(quelle='paypal-rueck').one()
        einnahme = Buchung.query.filter_by(quelle='sporist_zahlung').one()
        assert r.bezug_id == einnahme.id and r.betrag_cent == 4000
        assert Buchung.query.filter_by(quelle='paypal-gebuehr-rueck').one().betrag_cent == 80
        assert sporist.umsatz_cent(HEUTE.year) == 6000
        assert _stand('paypal') == 10000 - 210 - 4000 + 80
        assert any('Rückerstattung' in m.subject for m in post)
        assert db.session.get(Foerderer, SporistZahlung.query.one().foerderer_id).status == 'active'   # bleibt
        offen = Z.stornorechnung_offen(_rt())
        assert [x[1].id for x in offen] == [r.id]
        n = Z.stornorechnung_anlegen(r, 'robby')
        assert n.zustand == 'erledigt' and n.ergebnis == f'OMN-{HEUTE.year}-0002'
        assert Beleg.query.filter_by(buchung_id=r.id).count() == 1
        assert Z.stornorechnung_offen(_rt()) == [] and Z.rechnungsnummern_pruefen() == []
    # Gegenprobe: dieselbe Rueckerstattung noch einmal gemeldet -> nichts doppelt
    _meldung(app, payment_status='Refunded', txn_id='TXN-R1', parent_txn_id='TXN-1', mc_gross='-40.00',
             mc_fee='-0.80', payment_date=f'13:00:00 {PP_DATUM[9:]}')
    with app.app_context():
        assert Buchung.query.filter_by(quelle='paypal-rueck').count() == 1


def test_meldungen_in_falscher_reihenfolge(app):
    """Die Erstattung kommt vor der Zahlung an: erst ungeklaert ohne Buchung, mit der Zahlung wird nach
    PayPal-Zeitstempel nachgespielt -> Eingang, dann Rueckerstattung."""
    _eintrag(app)
    eid = _meldung(app, payment_status='Refunded', txn_id='TXN-R1', parent_txn_id='TXN-1', mc_gross='-100.00',
                   mc_fee='-2.10', payment_date=f'13:00:00 {PP_DATUM[9:]}')
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        assert e.zustand == 'ungeklaert' and 'kein Eingang verbucht' in e.grund and Buchung.query.count() == 0
    _meldung(app)
    with app.app_context():
        assert db.session.get(Zahlungseingang, eid).zustand == 'verarbeitet'
        assert [b.vorgang for b in Buchung.query.order_by(Buchung.kette_nr)] == [
            'einnahme', 'ausgabe', 'rueckerstattung', 'rueckerstattung']
        assert _stand('paypal') == 0 and sporist.umsatz_cent(HEUTE.year) == 0


def test_rueckbuchung_und_aufhebung(app):
    _eintrag(app)
    _meldung(app)
    _meldung(app, payment_status='Reversed', txn_id='TXN-RV', parent_txn_id='TXN-1', mc_gross='-100.00',
             mc_fee='-2.10', payment_date=f'13:00:00 {PP_DATUM[9:]}')
    with app.app_context():
        assert sporist.umsatz_cent(HEUTE.year) == 0 and _stand('paypal') == 0
    _meldung(app, payment_status='Canceled_Reversal', txn_id='TXN-CR', parent_txn_id='TXN-1', mc_gross='100.00',
             mc_fee='2.10', payment_date=f'14:00:00 {PP_DATUM[9:]}')
    with app.app_context():
        w = Buchung.query.filter_by(quelle='paypal-wieder').one()
        assert w.vorgang == 'einnahme' and sporist.umsatz_cent(HEUTE.year) == 10000
        assert _stand('paypal') == 10000 - 210
        assert Z.pruefung_b2(_rt())[0][2][1] == 'ok'          # weiterhin genau EINE Sporist-Einnahme


def test_erstattung_eines_teilweise_geklaerten_eingangs(app):
    """Erst der ungeklaerte Rest, dann die neueste Klaerung."""
    eid = _meldung(app, custom=None, txn_id='TXN-MYC', mc_gross='30.00', mc_fee='0')
    with app.app_context():
        zuw = next(k for k in B.kategorien('einnahme') if k.schluessel == 'zuwendung')
        Z.klaeren_zuordnen(db.session.get(Zahlungseingang, eid), zuw.id, 2000, 'Zuwendung (Mail)', 'robby')
    _meldung(app, payment_status='Refunded', txn_id='TXN-R', parent_txn_id='TXN-MYC', mc_gross='-15.00',
             mc_fee=None, payment_date=f'13:00:00 {PP_DATUM[9:]}')
    with app.app_context():
        teile = {(b.quelle_ref, b.betrag_cent, db.session.get(Buchung, b.bezug_id).vorgang)
                 for b in Buchung.query.filter_by(quelle='paypal-rueck')}
        assert teile == {('TXN-R', 1000, 'ungeklaert'), ('TXN-R:2', 500, 'klaerung')}
        assert B.ungeklaert_summe(_rt()) == 0 and B.gegenueberstellung(_rt(), HEUTE.year)['stimmt']
        assert db.session.get(Zahlungseingang, eid).zustand == 'verarbeitet'


# --- Fremdwaehrung (V2.15 Nr. 1) ----------------------------------------------------------------

def test_fremdwaehrung_mit_paypal_umrechnung(app):
    _eintrag(app)
    eid = _meldung(app, mc_currency='USD', mc_gross='110.00', mc_fee='3.50', settle_amount='96.40',
                   settle_currency='EUR', exchange_rate='0.906')
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        u = Z.haupt_buchung(e)
        assert e.zustand == 'ungeklaert' and u.vorgang == 'ungeklaert'
        assert (u.betrag_cent, u.betrag_original_cent, u.waehrung, u.kurs, u.kurs_quelle) == (
            9640, 11000, 'USD', '0.906', 'paypal')
        assert Buchung.query.filter_by(quelle='paypal-gebuehr').count() == 0   # Gebuehr steckt in settle_amount
        assert B.kette_pruefen(_rt()) == []


def test_fremdwaehrung_ohne_eur_betrag_bleibt_ungebucht(app):
    eid = _meldung(app, custom=None, mc_currency='CHF', mc_gross='50.00', mc_fee='1.00')
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        assert e.zustand == 'ungeklaert' and 'ohne gutgeschriebenen EUR-Betrag' in e.grund
        assert Buchung.query.count() == 0
        assert Z.eur_betrag_eintragen(e, 5180, 'robby') == 'ungeklaert'
        u = Z.haupt_buchung(db.session.get(Zahlungseingang, eid))
        assert u.betrag_cent == 5180 and u.kurs_quelle == 'kontoauszug' and u.kurs == '1.036000'


# --- Nacharbeit: Rechnung + Mail wiederholbar ---------------------------------------------------

def test_mail_scheitert_buchung_steht_trotzdem(app, monkeypatch):
    _eintrag(app)

    def kaputt(*a, **kw):
        raise OSError('Mailserver weg')
    monkeypatch.setattr(sporist, '_mail_veroeffentlicht', kaputt)
    with mail.record_messages() as post:
        _meldung(app)
        with app.app_context():
            n = FinNacharbeit.query.filter_by(art='mail_sporist').one()
            assert n.zustand == 'fehler' and n.versuche == 1 and 'Mailserver weg' in n.letzter_fehler
            assert SporistZahlung.query.one().rechnung_nr                 # Rechnung + Buchung stehen fest
            Z.nacharbeit_ausfuehren()
            Z.nacharbeit_ausfuehren()
            n = FinNacharbeit.query.filter_by(art='mail_sporist').one()
            assert n.versuche == 3
            assert any(t[0] == '📮' for t in B.steht_an(_rt()))
        assert sum('Nacharbeit scheitert' in m.subject for m in post) == 1   # genau eine Mail nach 3 Versuchen
    monkeypatch.undo()
    with app.app_context():
        assert Z.nacharbeit_ausfuehren() == (1, 0)
        assert FinNacharbeit.query.filter_by(art='mail_sporist').one().zustand == 'erledigt'


def test_rechnungsnummer_wird_nie_neu_vergeben(app, monkeypatch):
    """PDF scheitert nach der Nummernvergabe -> beim naechsten Versuch dieselbe Nummer."""
    _eintrag(app)
    echt = sporist.rechnung_pdf
    monkeypatch.setattr(sporist, 'rechnung_pdf', lambda *a, **kw: (_ for _ in ()).throw(OSError('Platte voll')))
    _meldung(app)
    with app.app_context():
        z = SporistZahlung.query.one()
        nr = z.rechnung_nr
        assert nr and FinNacharbeit.query.filter_by(art='rechnung').one().zustand == 'fehler'
        assert FinNacharbeit.query.filter_by(art='mail_sporist').one().zustand == 'fehler'   # wartet auf Rechnung
        monkeypatch.setattr(sporist, 'rechnung_pdf', echt)
        Z.nacharbeit_ausfuehren()
        assert SporistZahlung.query.one().rechnung_nr == nr
        assert RechnungsZaehler.query.get(HEUTE.year).zaehler == 1
        assert all(n.zustand == 'erledigt' for n in FinNacharbeit.query.all())


# --- Pruefung, Kettenanker, taeglicher Lauf -----------------------------------------------------

def test_taeglich_pruefung_anker_und_wochenmail(app):
    _eintrag(app)
    _meldung(app)
    with app.app_context(), mail.record_messages() as post:
        zahlen = Z.taeglich()
        assert zahlen['pruefung']['fehler'] == 0 and zahlen['anker'] and zahlen['anker_mail'] is True
        a = FinKettenanker.query.one()
        assert a.pruefsumme == Buchung.query.order_by(Buchung.kette_nr.desc()).first().pruefsumme
        assert any('Kettenanker' in m.subject and a.pruefsumme in m.body for m in post)
        zahlen = Z.taeglich()                                    # gleicher Tag: kein zweiter Anker, keine Mail
        assert zahlen['anker'] is False and zahlen['anker_mail'] is False
        assert FinPrueflauf.query.count() == 2
        from omn.kontrollzentrum import check_finanzen
        assert check_finanzen()[0] == 'ok'


def test_gegenprobe_manipulierter_anker_wird_rot(app):
    _eintrag(app)
    _meldung(app)
    with app.app_context():
        Z.taeglich()
        a = FinKettenanker.query.one()
        a.pruefsumme = '0' * 64                                   # Kette und externer Anker passen nicht mehr
        db.session.commit()
        assert Z.anker_pruefen(_rt())
        lauf = Z.prueflauf_speichern(_rt())
        assert lauf.fehler == 1
        from omn.kontrollzentrum import check_finanzen
        assert check_finanzen()[0] == 'fehler'


def test_gegenprobe_rechnungsnummer_luecke_und_fehlende_einnahme(app):
    fid = _eintrag(app)
    with app.app_context():
        Z.rt_sicherstellen()
        db.session.add(RechnungsZaehler(jahr=HEUTE.year, zaehler=2))     # zwei vergeben, keine zugeordnet
        db.session.add(SporistZahlung(foerderer_id=fid, betrag=80.0, art='ueberweisung', zeitraum_von=HEUTE,
                                      zeitraum_bis=HEUTE, bezahlt_am=datetime.now(timezone.utc)))
        db.session.commit()
        integritaet, _ = Z.pruefung_b2(_rt())
        zustand = {titel: z for titel, z, _ in integritaet}
        assert zustand['Rechnungsnummern OMN-JJJJ-NNNN lückenlos'] == 'fehler'
        assert zustand['Jede Sporist-Zahlung hat genau eine Einnahme-Buchung'] == 'fehler'
        assert Z.nachbuchen() == 1                                       # Einfuehrung: Bestand nachbuchen
        assert Z.nachbuchen() == 0                                       # Doppelschutz
        integritaet, _ = Z.pruefung_b2(_rt())
        assert {t: z for t, z, _ in integritaet}['Jede Sporist-Zahlung hat genau eine Einnahme-Buchung'] == 'ok'


# --- Jahreswechsel (V2.15 Nr. 2) ------------------------------------------------------------------

def _tag(monkeypatch, tag):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: tag)


def test_annahme_im_dezember_zahlung_im_januar(app, monkeypatch):
    fid = _eintrag(app, status='eingereicht', zahlung_schluessel=None)
    _tag(monkeypatch, date(2026, 12, 20))
    with app.app_context():
        sporist.annehmen(db.session.get(Foerderer, fid))
        assert sporist.reserviert_cent(2026) == 10000
    _tag(monkeypatch, date(2027, 1, 5))
    _meldung(app, payment_date='03:00:00 Jan 05, 2027 PST')
    with app.app_context():
        assert sporist.umsatz_cent(2027) == 10000 and sporist.umsatz_cent(2026) == 0
        assert sporist.reserviert_cent(2026) == 0                        # Reservierung dem Zahlungsjahr zugerechnet
        p = SporistPlatz.query.filter_by(zustand='belegt').one()
        assert p.jahr == 2027 and p.zahlungsjahr == 2027
        assert Buchung.query.filter_by(quelle='sporist_zahlung').one().nr == 1 and \
            Buchung.query.filter_by(quelle='sporist_zahlung').one().jahr == 2027


def test_silvester_zahlung_zaehlt_nach_deutscher_zeit():
    assert Z.berlin_datum(Z.paypal_zeit('14:30:00 Dec 31, 2026 PST')) == date(2026, 12, 31)   # 23:30 Berlin
    assert Z.berlin_datum(Z.paypal_zeit('15:30:00 Dec 31, 2026 PST')) == date(2027, 1, 1)     # 00:30 Berlin
    assert Z.paypal_zeit('Unsinn') is None


def test_verspaetete_zahlung_nach_verfall_wird_ungeklaert(app):
    _eintrag(app, status='verfallen')
    eid = _meldung(app)
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        assert e.zustand == 'ungeklaert' and 'verfallen' in e.grund
        ok, eintrag = Z.klaeren_sporist_moeglich(e)
        assert ok                                                         # Robby kann trotzdem zuordnen
        Z.klaeren_sporist(e, 'Zahlung kam nach Fristablauf, Platz frei', 'robby')
        assert eintrag.status == 'active'


def test_noch_laufender_eintrag_doppelte_zahlung_wird_ungeklaert(app):
    from datetime import timedelta
    _eintrag(app, status='active', laeuft_ab_am=HEUTE + timedelta(days=200),
             aktiviert_am=datetime(2026, 1, 1))
    eid = _meldung(app)
    with app.app_context():
        e = db.session.get(Zahlungseingang, eid)
        assert e.zustand == 'ungeklaert' and 'doppelte Zahlung' in e.grund


# --- Oberflaeche ---------------------------------------------------------------------------------

def test_admin_seiten_und_klaeren_per_formular(client, app, superadmin):
    from conftest import eingeloggt
    eid = _meldung(app, custom=None, txn_id='TXN-MYC', mc_gross='25.00', mc_fee='0')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert 'Ungeklärt' in client.get('/admin/buchhaltung/eingaenge').get_data(as_text=True)
    html = client.get(f'/admin/buchhaltung/eingang/{eid}').get_data(as_text=True)
    assert 'Klären' in html and 'in PayPal erstatten' in html
    assert 'ungeklärte' in client.get('/admin/buchhaltung').get_data(as_text=True)
    with app.app_context():
        zuw = next(k for k in B.kategorien('einnahme') if k.schluessel == 'zuwendung')
    r = client.post(f'/admin/buchhaltung/eingang/{eid}/zuordnen',
                    data={'kategorie_id': zuw.id, 'betrag': '25,00', 'grund': 'Zuwendung, Mail vom 03.12.'})
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Zahlungseingang, eid).zustand == 'verarbeitet'
    r = client.post('/admin/buchhaltung/nacharbeit/1/wiederholen', data={'zurueck': 'https://boese.example/'})
    assert r.headers['Location'].endswith('/admin/buchhaltung/eingaenge')    # keine offene Weiterleitung
