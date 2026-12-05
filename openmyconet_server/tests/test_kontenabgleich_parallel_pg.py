"""Stufe B3a (Auflage 05.12.2026 abends): Kontenabgleich speichern und GLEICHZEITIG eine rueckdatierte Buchung
festschreiben -- nur gegen echtes PostgreSQL (eigene Verbindung je Faden).

Beide nehmen dieselbe Rechtstraeger-Sperre. Gebucht wird ein saldoneutrales Paar (+50 € / −50 €, Zahlungsdatum vor dem
Stichtag): der Endbetrag aendert sich nicht, also faellt ein Fehler nur an `kette_bis` auf -- genau der heikle Fall.
Das Zeitfenster wird kuenstlich aufgerissen (Verzoegerung NACH der Sperre im jeweils ersten Faden), damit die
Gegenprobe ohne Sperre sicher rot wird.
1. Abgleich zuerst: das Festschreiben wartet, bis der Abgleich gespeichert ist; danach ist der Abgleich ungueltig
   („nachträglich gebucht“) und bestaetigt das Paar nicht.
2. Festschreiben zuerst: der Abgleich wartet und umfasst danach das Paar (kette_bis, Stand) -> gueltig.
Nie: ein gueltiger Abgleich, der Buchungen „bestaetigt“, die er beim Rechnen nicht gesehen hat (oder umgekehrt).
"""
import io
import os
import threading
import time
from datetime import date

import pytest
from werkzeug.datastructures import FileStorage

from omn import buchhaltung as B
from omn import kontenabgleich as K
from omn import sporist
from omn.extensions import db
from omn.models import Buchung, FinAbgleich, FinKategorie, FinKonto

pytestmark = pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                                reason='nur gegen PostgreSQL (DATABASE_URL)')

FENSTER = 0.6        # so lange haelt der erste Faden NACH der Sperre inne
VERSATZ = 0.15       # der zweite Faden startet, wenn der erste die Sperre sicher hat
STICHTAG = date(2026, 12, 31)
PDF = b'%PDF-1.4\n%%EOF\n'


def _gleichzeitig(app, auftraege):
    """auftraege: [(name, funktion)] -- jeder Faden mit eigener Verbindung; Ergebnis je Name."""
    start = threading.Barrier(len(auftraege))
    ergebnis = {}

    def lauf(name, auftrag):
        with app.app_context():
            try:
                start.wait(timeout=10)
                ergebnis[name] = auftrag()
            except Exception as f:
                ergebnis[name] = f'FEHLER {type(f).__name__}: {f}'
            finally:
                db.session.rollback()
                db.session.remove()
    faeden = [threading.Thread(target=lauf, args=(n, a), name=n) for n, a in auftraege]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(timeout=90)
    assert not any(t.is_alive() for t in faeden), 'Faden haengt (Verklemmung?)'
    return ergebnis


@pytest.fixture()
def konto(app, monkeypatch):
    """Eine Einnahme 2026 auf der Bank, heute = 10.01.2027 (2026 noch offen)."""
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(2027, 1, 10))
    with app.app_context():
        B.grunddaten_sicherstellen('test')
        db.session.commit()
        rt = B.rechtstraeger()
        b = _entwurf(rt, 'einnahme', 50000, date(2026, 5, 1), 'zuwendung')
        B.festschreiben([b], 'test')
        db.session.commit()
        return {'bank': FinKonto.query.filter_by(art='bank').first().id, 'stand': 50000}


def _entwurf(rt, vorgang, cent, tag, kat):
    b = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang=vorgang, belegdatum=tag, zahlungsdatum=tag,
                betrag_cent=cent, konto_id=FinKonto.query.filter_by(art='bank').first().id,
                kategorie_id=FinKategorie.query.filter_by(schluessel=kat).first().id, beschreibung=f'{vorgang} {cent}',
                erfasst_am=B.jetzt(), erfasst_von='faden')
    db.session.add(b)
    db.session.flush()
    B.beleg_speichern(b, FileStorage(io.BytesIO(PDF + vorgang.encode()), filename='r.pdf'), 'eingangsrechnung', 'faden')
    return b


