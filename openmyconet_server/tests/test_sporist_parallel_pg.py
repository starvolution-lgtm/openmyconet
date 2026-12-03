"""Parallelitaet der Platz- und Umsatzvergabe (Stufe A, 03.12.2026) -- nur gegen echtes PostgreSQL.

Unter SQLite gibt es kein SELECT ... FOR UPDATE (SQLite serialisiert Schreiber ohnehin); deshalb laufen diese
Tests nur, wenn DATABASE_URL auf PostgreSQL zeigt (CI-Job backend-postgres, lokal PG 18 auf Port 55432).
Jeder Faden hat einen eigenen App-Kontext und damit eine eigene DB-Sitzung (= eigene Transaktion).
"""
import os
import threading
import time
from datetime import date, timedelta

import pytest

from omn import einstellungen as E
from omn import sporist
from omn.extensions import db
from omn.models import Foerderer, SporistPlatz, SporistZahlung

pytestmark = [
    pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                       reason='nur gegen PostgreSQL (DATABASE_URL)'),
    pytest.mark.usefixtures('zahlungen_frei'),
]


def _setzen(app, **werte):
    with app.app_context():
        for k, v in werte.items():
            E.setzen(k, v, 'test')
        db.session.commit()


def _eintraege(app, anzahl, **kw):
    ids = []
    with app.app_context():
        for i in range(anzahl):
            basis = dict(token=f'par-{i}', status='eingereicht', typ='foerderer', firma=f'Firma {i}', land='DE',
                         beschreibung='Beschreibung', email=f'f{i}@example.com', betrag=100.0,
                         rechnungsanschrift='Weg 1\n63477 Maintal')
            basis.update(kw)
            f = Foerderer(**basis)
            db.session.add(f)
            db.session.flush()
            ids.append(f.id)
        db.session.commit()
    return ids


def _parallel(app, ids, aufgabe):
    """Startet je Eintrag einen Faden, alle gleichzeitig (Barriere). Liefert {id: 'ok' | grund | Fehlertext}."""
    ergebnis = {}
    start = threading.Barrier(len(ids))

    def lauf(fid):
        with app.app_context():
            try:
                f = db.session.get(Foerderer, fid)
                start.wait(timeout=10)
                aufgabe(f)
                ergebnis[fid] = 'ok'
            except sporist.PlatzFehler as fehler:
                ergebnis[fid] = fehler.grund
            except Exception as fehler:  # im Test sichtbar machen
                ergebnis[fid] = f'FEHLER {type(fehler).__name__}: {fehler}'
            finally:
                db.session.rollback()
                db.session.remove()

    faeden = [threading.Thread(target=lauf, args=(fid,)) for fid in ids]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in faeden), 'Faden haengt (Verklemmung?)'
    return ergebnis


def test_letzter_platz_bei_gleichzeitiger_annahme_nur_einmal(app):
    """8 Annahmen gleichzeitig, 1 Platz frei, Sperrzeile des Jahres existiert noch nicht (wird parallel angelegt)."""
    _setzen(app, sporist_plaetze=1)
    ids = _eintraege(app, 8)
    ergebnis = _parallel(app, ids, sporist.annehmen)
    assert sorted(ergebnis.values()) == ['ok'] + ['voll'] * 7, ergebnis
    with app.app_context():
        assert SporistPlatz.query.count() == 1
        assert Foerderer.query.filter_by(status='angenommen').count() == 1


def test_mehrere_plaetze_gleichzeitig_eindeutige_nummern(app):
    _setzen(app, sporist_plaetze=5)
    ids = _eintraege(app, 12)
    ergebnis = _parallel(app, ids, sporist.annehmen)
    assert list(ergebnis.values()).count('ok') == 5 and list(ergebnis.values()).count('voll') == 7, ergebnis
    with app.app_context():
        nummern = sorted(p.nr for p in SporistPlatz.query.all())
        assert nummern == [1, 2, 3, 4, 5]


def test_umsatzgrenze_bei_gleichzeitiger_annahme(app):
    """Grenze 250 EUR, 6 x 100 EUR gleichzeitig: genau zwei passen (200), die Warnmail kommt nur einmal."""
    _setzen(app, umsatz_grenze=250, sporist_plaetze=50)
    ids = _eintraege(app, 6)
    ergebnis = _parallel(app, ids, sporist.annehmen)
    assert sorted(ergebnis.values()) == ['ok', 'ok'] + ['umsatz'] * 4, ergebnis
    with app.app_context():
        assert sporist.reserviert_cent(sporist.heute_berlin().year) == 20000
        assert E.wert(f'_umsatz_gewarnt_{sporist.heute_berlin().year}') == [70]


