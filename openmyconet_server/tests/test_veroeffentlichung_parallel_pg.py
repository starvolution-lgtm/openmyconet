"""Veroeffentlichung B4a/EL4a (08.12.2026) unter Gleichzeitigkeit -- nur gegen PostgreSQL.

Freigeben rechnet unter der Sperre des Rechtstraegers neu (B._sperren) und vergleicht mit der Pruefsumme der Vorschau.
Zwei gleichzeitige Freigaben derselben Vorschau: genau ein Stand (Nr. 1, Kette 1); die zweite wartet und wird danach
abgelehnt -- vorlaeufig wegen des Mindestabstands. Eine Buchung, die waehrend der Freigabe festgeschrieben wird,
wartet und steht nicht im Stand; die Pruefsumme der Vorschau passt dann nicht mehr fuer eine neue Freigabe.
"""
import json
import os
import threading
import time
from datetime import date, datetime, timezone

import pytest
from test_buchhaltung_b3a import _fest, _tag

from omn import buchhaltung as B
from omn import veroeffentlichung as V
from omn import veroeffentlichung_fin as VF
from omn.extensions import db
from omn.models import FinVeroeffentlichung, Rechtstraeger

pytestmark = pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                                reason='nur gegen PostgreSQL (DATABASE_URL)')

JETZT = datetime(2027, 3, 1, 10, 0, tzinfo=timezone.utc)
PAUSE = 1.5


@pytest.fixture()
def lage(app, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    rt = B.rechtstraeger()
    for i, wer in enumerate(('Alpha GmbH', 'Beta UG', 'Gamma e.V.')):
        _fest(rt, 'einnahme', 10000 + i, date(2026, 3, 1 + i), kat='zuwendung', gegenpartei=wer)
    _fest(rt, 'einlage', 5000, date(2026, 5, 1))

    def erzeugen(entwurf, r):
        roh = V.kanonisch(entwurf['oeffentlich']).encode()
        return [('json', '--', 'stand.json', roh)] + [('pdf', s, f'{s}.pdf', b'%PDF ' + roh) for s in V.SPRACHEN]
    monkeypatch.setitem(V.DATEI_ERZEUGER, 'fin', erzeugen)
    return {'rt': rt.id, 'sha': VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=JETZT)['vorschau_sha']}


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
        time.sleep(0.2)
    for t in faeden:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in faeden)
    return erg


def _freigabe(lage, pause=0.0):
    def auftrag():
        rt = B._sperren(db.session.get(Rechtstraeger, lage['rt']))
        entwurf = VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=JETZT)
        time.sleep(pause)
        s = V.freigeben('fin', rt, entwurf, lage['sha'], True, 'test', JETZT)
        return s.kette_nr
    return auftrag


def test_zwei_gleichzeitige_freigaben_genau_ein_stand(app, lage):
    erg = _faeden(app, {'a': _freigabe(lage, PAUSE), 'b': _freigabe(lage)})
    ok = [n for n, (z, _, _) in erg.items() if z == 'ok']
    assert ok == ['a'], erg
    # b sieht nach dem Warten den Stand von a: entweder hat sich damit die
    # Vorschau geaendert oder der Mindestabstand greift - beides lehnt ab.
    assert ('höchstens alle 30 Tage' in erg['b'][0]
            or 'Seit der Vorschau hat sich etwas geändert' in erg['b'][0]), erg
    with app.app_context():
        staende = FinVeroeffentlichung.query.all()
        assert [(s.nr, s.kette_nr) for s in staende] == [(1, 1)]
        assert V.kette_pruefen('fin', db.session.get(Rechtstraeger, lage['rt'])) == []


def test_buchung_waehrend_der_freigabe_wartet(app, lage):
    def buchen():
        rt = db.session.get(Rechtstraeger, lage['rt'])
        return _fest(rt, 'einnahme', 777, date(2026, 12, 2), kat='zuwendung', gegenpartei='Delta AG').kette_nr

    erg = _faeden(app, {'freigabe': _freigabe(lage, PAUSE), 'buchung': buchen})
    assert erg['freigabe'][0] == 'ok' and erg['buchung'][0] == 'ok'
    assert erg['buchung'][1] >= erg['freigabe'][1]           # die Buchung wartete auf die Sperre
    with app.app_context():
        s = FinVeroeffentlichung.query.one()
        rt = db.session.get(Rechtstraeger, lage['rt'])
        assert json.loads(s.positionen)['kette_bis'] < erg['buchung'][2]
        assert VF.neu_berechnen(rt, s) == []
        neu = VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=JETZT)
        assert neu['vorschau_sha'] != lage['sha']

