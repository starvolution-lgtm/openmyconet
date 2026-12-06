"""Eigenleistungsdokumentation Stufe EL2b (06.12.2026): Verknuepfung Eintrag <-> Ergebnis, Auswertung je Ergebnis,
Jahresuebersicht „nach Ergebnis“, historischer Stand. Laeuft auf SQLite und PostgreSQL (parallel:
test_eigenleistung_parallel_pg.py).

Umsetzungsplan EL2b (freigegeben 06.12.2026) mit den Auflagen aus der Freigabe EL2a:
- Mehrfachverknuepfungen erhoehen NIE die Gesamtarbeitsleistung oder deren kalkulatorischen Gesamtwert;
- Storno und Berichtigung behandeln Verknuepfungen nachvollziehbar (Uebernahme vorausgewaehlt + abwaehlbar,
  Uebertragung = neue Verknuepfung + Widerruf mit Verweis, Storno widerruft nichts still);
- historischer Stand: Eintraege, Ergebnisse, Verknuepfungen, Widerrufe auf EINEM Zeitpunkt, BW eindeutig genannt;
- unbekannter Umfang wird ausgewiesen, nie als 0 Stunden gezaehlt; Beitraege Dritter getrennt und nie bewertet.
"""
from datetime import date, datetime, timedelta, timezone

import pytest
from conftest import eingeloggt
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_eigenleistung_el1a import _entwurf, _fest
from test_eigenleistung_el2a import ER_TABELLEN, HEUTE, _er_fest, _ergebnis, _ohne_schutz, _punkte

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_bewertung as BW
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_verknuepfung as VK
from omn import sporist
from omn.extensions import db
from omn.models import AdminAudit, ElEintrag, ElVerknuepfung, ElVerknuepfungWiderruf, ElVormerkung

TABELLEN_EL2 = (*ER_TABELLEN, 'el_vormerkung')


@pytest.fixture()
def rt(app, monkeypatch):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    r = B.rechtstraeger()
    EL.grunddaten_sicherstellen(r, 'test')
    EL.projektbeginn_setzen(r, date(2025, 1, 1), 'test')
    db.session.commit()
    return r


def _vk_fehler(fn, *a, **kw):
    with pytest.raises(EL.ElFehler) as f:
        fn(*a, **kw)
    db.session.rollback()
    return str(f.value)


def _verknuepfen(e, er, grund='gehört zu diesem Ergebnis'):
    neu = VK.verknuepfen(e, er, grund, 'test')
    db.session.commit()
    return neu


def _mit_vormerkung(rt, ergebnisse, **kw):
    e = _entwurf(rt, **kw)
    VK.vormerken(e, [er.id for er in ergebnisse], 'test')
    db.session.commit()
    return e


def _festschreiben_mit_vk(*entwuerfe, abgewaehlt=frozenset()):
    rt = B.rechtstraeger()
    neu = EL.festschreiben(list(entwuerfe), 'test')
    vk = VK.beim_festschreiben(rt, list(entwuerfe), 'test', abgewaehlt)
    db.session.commit()
    return neu, vk


def _werkstatt(rt):
    return EL.externe_person(rt, neuer_name='Werkstatt Beispiel', von='test')


class _Uhr:
    """Steuert EL.jetzt() (ueber B.jetzt) fuer den historischen Stand."""

    def __init__(self, monkeypatch, start):
        self.wert = start
        monkeypatch.setattr(B, 'jetzt', lambda: self.wert)

    def tag(self, d, stunde=12):
        self.wert = datetime(d.year, d.month, d.day, stunde, tzinfo=timezone.utc)


# --------------------------------------------------------------------------------------------------------------
# Vormerken (Entwurf) -> Festschreiben
# --------------------------------------------------------------------------------------------------------------

def test_vormerken_und_festschreiben_legt_verknuepfung_je_teil_an(rt):
    er1, er2 = _er_fest(_ergebnis(rt)), _er_fest(_ergebnis(rt, version='Rev 5'))
    e = _mit_vormerkung(rt, [er1, er2], zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4),
                        minuten=900, taetigkeit='Jahreswechsel')
    assert [x.id for x in VK.vormerkungen(e)] == [er1.id, er2.id]
    vorschau = VK.vorschau([e])[e.id]
    assert [x.id for x in vorschau['vormerkungen']] == [er1.id, er2.id] and vorschau['uebernahmen'] == []
    glieder_vorher = len(ER.kette(rt))
    neu, vk = _festschreiben_mit_vk(e)
    teile = [t for t in neu if t.art == 'eintrag']
    assert len(teile) == 2                                                       # Jahresteile 2025 + 2026
    assert len(vk) == 4 and {k.herkunft for k in vk} == {'erfassung'}           # je Teil und Ergebnis eine Zeile
    assert {(k.eintrag_id, k.ergebnis_id) for k in vk} == {(t.id, x.id) for t in teile for x in (er1, er2)}
    assert ElVormerkung.query.count() == 0                                        # Vormerkungen entfallen
    assert [g.ereignis for g in ER.kette(rt)][glieder_vorher:] == ['verknuepfung'] * 4
    assert ER.kette_pruefen(rt) == []
    assert len(VK.gruppen(VK.verknuepfungen_eintrag(teile[0]))) == 2              # eine Verknuepfung je Ergebnis
    assert {x.id for x in VK.aktive_ergebnisse(teile[1])} == {er1.id, er2.id}
    assert all(z == 'ok' for z, _ in _punkte(rt).values()), _punkte(rt)


