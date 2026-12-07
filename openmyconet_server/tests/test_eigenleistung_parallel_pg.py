"""Eigenleistung EL1a: paralleles Festschreiben sicher (Spezifikation V2.2, Abschnitt 12) -- nur gegen PostgreSQL.

Jeder Faden hat einen eigenen App-Kontext und damit eine eigene Transaktion. Die Rechtstraeger-Zeile wird beim
Festschreiben gesperrt (wie in der Finanzverwaltung); ohne Sperre bekaemen zwei Vorgaenge dieselbe Nummer bzw.
dasselbe Kettenglied, oder zwei gleiche Eintraege kaemen beide durch.
"""
import os
import threading
from datetime import date

import pytest

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import sporist
from omn.extensions import db
from omn.models import Buchung, ElEintrag, ElTaetigkeitsart, FinKategorie, FinKonto

pytestmark = pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').startswith('postgres'),
                                reason='nur gegen PostgreSQL (DATABASE_URL)')


@pytest.fixture()
def grund(app, monkeypatch):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(2026, 12, 6))
    B.grunddaten_sicherstellen('test')
    rt = B.rechtstraeger()
    EL.grunddaten_sicherstellen(rt, 'test')
    EL.projektbeginn_setzen(rt, date(2025, 1, 1), 'test')
    db.session.commit()
    return rt


def _entwurf(rt, i, gleich=False, **kw):
    werte = dict(rechtstraeger_id=rt.id, person_id=EL.interne_person(rt).id, zeitraum_art='tag',
                 von=date(2026, 3, 1 + (0 if gleich else i)), bis=date(2026, 3, 1 + (0 if gleich else i)), minuten=60,
                 taetigkeit='gleich' if gleich else f'Parallel {i}',
                 taetigkeitsart_id=ElTaetigkeitsart.query.filter_by(schluessel='firmware').one().id,
                 erfassungsart='geschaetzt', schaetzgrundlage='Test', herkunft='eigen', erfasst_am=EL.jetzt(),
                 erfasst_von='test')
    werte.update(kw)
    e = ElEintrag(**werte)
    db.session.add(e)
    db.session.flush()
    return e.id


def _gleichzeitig(app, auftraege):
    start = threading.Barrier(len(auftraege))
    ergebnis = {}

    def lauf(i, auftrag):
        with app.app_context():
            try:
                start.wait(timeout=10)
                auftrag()
                db.session.commit()
                ergebnis[i] = 'ok'
            except (EL.ElFehler, B.BuchungsFehler) as fehler:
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


def _festschreiben(eid):
    return lambda: EL.festschreiben([db.session.get(ElEintrag, eid)], 'test')


def test_parallel_lueckenlos_und_kette_intakt(app, grund):
    ids = [_entwurf(grund, i) for i in range(8)]
    ids.append(_entwurf(grund, 9, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=600))
    db.session.commit()
    assert set(_gleichzeitig(app, [_festschreiben(i) for i in ids])) == {'ok'}
    with app.app_context():
        rt = B.rechtstraeger()
        fest = ElEintrag.query.filter_by(status='fest').all()
        assert sorted(e.nr for e in fest if e.jahr == 2026) == list(range(1, 10))
        assert sorted(e.kette_nr for e in fest) == list(range(1, 11))
        assert EL.kette_pruefen(rt) == [] and EL.nummern_pruefen(rt) == []


def test_parallel_gleiche_eintraege_nur_einer(app, grund):
    """Zwei gleiche Entwuerfe gleichzeitig: ohne Sperre saehe keiner den anderen -- mit Sperre wird der zweite
    als „gleicher Eintrag“ abgelehnt."""
    ids = [_entwurf(grund, 0, gleich=True), _entwurf(grund, 1, gleich=True)]
    db.session.commit()
    ergebnis = sorted(_gleichzeitig(app, [_festschreiben(i) for i in ids]))
    assert ergebnis[0].startswith('abgelehnt') and 'Gleicher Eintrag' in ergebnis[0] and ergebnis[1] == 'ok'


