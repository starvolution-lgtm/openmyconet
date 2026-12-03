"""Finanzverwaltung B1: lueckenlose Nummern + Kette bei gleichzeitigem Festschreiben -- nur gegen echtes PostgreSQL.

Jeder Faden hat einen eigenen App-Kontext und damit eine eigene Transaktion (wie test_sporist_parallel_pg.py).
Die Rechtstraeger-Zeile wird beim Festschreiben gesperrt (SELECT ... FOR UPDATE); ohne Sperre bekaemen zwei
Vorgaenge dieselbe Nummer bzw. dasselbe Kettenglied und einer scheiterte am UNIQUE-Schluessel.
"""
import os
import threading
from datetime import date

import pytest

from omn import buchhaltung as B
from omn.extensions import db
from omn.models import Buchung, FinKategorie, FinKonto

pytestmark = pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                                reason='nur gegen PostgreSQL (DATABASE_URL)')


def _entwuerfe(app, anzahl):
    with app.app_context():
        B.grunddaten_sicherstellen('test')
        rt = B.rechtstraeger()
        bank = FinKonto.query.filter_by(art='bank').one().id
        kat = FinKategorie.query.filter_by(schluessel='zuwendung').one().id
        ids = []
        for i in range(anzahl):
            b = Buchung(rechtstraeger_id=rt.id, vorgang='einnahme', belegdatum=date(2026, 11, 1),
                        zahlungsdatum=date(2026, 11, 1), betrag_cent=1000 + i, konto_id=bank, kategorie_id=kat,
                        beschreibung=f'Parallel {i}', erfasst_am=B.jetzt(), erfasst_von='test')
            db.session.add(b)
            db.session.flush()
            ids.append(b.id)
        db.session.commit()
    return ids


def test_gleichzeitig_festschreiben_lueckenlos_und_kette_intakt(app):
    ids = _entwuerfe(app, 8)
    start = threading.Barrier(len(ids))
    ergebnis = {}

    def lauf(bid):
        with app.app_context():
            try:
                b = db.session.get(Buchung, bid)
                start.wait(timeout=10)
                B.festschreiben([b], 'test')
                db.session.commit()
                ergebnis[bid] = 'ok'
            except Exception as fehler:  # im Test sichtbar machen
                db.session.rollback()
                ergebnis[bid] = f'FEHLER {type(fehler).__name__}: {fehler}'
            finally:
                db.session.remove()

    faeden = [threading.Thread(target=lauf, args=(bid,)) for bid in ids]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in faeden)
    assert set(ergebnis.values()) == {'ok'}, ergebnis
    with app.app_context():
        rt = B.rechtstraeger()
        assert sorted(b.nr for b in Buchung.query.all()) == list(range(1, 9))
        assert sorted(b.kette_nr for b in Buchung.query.all()) == list(range(1, 9))
        assert B.kette_pruefen(rt) == [] and B.nummern_pruefen(rt) == []


def _gleichzeitig(app, auftraege):
    """auftraege: [funktion()] -- jede laeuft in eigenem Faden/App-Kontext/Transaktion, Start per Barriere."""
    start = threading.Barrier(len(auftraege))
    ergebnis = {}

    def lauf(i, auftrag):
        with app.app_context():
            try:
                vorbereitet = auftrag[0]()
                start.wait(timeout=10)
                auftrag[1](vorbereitet)
                db.session.commit()
                ergebnis[i] = 'ok'
            except B.BuchungsFehler as fehler:
                db.session.rollback()
                ergebnis[i] = f'abgelehnt: {fehler}'
            except Exception as fehler:  # im Test sichtbar machen
                db.session.rollback()
                ergebnis[i] = f'FEHLER {type(fehler).__name__}: {fehler}'
            finally:
                db.session.remove()

    faeden = [threading.Thread(target=lauf, args=(i, a)) for i, a in enumerate(auftraege)]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in faeden)
    return [ergebnis[i] for i in range(len(auftraege))]


def _berichtigung(original):
    return Buchung(rechtstraeger_id=original.rechtstraeger_id, vorgang=original.vorgang,
                   belegdatum=original.belegdatum, zahlungsdatum=original.zahlungsdatum,
                   betrag_cent=original.betrag_cent + 1, konto_id=original.konto_id,
                   kategorie_id=original.kategorie_id, beschreibung='berichtigt', erfasst_am=B.jetzt(),
                   erfasst_von='test')


def test_gleichzeitige_korrekturen_und_festschreibungen_lueckenlos(app):
    fest = _entwuerfe(app, 3)
    with app.app_context():
        B.festschreiben([db.session.get(Buchung, i) for i in fest], 'test')
        db.session.commit()
    neue = _entwuerfe(app, 3)
    auftraege = []
    for bid in fest:
        auftraege.append((lambda bid=bid: db.session.get(Buchung, bid),
                          lambda o: B.stornieren(o, 'paralleler Test', 'test', berichtigung=_berichtigung(o))))
    for bid in neue:
        auftraege.append((lambda bid=bid: db.session.get(Buchung, bid), lambda b: B.festschreiben([b], 'test')))
    assert _gleichzeitig(app, auftraege) == ['ok'] * 6
    with app.app_context():
        rt = B.rechtstraeger()
        alle = Buchung.query.filter_by(status='fest').all()
        assert sorted(b.nr for b in alle) == list(range(1, 13))       # 3 + 3 Storno + 3 Berichtigung + 3 neu
        assert B.kette_pruefen(rt) == [] and B.nummern_pruefen(rt) == []
        for storno in Buchung.query.filter_by(vorgang='storno'):    # Storno + Berichtigung direkt hintereinander
            berichtigt = Buchung.query.filter_by(ersetzt_id=storno.bezug_id).one()
            assert berichtigt.nr == storno.nr + 1


def test_dieselbe_buchung_gleichzeitig_korrigieren_nur_einmal(app):
    (bid,) = _entwuerfe(app, 1)
    with app.app_context():
        B.festschreiben([db.session.get(Buchung, bid)], 'test')
        db.session.commit()
    auftrag = (lambda: db.session.get(Buchung, bid),
               lambda o: B.stornieren(o, 'paralleler Test', 'test', berichtigung=_berichtigung(o)))
    ergebnis = _gleichzeitig(app, [auftrag, auftrag])
    assert sorted(e.split(':')[0] for e in ergebnis) == ['abgelehnt', 'ok'], ergebnis
    with app.app_context():
        assert Buchung.query.filter_by(vorgang='storno').count() == 1
        assert Buchung.query.filter(Buchung.ersetzt_id == bid).count() == 1
        assert B.kette_pruefen(B.rechtstraeger()) == [] and B.nummern_pruefen(B.rechtstraeger()) == []


def test_derselbe_entwurf_gleichzeitig_festschreiben_nur_einmal(app):
    (bid,) = _entwuerfe(app, 1)
    auftrag = (lambda: db.session.get(Buchung, bid), lambda b: B.festschreiben([b], 'test'))
    ergebnis = _gleichzeitig(app, [auftrag, auftrag, auftrag])
    assert sorted(e.split(':')[0] for e in ergebnis) == ['abgelehnt', 'abgelehnt', 'ok'], ergebnis
    with app.app_context():
        b = db.session.get(Buchung, bid)
        assert b.status == 'fest' and b.nr == 1 and B.kette_pruefen(B.rechtstraeger()) == []