def test_vormerken_nur_entwurf_und_nur_feste_aktive_ergebnisse(rt):
    er = _er_fest(_ergebnis(rt))
    entwurf_er = _ergebnis(rt, version='Rev 9')
    storniert = _er_fest(_ergebnis(rt, version='Rev 3'))
    ER.stornieren(storniert, 'doppelt angelegt', 'test')
    db.session.commit()
    e = _entwurf(rt)
    assert 'nicht stornierte' in _vk_fehler(VK.vormerken, e, [entwurf_er.id], 'test')
    assert 'nicht stornierte' in _vk_fehler(VK.vormerken, e, [storniert.id], 'test')
    VK.vormerken(e, [er.id, 'x', ''], 'test')                                       # Unsinn wird ignoriert
    db.session.commit()
    VK.vormerken(e, [], 'test')                                                      # abwaehlen
    db.session.commit()
    assert VK.vormerkungen(e) == []
    fest = _fest(_entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13)))[0]
    assert 'nur bei Entwürfen' in _vk_fehler(VK.vormerken, fest, [er.id], 'test')
    # Trigger: keine Vormerkung an einem festgeschriebenen Eintrag (auch nicht an den Funktionen vorbei)
    with pytest.raises(DBAPIError, match='Vormerkung nur an Entwuerfen'):
        db.session.execute(text(f'INSERT INTO el_vormerkung (eintrag_id, ergebnis_id, am) VALUES '
                                f'({fest.id}, {er.id}, CURRENT_TIMESTAMP)'))
        db.session.flush()
    db.session.rollback()
    # Vormerkung, die beim Festschreiben am Entwurf haengt, darf nicht „mitwandern“: Trigger auf UPDATE
    VK.vormerken(e, [er.id], 'test')
    db.session.commit()
    with pytest.raises(DBAPIError, match='Vormerkung nur an Entwuerfen'):
        db.session.execute(text(f'UPDATE el_vormerkung SET eintrag_id = {fest.id}'))
        db.session.flush()
    db.session.rollback()


def test_vorgemerktes_ergebnis_inzwischen_storniert_sperrt_festschreiben(rt):
    er = _er_fest(_ergebnis(rt))
    e = _mit_vormerkung(rt, [er])
    ER.stornieren(er, 'falsch angelegt', 'test')
    db.session.commit()
    assert VK.vorschau([e])[e.id]['fehler']
    EL.festschreiben([e], 'test')
    with pytest.raises(VK.VerknuepfungFehler, match='storniert'):
        VK.beim_festschreiben(rt, [e], 'test')
    db.session.rollback()
    assert db.session.get(ElEintrag, e.id).status == 'entwurf'                   # alles oder nichts


def test_entwurf_mit_vormerkung_loeschen(rt):
    er = _er_fest(_ergebnis(rt))
    e = _mit_vormerkung(rt, [er])
    EL.entwurf_loeschen(e)
    db.session.commit()
    assert ElVormerkung.query.count() == 0 and ElEintrag.query.count() == 0


# --------------------------------------------------------------------------------------------------------------
# Nachtraeglich verknuepfen + widerrufen
# --------------------------------------------------------------------------------------------------------------

def test_nachtraeglich_verknuepfen_und_widerrufen(rt):
    er = _er_fest(_ergebnis(rt))
    e = _fest(_entwurf(rt))[0]
    assert 'Grund' in _vk_fehler(VK.verknuepfen, e, er, 'kurz', 'test')
    k = _verknuepfen(e, er)[0]
    assert (k.herkunft, k.nachtraeglich, k.grund) == ('nachtraeglich', True, 'gehört zu diesem Ergebnis')
    assert 'schon verknüpft' in _vk_fehler(VK.verknuepfen, e, er, 'noch einmal verknüpft', 'test')
    assert 'Grund' in _vk_fehler(VK.widerrufen, e, er, '', 'test')
    VK.widerrufen(e, er, 'falsches Ergebnis gewählt', 'test')
    db.session.commit()
    assert VK.zustand(k) == 'widerrufen' and VK.aktive_ergebnisse(e) == []
    assert 'nicht (mehr) aktiv' in _vk_fehler(VK.widerrufen, e, er, 'noch einmal widerrufen', 'test')
    k2 = _verknuepfen(e, er, 'doch richtig, erneut verknüpft')[0]                   # neu verknuepfen erlaubt
    assert k2.id != k.id and VK.ist_aktiv(k2) and not VK.ist_aktiv(k)
    assert [g.ereignis for g in ER.kette(rt)][-3:] == ['verknuepfung', 'widerruf', 'verknuepfung']
    assert ER.kette_pruefen(rt) == []
    # Entwuerfe, stornierte Ergebnisse, stornierte Eintraege: gesperrt
    entwurf = _entwurf(rt, von=date(2026, 3, 14), bis=date(2026, 3, 14))
    assert 'festgeschriebene Einträge' in _vk_fehler(VK.verknuepfen, entwurf, er, 'Grund genug', 'test')
    er_entwurf = _ergebnis(rt, version='Rev 7')
    assert 'festgeschriebenen Ergebnis' in _vk_fehler(VK.verknuepfen, e, er_entwurf, 'Grund genug', 'test')
    alt = _er_fest(_ergebnis(rt, version='Rev 3'))
    d = ER.berichtigung_anlegen(alt, 'Version falsch eingetragen', 'test')
    db.session.commit()
    _er_fest(d)
    assert f'Berichtigung {ER.nummer(d)}' in _vk_fehler(VK.verknuepfen, e, alt, 'Grund genug', 'test')
    e2 = _fest(_entwurf(rt, von=date(2026, 3, 15), bis=date(2026, 3, 15)))[0]
    EL.stornieren(e2, 'doppelt erfasst', 'test')
    db.session.commit()
    assert 'storniert' in _vk_fehler(VK.verknuepfen, e2, er, 'Grund genug', 'test')


def test_nummer_lesen(rt):
    e = _fest(_entwurf(rt))[0]
    assert VK.eintrag_nach_nummer(rt, ' el-2026-1 ').id == e.id
    assert 'gibt es nicht' in _vk_fehler(VK.eintrag_nach_nummer, rt, 'EL-2026-0099')
    assert 'Eintragsnummer' in _vk_fehler(VK.eintrag_nach_nummer, rt, 'ER-2026-0001')
    s = EL.stornieren(e, 'doppelt erfasst', 'test')[0]
    db.session.commit()
    assert 'Storno' in _vk_fehler(VK.eintrag_nach_nummer, rt, EL.nummer(s))