def test_parallel_tagessumme_bleibt_unter_24h(app, grund):
    ids = [_entwurf(grund, i, gleich=True, minuten=13 * 60, taetigkeit=f'Lang {i}') for i in range(2)]
    db.session.commit()
    ergebnis = sorted(_gleichzeitig(app, [_festschreiben(i) for i in ids]))
    assert 'mehr als 24 Stunden' in ergebnis[0] and ergebnis[1] == 'ok'


def test_parallel_zwei_berichtigungen_nur_eine(app, grund):
    alt = _entwurf(grund, 0)
    db.session.commit()
    EL.festschreiben([db.session.get(ElEintrag, alt)], 'test')
    db.session.commit()
    d1 = EL.berichtigung_anlegen(db.session.get(ElEintrag, alt), 'erste Korrektur', 'test')
    db.session.flush()
    # zweiter Entwurf an korrigierbar() vorbei (zweiter Tab mit altem Stand)
    d2 = ElEintrag(**{c: getattr(d1, c) for c in ('rechtstraeger_id', 'person_id', 'zeitraum_art', 'von', 'bis',
                                                   'taetigkeitsart_id', 'erfassungsart', 'schaetzgrundlage', 'herkunft',
                                                   'ersetzt_id', 'erfasst_am')},
                   minuten=30, taetigkeit='zweite Fassung', korrektur_grund='zweite Korrektur', status='entwurf')
    d1.minuten = 45
    db.session.add(d2)
    db.session.commit()
    ergebnis = sorted(_gleichzeitig(app, [_festschreiben(d1.id), _festschreiben(d2.id)]))
    assert 'bereits storniert' in ergebnis[0] and ergebnis[1] == 'ok'
    with app.app_context():
        assert ElEintrag.query.filter_by(art='storno', status='fest').count() == 1
        assert EL.kette_pruefen(B.rechtstraeger()) == []


def test_parallel_mit_finanzbuchung(app, grund):
    """Finanzen und Eigenleistung teilen die Sperre, nicht Nummern oder Ketten: beide bleiben intakt."""
    bank = FinKonto.query.filter_by(art='bank').one().id
    kat = FinKategorie.query.filter_by(schluessel='zuwendung').one().id
    b = Buchung(rechtstraeger_id=grund.id, vorgang='einnahme', belegdatum=date(2026, 11, 1),
                zahlungsdatum=date(2026, 11, 1), betrag_cent=1000, konto_id=bank, kategorie_id=kat,
                beschreibung='parallel', erfasst_am=B.jetzt(), erfasst_von='test')
    db.session.add(b)
    ids = [_entwurf(grund, i) for i in range(4)]
    db.session.commit()
    bid = b.id
    auftraege = [_festschreiben(i) for i in ids] + [lambda: B.festschreiben([db.session.get(Buchung, bid)], 'test')]
    assert set(_gleichzeitig(app, auftraege)) == {'ok'}
    with app.app_context():
        rt = B.rechtstraeger()
        assert B.kette_pruefen(rt) == [] and EL.kette_pruefen(rt) == []
        assert db.session.get(Buchung, bid).nr == 1


def test_parallel_bewertungsversionen_lueckenlos(app, grund):
    """EL1b: zwei Bewertungsversionen gleichzeitig (je mit neuer Satzversion) -- die Rechtstraeger-Sperre gibt BW-1
    und BW-2 in Reihenfolge, die BW-Kette bleibt intakt. Ohne Sperre bekaemen beide nr 1 (UNIQUE -> Fehler)."""
    from omn import eigenleistung_bewertung as BW

    def satz_und_bw(i):
        def auftrag():
            rt = B.rechtstraeger()
            BW.satz_anlegen(rt, date(2025 + i, 1, 1), 4500 + i * 100, f'Grundlage Faden {i}', 'test')
            BW.bewertung_anlegen(rt, f'Bewertung Faden {i}', 'test')
        return auftrag

    assert _gleichzeitig(app, [satz_und_bw(0), satz_und_bw(1)]) == ['ok', 'ok']
    with app.app_context():
        rt = B.rechtstraeger()
        alle = BW.bewertungen(rt)
        assert [b.nr for b in alle] == [1, 2] and BW.bw_kette_pruefen(rt) == []
        assert len(BW.bw_saetze(alle[1])) == 2                    # BW-2 sieht auch die Satzversion des anderen Fadens


