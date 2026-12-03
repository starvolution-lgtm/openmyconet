"""Stufe B2: gleichzeitige Zahlungseingaenge -- nur gegen echtes PostgreSQL (eigene Verbindung je Faden).

1. Dieselbe PayPal-Meldung kommt zweimal im selben Moment -> eine Meldung, eine Buchung.
2. Derselbe Eingang wird zweimal gleichzeitig verarbeitet -> nichts doppelt.
3. Zwei Zahlungen um den letzten Platz -> eine Sporist-Zahlung, die andere ungeklaert; beide Betraege gebucht
   (Kontostand stimmt), keine Verklemmung.
4. Zwei Zahlungen um den letzten Umsatzrest -> genau eine wird Umsatz. (Gleiches Laufzeitjahr: hier waere ohne Sperre
   zusaetzlich die UNIQUE-Platznummer eine zweite Sicherung.)
4b. Umsatzgrenze ISOLIERT (Robbys Auflage 03.12.2026): reichlich freie Plaetze, die beiden Zahlungen belegen Plaetze in
   VERSCHIEDENEN Laufzeitjahren (Verlaengerung ab 01.01. + neue Anfrage) -> keine gemeinsame Platznummer, einzig der
   Umsatz des gemeinsamen Zahlungsjahres verbindet sie. Ohne Sperre wuerden beide Umsatz (Gegenprobe rot).
5. Rechnungsnummern unter Last lueckenlos und eindeutig.
"""
import os
import threading
import time
from datetime import date, datetime

import pytest

from omn import buchhaltung as B
from omn import einstellungen as E
from omn import sporist
from omn import zahlungseingang as Z
from omn.extensions import db
from omn.models import (Buchung, Foerderer, RechnungsZaehler, SporistKontingent, SporistPlatz, SporistZahlung,
                        Zahlungseingang, ZahlungseingangMeldung)

pytestmark = [
    pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                       reason='nur gegen PostgreSQL (DATABASE_URL)'),
    pytest.mark.usefixtures('zahlungen_frei'),
]

HEUTE = sporist.heute_berlin()
PP_DATUM = f'12:00:00 {HEUTE.strftime("%b")} {HEUTE.day:02d}, {HEUTE.year} PST'


def _form(i, **kw):
    f = {'payment_status': 'Completed', 'txn_id': f'TXN-{i}', 'mc_gross': '100.00', 'mc_fee': '2.10',
         'mc_currency': 'EUR', 'custom': f'tok-{i}', 'payment_date': PP_DATUM}
    f.update(kw)
    return f


def _eintraege(app, anzahl):
    """Grunddaten (Rechtstraeger, Konten) und die Sperrzeile des Jahres gibt es vorher schon -- wie in Prod. Sonst
    serialisiert schon deren gleichzeitige Anlage (Wartezeit am UNIQUE-Schluessel) die Faeden, und die Tests
    wuerden die eigentlichen Zeilensperren nicht pruefen (die Gegenprobe ohne Sperre blieb deshalb gruen)."""
    with app.app_context():
        Z.rt_sicherstellen()
        db.session.add(SporistKontingent(jahr=HEUTE.year))
        db.session.add(SporistKontingent(jahr=HEUTE.year + 1))
        db.session.commit()
        for i in range(anzahl):
            db.session.add(Foerderer(token=f'tok-{i}', status='angenommen', typ='foerderer', firma=f'Firma {i}',
                                     beschreibung='B', email=f'f{i}@example.com', betrag=100.0, land='DE',
                                     rechnungsanschrift='Weg 1\n63477 Maintal'))
        db.session.commit()


def _gleichzeitig(app, auftraege):
    """Startet alle Auftraege gleichzeitig (Barriere), je mit eigenem App-Kontext. Liefert Ergebnisse/Fehler."""
    start = threading.Barrier(len(auftraege))
    ergebnis = [None] * len(auftraege)

    def lauf(i, auftrag):
        with app.app_context():
            try:
                start.wait(timeout=10)
                ergebnis[i] = auftrag()
            except Exception as f:          # im Test sichtbar machen
                ergebnis[i] = f'FEHLER {type(f).__name__}: {f}'
            finally:
                db.session.rollback()
                db.session.remove()
    faeden = [threading.Thread(target=lauf, args=(i, a)) for i, a in enumerate(auftraege)]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(timeout=90)
    assert not any(t.is_alive() for t in faeden), 'Faden haengt (Verklemmung?)'
    return ergebnis


def _ipn(form):
    e, neu = Z.paypal_meldung_speichern(form)
    return Z.verarbeiten(e.id) if neu else 'doppelt'


def test_dieselbe_meldung_gleichzeitig(app):
    _eintraege(app, 1)
    ergebnis = _gleichzeitig(app, [lambda: _ipn(_form(0))] * 4)
    assert sorted(ergebnis) == ['doppelt'] * 3 + ['verarbeitet'], ergebnis
    with app.app_context():
        assert ZahlungseingangMeldung.query.count() == 1 and Zahlungseingang.query.count() == 1
        assert SporistZahlung.query.count() == 1
        assert Buchung.query.filter_by(quelle='sporist_zahlung').count() == 1
        assert Buchung.query.filter_by(quelle='paypal-gebuehr').count() == 1


def test_derselbe_eingang_gleichzeitig_verarbeitet(app):
    _eintraege(app, 1)
    with app.app_context():
        e, _ = Z.paypal_meldung_speichern(_form(0))
        eid = e.id
    ergebnis = _gleichzeitig(app, [lambda: Z.verarbeiten(eid)] * 4)
    assert ergebnis == ['verarbeitet'] * 4, ergebnis
    with app.app_context():
        assert SporistZahlung.query.count() == 1 and Buchung.query.count() == 2
        assert db.session.get(Zahlungseingang, eid).versuche == 4
        assert B.kette_pruefen(B.rechtstraeger()) == [] and B.nummern_pruefen(B.rechtstraeger()) == []