# --------------------------------------------------------------------------------------------------------------
# Storno + Berichtigung
# --------------------------------------------------------------------------------------------------------------

def test_eintrag_storno_deaktiviert_ohne_stillen_widerruf(rt):
    er = _er_fest(_ergebnis(rt))
    e = _fest(_entwurf(rt))[0]
    k = _verknuepfen(e, er)[0]
    assert VK.auswertung(er, None)['summen']['gesamt'] == 120
    EL.stornieren(e, 'doppelt erfasst', 'test')
    db.session.commit()
    assert VK.zustand(k) == 'eintrag_storniert'
    assert ElVerknuepfungWiderruf.query.count() == 0                               # nichts verschwindet still
    assert VK.auswertung(er, None)['summen']['gesamt'] == 0
    g = VK.gruppen(VK._zeilen(ergebnis_id=er.id))
    assert len(g) == 1 and g[0]['zustand'] == 'eintrag_storniert'               # bleibt sichtbar
    assert all(z == 'ok' for z, _ in _punkte(rt).values()), _punkte(rt)


def test_eintrag_berichtigung_uebernimmt_vorausgewaehlt_und_abwaehlbar(rt):
    er1, er2 = _er_fest(_ergebnis(rt)), _er_fest(_ergebnis(rt, version='Rev 5'))
    e = _fest(_entwurf(rt))[0]
    alt1 = _verknuepfen(e, er1)[0]
    _verknuepfen(e, er2)
    d = EL.berichtigung_anlegen(e, 'Dauer war falsch', 'test')
    d.minuten = 180
    db.session.commit()
    angebot = VK.vorschau([d])[d.id]
    assert [(x.id, h) for x, _, h in angebot['uebernahmen']] == [(er1.id, None), (er2.id, None)]
    assert angebot['original'].id == e.id
    neu, vk = _festschreiben_mit_vk(d, abgewaehlt={f'{d.id}:{er2.id}'})
    assert len(vk) == 1
    k = vk[0]
    assert (k.ergebnis_id, k.herkunft, k.uebernommen_von_id) == (er1.id, 'uebernahme', alt1.id)
    assert EL.nummer(e) in k.grund
    assert VK.zustand(alt1) == 'eintrag_storniert' and ElVerknuepfungWiderruf.query.count() == 0
    berichtigt = next(t for t in neu if t.art == 'eintrag')
    assert [x.id for x in VK.aktive_ergebnisse(berichtigt)] == [er1.id]          # er2 bewusst abgewaehlt
    assert VK.auswertung(er1, None)['summen']['gesamt'] == 180
    assert VK.auswertung(er2, None)['summen']['gesamt'] == 0
    assert all(z == 'ok' for z, _ in _punkte(rt).values()), _punkte(rt)
    assert ER.kette_pruefen(rt) == []


def test_eintrag_berichtigung_storniertes_ergebnis_wird_genannt_nicht_uebernommen(rt):
    er = _er_fest(_ergebnis(rt))
    e = _fest(_entwurf(rt))[0]
    _verknuepfen(e, er)
    erb = ER.berichtigung_anlegen(er, 'Version falsch eingetragen', 'test')
    db.session.commit()
    _er_fest(erb)                                    # uebertraegt die Verknuepfung auf erb
    assert [x.id for x in VK.aktive_ergebnisse(e)] == [erb.id]
    d = EL.berichtigung_anlegen(e, 'Dauer war falsch', 'test')
    db.session.commit()
    angebot = VK.uebernahme_angebot(d)
    assert [(x.id, h) for x, _, h in angebot] == [(erb.id, None)]                  # der widerrufene alte fehlt
    # ohne Uebertragung: alte Verknuepfung bleibt am stornierten Ergebnis -> Hinweis, keine Uebernahme
    er3 = _er_fest(_ergebnis(rt, version='Rev 6'))
    e3 = _fest(_entwurf(rt, von=date(2026, 3, 20), bis=date(2026, 3, 20)))[0]
    _verknuepfen(e3, er3)
    erb3 = ER.berichtigung_anlegen(er3, 'Version falsch eingetragen', 'test')
    db.session.commit()
    ER.festschreiben(erb3, 'test', {str(e3.id)})
    db.session.commit()
    d3 = EL.berichtigung_anlegen(e3, 'Dauer war falsch', 'test')
    db.session.commit()
    (x, _, hinweis), = VK.uebernahme_angebot(d3)
    assert x.id == er3.id and 'storniert' in hinweis and ER.nummer(erb3) in hinweis
    _, vk = _festschreiben_mit_vk(d3)
    assert vk == []


def test_ergebnis_berichtigung_uebertraegt_mit_widerruf_und_verweis(rt):
    er = _er_fest(_ergebnis(rt))
    e1 = _fest(_entwurf(rt))[0]
    e2 = _fest(_entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13)))[0]
    k1, = _verknuepfen(e1, er)
    k2, = _verknuepfen(e2, er)
    d = ER.berichtigung_anlegen(er, 'Version falsch eingetragen', 'test')
    db.session.commit()
    assert {g['wurzel'].id for g in VK.uebertragung_angebot(d)} == {e1.id, e2.id}
    glieder = ER.festschreiben(d, 'test', {str(e2.id)})
    db.session.commit()
    assert glieder[-1].ereignis == 'ergebnis'
    neu = ElVerknuepfung.query.filter_by(ergebnis_id=d.id).one()
    assert (neu.eintrag_id, neu.herkunft, neu.uebernommen_von_id) == (e1.id, 'uebernahme', k1.id)
    w = VK.widerruf_von(k1)
    assert w is not None and ER.nummer(d) in w.grund and VK.zustand(k1) == 'widerrufen'
    assert VK.zustand(k2) == 'ergebnis_storniert' and VK.widerruf_von(k2) is None          # abgewaehlt: bleibt
    assert [g.ereignis for g in ER.kette(rt)][-4:] == ['vorgang', 'ergebnis', 'verknuepfung', 'widerruf']
    assert ER.kette_pruefen(rt) == []
    punkte = _punkte(rt)
    assert punkte['Hinweise zu Verknüpfungen'][0] == 'hinweis'
    assert any(EL.nummer(e2) in m and ER.nummer(d) in m for m in punkte['Hinweise zu Verknüpfungen'][1])
    assert all(z == 'ok' for t, (z, _) in punkte.items() if t != 'Hinweise zu Verknüpfungen'), punkte
    # nicht uebertragene Gruppe spaeter nachtraeglich verknuepfen
    _verknuepfen(e2, d, 'nachträglich auf die Berichtigung')
    assert VK.auswertung(d, None)['gruppen'] == 2