def test_parallel_ergebnisse_lueckenlos_und_kette_intakt(app, grund):
    """EL2a: Ergebnisse, Vorgaenge und Eintraege gleichzeitig -- Ergebnis-Nummern je Jahr und die Ergebnis-Kette
    bleiben lueckenlos, die Eintragskette ebenso (gemeinsame Sperre, getrennte Nummern und Ketten)."""
    from omn import eigenleistung_ergebnisse as ER
    from omn.models import ElErgebnis

    def neu(i):
        er = ElErgebnis(rechtstraeger_id=grund.id, status='entwurf', typ='firmware', bezeichnung=f'Firmware {i}',
                        version=f'v1.{i}', datum=date(2026, 2, 1 + i), lizenz='GPL-3.0-or-later', stufe='intern',
                        erfasst_am=EL.jetzt(), erfasst_von='test')
        db.session.add(er)
        db.session.flush()
        return er.id

    basis = neu(20)
    db.session.commit()
    ER.festschreiben(db.session.get(ElErgebnis, basis), 'test')
    db.session.commit()
    ids = [neu(i) for i in range(6)]
    eintraege = [_entwurf(grund, i) for i in range(3)]
    db.session.commit()
    auftraege = [(lambda i=i: ER.festschreiben(db.session.get(ElErgebnis, i), 'test')) for i in ids]
    auftraege += [lambda: ER.stufe_aendern(db.session.get(ElErgebnis, basis), 'oeffentlich', date(2026, 12, 1),
                                           'Veröffentlicht auf GitHub', 'test')]
    auftraege += [_festschreiben(i) for i in eintraege]
    assert set(_gleichzeitig(app, auftraege)) == {'ok'}
    with app.app_context():
        rt = B.rechtstraeger()
        assert sorted(e.nr for e in ElErgebnis.query.filter_by(status='fest')) == list(range(1, 8))
        assert len(ER.kette(rt)) == 8
        assert ER.kette_pruefen(rt) == [] and ER.nummern_pruefen(rt) == [] and EL.kette_pruefen(rt) == []


def test_parallel_storno_und_vorgang_nie_beides_nach_storno(app, grund):
    from omn import eigenleistung_ergebnisse as ER
    from omn.models import ElErgebnis
    er = ElErgebnis(rechtstraeger_id=grund.id, status='entwurf', typ='hardware', bezeichnung='BioComm Node',
                    version='Rev 4', datum=date(2026, 11, 20), lizenz='CERN-OHL-S-2.0', stufe='intern',
                    erfasst_am=EL.jetzt(), erfasst_von='test')
    db.session.add(er)
    db.session.commit()
    ER.festschreiben(er, 'test')
    db.session.commit()
    eid = er.id
    ergebnis = _gleichzeitig(app, [
        lambda: ER.stornieren(db.session.get(ElErgebnis, eid), 'doppelt angelegt', 'test'),
        lambda: ER.lizenz_aendern(db.session.get(ElErgebnis, eid), 'CERN-OHL-W-2.0', '', date(2026, 12, 1),
                                  'Lizenz gelockert', 'test')])
    with app.app_context():
        rt = B.rechtstraeger()
        assert ER.kette_pruefen(rt) == []
        punkte = {t: z for _, _, p in [ER.pruefung(rt)] for t, z, _ in p}
        assert punkte['Angaben stimmig (Anfangswerte + Vorgänge)'] == 'ok', ergebnis


def _er_und_eintraege(rt, n=1):
    """Festes Ergebnis + n feste Eintraege (EL2b-Paralleltests)."""
    from omn import eigenleistung_ergebnisse as ER
    from omn.models import ElErgebnis
    er = ElErgebnis(rechtstraeger_id=rt.id, status='entwurf', typ='hardware', bezeichnung='BioComm Node',
                    version='Rev 4', datum=date(2026, 11, 20), lizenz='CERN-OHL-S-2.0', stufe='intern',
                    erfasst_am=EL.jetzt(), erfasst_von='test')
    db.session.add(er)
    db.session.commit()
    ER.festschreiben(er, 'test')
    ids = [_entwurf(rt, i) for i in range(n)]
    EL.festschreiben([db.session.get(ElEintrag, i) for i in ids], 'test')
    db.session.commit()
    return er.id, ids