def test_gleichzeitige_zahlungen_um_den_letzten_platz(app):
    """Zwei Ueberweisungen werden im selben Moment verbucht, nur ein Platz: eine wird verbucht,
    die andere abgewiesen, ohne Zahlung, Rechnung oder Statuswechsel."""
    _setzen(app, sporist_plaetze=1)
    ids = _eintraege(app, 2, status='angenommen')
    ergebnis = _parallel(app, ids, lambda f: sporist.zahlung_verbuchen(f, 100, 'ueberweisung'))
    assert sorted(ergebnis.values()) == ['ok', 'voll'], ergebnis
    with app.app_context():
        assert SporistZahlung.query.count() == 1
        assert Foerderer.query.filter_by(status='active').count() == 1
        assert SporistPlatz.query.filter_by(zustand='belegt').count() == 1


def test_zweiter_vorgang_wartet_auf_die_sperre(app):
    """Faden A haelt die Sperre (Platz gesichert, noch nicht committet); B muss warten und sieht danach
    den vergebenen Platz -- ohne Sperre saehe B einen freien Platz."""
    _setzen(app, sporist_plaetze=1)
    a, b = _eintraege(app, 2)
    gesichert = threading.Event()
    gemessen = {}

    def faden_a():
        with app.app_context():
            sporist.platz_sichern(db.session.get(Foerderer, a), 2027, 100, 'erstzahlung',
                                  reserviert_bis=date(2027, 1, 30), zahlungsjahr=2027, heute=date(2027, 1, 1))
            gesichert.set()
            time.sleep(1.5)
            db.session.commit()
            db.session.remove()

    def faden_b():
        with app.app_context():
            f = db.session.get(Foerderer, b)
            gesichert.wait(timeout=10)
            beginn = time.monotonic()
            try:
                sporist.platz_sichern(f, 2027, 100, 'erstzahlung', reserviert_bis=date(2027, 1, 30),
                                      zahlungsjahr=2027, heute=date(2027, 1, 1))
                gemessen['ergebnis'] = 'ok'
            except sporist.PlatzFehler as fehler:
                gemessen['ergebnis'] = fehler.grund
            gemessen['wartezeit'] = time.monotonic() - beginn
            db.session.rollback()
            db.session.remove()

    faeden = [threading.Thread(target=faden_a), threading.Thread(target=faden_b)]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(timeout=30)
    assert gemessen['ergebnis'] == 'voll'
    assert gemessen['wartezeit'] >= 1.0, gemessen


def test_jahreswechsel_ueber_kreuz_ohne_verklemmung(app):
    """A: Laufzeit 2027, Zahlung 2026 (Verlaengerung im Dezember); B: Laufzeit 2026, Zahlung 2027 (spaete
    Zahlung). Beide sperren dieselben zwei Jahre -- in fester Reihenfolge, also keine Verklemmung."""
    _setzen(app, sporist_plaetze=10)
    a, b = _eintraege(app, 2)
    jahre = {a: (2027, 2026), b: (2026, 2027)}
    for _ in range(5):
        ergebnis = _parallel(app, [a, b], lambda f: (
            sporist.platz_sichern(f, jahre[f.id][0], 100, 'verlaengerung', reserviert_bis=date(2027, 1, 20),
                                  zahlungsjahr=jahre[f.id][1], heute=date(2026, 12, 20)),
            db.session.commit()))
        assert ergebnis == {a: 'ok', b: 'ok'}, ergebnis
    with app.app_context():
        assert {(p.jahr, p.zahlungsjahr) for p in SporistPlatz.query.all()} == {(2027, 2026), (2026, 2027)}


def test_abgelaufene_reservierung_wird_unter_last_frei(app):
    _setzen(app, sporist_plaetze=1)
    alt, *neue = _eintraege(app, 5)
    with app.app_context():
        heute = sporist.heute_berlin()
        db.session.add(SporistPlatz(jahr=heute.year, nr=1, foerderer_id=alt, zustand='reserviert', art='erstzahlung',
                                    reserviert_bis=heute - timedelta(days=1), zahlungsjahr=heute.year,
                                    betrag_cent=10000))
        db.session.commit()
    ergebnis = _parallel(app, neue, sporist.annehmen)
    assert sorted(ergebnis.values()) == ['ok', 'voll', 'voll', 'voll'], ergebnis
    with app.app_context():
        assert SporistPlatz.query.count() == 1