def test_zwei_zahlungen_um_den_letzten_platz(app):
    with app.app_context():
        E.setzen('sporist_plaetze', 1, 'test')
        db.session.commit()
    _eintraege(app, 2)
    ergebnis = _gleichzeitig(app, [lambda: _ipn(_form(0)), lambda: _ipn(_form(1))])
    assert sorted(ergebnis) == ['ungeklaert', 'verarbeitet'], ergebnis
    with app.app_context():
        assert SporistZahlung.query.count() == 1
        assert Buchung.query.filter_by(vorgang='ungeklaert').one().betrag_cent == 10000
        rt = B.rechtstraeger()
        paypal = next(k for k in B.konten(rt) if k.art == 'paypal')
        assert B.kontostaende(rt)[paypal.id] == 2 * (10000 - 210)      # beide Betraege sind auf dem Konto
        assert 'Plätze' in Zahlungseingang.query.filter_by(zustand='ungeklaert').one().grund
        assert B.gegenueberstellung(rt, HEUTE.year)['stimmt'] and B.kette_pruefen(rt) == []


def test_zwei_zahlungen_um_den_letzten_umsatzrest(app):
    with app.app_context():
        E.setzen('umsatz_grenze', 150, 'test')
        db.session.commit()
    _eintraege(app, 2)
    ergebnis = _gleichzeitig(app, [lambda: _ipn(_form(0)), lambda: _ipn(_form(1))])
    assert sorted(ergebnis) == ['ungeklaert', 'verarbeitet'], ergebnis
    with app.app_context():
        assert sporist.umsatz_cent(HEUTE.year) == 10000
        assert sporist.ungeklaert_cent(HEUTE.year) == 10000          # zaehlt vorsorglich zur Grenze (V2.15 Nr. 1)


def test_umsatzgrenze_isoliert_bei_freien_plaetzen(app, monkeypatch):
    jahr = HEUTE.year
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(jahr, 12, 20))   # Verlaengerungszeit, jeder Testtag
    echt = sporist.umsatz_cent

    def umsatz_langsam(j, rt=None):                                     # Zeitfenster Lesen -> Eintragen aufreissen:
        wert = echt(j, rt) if rt is not None else echt(j)               # ohne Sperre lesen dann sicher beide
        time.sleep(0.4)                                                 # denselben alten Umsatz (Gegenprobe rot)
        return wert
    monkeypatch.setattr(sporist, 'umsatz_cent', umsatz_langsam)
    with app.app_context():
        E.setzen('sporist_plaetze', 50, 'test')                         # reichlich Plaetze
        E.setzen('umsatz_grenze', 150, 'test')                          # Rest reicht fuer genau einen Beitrag
        db.session.commit()
    _eintraege(app, 2)
    with app.app_context():                                             # Firma 0: laeuft am 31.12. ab -> Verlaengerung
        f = Foerderer.query.filter_by(token='tok-0').one()
        f.status, f.laeuft_ab_am, f.aktiviert_am = 'active', date(jahr, 12, 31), datetime(jahr, 1, 1)
        db.session.commit()
        verlaengerung_id = f.id
    zahltag = f'01:00:00 Dec 20, {jahr} PST'                            # beide zahlen im selben Jahr
    ergebnis = _gleichzeitig(app, [lambda: _ipn(_form(0, payment_date=zahltag)),
                                   lambda: _ipn(_form(1, payment_date=zahltag))])
    assert sorted(ergebnis) == ['ungeklaert', 'verarbeitet'], ergebnis
    with app.app_context():
        assert sporist.umsatz_cent(jahr) == 10000                        # nie beide
        assert sporist.ungeklaert_cent(jahr) == 10000
        abgelehnt = Zahlungseingang.query.filter_by(zustand='ungeklaert').one()
        assert 'Jahresumsatzgrenze' in abgelehnt.grund                   # entschieden hat die Umsatzgrenze
        platz = SporistPlatz.query.filter_by(zustand='belegt').one()
        gewonnen = Zahlungseingang.query.filter_by(zustand='verarbeitet').one()
        # Isolation belegt: die Gewinnerin hat ihren Platz in IHREM Laufzeitjahr; die andere haette ihn im anderen Jahr
        assert platz.jahr == (jahr + 1 if gewonnen.foerderer_id == verlaengerung_id else jahr)
        assert platz.zahlungsjahr == jahr
        assert B.gegenueberstellung(B.rechtstraeger(), jahr)['stimmt'] and B.kette_pruefen(B.rechtstraeger()) == []


def test_rechnungsnummern_unter_last(app):
    with app.app_context():
        E.setzen('sporist_plaetze', 50, 'test')
        db.session.commit()
    _eintraege(app, 8)
    ergebnis = _gleichzeitig(app, [lambda i=i: _ipn(_form(i)) for i in range(8)])
    assert ergebnis == ['verarbeitet'] * 8, ergebnis
    with app.app_context():
        nummern = sorted(z.rechnung_nr for z in SporistZahlung.query.all())
        assert nummern == [f'OMN-{HEUTE.year}-{i:04d}' for i in range(1, 9)]
        assert RechnungsZaehler.query.get(HEUTE.year).zaehler == 8
        assert Z.rechnungsnummern_pruefen() == [] and B.nummern_pruefen(B.rechtstraeger()) == []