def test_parallel_gleiche_verknuepfung_nur_einmal_aktiv(app, grund):
    from omn import eigenleistung_ergebnisse as ER
    from omn import eigenleistung_verknuepfung as VK
    from omn.models import ElErgebnis
    erid, (eid,) = _er_und_eintraege(grund)
    ergebnis = _gleichzeitig(app, [lambda: VK.verknuepfen(db.session.get(ElEintrag, eid),
                                                          db.session.get(ElErgebnis, erid), 'parallel verknüpft', 'test')
                                   for _ in range(4)])
    assert ergebnis.count('ok') == 1, ergebnis
    assert all(x == 'ok' or 'schon verknüpft' in x for x in ergebnis), ergebnis
    with app.app_context():
        rt = B.rechtstraeger()
        assert ER.kette_pruefen(rt) == [] and len(VK.aktive_ergebnisse(db.session.get(ElEintrag, eid))) == 1


def test_parallel_storno_und_verknuepfen_nie_aktiv_am_stornierten(app, grund):
    from omn import eigenleistung_ergebnisse as ER
    from omn import eigenleistung_verknuepfung as VK
    from omn.models import ElErgebnis, ElVerknuepfung
    erid, (eid,) = _er_und_eintraege(grund)
    ergebnis = _gleichzeitig(app, [
        lambda: EL.stornieren(db.session.get(ElEintrag, eid), 'doppelt erfasst', 'test'),
        lambda: VK.verknuepfen(db.session.get(ElEintrag, eid), db.session.get(ElErgebnis, erid), 'parallel', 'test'),
        lambda: ER.stornieren(db.session.get(ElErgebnis, erid), 'falsch angelegt', 'test')])
    assert not any(x.startswith('FEHLER') for x in ergebnis), ergebnis       # sauber abgelehnt, nicht nur DB-Fehler
    with app.app_context():
        rt = B.rechtstraeger()
        assert ER.kette_pruefen(rt) == [] and EL.kette_pruefen(rt) == [], ergebnis
        for k in ElVerknuepfung.query:                 # wenn verknuepft, dann VOR dem Storno (Reihenfolge der Kette)
            assert VK.zustand(k) in ('eintrag_storniert', 'ergebnis_storniert'), ergebnis
            e = db.session.get(ElEintrag, k.eintrag_id)
            s = VK.eintrag_storno(e)
            assert s is None or B._utc_text(s.festgeschrieben_am) >= B._utc_text(k.am)


def test_parallel_ergebnis_berichtigung_und_widerruf(app, grund):
    from omn import eigenleistung_ergebnisse as ER
    from omn import eigenleistung_verknuepfung as VK
    from omn.models import ElErgebnis
    erid, ids = _er_und_eintraege(grund, 3)
    for eid in ids:
        VK.verknuepfen(db.session.get(ElEintrag, eid), db.session.get(ElErgebnis, erid), 'Grundverknüpfung', 'test')
    db.session.commit()
    d = ER.berichtigung_anlegen(db.session.get(ElErgebnis, erid), 'Version falsch eingetragen', 'test')
    db.session.commit()
    did = d.id
    ergebnis = _gleichzeitig(app, [
        lambda: ER.festschreiben(db.session.get(ElErgebnis, did), 'test'),
        lambda: VK.widerrufen(db.session.get(ElEintrag, ids[0]), db.session.get(ElErgebnis, erid), 'parallel', 'test')])
    assert not any(x.startswith('FEHLER') for x in ergebnis), ergebnis       # sauber abgelehnt, nicht nur DB-Fehler
    with app.app_context():
        rt = B.rechtstraeger()
        assert ER.kette_pruefen(rt) == [], ergebnis
        punkte = {t: z for t, z, _ in ER.pruefung(rt)[2]}
        assert punkte['Je Eintrag und Ergebnis höchstens eine aktive Verknüpfung'] == 'ok', ergebnis
        assert punkte['Übernahmen und Übertragungen nachvollziehbar'] == 'ok', ergebnis
        for eid in ids:                                 # nie doppelt widerrufen, nie doppelt aktiv
            assert len(VK.aktive_ergebnisse(db.session.get(ElEintrag, eid))) <= 1, ergebnis


