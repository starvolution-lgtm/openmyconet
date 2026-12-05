"""Stufe B3a: Jahresabschluss unter Gleichzeitigkeit -- nur gegen echtes PostgreSQL (eigene Verbindung je Faden).

Der Abschluss nimmt dieselbe Rechtstraeger-Sperre wie jedes Festschreiben und prueft danach alle Voraussetzungen neu.
Das Zeitfenster zwischen Pruefen und Speichern wird kuenstlich aufgerissen (Kennzahlen verzoegert), damit die
Gegenprobe ohne Sperre sicher rot wird.
1. Abschluss + gleichzeitig neue Buchung ins abzuschliessende Jahr -> nie beides; die Buchung wird abgewiesen.
2. Zwei Abschluesse desselben Jahres gleichzeitig -> genau einer, der andere mit lesbarer Meldung.
3. Korrektur (Berichtigung: Storno + berichtigte Buchung, saldoneutral) einer Buchung des Jahres waehrend des
   Abschlusses -> beide landen im laufenden Jahr (tatsaechliches Datum + Ursprungsjahr dokumentiert), der
   eingefrorene Abschluss bleibt gueltig.
"""
import os
import threading
import time
from datetime import date

import pytest

from omn import buchhaltung as B
from omn import jahresabschluss as J
from omn import sporist
from omn.extensions import db
from omn.models import Buchung, FinJahresabschluss, FinKategorie, FinKonto

pytestmark = pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                                reason='nur gegen PostgreSQL (DATABASE_URL)')

FENSTER = 0.6        # so lange haelt der Abschluss zwischen Pruefen und Speichern inne
VERSATZ = 0.15       # der zweite Faden startet, wenn der Abschluss sicher schon geprueft hat


def _gleichzeitig(app, auftraege):
    start = threading.Barrier(len(auftraege))
    ergebnis = [None] * len(auftraege)

    def lauf(i, auftrag):
        with app.app_context():
            try:
                start.wait(timeout=10)
                ergebnis[i] = auftrag()
            except Exception as f:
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


@pytest.fixture()
def jahr_2026(app, monkeypatch):
    """Buchungen 2026, alle Konten zum 31.12. abgestimmt, heute = 10.01.2027; Kennzahlen verzoegert."""
    import io

    from werkzeug.datastructures import FileStorage

    from omn import kontenabgleich as K
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(2027, 1, 10))
    with app.app_context():
        B.grunddaten_sicherstellen('test')
        db.session.commit()
        rt = B.rechtstraeger()
        bank = FinKonto.query.filter_by(art='bank').first().id
        kat = FinKategorie.query.filter_by(schluessel='zuwendung').first().id
        b = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang='einnahme', belegdatum=date(2026, 5, 1),
                    zahlungsdatum=date(2026, 5, 1), betrag_cent=50000, konto_id=bank, kategorie_id=kat,
                    beschreibung='Zuwendung', erfasst_am=B.jetzt())
        db.session.add(b)
        db.session.flush()
        B.beleg_speichern(b, FileStorage(io.BytesIO(b'%PDF-1.4\n%%EOF\n'), filename='r.pdf'), 'eingangsrechnung', 't')
        B.festschreiben([b], 'test')
        db.session.commit()
        K.speichern(rt, bank, date(2026, 12, 31), 50000, FileStorage(io.BytesIO(b'%PDF-1.4\n%%EOF\n'), filename='a.pdf'),
                    'test')
        K.speichern(rt, FinKonto.query.filter_by(art='paypal').first().id, date(2026, 12, 31), 0,
                    FileStorage(io.BytesIO(b'%PDF-1.4\n%%EOF\n'), filename='p.pdf'), 'test')
        K.speichern(rt, FinKonto.query.filter_by(art='bar').first().id, date(2026, 12, 31), 0, None, 'test')
        db.session.commit()
        einnahme_id = b.id
    echt = J.kennzahlen

    def langsam(rt, jahr):
        time.sleep(FENSTER)
        return echt(rt, jahr)
    monkeypatch.setattr(J, 'kennzahlen', langsam)
    return {'einnahme': einnahme_id, 'echt': echt}