def test_jahresteile_gemeinsam_verknuepft_und_widerrufen(rt):
    er = _er_fest(_ergebnis(rt))
    e = _fest(_entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=900,
                       taetigkeit='Jahreswechsel'))[0]
    assert len(_verknuepfen(e, er)) == 2
    teil2 = EL.gruppe(e)[1]
    VK.widerrufen(teil2, er, 'falsches Ergebnis gewählt', 'test')                    # ueber den zweiten Teil
    db.session.commit()
    assert ElVerknuepfungWiderruf.query.count() == 2
    assert VK.auswertung(er, None)['eintraege'] == []
    # Gegenprobe: nur ein Teil aktiv -> Pruefung rot
    _verknuepfen(e, er, 'wieder richtig verknüpft')
    k = ElVerknuepfung.query.filter_by(eintrag_id=teil2.id).order_by(ElVerknuepfung.id.desc()).first()
    db.session.add(ElVerknuepfungWiderruf(verknuepfung_id=k.id, grund='nur ein Teil', am=EL.jetzt(), von='x'))
    db.session.commit()
    assert _punkte(rt)['Jahresteile gemeinsam verknüpft und widerrufen'][0] == 'fehler'


# --------------------------------------------------------------------------------------------------------------
# Auswertung je Ergebnis, unbekannter Umfang, historischer Stand
# --------------------------------------------------------------------------------------------------------------

def test_auswertung_dritte_getrennt_und_unbekannter_umfang_ausgewiesen(rt):
    from test_eigenleistung_el1b import _bw, _satz
    er = _er_fest(_ergebnis(rt))
    w = _werkstatt(rt)
    eigen = _fest(_entwurf(rt))[0]
    ki = _fest(_entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13), herkunft='ki', ki_werkzeug='Claude',
                        ki_art='code', minuten=60))[0]
    dritt = _fest(_entwurf(rt, von=date(2026, 3, 14), bis=date(2026, 3, 14), herkunft='dritter', person_id=w.id,
                           beitragsart='kooperation', minuten=240))[0]
    unbekannt = _fest(_entwurf(rt, von=date(2026, 3, 15), bis=date(2026, 3, 15), herkunft='dritter', person_id=w.id,
                               beitragsart='kooperation', minuten=None))[0]
    for e in (eigen, ki, dritt, unbekannt):
        _verknuepfen(e, er)
    _satz(rt, 4500)
    bw = _bw(rt)
    a = VK.auswertung(er, bw)
    s = a['summen']
    assert (s['gesamt'], s['eigen'], s['ki'], s['dritter'], s['unbekannt']) == (180, 120, 60, 240, 1)
    assert a['wert'] == {'cent': 13500, 'bewertete_minuten': 180, 'ohne_satz_minuten': 0}   # nie Dritte
    werkstatt = next(b for b in a['beteiligte'] if b['herkunft'] == 'dritter')
    assert (werkstatt['minuten'], werkstatt['unbekannt'], werkstatt['eintraege'], werkstatt['teile']) == (240, 1, 2, 2)
    assert a['gruppen'] == 4 and a['von'] == date(2026, 3, 12) and a['bis'] == date(2026, 3, 15)


def test_historischer_stand_ein_zeitpunkt_und_bw_eindeutig(rt, monkeypatch):
    from test_eigenleistung_el1b import _bw, _satz
    uhr = _Uhr(monkeypatch, datetime(2026, 11, 1, 12, tzinfo=timezone.utc))
    uhr.tag(date(2026, 11, 1))
    er = _er_fest(_ergebnis(rt, datum=date(2026, 10, 20)))
    e1 = _fest(_entwurf(rt))[0]
    _verknuepfen(e1, er)
    _satz(rt, 4500)
    bw1 = _bw(rt)
    uhr.tag(date(2026, 11, 10))
    e2 = _fest(_entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13), minuten=60))[0]
    _verknuepfen(e2, er)
    uhr.tag(date(2026, 11, 20))
    VK.widerrufen(e1, er, 'gehört doch nicht dazu', 'test')
    db.session.commit()
    _satz(rt, 6000, ab=date(2026, 1, 1))
    bw2 = _bw(rt, 'Neuer Satz')
    uhr.tag(date(2026, 11, 25))
    EL.stornieren(e2, 'doppelt erfasst', 'test')
    db.session.commit()

    def stand(tag, nr=None):
        z = VK.stichtag_grenze(tag)
        bw, hinweis = VK.bewertung_waehlen(rt, nr, z)
        a = VK.auswertung(er, bw, z)
        return a['summen']['gesamt'], a['wert']['cent'], bw.nr if bw else None, hinweis

    assert stand(date(2026, 10, 31)) == (0, 0, None, None)                         # vor allem
    assert stand(date(2026, 11, 1)) == (120, 9000, bw1.nr, None)
    assert stand(date(2026, 11, 10)) == (180, 13500, bw1.nr, None)                 # e1 + e2, alte BW
    assert stand(date(2026, 11, 20)) == (60, 6000, bw2.nr, None)                   # e1 widerrufen, neue BW
    assert stand(date(2026, 11, 25)) == (0, 0, bw2.nr, None)                       # e2 storniert
    gesamt, cent, nr, hinweis = stand(date(2026, 11, 10), nr=bw2.nr)                # nachtraegliche Bewertung
    assert (gesamt, cent, nr) == (180, 18000, bw2.nr) and 'nach dem Stichtag' in hinweis
    assert VK.bewertung_waehlen(rt, 99, None) == (None, None)
    # Zustand je Verknuepfung damals vs. heute
    k1 = ElVerknuepfung.query.filter_by(eintrag_id=e1.id).one()
    k2 = ElVerknuepfung.query.filter_by(eintrag_id=e2.id).one()
    assert [VK.zustand(k2, VK.stichtag_grenze(t)) for t in (date(2026, 11, 1), date(2026, 11, 10), date(2026, 11, 25))] \
        == ['noch_nicht', 'aktiv', 'eintrag_storniert']
    assert VK.zustand(k1, VK.stichtag_grenze(date(2026, 11, 19))) == 'aktiv' and VK.zustand(k1) == 'widerrufen'
    # Eintraege und Ergebnis auf demselben Zeitpunkt
    assert [e.id for e in VK.eintraege_damals(rt, VK.stichtag_grenze(date(2026, 11, 1)))] == [e1.id]
    assert VK.ergebnis_damals(er, VK.stichtag_grenze(date(2026, 10, 31)))['fest'] is False
    damals = VK.ergebnis_damals(er, VK.stichtag_grenze(date(2026, 11, 10)))
    assert damals['fest'] and not damals['storniert'] and damals['glied'] == 3