# ---------------------------------------------------------------------------------------------------------------
# Stufe EL3a: Jahresstaende + Kettenanker parallel
# ---------------------------------------------------------------------------------------------------------------

def _zwei_jahre(rt, monkeypatch):
    ids = [_entwurf(rt, 0, von=date(2025, 5, 2), bis=date(2025, 5, 2)), _entwurf(rt, 1)]
    db.session.commit()
    EL.festschreiben([db.session.get(ElEintrag, i) for i in ids], 'test')
    db.session.commit()
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(2027, 1, 5))
    return ids


def test_parallel_zweimal_stand1_nur_einer(app, grund, monkeypatch):
    """Zwei gleichzeitige „Stand 1 einfrieren“ desselben Jahres: einer gewinnt, der andere sieht Stand 1 und wird
    fachlich abgelehnt (Folgestand braucht einen Grund) -- nie zwei Stand 1, nie eine Luecke."""
    from omn import eigenleistung_jahresstand as JS
    from omn.models import ElJahresstand
    _zwei_jahre(grund, monkeypatch)
    ergebnis = sorted(_gleichzeitig(app, [lambda: JS.einfrieren(B.rechtstraeger(), 2025, None, 'test')] * 2))
    assert ergebnis[0].startswith('abgelehnt') and 'braucht einen Grund' in ergebnis[0] and ergebnis[1] == 'ok'
    with app.app_context():
        rt = B.rechtstraeger()
        assert [(s.jahr, s.nr, s.kette_nr) for s in ElJahresstand.query] == [(2025, 1, 1)]
        assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == []


def test_parallel_zwei_folgestaende_nur_einer(app, grund, monkeypatch):
    from omn import eigenleistung_jahresstand as JS
    from omn.models import ElJahresstand
    _zwei_jahre(grund, monkeypatch)
    JS.einfrieren(grund, 2025, None, 'test')
    db.session.commit()
    i = _entwurf(grund, 2, von=date(2025, 6, 3), bis=date(2025, 6, 3))
    db.session.commit()
    EL.festschreiben([db.session.get(ElEintrag, i)], 'test')
    db.session.commit()
    ergebnis = sorted(_gleichzeitig(app, [lambda: JS.einfrieren(B.rechtstraeger(), 2025, 'Nachtrag Juni', 'test')] * 2))
    assert ergebnis[0].startswith('abgelehnt') and 'nichts geändert' in ergebnis[0] and ergebnis[1] == 'ok'
    with app.app_context():
        rt = B.rechtstraeger()
        assert sorted((s.nr, s.kette_nr) for s in ElJahresstand.query) == [(1, 1), (2, 2)]
        assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == []


def test_parallel_verschiedene_jahre_kette_lueckenlos(app, grund, monkeypatch):
    from omn import eigenleistung_jahresstand as JS
    from omn.models import ElJahresstand
    _zwei_jahre(grund, monkeypatch)
    ergebnis = _gleichzeitig(app, [lambda: JS.einfrieren(B.rechtstraeger(), 2025, None, 'test'),
                                   lambda: JS.einfrieren(B.rechtstraeger(), 2026, None, 'test')])
    assert ergebnis == ['ok', 'ok']
    with app.app_context():
        rt = B.rechtstraeger()
        assert sorted(s.kette_nr for s in ElJahresstand.query) == [1, 2]
        assert {s.jahr: s.nr for s in ElJahresstand.query} == {2025: 1, 2026: 1}
        assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == []


def test_parallel_anker_nachreichen_umstufen_einfrieren(app, grund, monkeypatch):
    """Anker, Nachreichen, Umstufen und Einfrieren gleichzeitig: der Anker zeigt immer einen konsistenten Zeitpunkt
    (Listen-Pruefsummen passen hinterher), Jahresstaende rekonstruierbar."""
    from omn import eigenleistung_anker as EA
    from omn import eigenleistung_jahresstand as JS
    from omn.models import ElNachweis
    from test_eigenleistung_el1a import PDF, _Datei
    ids = _zwei_jahre(grund, monkeypatch)
    n = EL.nachweis_verweis_anlegen(db.session.get(ElEintrag, ids[0]), 'https://example.org/alt', 'test', nachgereicht=True)
    db.session.commit()
    nid = n.id

    def nachreichen():
        EL.nachweis_datei_speichern(db.session.get(ElEintrag, ids[1]), _Datei(PDF + b'p', 'p.pdf'), 'test',
                                    nachgereicht=True)

    ergebnis = _gleichzeitig(app, [
        lambda: EA.anker_speichern(B.rechtstraeger()),
        nachreichen,
        lambda: EL.stufe_aendern(db.session.get(ElNachweis, nid), 'vertraulich', 'enthält Namen', 'test'),
        lambda: JS.einfrieren(B.rechtstraeger(), 2025, None, 'test')])
    assert not any(x.startswith('FEHLER') for x in ergebnis), ergebnis
    with app.app_context():
        rt = B.rechtstraeger()
        assert EA.anker_pruefen(rt) == [], ergebnis
        assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == [], ergebnis


def test_parallel_nachreichen_vertauschte_commits_anker_bleibt_gueltig(app, grund, monkeypatch):
    """Zwei Nachtraege + Anker: Faden 0 reicht nach und committet erst spaet, Faden 1 reicht danach nach und committet
    sofort, der Anker entsteht dazwischen. Ohne Sperre bekaeme Faden 1 die groessere ID, committete zuerst, der Anker
    nimmt „bis ID n+1“ -- und nach dem spaeten Commit von Faden 0 passt die Liste nicht mehr. Mit Sperre wartet
    Faden 1 (und der Anker), die IDs entstehen in Commit-Reihenfolge."""
    import time

    from omn import eigenleistung_anker as EA
    ids = _zwei_jahre(grund, monkeypatch)

    def nachreichen(eid, text, warten_vorher=0.0, warten_nachher=0.0):
        def lauf():
            time.sleep(warten_vorher)
            EL.nachweis_verweis_anlegen(db.session.get(ElEintrag, eid), text, 'test', nachgereicht=True)
            db.session.flush()
            time.sleep(warten_nachher)
        return lauf

    def anker():
        time.sleep(0.4)
        EA.anker_speichern(B.rechtstraeger())

    ergebnis = _gleichzeitig(app, [nachreichen(ids[0], 'Laborbuch Seite 3', warten_nachher=0.8),
                                   nachreichen(ids[1], 'Mail vom 02.03.2026', warten_vorher=0.2), anker])
    assert ergebnis == ['ok', 'ok', 'ok'], ergebnis
    with app.app_context():
        rt = B.rechtstraeger()
        assert EA.anker_pruefen(rt) == []


def test_parallel_zwischenstaende_und_jahresstand_getrennt_nummeriert(app, grund, monkeypatch):
    """Nachtrag 07.12.2026 (Punkt 1): zwei gleichzeitige Zwischenstaende im laufenden Jahr + gleichzeitig Stand 1 des
    Vorjahres -> genau ein Zwischenstand (der andere: nichts geaendert), Stand 1 2025 bleibt Stand 1, Kette lueckenlos."""
    from omn import eigenleistung_jahresstand as JS
    from omn.models import ElJahresstand
    _zwei_jahre(grund, monkeypatch)
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(2026, 12, 6))
    ergebnis = sorted(_gleichzeitig(app, [
        lambda: JS.einfrieren(B.rechtstraeger(), 2026, None, 'test', 'zwischenstand'),
        lambda: JS.einfrieren(B.rechtstraeger(), 2026, None, 'test', 'zwischenstand'),
        lambda: JS.einfrieren(B.rechtstraeger(), 2025, None, 'test')]))
    assert ergebnis[0].startswith('abgelehnt') and 'nichts geändert' in ergebnis[0], ergebnis
    assert ergebnis[1:] == ['ok', 'ok']
    with app.app_context():
        rt = B.rechtstraeger()
        assert sorted((s.jahr, s.art, s.nr) for s in ElJahresstand.query) == [(2025, 'jahresstand', 1),
                                                                             (2026, 'zwischenstand', 1)]
        assert sorted(s.kette_nr for s in ElJahresstand.query) == [1, 2]
        assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == []
