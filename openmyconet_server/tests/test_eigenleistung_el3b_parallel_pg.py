"""Eigenleistung EL3b, Punkt 4 der Durchsicht (07.12.2026): Export und gleichzeitige Umstufung -- nur gegen PostgreSQL.

Erneute Pruefung der Inhaltsuebersicht, heutige Stufen und Datenauswahl muessen auf EINEM Stand laufen. erzeugen()
sperrt dazu zuerst den Rechtstraeger -- dieselbe Sperre wie jede Stufenaenderung. Zwei Reihenfolgen:

1. Der Export hat die Uebersicht schon geprueft, die Umstufung kommt waehrenddessen: sie wartet, bis das Paket
   protokolliert ist (das Paket gibt einheitlich den Stand VOR der Umstufung wieder).
2. Die Umstufung laeuft schon (noch nicht committet), der Export kommt: er wartet, sieht danach die neue Stufe und
   lehnt ab (Uebersicht geaendert) -- statt mit dem alten Stand ein inzwischen vertrauliches Stueck mitzunehmen.

Ohne die Sperre faellt beides um (Gegenprobe G25 im Pruefbericht).
"""
import json
import os
import threading
import time
from datetime import date

import pytest
from test_eigenleistung_el3a import _einfrieren, _jahr_2025

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_export as EX
from omn import sporist
from omn.extensions import db
from omn.models import ElMappe, ElNachweis, Rechtstraeger

pytestmark = pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                                reason='nur gegen PostgreSQL (DATABASE_URL)')

PAUSE = 1.5


@pytest.fixture()
def lage(app, monkeypatch):
    """2025 mit Jahresstand 1; alles intern. Liefert ids + die Uebersicht, wie sie im Browser angezeigt wurde."""
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(2026, 12, 6))
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    rt = B.rechtstraeger()
    EL.grunddaten_sicherstellen(rt, 'test')
    EL.projektbeginn_setzen(rt, date(2025, 1, 1), 'test')
    db.session.commit()
    d = _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    g = EX.grundlage(rt, 'jahr', 2025, f'stand-{js.id}')
    ue = EX.uebersicht(g)
    n = ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first()
    lage = {'rt': rt.id, 'quelle': f'stand-{js.id}', 'sha': ue['sha'], 'nachweis': n.id,
            'gruppe': 'E:' + EL.nummer(d['e1']), 'mit': [k for k, p in EX.alle_punkte(ue).items()
                                                        if p['heute'] == 'intern']}
    db.session.commit()
    return lage


def _faeden(app, auftraege):
    """Jeder Auftrag in eigenem Faden/App-Kontext/Transaktion; Ergebnis + Zeitpunkt NACH dem Commit."""
    erg = {}

    def lauf(name, auftrag):
        with app.app_context():
            try:
                auftrag()
                db.session.commit()
                erg[name] = ('ok', time.monotonic())
            except EL.ElFehler as fehler:
                db.session.rollback()
                erg[name] = (f'abgelehnt: {fehler}', time.monotonic())
            except Exception as fehler:  # im Test sichtbar machen
                db.session.rollback()
                erg[name] = (f'FEHLER {type(fehler).__name__}: {fehler}', time.monotonic())
            finally:
                db.session.remove()

    faeden = [threading.Thread(target=lauf, args=(n, a)) for n, a in auftraege.items()]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in faeden)
    return erg


def _export(lage):
    rt = db.session.get(Rechtstraeger, lage['rt'])
    EX.erzeugen(rt, 'jahr', 2025, lage['quelle'], lage['sha'], lage['mit'], None, False, 'export')


def _umstufen(lage):
    EL.stufe_aendern(db.session.get(ElNachweis, lage['nachweis']), 'vertraulich', 'Partnerprotokoll, vertraulich',
                     'umstufung')


def test_umstufung_waehrend_export_wartet_bis_paket_protokolliert(app, lage, monkeypatch):
    geprueft = threading.Event()
    original = EX.auswahl

    def auswahl_mit_pause(*a, **kw):
        # Uebersicht ist neu geprueft, Stufen sind gelesen -- jetzt kommt die Umstufung dazwischen
        geprueft.set()
        time.sleep(PAUSE)
        return original(*a, **kw)

    monkeypatch.setattr(EX, 'auswahl', auswahl_mit_pause)

    def umstufen_nach_pruefung():
        assert geprueft.wait(timeout=10)
        _umstufen(lage)

    erg = _faeden(app, {'export': lambda: _export(lage), 'umstufung': umstufen_nach_pruefung})
    assert erg['export'][0] == 'ok' and erg['umstufung'][0] == 'ok', erg
    # Die Umstufung ist erst NACH dem Commit des Exports fertig geworden (sie hat auf die Sperre gewartet) ...
    assert erg['umstufung'][1] > erg['export'][1]
    # ... und das Paket gibt einheitlich den Stand davor wieder: Gruppe heute „intern“, enthalten
    m = ElMappe.query.one()
    punkte = {p[0]: p for p in json.loads(m.uebersicht)['punkte']}
    assert punkte[lage['gruppe']][2] == 'intern' and punkte[lage['gruppe']][3] is True
    assert m.vertraulich_anzahl == 0
    # Danach gilt die neue Stufe: eine neue Uebersicht zeigt die Gruppe vertraulich
    rt = db.session.get(Rechtstraeger, lage['rt'])
    ue = EX.uebersicht(EX.grundlage(rt, 'jahr', 2025, lage['quelle']))
    assert EX.alle_punkte(ue)[lage['gruppe']]['heute'] == 'vertraulich' and ue['sha'] != lage['sha']


def test_laufende_umstufung_export_wartet_und_lehnt_ab(app, lage):
    begonnen = threading.Event()

    def umstufen_langsam():
        _umstufen(lage)                     # nimmt die Sperre, noch nicht committet
        begonnen.set()
        time.sleep(PAUSE)

    def export_waehrenddessen():
        assert begonnen.wait(timeout=10)
        _export(lage)

    erg = _faeden(app, {'umstufung': umstufen_langsam, 'export': export_waehrenddessen})
    assert erg['umstufung'][0] == 'ok', erg
    assert erg['export'][0].startswith('abgelehnt: Der Inhalt hat sich seit dem Anzeigen'), erg
    assert erg['export'][1] > erg['umstufung'][1]
    assert ElMappe.query.count() == 0