def test_jahr_nach_ergebnis_mit_plus_ohne_gleich_gesamt(rt):
    from test_eigenleistung_el1b import _bw, _satz
    er1, er2 = _er_fest(_ergebnis(rt)), _er_fest(_ergebnis(rt, version='Rev 5'))
    e1 = _fest(_entwurf(rt))[0]
    e2 = _fest(_entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13), minuten=60))[0]
    _fest(_entwurf(rt, von=date(2026, 3, 14), bis=date(2026, 3, 14), minuten=30))
    _verknuepfen(e1, er1)
    _verknuepfen(e1, er2)                                                            # Mehrfachverknuepfung
    _verknuepfen(e2, er1)
    _satz(rt, 4500)
    bw = _bw(rt)
    j = VK.jahr_nach_ergebnis(rt, 2026, bw)
    gesamt = EL.summen(BW.eintraege_jahr(rt, 2026))
    assert gesamt['gesamt'] == 210
    assert (j['mit']['gesamt'], j['ohne']['gesamt'], j['mit_anzahl'], j['ohne_anzahl']) == (180, 30, 2, 1)
    assert j['mit_wert']['cent'] + j['ohne_wert']['cent'] == BW.bewertung_summe(BW.eintraege_jahr(rt, 2026), bw)['cent']
    zeilen = {er.id: (s['gesamt'], anzahl) for er, s, _, anzahl in j['zeilen']}
    assert zeilen == {er1.id: (180, 2), er2.id: (120, 1)}
    assert sum(z[0] for z in zeilen.values()) > gesamt['gesamt']                    # darum keine Summenzeile


# --------------------------------------------------------------------------------------------------------------
# Kette, Pruefung, Schutz
# --------------------------------------------------------------------------------------------------------------

def test_kette_erkennt_manipulation_an_verknuepfung_und_widerruf(rt):
    er = _er_fest(_ergebnis(rt))
    e = _fest(_entwurf(rt))[0]
    _verknuepfen(e, er)
    VK.widerrufen(e, er, 'falsches Ergebnis gewählt', 'test')
    db.session.commit()
    assert ER.kette_pruefen(rt) == []
    _ohne_schutz('el_verknuepfung', 'el_verknuepfung_schutz', "UPDATE el_verknuepfung SET herkunft = 'erfassung'")
    assert any('Glied 2' in f for f in ER.kette_pruefen(rt))
    _ohne_schutz('el_verknuepfung', 'el_verknuepfung_schutz', "UPDATE el_verknuepfung SET herkunft = 'nachtraeglich'")
    assert ER.kette_pruefen(rt) == []
    _ohne_schutz('el_verknuepfung_widerruf', 'el_verknuepfung_widerruf_schutz',
                 "UPDATE el_verknuepfung_widerruf SET grund = 'anderer Grund'")
    assert any('Glied 3' in f for f in ER.kette_pruefen(rt))
    _ohne_schutz('el_verknuepfung_widerruf', 'el_verknuepfung_widerruf_schutz',
                 "UPDATE el_verknuepfung_widerruf SET grund = 'falsches Ergebnis gewählt'")
    assert ER.kette_pruefen(rt) == []
    # Verknuepfung ohne Kettenglied (an der Funktion vorbei angelegt)
    e2 = _fest(_entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13)))[0]
    db.session.add(ElVerknuepfung(eintrag_id=e2.id, ergebnis_id=er.id, herkunft='nachtraeglich',
                                  grund='am Glied vorbei', am=EL.jetzt(), von='x'))
    db.session.commit()
    assert any('0 Kettenglieder statt genau einem' in f for f in ER.kette_pruefen(rt))
    assert _punkte(rt)['Ergebnis-Kette vollständig und unverändert'][0] == 'fehler'


def test_trigger_schuetzen_verknuepfung_und_widerruf(rt):
    er = _er_fest(_ergebnis(rt))
    e = _fest(_entwurf(rt))[0]
    _verknuepfen(e, er)
    VK.widerrufen(e, er, 'falsches Ergebnis gewählt', 'test')
    db.session.commit()
    for sql in ("UPDATE el_verknuepfung SET herkunft = 'erfassung'", 'UPDATE el_verknuepfung SET uebernommen_von_id = 1',
                'DELETE FROM el_verknuepfung', "UPDATE el_verknuepfung_widerruf SET grund = 'x'"):
        with pytest.raises(DBAPIError):
            db.session.execute(text(sql))
            db.session.flush()
        db.session.rollback()


def test_pruefung_erkennt_doppelt_aktiv_und_uebernahme_ohne_verweis(rt):
    er = _er_fest(_ergebnis(rt))
    e = _fest(_entwurf(rt))[0]
    _verknuepfen(e, er)
    assert all(z == 'ok' for t, (z, _) in _punkte(rt).items()), _punkte(rt)
    for herkunft, grund in (('nachtraeglich', 'doppelt angelegt'), ('uebernahme', 'ohne Verweis')):
        k = ElVerknuepfung(eintrag_id=e.id, ergebnis_id=er.id, herkunft=herkunft, grund=grund, am=EL.jetzt(),
                           von='x')
        db.session.add(k)
        db.session.flush()
        ER.glied_anlegen(rt, 'verknuepfung', k.am, ergebnis_id=er.id, verknuepfung_id=k.id)
        db.session.commit()
    punkte = _punkte(rt)
    assert punkte['Je Eintrag und Ergebnis höchstens eine aktive Verknüpfung'][0] == 'fehler'
    assert punkte['Übernahmen und Übertragungen nachvollziehbar'][0] == 'fehler'
    assert ER.kette_pruefen(rt) == []                                   # die Kette ist intakt, die Regeln nicht


def test_unique_vormerkung(rt):
    er = _er_fest(_ergebnis(rt))
    e = _mit_vormerkung(rt, [er])
    db.session.add(ElVormerkung(eintrag_id=e.id, ergebnis_id=er.id, am=EL.jetzt(), von='x'))
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


# --------------------------------------------------------------------------------------------------------------
# Pflichttest: Mehrfachverknuepfungen aendern keine Gesamtzahl, keinen Wert, keine EL1-/Finanzdaten
# --------------------------------------------------------------------------------------------------------------

