"""Eigenleistung EL3c1 (07.12.2026): Mappen-Wurzel unter Gleichzeitigkeit -- nur gegen PostgreSQL.

Blaetter entstehen nur im Anker-Schritt unter der Sperre des Rechtstraegers (dieselbe Sperre wie Festschreiben,
Nachreichen, Umstufen, Einfrieren). Drei Lagen:

1. Zwei Anker-Laeufe gleichzeitig (z. B. Timer + Hand): genau ein Anker, keine doppelten Blaetter, Positionen
   lueckenlos, Wurzel nachrechenbar.
2. Festschreiben laeuft (noch nicht committet), der Anker kommt: er wartet, sieht danach den neuen Eintrag und nimmt
   ihn als Blatt auf.
3. Der Anker laeuft (Blaetter angelegt, noch nicht committet), ein Festschreiben kommt: es wartet; der neue Eintrag
   steht in KEINER Wurzel dieses Ankers, sondern kommt mit dem naechsten -- beide Anker bleiben gruen.
"""
import os
import threading
import time
from datetime import date

import pytest
from test_eigenleistung_el1a import _entwurf
from test_eigenleistung_el3a import _einfrieren, _jahr_2025

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_blatt as BL
from omn import sporist
from omn.extensions import db
from omn.models import ElAnker, ElBlatt, ElEintrag, Rechtstraeger

pytestmark = pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                                reason='nur gegen PostgreSQL (DATABASE_URL)')

PAUSE = 1.5
HEUTE = date(2026, 12, 6)


@pytest.fixture()
def lage(app, monkeypatch):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    rt = B.rechtstraeger()
    EL.grunddaten_sicherstellen(rt, 'test')
    EL.projektbeginn_setzen(rt, date(2025, 1, 1), 'test')
    db.session.commit()
    _jahr_2025(rt)
    _einfrieren(rt)
    neu = _entwurf(rt, von=date(2025, 9, 1), bis=date(2025, 9, 1), taetigkeit='parallel festgeschrieben')
    db.session.commit()
    return {'rt': rt.id, 'entwurf': neu.id}


def _faeden(app, auftraege):
    erg = {}

    def lauf(name, auftrag):
        with app.app_context():
            try:
                wert = auftrag()
                db.session.commit()
                erg[name] = ('ok', time.monotonic(), wert)
            except Exception as fehler:  # im Test sichtbar machen
                db.session.rollback()
                erg[name] = (f'FEHLER {type(fehler).__name__}: {fehler}', time.monotonic(), None)
            finally:
                db.session.remove()

    faeden = [threading.Thread(target=lauf, args=(n, a)) for n, a in auftraege.items()]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in faeden)
    return erg


def _rt(lage):
    return db.session.get(Rechtstraeger, lage['rt'])


def _anker(lage, tag=HEUTE):
    a = EA.anker_speichern(_rt(lage), tag)
    return a.id if a is not None else None


def _festschreiben(lage):
    EL.festschreiben([db.session.get(ElEintrag, lage['entwurf'])], 'test')


def _alles_gruen(lage):
    rt = _rt(lage)
    blaetter = BL.blaetter(rt)
    assert [b.position for b in blaetter] == list(range(len(blaetter)))
    assert len({(b.art, b.bezug_id) for b in blaetter}) == len(blaetter)
    assert EA.anker_pruefen(rt) == []


def test_zwei_anker_laeufe_gleichzeitig_genau_einer(app, lage, monkeypatch):
    original = BL.nachziehen

    def langsam(*a, **kw):
        erg = original(*a, **kw)
        time.sleep(PAUSE)                    # Blaetter angelegt, Commit steht noch aus
        return erg

    monkeypatch.setattr(BL, 'nachziehen', langsam)
    erg = _faeden(app, {'eins': lambda: _anker(lage), 'zwei': lambda: _anker(lage)})
    assert erg['eins'][0] == 'ok' and erg['zwei'][0] == 'ok', erg
    assert sorted(x[2] is None for x in erg.values()) == [False, True]          # genau einer hat gespeichert
    assert ElAnker.query.count() == 1
    _alles_gruen(lage)
    assert ElAnker.query.one().blatt_anzahl == ElBlatt.query.count()


def test_laufendes_festschreiben_anker_wartet_und_nimmt_es_auf(app, lage):
    begonnen = threading.Event()

    def festschreiben_langsam():
        _festschreiben(lage)                # nimmt die Sperre, noch nicht committet
        begonnen.set()
        time.sleep(PAUSE)

    def anker_waehrenddessen():
        assert begonnen.wait(timeout=10)
        return _anker(lage)

    erg = _faeden(app, {'fest': festschreiben_langsam, 'anker': anker_waehrenddessen})
    assert erg['fest'][0] == 'ok' and erg['anker'][0] == 'ok', erg
    assert erg['anker'][1] > erg['fest'][1]                                     # hat auf die Sperre gewartet
    e = db.session.get(ElEintrag, lage['entwurf'])
    assert e.status == 'fest'
    b = ElBlatt.query.filter_by(art='eintrag', bezug_id=e.id).one()
    assert db.session.get(ElAnker, erg['anker'][2]).blatt_anzahl > b.position
    _alles_gruen(lage)


def test_laufender_anker_festschreiben_wartet_kommt_mit_naechstem(app, lage, monkeypatch):
    begonnen = threading.Event()
    original = BL.nachziehen

    def langsam(*a, **kw):
        erg = original(*a, **kw)
        begonnen.set()
        time.sleep(PAUSE)
        return erg

    monkeypatch.setattr(BL, 'nachziehen', langsam)

    def festschreiben_waehrenddessen():
        assert begonnen.wait(timeout=10)
        _festschreiben(lage)

    erg = _faeden(app, {'anker': lambda: _anker(lage), 'fest': festschreiben_waehrenddessen})
    assert erg['anker'][0] == 'ok' and erg['fest'][0] == 'ok', erg
    assert erg['fest'][1] > erg['anker'][1]
    e = db.session.get(ElEintrag, lage['entwurf'])
    assert ElBlatt.query.filter_by(art='eintrag', bezug_id=e.id).first() is None      # in keiner Wurzel
    assert BL.status(_rt(lage), 'eintrag', e.id)['status'] == BL.STATUS_NICHT
    monkeypatch.setattr(BL, 'nachziehen', original)
    a2 = EA.anker_speichern(_rt(lage), date(2026, 12, 7))
    db.session.commit()
    b = ElBlatt.query.filter_by(art='eintrag', bezug_id=e.id).one()
    assert a2.blatt_anzahl > b.position and BL.status(_rt(lage), 'eintrag', e.id)['seit'] == date(2026, 12, 7)
    _alles_gruen(lage)