def _abschliessen():
    J.abschliessen(B.rechtstraeger(), 2026, 'faden')
    db.session.commit()
    return 'abgeschlossen'


def _neue_buchung_2026():
    time.sleep(VERSATZ)
    rt = B.rechtstraeger()
    b = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang='ausgabe', belegdatum=date(2026, 12, 30),
                zahlungsdatum=date(2026, 12, 30), betrag_cent=1234, konto_id=FinKonto.query.filter_by(art='bank').first().id,
                kategorie_id=FinKategorie.query.filter_by(schluessel='versand').first().id, beschreibung='Porto',
                erfasst_am=B.jetzt())
    db.session.add(b)
    db.session.flush()
    try:
        B.festschreiben([b], 'faden')
    except B.BuchungsFehler as f:
        return f'abgewiesen: {f}'
    db.session.commit()
    return 'gebucht'


def test_abschluss_und_gleichzeitige_buchung_ins_alte_jahr(app, jahr_2026, monkeypatch):
    ergebnis = _gleichzeitig(app, [_abschliessen, _neue_buchung_2026])
    assert ergebnis[0] == 'abgeschlossen', ergebnis
    assert ergebnis[1].startswith('abgewiesen: ') and '2026 ist abgeschlossen' in ergebnis[1], ergebnis
    monkeypatch.setattr(J, 'kennzahlen', jahr_2026['echt'])
    with app.app_context():
        assert FinJahresabschluss.query.count() == 1
        assert Buchung.query.filter(Buchung.status == 'fest', Buchung.zahlungsdatum <= date(2026, 12, 31)).count() == 1
        assert J.pruefen(B.rechtstraeger()) == []


def test_zwei_abschluesse_gleichzeitig(app, jahr_2026, monkeypatch):
    def spaeter():
        time.sleep(VERSATZ)
        try:
            return _abschliessen()
        except B.BuchungsFehler as f:
            return f'abgewiesen: {f}'
    ergebnis = _gleichzeitig(app, [_abschliessen, spaeter])
    assert ergebnis[0] == 'abgeschlossen', ergebnis
    assert ergebnis[1].startswith('abgewiesen: ') and 'bereits abgeschlossen' in ergebnis[1], ergebnis
    monkeypatch.setattr(J, 'kennzahlen', jahr_2026['echt'])
    with app.app_context():
        assert FinJahresabschluss.query.count() == 1 and J.pruefen(B.rechtstraeger()) == []


def test_storno_waehrend_des_abschlusses_landet_im_laufenden_jahr(app, jahr_2026, monkeypatch):
    def storno():
        time.sleep(VERSATZ)
        o = db.session.get(Buchung, jahr_2026['einnahme'])
        neu = Buchung(rechtstraeger_id=o.rechtstraeger_id, status='entwurf', vorgang='einnahme', belegdatum=o.belegdatum,
                      zahlungsdatum=o.zahlungsdatum, betrag_cent=o.betrag_cent, konto_id=o.konto_id,
                      kategorie_id=FinKategorie.query.filter_by(schluessel='foerdermittel').first().id,
                      beschreibung='Fördermittel', erfasst_am=B.jetzt())
        erg = B.stornieren(o, 'Kategorie: es waren Fördermittel', 'faden', berichtigung=neu)
        db.session.commit()
        return [(b.vorgang, b.zahlungsdatum.isoformat(), b.jahr, b.tatsaechlich_am.isoformat(), b.betrifft_jahr)
                for b in erg]
    ergebnis = _gleichzeitig(app, [_abschliessen, storno])
    assert ergebnis == ['abgeschlossen', [('storno', '2027-01-10', 2027, '2026-05-01', 2026),
                                          ('einnahme', '2027-01-10', 2027, '2026-05-01', 2026)]], ergebnis
    monkeypatch.setattr(J, 'kennzahlen', jahr_2026['echt'])
    with app.app_context():
        rt = B.rechtstraeger()
        assert J.pruefen(rt) == [] and B.kette_pruefen(rt) == [] and B.nummern_pruefen(rt) == []
        g27 = B.gegenueberstellung(rt, 2027)
        assert g27['einnahmen'] == 0 and g27['stimmt'] and g27['geldbestand'] == 50000