def test_pflicht_mehrfachverknuepfungen_lassen_summen_finanzen_und_el1_byte_gleich(app, client, superadmin,
                                                                                    monkeypatch):
    from test_buchhaltung_b3a import _alle, _jahr_2026
    from test_eigenleistung_el1b import _finanzstand, _viel_eigenleistung

    from omn import jahresabschluss as J
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    rt = B.rechtstraeger()
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    EL.grunddaten_sicherstellen(rt, 'test')
    EL.projektbeginn_setzen(rt, date(2025, 1, 1), 'test')
    db.session.commit()
    _viel_eigenleistung(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')

    def stand():
        erg = _finanzstand(client, rt)
        for t in db.metadata.sorted_tables:
            if t.name.startswith('el_') and t.name not in TABELLEN_EL2:
                zeilen = db.session.execute(t.select().order_by(*t.primary_key.columns)).all()
                erg[f'tabelle_{t.name}'] = repr([tuple(z) for z in zeilen])
        erg['el_kette'] = repr(EL.kette_pruefen(rt))
        erg['bw_kette'] = repr(BW.bw_kette_pruefen(rt))
        for bw in BW.bewertungen(rt):
            erg[f'seit_bw{bw.nr}'] = repr(BW.seit_projektbeginn(rt, bw))
            for jahr in (2025, 2026):
                erg[f'jahr{jahr}_bw{bw.nr}'] = repr(BW.jahresauswertung(rt, jahr, bw))
        erg['summen_aktiv'] = repr(EL.summen(EL.aktive(rt)))
        return erg

    vorher = stand()
    ergebnisse = [_er_fest(_ergebnis(rt, version=f'v{i}', datum=date(2026, 1 + i, 1))) for i in range(6)]
    eintraege = [e for e in EL.aktive(rt) if e.id == EL.wurzel_id(e)]
    for i, e in enumerate(eintraege):
        for er in ergebnisse[:1 + i % 6]:                                 # bis zu sechs Ergebnisse je Eintrag
            VK.verknuepfen(e, er, 'Mehrfachverknüpfung Pflichttest', 'test')
        if i % 11 == 0:
            VK.widerrufen(e, ergebnisse[0], 'Widerruf im Pflichttest', 'test')
    db.session.commit()
    d = ER.berichtigung_anlegen(ergebnisse[1], 'Berichtigung im Pflichttest', 'test')
    db.session.commit()
    ER.festschreiben(d, 'test')
    ER.stornieren(ergebnisse[2], 'Storno im Pflichttest', 'test')
    db.session.commit()
    bw = BW.aktuelle_bewertung(rt)
    # Sichten je Ergebnis zaehlen Eintraege mehrfach -- die Gesamtzahl bleibt trotzdem genau gleich
    je_ergebnis = sum(VK.auswertung(er, bw)['summen']['gesamt'] for er in ergebnisse)
    assert je_ergebnis > EL.summen(EL.aktive(rt))['gesamt']
    for jahr in (2025, 2026):
        j = VK.jahr_nach_ergebnis(rt, jahr, bw)
        g = EL.summen(BW.eintraege_jahr(rt, jahr))
        assert j['mit']['gesamt'] + j['ohne']['gesamt'] == g['gesamt']
        assert j['mit_wert']['cent'] + j['ohne_wert']['cent'] == BW.jahresauswertung(rt, jahr, bw)['wert']['cent']
    for pfad in ('/admin/eigenleistung/ergebnisse', f'/admin/eigenleistung/ergebnis/{ergebnisse[0].id}',
                 f'/admin/eigenleistung/ergebnis/{d.id}?stand=2026-12-06&bw=1', '/admin/eigenleistung/pruefung',
                 '/admin/eigenleistung', '/admin/eigenleistung/jahr/2026', '/admin/eigenleistung/jahr/2025',
                 f'/admin/eigenleistung/{eintraege[5].id}'):
        assert client.get(pfad).status_code == 200, pfad
    assert ER.kette_pruefen(rt) == []
    punkte = _punkte(rt)
    assert all(z == 'ok' for t, (z, _) in punkte.items() if t.startswith(('Je ', 'Verknüpfungen', 'Jahresteile',
                                                                           'Übernahmen', 'Keine Vormerkung'))), punkte
    nachher = stand()
    assert nachher.keys() == vorher.keys()
    for schluessel in vorher:
        assert nachher[schluessel] == vorher[schluessel], schluessel


def test_keine_finanz_oder_el1_tabelle_kennt_die_verknuepfung(app):
    from sqlalchemy import inspect
    insp = inspect(db.engine)
    for tabelle in ('buchung', 'beleg', 'fin_abgleich', 'fin_jahresabschluss', 'el_eintrag', 'el_bewertung'):
        assert not [f for f in insp.get_foreign_keys(tabelle)
                    if f['referred_table'] in ('el_verknuepfung', 'el_vormerkung')], tabelle


# --------------------------------------------------------------------------------------------------------------
# Oberflaeche
# --------------------------------------------------------------------------------------------------------------

def test_admin_ablauf(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    er = _er_fest(_ergebnis(rt))
    er2 = _er_fest(_ergebnis(rt, version='Rev 5'))
    assert 'name="ergebnis_ids"' in client.get('/admin/eigenleistung/neu').get_data(as_text=True)
    # Vormerken im Entwurf -> Festschreib-Vorschau zeigt es -> Festschreiben verknuepft
    e = _mit_vormerkung(rt, [er])
    seite = client.get(f'/admin/eigenleistung/festschreiben/vorschau?ids={e.id}').get_data(as_text=True)
    assert ER.nummer(er) in seite
    assert client.post('/admin/eigenleistung/festschreiben', data={'ids': [e.id]}).status_code == 302
    e = db.session.get(ElEintrag, e.id)
    assert e.status == 'fest' and [x.id for x in VK.aktive_ergebnisse(e)] == [er.id]
    # Detailseite: nachtraeglich verknuepfen + widerrufen
    assert client.get(f'/admin/eigenleistung/{e.id}').status_code == 200
    client.post(f'/admin/eigenleistung/{e.id}/verknuepfen', data={'ergebnis_id': er2.id, 'grund': 'kurz'})
    assert len(VK.aktive_ergebnisse(e)) == 1                                        # Grund zu kurz
    client.post(f'/admin/eigenleistung/{e.id}/verknuepfen', data={'ergebnis_id': er2.id,
                                                                   'grund': 'gehört auch zu Rev 5'})
    assert len(VK.aktive_ergebnisse(e)) == 2
    antwort = client.post(f'/admin/eigenleistung/{e.id}/verknuepfung/{er2.id}/widerrufen',
                          data={'grund': 'doch nur Rev 4', 'zurueck': 'ergebnis'})
    assert antwort.status_code == 302 and f'/ergebnis/{er2.id}' in antwort.headers['Location']
    assert [x.id for x in VK.aktive_ergebnisse(e)] == [er.id]
    # Ergebnis-Seite: per Nummer verknuepfen, Auswertung, Stand am + BW
    e2 = _fest(_entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13), minuten=60))[0]
    client.post(f'/admin/eigenleistung/ergebnis/{er.id}/verknuepfen', data={'eintrag': EL.nummer(e2),
                                                                             'grund': 'nachträglich zugeordnet'})
    assert {x.eintrag_id for x in ElVerknuepfung.query.filter_by(ergebnis_id=er.id)} == {e.id, e2.id}
    seite = client.get(f'/admin/eigenleistung/ergebnis/{er.id}').get_data(as_text=True)
    assert VK.HINWEIS_MEHRFACH in seite and '3 h' in seite and 'noch nicht bewertet' in seite
    seite = client.get(f'/admin/eigenleistung/ergebnis/{er.id}?stand=2026-01-01').get_data(as_text=True)
    assert '01.01.2026' in seite and 'noch nicht festgeschrieben' in seite
    seite = client.get(f'/admin/eigenleistung/ergebnis/{er2.id}').get_data(as_text=True)
    assert 'widerrufen' in seite and 'doch nur Rev 4' in seite
    assert client.get('/admin/eigenleistung/jahr/2026').status_code == 200
    # Eintrags-Berichtigung: Uebernahme vorausgewaehlt in der Vorschau, abgewaehlt -> keine Uebernahme
    d = EL.berichtigung_anlegen(e2, 'Dauer war falsch', 'test')
    db.session.commit()
    seite = client.get(f'/admin/eigenleistung/festschreiben/vorschau?ids={d.id}').get_data(as_text=True)
    assert f'value="{d.id}:{er.id}" checked' in seite and f'war mit {EL.nummer(e2)}' in seite
    client.post('/admin/eigenleistung/festschreiben', data={'ids': [d.id], 'uebernahme_angeboten': f'{d.id}:{er.id}'})
    d = db.session.get(ElEintrag, d.id)
    assert d.status == 'fest' and VK.verknuepfungen_eintrag(d) == []
    # Ergebnis-Berichtigung: Uebertragung vorausgewaehlt, Formular mit Auswahl
    erb = ER.berichtigung_anlegen(er, 'Version falsch eingetragen', 'test')
    db.session.commit()
    seite = client.get(f'/admin/eigenleistung/ergebnis/{erb.id}').get_data(as_text=True)
    assert f'name="uebertragen" value="{e.id}" checked' in seite
    client.post(f'/admin/eigenleistung/ergebnis/{erb.id}/festschreiben',
                data={'uebertragung_formular': '1', 'uebertragen': [str(e.id)]})
    assert [x.id for x in VK.aktive_ergebnisse(e)] == [erb.id]
    aktionen = [a.aktion for a in AdminAudit.query]
    assert aktionen.count('eigenleistung_verknuepfung') >= 4 and 'eigenleistung_verknuepfung_widerruf' in aktionen
    assert all(len(a) <= 40 for a in aktionen)
    assert ER.kette_pruefen(rt) == []
    assert client.get('/admin/eigenleistung/pruefung').status_code == 200


def test_nur_superadmin(rt, client, editor):
    er = _er_fest(_ergebnis(rt))
    e = _fest(_entwurf(rt))[0]
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    for pfad, daten in ((f'/admin/eigenleistung/{e.id}/verknuepfen', {'ergebnis_id': er.id, 'grund': 'Versuch'}),
                        (f'/admin/eigenleistung/ergebnis/{er.id}/verknuepfen', {'eintrag': EL.nummer(e),
                                                                                 'grund': 'Versuch'}),
                        (f'/admin/eigenleistung/{e.id}/verknuepfung/{er.id}/widerrufen', {'grund': 'Versuch'})):
        assert client.post(pfad, data=daten).status_code in (302, 403), pfad
    assert ElVerknuepfung.query.count() == 0