def _verzoegern_im_faden(monkeypatch, modul, name, faden, zeiten):
    """Ersetzt modul.name so, dass es NUR im Faden `faden` nach dem Aufruf FENSTER Sekunden wartet."""
    echt = getattr(modul, name)

    def langsam(*a, **kw):
        erg = echt(*a, **kw)
        if threading.current_thread().name == faden:
            zeiten.setdefault(f'{faden}_in_sperre', time.monotonic())
            time.sleep(FENSTER)
        return erg
    monkeypatch.setattr(modul, name, langsam)


def _abgleich(zeiten, verzoegert):
    def auftrag():
        if not verzoegert:
            time.sleep(VERSATZ)
        rt = B.rechtstraeger()
        a = K.speichern(rt, FinKonto.query.filter_by(art='bank').first().id, STICHTAG, 50000,
                        FileStorage(io.BytesIO(PDF), filename='auszug.pdf'), 'faden')
        db.session.commit()
        zeiten['abgleich_gespeichert'] = time.monotonic()
        return a.id
    return auftrag


def _paar(zeiten, verzoegert):
    def auftrag():
        if not verzoegert:
            time.sleep(VERSATZ)
        rt = B.rechtstraeger()
        plus = _entwurf(rt, 'einnahme', 5000, date(2026, 12, 15), 'zuwendung')
        minus = _entwurf(rt, 'ausgabe', 5000, date(2026, 12, 15), 'bauteile')
        B.festschreiben([plus, minus], 'faden')
        zeiten['buchen_hat_sperre'] = zeiten.get('buchen_hat_sperre') or time.monotonic()
        db.session.commit()
        zeiten['buchen_gespeichert'] = time.monotonic()
        return [plus.id, minus.id]
    return auftrag


def test_abgleich_zuerst_dann_rueckdatierte_buchung(app, konto, monkeypatch):
    zeiten = {}
    # Abgleich haelt NACH der Sperre inne (zwischen gebuchtem Stand und kette_bis)
    _verzoegern_im_faden(monkeypatch, B, 'kontostaende', 'abgleich', zeiten)
    erg = _gleichzeitig(app, [('abgleich', _abgleich(zeiten, True)), ('buchen', _paar(zeiten, False))])
    assert isinstance(erg['abgleich'], int) and isinstance(erg['buchen'], list), erg
    # das Festschreiben musste auf den Abgleich warten
    assert zeiten['buchen_gespeichert'] > zeiten['abgleich_gespeichert'], zeiten
    with app.app_context():
        a = db.session.get(FinAbgleich, erg['abgleich'])
        plus, minus = (db.session.get(Buchung, i) for i in erg['buchen'])
        assert a.ergebnis == 'abgestimmt' and a.stand_gebucht_cent == 50000
        assert a.kette_bis < min(plus.kette_nr, minus.kette_nr)
        assert B.kontostaende(B.rechtstraeger(), STICHTAG)[a.konto_id] == a.stand_auszug_cent   # Endbetrag gleich
        assert [b.id for b in K.nachtraegliche(a)] == [plus.id, minus.id]
        assert not K.gueltig(a) and 'nachträglich gebucht' in K.ungueltig_grund(a)
        assert K.bestaetigt_durch(plus) == [] and K.bestaetigt_durch(minus) == []
        assert B.kette_pruefen(B.rechtstraeger()) == []


def test_rueckdatierte_buchung_zuerst_dann_abgleich(app, konto, monkeypatch):
    zeiten = {}
    # Festschreiben haelt NACH der Sperre inne (vor dem Commit)
    _verzoegern_im_faden(monkeypatch, B, '_festschreiben_eine', 'buchen', zeiten)
    erg = _gleichzeitig(app, [('buchen', _paar(zeiten, True)), ('abgleich', _abgleich(zeiten, False))])
    assert isinstance(erg['abgleich'], int) and isinstance(erg['buchen'], list), erg
    # der Abgleich musste auf das Festschreiben warten
    assert zeiten['abgleich_gespeichert'] > zeiten['buchen_gespeichert'], zeiten
    with app.app_context():
        a = db.session.get(FinAbgleich, erg['abgleich'])
        plus, minus = (db.session.get(Buchung, i) for i in erg['buchen'])
        assert a.kette_bis >= max(plus.kette_nr, minus.kette_nr)
        assert a.ergebnis == 'abgestimmt' and K.nachtraegliche(a) == [] and K.gueltig(a)
        assert K.bestaetigt_durch(plus) == [a] and K.bestaetigt_durch(minus) == [a]
        assert B.kette_pruefen(B.rechtstraeger()) == []