def test_stichtag_grenze_tagesende_berlin_exklusiv():
    """„Stand am“ = Tagesende Europe/Berlin (Robby 06.12.2026): exklusive Grenze = Beginn des naechsten lokalen Tags."""
    utc = timezone.utc
    erwartet = {date(2026, 3, 28): datetime(2026, 3, 28, 23, tzinfo=utc),      # Winterzeit (MEZ)
                date(2026, 3, 29): datetime(2026, 3, 29, 22, tzinfo=utc),      # Umstellung -> naechster Tag MESZ
                date(2026, 6, 30): datetime(2026, 6, 30, 22, tzinfo=utc),      # Sommerzeit
                date(2026, 10, 24): datetime(2026, 10, 24, 22, tzinfo=utc),
                date(2026, 10, 25): datetime(2026, 10, 25, 23, tzinfo=utc),    # Rueckstellung -> MEZ
                date(2026, 12, 31): datetime(2026, 12, 31, 23, tzinfo=utc)}    # Jahreswechsel
    for tag, grenze in erwartet.items():
        assert VK.stichtag_grenze(tag) == grenze, tag
    assert VK.stichtag_grenze(date(2026, 3, 29)) - VK.stichtag_grenze(date(2026, 3, 28)) == timedelta(hours=23)
    assert VK.stichtag_grenze(date(2026, 10, 25)) - VK.stichtag_grenze(date(2026, 10, 24)) == timedelta(hours=25)


def test_stand_am_grenzfaelle_sommerzeit_und_jahreswechsel(rt, monkeypatch):
    """Ereignisse genau an der Grenze: 23:59:59 deutscher Zeit zaehlt zum Tag, 00:00:00 schon zum naechsten."""
    utc = timezone.utc
    uhr = _Uhr(monkeypatch, datetime(2026, 3, 1, 10, tzinfo=utc))
    er = _er_fest(_ergebnis(rt, datum=date(2026, 2, 20)))
    e = [_fest(_entwurf(rt, von=date(2026, 2, 1 + i), bis=date(2026, 2, 1 + i), minuten=60))[0] for i in range(4)]
    for eintrag, zeit in ((e[0], datetime(2026, 3, 29, 21, 59, 59, tzinfo=utc)),     # 29.03. 23:59:59 MESZ
                          (e[1], datetime(2026, 3, 29, 22, 0, 0, tzinfo=utc)),       # 30.03. 00:00:00 MESZ
                          (e[2], datetime(2026, 12, 31, 22, 59, 59, tzinfo=utc)),    # 31.12. 23:59:59 MEZ
                          (e[3], datetime(2026, 12, 31, 23, 0, 0, tzinfo=utc))):     # 01.01.2027 00:00:00 MEZ
        uhr.wert = zeit
        _verknuepfen(eintrag, er)

    def gezaehlt(tag):
        return {x.id for x in VK.auswertung(er, None, VK.stichtag_grenze(tag))['eintraege']}

    assert gezaehlt(date(2026, 3, 29)) == {e[0].id}
    assert gezaehlt(date(2026, 3, 30)) == {e[0].id, e[1].id}
    assert gezaehlt(date(2026, 12, 31)) == {e[0].id, e[1].id, e[2].id}       # nach UTC-Regel waere es gleich,
    assert gezaehlt(date(2027, 1, 1)) == {x.id for x in e}                   # ab hier nicht mehr:
    uhr.wert = datetime(2026, 12, 31, 23, 30, tzinfo=utc)                    # 01.01.2027 00:30 deutscher Zeit
    VK.widerrufen(e[0], er, 'Widerruf in der Neujahrsnacht', 'test')
    db.session.commit()
    assert e[0].id in gezaehlt(date(2026, 12, 31))                           # UTC-Tag 31.12., Berlin schon 01.01.
    assert e[0].id not in gezaehlt(date(2027, 1, 1))
    k = ElVerknuepfung.query.filter_by(eintrag_id=e[1].id).one()
    assert VK.zustand(k, VK.stichtag_grenze(date(2026, 3, 29))) == 'noch_nicht'
    assert VK.zustand(k, VK.stichtag_grenze(date(2026, 3, 30))) == 'aktiv'
    assert VK.ergebnis_damals(er, VK.stichtag_grenze(date(2026, 2, 28)))['fest'] is False
    assert VK.ergebnis_damals(er, VK.stichtag_grenze(date(2026, 3, 1)))['fest'] is True


def test_beteiligte_eintraege_und_jahresteile_getrennt(rt, client, superadmin):
    er = _er_fest(_ergebnis(rt))
    w = _werkstatt(rt)
    woche = dict(zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4))
    eigen = _fest(_entwurf(rt, minuten=900, taetigkeit='Datenlabor über den Jahreswechsel', **woche))[0]
    dritt = _fest(_entwurf(rt, minuten=None, herkunft='dritter', person_id=w.id, beitragsart='kooperation',
                           taetigkeit='Werkstatt über den Jahreswechsel', **woche))[0]
    _verknuepfen(eigen, er)
    _verknuepfen(dritt, er)
    a = VK.auswertung(er, None)
    je = {b['herkunft']: b for b in a['beteiligte']}
    assert (je['eigen']['eintraege'], je['eigen']['teile'], je['eigen']['minuten']) == (1, 2, 900)
    assert (je['dritter']['eintraege'], je['dritter']['teile'], je['dritter']['unbekannt']) == (1, 2, 1)
    assert a['gruppen'] == 2 and len(a['eintraege']) == 4
    assert a['unbekannt_eintraege'] == 1                     # ein Eintrag, nicht zwei Jahresteile
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get(f'/admin/eigenleistung/ergebnis/{er.id}').get_data(as_text=True)
    assert '<th class="e-betrag">Jahresteile</th>' in seite and '+ 1 Beitrag mit unbekanntem Umfang' in seite
