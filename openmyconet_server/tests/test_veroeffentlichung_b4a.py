"""Veroeffentlichung „Finanzen & Transparenz“ Stufe B4a/EL4a (08.12.2026). Umsetzungsplan B4/EL4 mit P1-P6.

Laeuft auf SQLite und PostgreSQL. Schwerpunkt: Schutz vor Rueckrechnung (P1/P2) ueber ALLE Zahlen eines Stands und
alle frueheren Staende (auch zurueckgezogene, ueber Jahresgrenzen); keine Bestaetigung kann ihn uebergehen. Staende
entstehen nur vollstaendig (P5) -- dafuer setzen einzelne Tests einen Ersatz-Dateierzeuger ein, den es im Betrieb bis
Stufe B4b nicht gibt.

GEGENPROBE P1: `_erkennbar` prueft UNABHAENGIG vom Modul (eigene Matrix-Elimination ueber Brueche), ob sich aus den
gespeicherten Zusammensetzungen ALLER Staende (plus Kandidat) der Betrag einer Buchung bzw. die Summe eines
Unterstuetzers exakt errechnen laesst. Jeder Schutz-Test prueft zusaetzlich die Gegenrichtung: ohne die Massnahmen
des Systems WAERE der Betrag errechenbar.
"""
import json
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction

import pytest
from conftest import eingeloggt
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError
from test_buchhaltung_b3a import PDF, _alle, _fest, _tag
from test_eigenleistung_el1a import _Datei, _entwurf
from test_eigenleistung_el1a import _fest as _el_fest

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_jahresstand as JS
from omn import einstellungen as E
from omn import finanz_wiederherstellung as W
from omn import jahresabschluss as J
from omn import veroeffentlichung as V
from omn import veroeffentlichung_el as VE
from omn import veroeffentlichung_fin as VF
from omn import zahlungseingang as Z
from omn.anker_ausgabe import ausgabe as anker_ausgabe
from omn.buchhaltung_schutz import trigger_vorhanden
from omn.extensions import db
from omn.models import (AdminAudit, Buchung, ElVeroeffentlichung, FinKategorie, FinVeroeffentlichung,
                        Foerderer, Spende, VeroeffentlichungDatei, VeroeffentlichungRueckzug, Zahlungseingang)

JETZT = datetime(2027, 3, 1, 10, 0, tzinfo=timezone.utc)
SPAETER = JETZT + timedelta(days=31)


@pytest.fixture()
def rt(app, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    r = B.rechtstraeger()
    EL.grunddaten_sicherstellen(r, 'test')
    EL.projektbeginn_setzen(r, date(2025, 1, 1), 'test')
    db.session.commit()
    return r


@pytest.fixture()
def erzeuger(monkeypatch):
    """Ersatz fuer die Dateierzeugung aus Stufe B4b (P5): JSON + PDF in 5 Sprachen aus den oeffentlichen Zahlen."""
    def erzeugen(entwurf, rt):
        roh = V.kanonisch(entwurf['oeffentlich']).encode()
        return [('json', '--', 'stand.json', roh)] + [('pdf', s, f'stand_{s}.pdf', b'%PDF-1.4 ' + s.encode() + roh)
                                                      for s in V.SPRACHEN]
    monkeypatch.setitem(V.DATEI_ERZEUGER, 'fin', erzeugen)
    monkeypatch.setitem(V.DATEI_ERZEUGER, 'el', erzeugen)
    return erzeugen


# --------------------------------------------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------------------------------------------

def _zuwendung(rt, cent, tag, wer, kat='zuwendung'):
    return _fest(rt, 'einnahme', cent, tag, kat=kat, gegenpartei=wer)


def _fin(rt, jahr=2026, jetzt=JETZT, **optionen):
    return VF.vorschau(rt, jahr, optionen, jetzt=jetzt)


def _freigeben(rt, e, bereich='fin', jetzt=JETZT):
    s = V.freigeben(bereich, rt, e, e['vorschau_sha'], True, 'test', jetzt)
    db.session.commit()
    return s


def _sichtbar(e):
    return set(e['oeffentlich']['zeilen'])


def _drei_unterstuetzer(rt, tag0=date(2026, 3, 1), namen=('Alpha GmbH', 'Beta UG', 'Gamma e.V.')):
    return [_zuwendung(rt, 10000 + 1000 * i, tag0 + timedelta(days=i), wer) for i, wer in enumerate(namen)]


def _jahr(rt):
    """Drei Unterstuetzer, drei Ausgaben vom Projektkonto, eine Einlage."""
    b = _drei_unterstuetzer(rt)
    for i in range(3):
        b.append(_fest(rt, 'ausgabe', 2000 + 100 * i, date(2026, 4, 1 + i), gegenpartei='Elektronikhandel'))
    b.append(_fest(rt, 'einlage', 5000, date(2026, 5, 1)))
    return b


def _rang(zeilen, spalten):
    """Unabhaengige Gauss-Elimination (Matrix als Liste von Listen ueber Brueche)."""
    m = [[Fraction(z.get(s, 0)) for s in spalten] for z in zeilen]
    rang, spalte = 0, 0
    while rang < len(m) and spalte < len(spalten):
        pivot = next((i for i in range(rang, len(m)) if m[i][spalte] != 0), None)
        if pivot is None:
            spalte += 1
            continue
        m[rang], m[pivot] = m[pivot], m[rang]
        for i in range(len(m)):
            if i != rang and m[i][spalte] != 0:
                f = m[i][spalte] / m[rang][spalte]
                m[i] = [a - f * b for a, b in zip(m[i], m[rang], strict=True)]
        rang += 1
        spalte += 1
    return rang


def _erkennbar(zusammensetzungen, ziel):
    """Laesst sich das Ziel (Funktional {baustein: koeffizient}) aus allen veroeffentlichten Zeilen exakt errechnen?
    Bausteine = Variablen x_b (1 = vorhanden); eine Zeile ist sum(beitrag_b * x_b)."""
    zeilen = [dict(z) for zus in zusammensetzungen for z in zus['zeilen'].values()]
    spalten = sorted({b for z in zeilen for b in z} | set(ziel))
    return _rang([*zeilen, ziel], spalten) == _rang(zeilen, spalten)


def _alle_zus(rt, bereich='fin', kandidat=None):
    liste = [json.loads(s.zusammensetzung) for s in V.staende(bereich, rt)]
    return liste + ([kandidat['zusammensetzung']] if kandidat is not None else [])


def _buchung_erkennbar(rt, b, kandidat=None):
    return _erkennbar(_alle_zus(rt, kandidat=kandidat), {f'B{b.id}': b.betrag_cent})


def _ohne_schutz(rt, jahr, kandidat):
    """Gegenrichtung: alle Zeilen des Kandidaten-Grundzustands ohne Massnahmen (wie ohne Pruefung veroeffentlicht)."""
    roh, _ = VF.rohzeilen(rt, jahr, kandidat['stichtag'], kandidat['positionen']['kette_bis'])
    kat = {k.id: k.schluessel for k in FinKategorie.query.all()}
    alles = VF.zeilen(roh, {'weitere_e': [], 'weitere_a': [], 'aus': []}, kat)
    return {'zusammensetzung': {'zeilen': alles}}


# --------------------------------------------------------------------------------------------------------------
# Grundlagen, P5
# --------------------------------------------------------------------------------------------------------------

def test_vorschau_aendert_nichts_und_zahlen_stimmen(rt):
    _jahr(rt)
    vorher = Buchung.query.count()
    e = _fin(rt, eigene_frei=True)
    assert Buchung.query.count() == vorher and FinVeroeffentlichung.query.count() == 0
    z = e['oeffentlich']['zeilen']
    assert e['art'] == 'vorlaeufig' and e['stichtag'] == date(2026, 12, 20)
    assert z['einnahmen'] == 330 and z['ausgaben'] == 63 and z['private_geldleistung'] == 50
    assert z['geldbestand'] == 330 - 63 + 50 and z['frei'] == z['geldbestand'] and z['uebertrag'] == 0
    assert e['pruefbericht']['status'] == 'vollstaendig' and not e['fehler']
    g = B.gegenueberstellung(rt, 2026)
    assert VF.euro(g['geldbestand']) == z['geldbestand'] and VF.euro(g['einnahmen']) == z['einnahmen']


def test_freigabe_ohne_dateien_abgelehnt_p5(rt):
    _jahr(rt)
    e = _fin(rt, eigene_frei=True)
    e['dateien'] = None
    with pytest.raises(V.VeroeffentlichungFehler, match='JSON und PDF in allen fünf'):
        V.freigeben('fin', rt, e, e['vorschau_sha'], True, 'test', JETZT)
    db.session.rollback()
    assert FinVeroeffentlichung.query.count() == 0 and VeroeffentlichungDatei.query.count() == 0


def test_unvollstaendige_dateien_abgelehnt_p5(rt, monkeypatch):
    _jahr(rt)
    monkeypatch.setitem(V.DATEI_ERZEUGER, 'fin', lambda e, r: [('json', '--', 'x.json', b'{}'),
                                                              ('pdf', 'de', 'x.pdf', b'%PDF')])
    e = _fin(rt, eigene_frei=True)
    with pytest.raises(V.VeroeffentlichungFehler, match='nur vollständig'):
        V.freigeben('fin', rt, e, e['vorschau_sha'], True, 'test', JETZT)
    db.session.rollback()
    assert FinVeroeffentlichung.query.count() == 0


def test_freigabe_mit_dateien_legt_vollstaendigen_stand_an(rt, erzeuger):
    _jahr(rt)
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    assert (s.jahr, s.nr, s.kette_nr, s.art) == (2026, 1, 1, 'vorlaeufig')
    assert sorted((d.art, d.sprache) for d in V.dateien_von('fin', s)) == sorted(V.DATEIEN_SOLL)
    assert V.kette_pruefen('fin', rt) == [] and VF.neu_berechnen(rt, s) == []
    assert json.loads(s.oeffentlich)['nr'] == 1


def test_freigabe_braucht_haken_und_unveraenderte_vorschau(rt, erzeuger):
    _jahr(rt)
    e = _fin(rt, eigene_frei=True)
    with pytest.raises(V.VeroeffentlichungFehler, match='bestätigen'):
        V.freigeben('fin', rt, e, e['vorschau_sha'], False, 'test', JETZT)
    _zuwendung(rt, 777, date(2026, 12, 1), 'Delta AG')
    neu = _fin(rt, eigene_frei=True)
    with pytest.raises(V.VeroeffentlichungFehler, match='Seit der Vorschau'):
        V.freigeben('fin', rt, neu, e['vorschau_sha'], True, 'test', JETZT)
    db.session.rollback()
    assert FinVeroeffentlichung.query.count() == 0


def test_oeffentlich_enthaelt_nichts_internes(rt, erzeuger):
    """Keine Buchungsnummer, Gegenpartei, Anzahl, Konto, Bereich, Monat -- weder in den Zahlen noch in den Dateien."""
    b = _jahr(rt)
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    text_ = s.oeffentlich + ''.join(d.inhalt.decode('latin-1') for d in V.dateien_von('fin', s))
    for verboten in ('Alpha', 'Beta', 'Gamma', 'Elektronik', 'B-2026', 'anzahl', 'konto', 'bereich_id', 'monat',
                     'zusammensetzung', 'pruefbericht', f'B{b[0].id}"'):
        assert verboten.lower() not in text_.lower(), verboten
    assert set(json.loads(s.oeffentlich)) == {'format', 'bereich', 'jahr', 'art', 'stichtag', 'waehrung', 'zeilen',
                                              'kategorien', 'nr'}


# --------------------------------------------------------------------------------------------------------------
# P1/P2: Schutz vor Rueckrechnung -- jede Gegenprobe beidseitig
# --------------------------------------------------------------------------------------------------------------

def test_eine_neue_zuwendung_zwischen_zwei_staenden(rt, erzeuger):
    _jahr(rt)
    _freigeben(rt, _fin(rt, eigene_frei=True))
    delta = _zuwendung(rt, 4321, date(2026, 12, 1), 'Delta AG')
    e = _fin(rt, jetzt=SPAETER, eigene_frei=True)
    assert _buchung_erkennbar(rt, delta, _ohne_schutz(rt, 2026, e))          # ohne Schutz: errechenbar
    assert not _buchung_erkennbar(rt, delta, e)                              # mit Schutz: nicht
    assert e['pruefbericht']['status'] == 'reduziert'
    assert not {'einnahmen', 'einnahmen:zuwendung', 'geldbestand', 'frei'} & _sichtbar(e)
    assert e['pruefbericht']['gruende'][0]['grund'] == 'dritte'


def test_drei_neue_unterstuetzer_duerfen_gezeigt_werden(rt, erzeuger):
    _jahr(rt)
    _freigeben(rt, _fin(rt, eigene_frei=True))
    neu = _drei_unterstuetzer(rt, date(2026, 11, 1), ('Delta AG', 'Epsilon KG', 'Zeta GbR'))
    e = _fin(rt, jetzt=SPAETER, eigene_frei=True)
    assert e['pruefbericht']['status'] == 'vollstaendig' and {'einnahmen', 'geldbestand'} <= _sichtbar(e)
    assert not any(_buchung_erkennbar(rt, b, e) for b in neu)


def test_drei_buchungen_desselben_unterstuetzers_zaehlen_als_einer(rt):
    b = [_zuwendung(rt, 5000 + i, date(2026, 3, 1 + i), wer) for i, wer in
         enumerate(('Alpha GmbH', 'ALPHA gmbh', 'Älpha  GmbH'))]
    # „Älpha“ wird zu „aelpha“ -- ein anderer Name, also zwei Unterstuetzer: weiterhin unter drei
    e = _fin(rt, eigene_frei=True)
    assert not {'einnahmen', 'einnahmen:zuwendung', 'geldbestand', 'frei'} & _sichtbar(e)
    summe = {f'B{x.id}': x.betrag_cent for x in b}
    assert _erkennbar([_ohne_schutz(rt, 2026, e)['zusammensetzung']], summe)
    assert not _erkennbar(_alle_zus(rt, kandidat=e), summe)


def test_namensvarianten_werden_zusammengefuehrt():
    assert V.name_normal('Alpha GmbH') == V.name_normal('ALPHA  gmbh') == V.name_normal('alpha')
    assert V.name_normal('Müller & Söhne GmbH & Co. KG') == V.name_normal('mueller soehne')
    v = V.parteien_vereinigen({'N:alpha', 'N:alphapilzzucht', 'N:beta', 'unbekannt'})
    assert v['N:alpha'] == v['N:alphapilzzucht'] != v['N:beta'] and v['unbekannt'] == 'unbekannt'


def test_unklare_identitaeten_konservativ(rt):
    """Ohne Gegenpartei = ein einziger Unterstuetzer; Namen mit gemeinsamem Anfang = derselbe."""
    for i in range(3):
        _fest(rt, 'einnahme', 3000 + i, date(2026, 3, 1 + i), kat='zuwendung')
    e = _fin(rt, eigene_frei=True)
    assert 'einnahmen' not in _sichtbar(e)
    for i, wer in enumerate(('Alpha', 'Alpha Pilzzucht GmbH')):
        _zuwendung(rt, 4000 + i, date(2026, 4, 1 + i), wer)
    assert 'einnahmen' not in _sichtbar(_fin(rt, eigene_frei=True))   # unbekannt + Alpha(+Pilzzucht) = 2
    _zuwendung(rt, 4100, date(2026, 4, 9), 'Beta')
    assert 'einnahmen' in _sichtbar(_fin(rt, eigene_frei=True))       # + Beta = 3 unterschiedliche
    meta = VF.meta_von(Buchung.query.filter_by(gegenpartei='Alpha Pilzzucht GmbH').one(), B._cache(rt))
    assert meta == {'klasse': 'unterstuetzer', 'partei': 'N:alphapilzzucht'}


def test_gebuehr_gehoert_zum_zahler(rt):
    """PayPal-Gebuehren verraten den Betrag -- sie zaehlen als Baustein des Zahlers, nicht als Ausgabe."""
    f = Foerderer(token='t-1', firma='Pilz GmbH', beschreibung='x', email='p@example.com')
    db.session.add(f)
    db.session.flush()
    e = Zahlungseingang(quelle='paypal', referenz='TX1', zustand='verarbeitet', foerderer_id=f.id, zahler='Max M.')
    db.session.add(e)
    db.session.commit()
    geb = _fest(rt, 'ausgabe', 135, date(2026, 3, 1), kat='gebuehren', gegenpartei='PayPal', zahlungseingang_id=e.id)
    assert VF.meta_von(geb, B._cache(rt)) == {'klasse': 'unterstuetzer', 'partei': 'N:pilz'}


def test_weitere_mit_einer_buchung_wird_mit_zusammengefasst(rt):
    _drei_unterstuetzer(rt)
    for i in range(3):
        _fest(rt, 'ausgabe', 2000 + i, date(2026, 4, 1 + i), kat='bauteile')
    porto = _fest(rt, 'ausgabe', 455, date(2026, 4, 9), kat='versand')
    e = _fin(rt, eigene_frei=True)
    assert 'ausgaben:versand' not in _sichtbar(e) and 'ausgaben:bauteile' not in _sichtbar(e)
    assert 'ausgaben:weitere' in _sichtbar(e) and e['pruefbericht']['status'] == 'reduziert'
    assert any('zusammengefasst' in s for s in e['pruefbericht']['schritte'])
    assert _buchung_erkennbar(rt, porto, _ohne_schutz(rt, 2026, e)) and not _buchung_erkennbar(rt, porto, e)


def test_kategorie_wechselt_auf_nicht_oeffentlich(rt, erzeuger):
    _drei_unterstuetzer(rt)
    for i in range(3):
        _fest(rt, 'ausgabe', 2000 + i, date(2026, 4, 1 + i), kat='bauteile')
        _fest(rt, 'ausgabe', 500 + i, date(2026, 4, 10 + i), kat='versand')
    e1 = _fin(rt, eigene_frei=True)
    assert {'ausgaben:bauteile', 'ausgaben:versand'} <= _sichtbar(e1)
    _freigeben(rt, e1)
    FinKategorie.query.filter_by(schluessel='versand').one().oeffentlich = False
    db.session.commit()
    neu = _fest(rt, 'ausgabe', 999, date(2026, 11, 2), kat='versand')
    e2 = _fin(rt, jetzt=SPAETER, eigene_frei=True)
    assert 'ausgaben:versand' not in _sichtbar(e2)
    assert _buchung_erkennbar(rt, neu, _ohne_schutz(rt, 2026, e2)) and not _buchung_erkennbar(rt, neu, e2)


def test_geldbestand_differenz_aus_einer_buchung(rt, erzeuger):
    """Nur der Geldbestand aendert sich (Ausgabe in einer schon zusammengefassten Kategorie)."""
    _jahr(rt)
    _freigeben(rt, _fin(rt, eigene_frei=True, aus=['ausgaben']))
    neu = _fest(rt, 'ausgabe', 1234, date(2026, 12, 2), gegenpartei='Elektronikhandel')
    e = _fin(rt, jetzt=SPAETER, eigene_frei=True, aus=['ausgaben'])
    assert not {'geldbestand', 'frei'} & _sichtbar(e)
    assert _buchung_erkennbar(rt, neu, _ohne_schutz(rt, 2026, e)) and not _buchung_erkennbar(rt, neu, e)


def test_eigene_geldleistung_nur_mit_ausdruecklicher_freigabe(rt):
    einlage = _jahr(rt)[-1]
    ohne = _fin(rt)
    assert 'private_geldleistung' not in _sichtbar(ohne) and ohne['pruefbericht']['status'] == 'reduziert'
    assert _buchung_erkennbar(rt, einlage, _ohne_schutz(rt, 2026, ohne))
    assert not _buchung_erkennbar(rt, einlage, ohne)            # auch nicht ueber Geldbestand - Einnahmen + Ausgaben
    mit = _fin(rt, eigene_frei=True)
    assert {'private_geldleistung', 'geldbestand', 'frei'} <= _sichtbar(mit)


def test_eigene_freigabe_hebt_schutz_dritter_nicht_auf(rt):
    _fest(rt, 'einlage', 5000, date(2026, 5, 1))
    einzeln = _zuwendung(rt, 777, date(2026, 6, 1), 'Einzel GmbH')
    e = _fin(rt, eigene_frei=True)
    assert 'private_geldleistung' in _sichtbar(e) and 'einnahmen' not in _sichtbar(e)
    assert not _buchung_erkennbar(rt, einzeln, e)


def test_zurueckgezogener_stand_zaehlt_weiter(rt, erzeuger):
    _jahr(rt)
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    V.rueckziehen('fin', s, 'fehler', 'Testfall: Rückzug wegen Fehler', 'test', JETZT)
    db.session.commit()
    delta = _zuwendung(rt, 4321, date(2026, 12, 1), 'Delta AG')
    e = _fin(rt, jetzt=SPAETER, eigene_frei=True)
    assert e['pruefbericht']['verglichen_mit'] == 1 and not _buchung_erkennbar(rt, delta, e)
    assert 'einnahmen' not in _sichtbar(e)


def test_ueber_jahresgrenzen(rt, monkeypatch, erzeuger):
    """Stand 2026 (vorlaeufig am 20.12.), danach eine einzelne Zuwendung am 28.12.: der Uebertrag 2027 verriete sie."""
    _jahr(rt)
    _freigeben(rt, _fin(rt, eigene_frei=True))
    _tag(monkeypatch, date(2026, 12, 28))
    spaet = _zuwendung(rt, 2222, date(2026, 12, 28), 'Spät GmbH')
    _tag(monkeypatch, date(2027, 2, 1))
    _drei_unterstuetzer(rt, date(2027, 1, 5), ('Eta AG', 'Theta UG', 'Iota KG'))
    e = _fin(rt, jahr=2027, jetzt=SPAETER, eigene_frei=True)
    assert 'uebertrag' not in _sichtbar(e) and e['pruefbericht']['status'] == 'reduziert'
    assert _buchung_erkennbar(rt, spaet, _ohne_schutz(rt, 2027, e)) and not _buchung_erkennbar(rt, spaet, e)


def test_keine_bestaetigung_uebergeht_den_schutz(rt, erzeuger):
    """Die Admin-Auswahl kennt nur strenger; ein Entwurf mit veraenderten Zeilen scheitert an der Pruefsumme; ein
    zurueckgestellter Stand laesst sich nicht freigeben."""
    einzeln = _zuwendung(rt, 777, date(2026, 6, 1), 'Einzel GmbH')
    e = _fin(rt, eigene_frei=True, aus=[], weitere_e=[], weitere_a=[], zeige_alles=True)   # Unbekanntes zaehlt nicht
    assert 'einnahmen' not in _sichtbar(e) and 'zeige_alles' not in e['optionen']
    with pytest.raises(V.VeroeffentlichungFehler, match='Seit der Vorschau'):
        V.freigeben('fin', rt, e, V.sha('andere Vorschau'), True, 'test', JETZT)
    db.session.rollback()
    leer = dict(e, pruefbericht=dict(e['pruefbericht'], status='zurueckstellen'))
    with pytest.raises(V.VeroeffentlichungFehler, match='zurückstellen'):
        V.freigeben('fin', rt, leer, leer['vorschau_sha'], True, 'test', JETZT)
    db.session.rollback()
    assert not _buchung_erkennbar(rt, einzeln, e)


def test_strengere_auswahl_wirkt(rt):
    _jahr(rt)
    e = _fin(rt, eigene_frei=True, aus=['frei'], weitere_e=['zuwendung'])
    assert 'frei' not in _sichtbar(e) and 'einnahmen:zuwendung' not in _sichtbar(e)
    assert 'einnahmen:weitere' in _sichtbar(e)


# --- Ausnahme „alt“: gemeinsame Pruefung kleiner alter Atome (Robby 08.12.2026) -----------------------------------
# Kleine alte Atome entstehen nur, wenn sich NACH einer Veroeffentlichung etwas aendert (strengere Mindestwerte,
# spaeter vertraulich, anderer Zuordnungsstand). Darum hier direkt auf der Ebene des Pruefkerns: Zeilen als
# {baustein: beitrag}, A und C je EINE Zuwendung verschiedener Unterstuetzer, X/Y/Q/R/Z/W eigene Angaben (freigegeben).

_W = {b: 1000 + 37 * i for i, b in enumerate('ACXYQRZW')}
_META = {**{b: {'klasse': 'unterstuetzer', 'partei': f'N:firma{b.lower()}'} for b in 'AC'},
         **{b: {'klasse': 'eigen', 'partei': 'eigen'} for b in 'XYQRZW'}}


def _z(bausteine):
    return {b: _W[b] for b in bausteine}


def _hist(*zeilen):
    return {(1, f'r{i}'): _z(z) for i, z in enumerate(zeilen, 1)}


def _neu_errechenbar(historie, neu, gruppen):
    """UNABHAENGIG vom Pruefkern (eigene Elimination `_rang` ueber Bausteine): welche der Gruppen (Summe ihrer
    Betraege) werden durch den Kandidaten NEU exakt errechenbar?"""
    vorher, nachher = list(historie.values()), [*historie.values(), *neu.values()]
    spalten = sorted(_W)

    def ableitbar(zeilen, gruppe):
        return _rang([*zeilen, _z(gruppe)], spalten) == _rang(zeilen, spalten)
    return [g for g in gruppen if ableitbar(nachher, g) and not ableitbar(vorher, g)]


_KLEINE_GRUPPEN = ['A', 'C', 'AC']
# Historie: A und C sind getrennte alte Atome, einzeln und zusammen NICHT errechenbar. Der Kandidat (X+Y) macht A+C
# errechenbar: (A+X) + (C+Y) - (X+Y) -- eine Kombination mehrerer kleiner alter Atome.
_H_NEU = _hist('AX', 'CY', 'XQ', 'YR')
_K_NEU = {'n1': _z('XY')}


def _gegen_schutzziel(erg, historie, neu):
    """Schutzziel: keine kleine Gruppe wird durch den Kandidaten neu errechenbar, ohne dass er blockiert ist."""
    blockiert = {b for a, _, _ in erg for b in a}
    verletzt = [g for g in _neu_errechenbar(historie, neu, _KLEINE_GRUPPEN) if not set(g) <= blockiert]
    assert not verletzt, f'neu errechenbar und nicht gesperrt: {verletzt}'


def test_alt_kombination_neu_errechenbar_fuehrt_zur_sperre(app):
    assert _neu_errechenbar(_H_NEU, _K_NEU, _KLEINE_GRUPPEN) == ['AC']       # Gegenprobe: nur die Summe, einzeln nicht
    for g in ('A', 'C'):                                                       # einzeln nie errechenbar
        assert not _neu_errechenbar(_H_NEU, _K_NEU, [g]) and g not in _neu_errechenbar({}, {**_H_NEU, **_K_NEU}, [g])
    assert sorted(V.atome({('alt', *k): v for k, v in _H_NEU.items()}, _W)) == [['A'], ['C'], ['Q'], ['R'], ['X'],
                                                                               ['Y']]
    erg, alt = V.bewerten(_K_NEU, _H_NEU, _W, _META, True, mit_alt=True)
    assert sorted(a for a, _, _ in erg) == [['A'], ['C']] and alt == []       # beide sperren, keine Ausnahme
    _gegen_schutzziel(erg, _H_NEU, _K_NEU)


def test_alt_unveraenderte_ableitbarkeit_sperrt_nicht(app):
    """A+C war schon aus den bisherigen Staenden errechenbar ((A+X)+(C+Y)-(X+Y)); der Kandidat (Z+W) beruehrt nur
    andere Atome und erhoeht den GESAMTRANG, aber nicht den Raum der Kombinationen innerhalb von A und C -> keine
    Sperre, A und C bleiben „alt“ (Rueckzug pruefen). Ein reiner Gesamtrang-Vergleich wuerde hier faelschlich sperren."""
    historie = _hist('AX', 'CY', 'XQ', 'YR', 'XY')
    kandidat = {'n1': _z('ZW')}
    alle = [*historie.values(), *kandidat.values()]
    assert _rang(alle, sorted(_W)) > _rang(list(historie.values()), sorted(_W))   # Gesamtrang steigt
    assert _neu_errechenbar(historie, kandidat, _KLEINE_GRUPPEN) == []          # nichts Kleines neu errechenbar
    assert _neu_errechenbar({}, historie, ['AC']) == ['AC']                       # A+C schon vorher errechenbar
    erg, alt = V.bewerten(kandidat, historie, _W, _META, True, mit_alt=True)
    assert erg == [] and sorted(a for a, _, _ in alt) == [['A'], ['C']]
    _gegen_schutzziel(erg, historie, kandidat)


def test_alt_gegenprobe_ohne_gemeinsame_pruefung_aus_dem_richtigen_grund(app, monkeypatch):
    """Gegenprobe: mit abgeschalteter gemeinsamer Pruefung wuerde der Kandidat freigegeben (A und C nur „alt“), und
    das Schutzziel scheitert genau an der neu errechenbaren Summe A+C -- nicht an A oder C einzeln."""
    monkeypatch.setattr(V, 'alt_kombination_neu', lambda *a: False)
    erg, alt = V.bewerten(_K_NEU, _H_NEU, _W, _META, True, mit_alt=True)
    assert erg == [] and sorted(a for a, _, _ in alt) == [['A'], ['C']]
    with pytest.raises(AssertionError, match=r"nicht gesperrt: \['AC'\]"):
        _gegen_schutzziel(erg, _H_NEU, _K_NEU)


def test_nicht_oeffentliche_kategorie_immer_unter_weitere(rt):
    _drei_unterstuetzer(rt)
    FinKategorie.query.filter_by(schluessel='bauteile').one().oeffentlich = False
    db.session.commit()
    for i in range(3):
        _fest(rt, 'ausgabe', 2000 + i, date(2026, 4, 1 + i), kat='bauteile')
    assert 'ausgaben:bauteile' not in _sichtbar(_fin(rt, eigene_frei=True))


def test_kategoriename_in_allen_sprachen_noetig(rt):
    _drei_unterstuetzer(rt)
    for i in range(3):
        _fest(rt, 'ausgabe', 2000 + i, date(2026, 4, 1 + i), kat='bauteile')
    kat = FinKategorie.query.filter_by(schluessel='bauteile').one()
    v = B.aktuelle_version(kat)
    namen = json.loads(v.namen)
    db.session.execute(text('UPDATE fin_kategorie_version SET namen = :n WHERE id = :i'),
                       {'n': json.dumps({**namen, 'fr': ''}), 'i': v.id})
    db.session.commit()
    e = _fin(rt, eigene_frei=True)
    assert any('Name in fr fehlt' in f for f in e['fehler'])


def test_mindestabstand_vorlaeufiger_staende(rt, erzeuger):
    _jahr(rt)
    _freigeben(rt, _fin(rt, eigene_frei=True))
    e20 = _fin(rt, jetzt=JETZT + timedelta(days=20), eigene_frei=True)
    assert any('höchstens alle 30 Tage' in f for f in e20['fehler'])
    with pytest.raises(V.VeroeffentlichungFehler, match='höchstens alle 30 Tage'):
        V.freigeben('fin', rt, e20, e20['vorschau_sha'], True, 'test', JETZT + timedelta(days=20))
    db.session.rollback()
    e30 = _fin(rt, jetzt=JETZT + timedelta(days=30), eigene_frei=True)
    assert not e30['fehler']


def test_endgueltiger_stand_nach_jahresabschluss(rt, monkeypatch, erzeuger):
    _jahr(rt)
    _tag(monkeypatch, date(2027, 1, 10))
    _alle(rt, date(2026, 12, 31))
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    e = _fin(rt, eigene_frei=True)
    assert e['art'] == 'endgueltig' and e['stichtag'] == date(2026, 12, 31) and not e['fehler']
    assert e['oeffentlich']['zeilen']['geldbestand'] == VF.euro(a.geldbestand_cent)
    s = _freigeben(rt, e)
    assert s.jahresabschluss_id == a.id
    # endgueltige Staende unterliegen nicht dem Mindestabstand (eine Korrektur ist ein neuer Stand)
    assert not _fin(rt, jetzt=JETZT + timedelta(days=1), eigene_frei=True)['fehler']


def test_einstellungen_mindestwerte_nie_unter_drei():
    for s in ('oeffentlich_min_buchungen', 'oeffentlich_min_unterstuetzer'):
        with pytest.raises(ValueError):
            E.eingabe_lesen(s, '2')
        assert E.eingabe_lesen(s, '5') == 5
    with pytest.raises(ValueError):
        E.eingabe_lesen('oeffentlich_abstand_tage', '20')


def test_hoehere_mindestwerte_wirken(rt):
    _jahr(rt)
    E.setzen('oeffentlich_min_unterstuetzer', 4, 'test')
    db.session.commit()
    assert 'einnahmen' not in _sichtbar(_fin(rt, eigene_frei=True))


# --------------------------------------------------------------------------------------------------------------
# Unveraenderlichkeit, Kette, Neuberechnung
# --------------------------------------------------------------------------------------------------------------

def _ohne_trigger(tabelle, trigger, sql, **werte):
    from omn.buchhaltung_schutz import schutz_anlegen
    if db.session.connection().dialect.name == 'postgresql':
        db.session.execute(text(f'ALTER TABLE {tabelle} DISABLE TRIGGER {trigger}'))
        db.session.execute(text(sql), werte)
        db.session.execute(text(f'ALTER TABLE {tabelle} ENABLE TRIGGER {trigger}'))
    else:
        db.session.execute(text(f'DROP TRIGGER {trigger}'))
        db.session.execute(text(f'DROP TRIGGER IF EXISTS {trigger}_loeschen'))
        db.session.execute(text(sql), werte)
        schutz_anlegen(db.session.connection())
    db.session.commit()


@pytest.mark.parametrize('tabelle', ['fin_veroeffentlichung', 'veroeffentlichung_datei', 'veroeffentlichung_rueckzug'])
def test_trigger_verbieten_aendern_und_loeschen(rt, erzeuger, tabelle):
    _jahr(rt)
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    V.rueckziehen('fin', s, 'fehler', 'Grund für den Rückzug', 'test', JETZT)
    db.session.commit()
    spalte = {'fin_veroeffentlichung': 'art', 'veroeffentlichung_datei': 'name',
              'veroeffentlichung_rueckzug': 'grund'}[tabelle]
    for sql in (f"UPDATE {tabelle} SET {spalte} = 'x'", f'DELETE FROM {tabelle}'):
        with pytest.raises(DatabaseError):
            db.session.execute(text(sql))
            db.session.flush()
        db.session.rollback()
    vorhanden = trigger_vorhanden(db.session.connection())
    assert {'fin_veroeffentlichung_schutz', 'veroeffentlichung_datei_schutz',
            'veroeffentlichung_rueckzug_schutz'} <= set(vorhanden)


def test_el_trigger(rt):
    from omn.eigenleistung_schutz import TRIGGER
    from omn.eigenleistung_schutz import trigger_vorhanden as el_vorhanden
    assert 'el_veroeffentlichung_schutz' in TRIGGER
    assert 'el_veroeffentlichung_schutz' in el_vorhanden(db.session.connection())


def test_stand_bleibt_byte_gleich_bei_spaeteren_aenderungen(rt, erzeuger):
    _jahr(rt)
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    vorher = (s.oeffentlich, s.zusammensetzung, s.pruefsumme, [d.sha256 for d in V.dateien_von('fin', s)])
    kat = FinKategorie.query.filter_by(schluessel='zuwendung').one()
    B.aktuelle_version(kat)
    _zuwendung(rt, 999, date(2026, 12, 5), 'Neu GmbH')
    _fest(rt, 'ausgabe', 300, date(2026, 12, 6))
    db.session.expire_all()
    s = db.session.get(FinVeroeffentlichung, s.id)
    assert (s.oeffentlich, s.zusammensetzung, s.pruefsumme, [d.sha256 for d in V.dateien_von('fin', s)]) == vorher
    assert VF.neu_berechnen(rt, s) == [] and V.kette_pruefen('fin', rt) == []


def test_manipulation_wird_rot(rt, erzeuger):
    _jahr(rt)
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    z = json.loads(s.oeffentlich)
    z['zeilen']['einnahmen'] += 1
    _ohne_trigger('fin_veroeffentlichung', 'fin_veroeffentlichung_schutz',
                  'UPDATE fin_veroeffentlichung SET oeffentlich = :o', o=V.kanonisch(z))
    db.session.expire_all()
    s = db.session.get(FinVeroeffentlichung, s.id)
    assert any('Prüfsumme passt nicht' in f for f in V.kette_pruefen('fin', rt))
    assert any('passen nicht zur Zusammensetzung' in f for f in VF.neu_berechnen(rt, s))


def test_manipulierte_datei_wird_rot(rt, erzeuger):
    _jahr(rt)
    _freigeben(rt, _fin(rt, eigene_frei=True))
    _ohne_trigger('veroeffentlichung_datei', 'veroeffentlichung_datei_schutz',
                  "UPDATE veroeffentlichung_datei SET inhalt = :i WHERE sprache = 'fr'", i=b'%PDF manipuliert')
    assert any('passt nicht zu ihrer Prüfsumme' in f for f in V.kette_pruefen('fin', rt))


def test_rueckzug_braucht_grund_und_nur_einmal(rt, erzeuger):
    _jahr(rt)
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    with pytest.raises(V.VeroeffentlichungFehler, match='Grund'):
        V.rueckziehen('fin', s, 'fehler', 'kurz', 'test', JETZT)
    with pytest.raises(V.VeroeffentlichungFehler, match='Anlass'):
        V.rueckziehen('fin', s, 'egal', 'ausreichend langer Grund', 'test', JETZT)
    V.rueckziehen('fin', s, 'datenschutz', 'ausreichend langer Grund', 'test', JETZT)
    db.session.commit()
    with pytest.raises(V.VeroeffentlichungFehler, match='schon zurückgezogen'):
        V.rueckziehen('fin', s, 'datenschutz', 'ausreichend langer Grund', 'test', JETZT)
    assert V.kette_pruefen('fin', rt) == []          # der Stand selbst bleibt unveraendert


def test_kette_ueber_jahre_und_nummern(rt, monkeypatch, erzeuger):
    _jahr(rt)
    s1 = _freigeben(rt, _fin(rt, eigene_frei=True))
    _tag(monkeypatch, date(2027, 2, 1))
    _drei_unterstuetzer(rt, date(2027, 1, 5), ('Eta AG', 'Theta UG', 'Iota KG'))
    spaeter = JETZT + timedelta(days=1)
    s2 = _freigeben(rt, _fin(rt, jahr=2027, eigene_frei=True, jetzt=spaeter), jetzt=spaeter)
    assert (s2.jahr, s2.nr, s2.kette_nr, s2.vorgaenger_id) == (2027, 1, 2, s1.id)
    assert V.kette_pruefen('fin', rt) == [] and VF.neu_berechnen(rt, s2) == []


# --------------------------------------------------------------------------------------------------------------
# Anker, taegliche Pruefung, Wiederherstellung
# --------------------------------------------------------------------------------------------------------------

def test_kettenanker_traegt_veroeffentlichung(rt, monkeypatch, erzeuger, app):
    _jahr(rt)
    a0 = Z.kettenanker_speichern(rt, date(2026, 12, 20))
    assert a0.veroeffentlichung_nr is None
    alt = anker_ausgabe()['finanzen'][rt.kurz][0]
    assert set(alt) == {'datum', 'kette_nr', 'nummer', 'pruefsumme'}     # alte Anker byte-gleich ausgegeben
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    a1 = Z.kettenanker_speichern(rt, date(2026, 12, 21))
    assert (a1.veroeffentlichung_nr, a1.veroeffentlichung_pruefsumme) == (s.kette_nr, s.pruefsumme)
    assert anker_ausgabe()['finanzen'][rt.kurz][1]['veroeffentlichung_nr'] == 1
    assert Z.anker_pruefen(rt) == []
    z = json.loads(s.optionen)
    z['eigene_frei'] = False
    _ohne_trigger('fin_veroeffentlichung', 'fin_veroeffentlichung_schutz',
                  'UPDATE fin_veroeffentlichung SET optionen = :o, pruefsumme = :p', o=V.kanonisch(z), p='0' * 64)
    assert any('Veröffentlichung Nr. 1' in f for f in Z.anker_pruefen(rt))


def test_taegliche_pruefung_enthaelt_veroeffentlichung(rt, erzeuger):
    _jahr(rt)
    _freigeben(rt, _fin(rt, eigene_frei=True))
    integritaet, _ = Z.pruefung_b2(rt)
    punkt = next(p for p in integritaet if p[0].startswith('Veröffentlichungsstände'))
    assert punkt[1] == 'ok'
    _ohne_trigger('veroeffentlichung_datei', 'veroeffentlichung_datei_schutz',
                  "UPDATE veroeffentlichung_datei SET inhalt = :i WHERE sprache = 'de'", i=b'x')
    integritaet, _ = Z.pruefung_b2(rt)
    assert next(p for p in integritaet if p[0].startswith('Veröffentlichungsstände'))[1] == 'fehler'


def test_wiederherstellung_prueft_staende_und_dateien(rt, erzeuger):
    _jahr(rt)
    s = _freigeben(rt, _fin(rt, eigene_frei=True))
    V.rueckziehen('fin', s, 'fehler', 'ausreichend langer Grund', 'test', JETZT)
    db.session.commit()
    kenn = W.kennzahlen()
    soll = kenn['rechtstraeger'][rt.kurz]['veroeffentlichung']
    assert soll['anzahl'] == 1 and soll['rueckzuege'] == 1 and len(soll['dateien']) == 6
    assert V.wiederherstellung_pruefen('fin', rt, soll) == []
    _ohne_trigger('veroeffentlichung_rueckzug', 'veroeffentlichung_rueckzug_schutz',
                  'DELETE FROM veroeffentlichung_rueckzug')
    assert any('Rückzug' in f for f in V.wiederherstellung_pruefen('fin', rt, soll))
    _ohne_trigger('veroeffentlichung_datei', 'veroeffentlichung_datei_schutz',
                  "UPDATE veroeffentlichung_datei SET inhalt = :i WHERE sprache = 'es'", i=b'x')
    assert any('weicht ab' in f for f in V.wiederherstellung_pruefen('fin', rt, soll))


# --------------------------------------------------------------------------------------------------------------
# Eigenleistung (EL4a)
# --------------------------------------------------------------------------------------------------------------

def _nachweis(e, stufe, n, **kw):
    nw = EL.nachweis_datei_speichern(e, _Datei(PDF + str(n).encode(), f'nw{n}.pdf'), 'test', stufe=stufe, **kw)
    db.session.commit()
    return nw


def _el_jahr(rt, dritte=0, vertraulich=False):
    eigene = [_entwurf(rt, von=date(2026, 3, 10 + i), bis=date(2026, 3, 10 + i), minuten=600 + 60 * i,
                       herkunft='ki' if i == 1 else 'eigen', ki_werkzeug='Claude' if i == 1 else None,
                       ki_art='code' if i == 1 else None) for i in range(3)]
    if vertraulich:
        _nachweis(eigene[2], 'vertraulich', 1)
    fremde = []
    for i in range(dritte):
        p = EL.externe_person(rt, neuer_name=f'Helfer {i}', von='test')
        fremde.append(_entwurf(rt, person_id=p.id, herkunft='dritter', beitragsart='unentgeltlich', minuten=300 + 15 * i,
                               von=date(2026, 5, 1 + i), bis=date(2026, 5, 1 + i)))
    _el_fest(*eigene, *fremde)
    return eigene, fremde


def _zwischenstand(rt, grund='Test'):
    js = JS.einfrieren(rt, 2026, grund, 'test', art='zwischenstand')
    db.session.commit()
    return js


def _el(rt, js, jetzt=JETZT, **o):
    return VE.vorschau(rt, js, o, jetzt=jetzt)


def test_el_stunden_nur_mit_ausdruecklicher_freigabe(rt):
    _el_jahr(rt)
    js = _zwischenstand(rt)
    ohne = _el(rt, js)
    assert ohne['oeffentlich']['zeilen'] == {} and ohne['pruefbericht']['status'] == 'zurueckstellen'
    mit = _el(rt, js, zeige_stunden=True)
    z = mit['oeffentlich']['zeilen']
    assert mit['art'] == 'vorlaeufig' and z['stunden'] == 30 and z['stunden:ki'] == 10      # 33 h -> 30, 11 h -> 10
    assert mit['oeffentlich']['kennzeichnung'] == 'freigegebene_eigenleistung'
    assert 'wert' not in z and not mit['fehler']


def test_el_vertraulich_ausgeschlossen(rt):
    eigene, _ = _el_jahr(rt, vertraulich=True)
    js = _zwischenstand(rt)
    e = _el(rt, js, zeige_stunden=True)
    assert e['anzeige'][0]['exakt'] == 600 + 660                 # der vertrauliche Eintrag (720 min) fehlt
    assert e['pruefbericht']['vertraulich_ausgeschlossen'] == 1
    assert f'E{eigene[2].kette_nr}' not in json.dumps(e['zusammensetzung'])


def test_el_spaeter_vertraulich_wird_nicht_erkennbar(rt, erzeuger):
    """P3/P1: ein schon veroeffentlichter Eintrag wird vertraulich -- die neue Summe ohne ihn darf neben der alten
    nicht erscheinen."""
    eigene, _ = _el_jahr(rt)
    js1 = _zwischenstand(rt)
    _freigeben(rt, _el(rt, js1, zeige_stunden=True), 'el')
    nw = _nachweis(eigene[0], 'intern', 2, nachgereicht=True)
    EL.stufe_aendern(nw, 'vertraulich', 'jetzt vertraulich', 'test')
    db.session.commit()
    e2 = _el(rt, js1, jetzt=SPAETER, zeige_stunden=True)
    ziel = {f'E{eigene[0].kette_nr}': eigene[0].minuten}
    roh = VE.rohdaten(rt, js1, e2['positionen'])
    alles = {'zeilen': VE.alle_zeilen(roh, False)}
    assert _erkennbar([*_alle_zus(rt, 'el'), alles], ziel)               # ohne Schutz errechenbar
    assert not _erkennbar(_alle_zus(rt, 'el', e2), ziel)
    assert e2['pruefbericht']['status'] in ('reduziert', 'zurueckstellen')


def test_el_dritte_nur_ab_drei_personen_und_ohne_namen(rt):
    _el_jahr(rt, dritte=2)
    js = _zwischenstand(rt)
    e = _el(rt, js, zeige_stunden=True)
    assert 'dritte' not in e['oeffentlich']['zeilen'] and e['oeffentlich']['dritte_vorhanden'] is True
    assert 'stunden' in e['oeffentlich']['zeilen']                   # Dritte nie in der eigenen Arbeit
    assert 'Helfer' not in json.dumps(e['oeffentlich'])


def test_el_dritte_mit_drei_personen(rt):
    _el_jahr(rt, dritte=3)
    e = _el(rt, _zwischenstand(rt), zeige_stunden=True)
    assert e['oeffentlich']['zeilen']['dritte'] == 20 and e['oeffentlich']['dritte_vorhanden'] is False


def test_el_wert_gesperrt_bis_grundlage(rt):
    _el_jahr(rt)
    js = _zwischenstand(rt)
    e = _el(rt, js, zeige_stunden=True, zeige_wert=True)
    assert any('gesperrt' in f for f in e['fehler']) and 'wert' not in e['oeffentlich']['zeilen']
    E.setzen('el_wert_oeffentlich', True, 'test')
    db.session.commit()
    assert not VE.wert_erlaubt()                                       # ohne Grundlage weiter gesperrt
    E.setzen('el_wert_grundlage', 'Auskunft Steuerberatung vom 01.02.2027', 'test')
    db.session.commit()
    assert VE.wert_erlaubt()


def test_el_freigabe_anker_und_pruefung(rt, erzeuger):
    _el_jahr(rt)
    js = _zwischenstand(rt)
    s = _freigeben(rt, _el(rt, js, zeige_stunden=True), 'el')
    assert isinstance(s, ElVeroeffentlichung) and s.jahresstand_id == js.id
    assert VE.neu_berechnen(rt, s) == [] and V.kette_pruefen('el', rt) == []
    a = EA.anker_speichern(rt, date(2026, 12, 21))
    assert (a.veroeffentlichung_nr, a.veroeffentlichung_pruefsumme) == (1, s.pruefsumme)
    assert EA.ausgabe(a)['veroeffentlichung_nr'] == 1 and EA.anker_pruefen(rt) == []
    assert any('Veröffentlichungsstände: Nr. 1' in z for z in EA.mail_zeilen(rt, a))
    titel = [t for t, _, _ in VE.pruefpunkte(rt)]
    assert len(titel) == 2 and all(f == [] for _, f, _ in VE.pruefpunkte(rt))


def test_el_mindestabstand(rt, erzeuger):
    _el_jahr(rt)
    js = _zwischenstand(rt)
    _freigeben(rt, _el(rt, js, zeige_stunden=True), 'el')
    assert any('höchstens alle 30 Tage' in f for f in _el(rt, js, jetzt=JETZT + timedelta(days=10),
                                                          zeige_stunden=True)['fehler'])


def test_trennung_finanzen_unberuehrt_von_eigenleistung(rt):
    _jahr(rt)
    vorher = _fin(rt, eigene_frei=True)
    _el_jahr(rt, dritte=3)
    _zwischenstand(rt)
    nachher = _fin(rt, eigene_frei=True)
    assert nachher['vorschau_sha'] == vorher['vorschau_sha']


def test_trennung_eigenleistung_unberuehrt_von_finanzen(rt):
    _el_jahr(rt)
    js = _zwischenstand(rt)
    vorher = _el(rt, js, zeige_stunden=True)
    _jahr(rt)
    assert _el(rt, js, zeige_stunden=True)['vorschau_sha'] == vorher['vorschau_sha']


# --------------------------------------------------------------------------------------------------------------
# P6: keine anderen Wege nach draussen
# --------------------------------------------------------------------------------------------------------------

def test_keine_oeffentliche_route_und_spenden_api_ohne_buchhaltung(app, client, rt):
    regeln = [str(r) for r in app.url_map.iter_rules() if 'veroeffentlichung' in str(r)]
    assert regeln and all(r.startswith('/admin/') for r in regeln)
    db.session.add(Spende(ziel_betrag=1000, aktueller_betrag=12, sichtbar=True))
    db.session.commit()
    vorher = client.get('/api/v1/spenden').get_data()
    _jahr(rt)
    assert client.get('/api/v1/spenden').get_data() == vorher          # keine Live-Daten aus der Buchhaltung


def test_service_worker_cacht_keine_admin_seiten(app):
    import os
    with open(os.path.join(app.static_folder, 'sw.js'), encoding='utf-8') as f:
        sw = f.read()
    assert "reqPath.indexOf('/admin/') === 0) return;" in sw and 'veroeffentlichung' not in sw


# --------------------------------------------------------------------------------------------------------------
# Admin-Routen
# --------------------------------------------------------------------------------------------------------------

def test_admin_get_aendert_nichts_und_zeigt_bericht(rt, client, superadmin):
    _jahr(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    r = client.get('/admin/buchhaltung/veroeffentlichung?jahr=2026&eigene_frei=1')
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'Prüfbericht' in html and 'Stand freigeben' in html
    assert FinVeroeffentlichung.query.count() == 0
    r = client.get('/admin/eigenleistung/veroeffentlichung')
    assert r.status_code == 200 and 'Noch kein eingefrorener Stand' in r.get_data(as_text=True)


def test_admin_freigeben_ohne_dateien_abgelehnt_p5(rt, client, superadmin, app, monkeypatch):
    _jahr(rt)
    monkeypatch.setitem(V.DATEI_ERZEUGER, 'fin', None)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    with app.test_request_context():
        e = _fin(rt, eigene_frei=True, jetzt=B.jetzt())
    r = client.post('/admin/buchhaltung/veroeffentlichung/freigeben',
                    data={'jahr': '2026', 'eigene_frei': '1', 'vorschau_sha': e['vorschau_sha'], 'bestaetigt': '1'},
                    follow_redirects=True)
    assert r.status_code == 400 and 'in allen fünf' in r.get_data(as_text=True) and FinVeroeffentlichung.query.count() == 0


def test_admin_freigeben_und_zurueckziehen_mit_audit(rt, client, superadmin, erzeuger, monkeypatch):
    _jahr(rt)
    monkeypatch.setattr(B, 'jetzt', lambda: JETZT)                    # nicht vor dem simulierten Stichtag
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    e = _fin(rt, eigene_frei=True, jetzt=B.jetzt())
    daten = {'jahr': '2026', 'eigene_frei': '1', 'vorschau_sha': e['vorschau_sha']}
    client.post('/admin/buchhaltung/veroeffentlichung/freigeben', data=daten)
    assert FinVeroeffentlichung.query.count() == 0                     # ohne Haken nichts
    client.post('/admin/buchhaltung/veroeffentlichung/freigeben', data={**daten, 'bestaetigt': '1'})
    s = FinVeroeffentlichung.query.one()
    assert AdminAudit.query.filter_by(aktion='veroeffentlichung_freigegeben').count() == 1
    r = client.post(f'/admin/veroeffentlichung/fin/{s.id}/zurueckziehen',
                    data={'anlass': 'vertraulichkeit', 'grund': 'Ergebnis inzwischen vertraulich'})
    assert r.status_code == 302 and VeroeffentlichungRueckzug.query.count() == 1
    assert AdminAudit.query.filter_by(aktion='veroeffentlichung_zurueckgezogen').count() == 1


def test_admin_gefaelschtes_formular_zeigt_nichts_verborgenes(rt, client, superadmin, erzeuger, monkeypatch):
    """Die Route rechnet unter der Sperre neu -- ausgeblendete Zahlen lassen sich per Formular nicht einschmuggeln."""
    _zuwendung(rt, 777, date(2026, 6, 1), 'Einzel GmbH')
    monkeypatch.setattr(B, 'jetzt', lambda: JETZT)                    # nicht vor dem simulierten Stichtag
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    e = _fin(rt, eigene_frei=True, jetzt=B.jetzt())
    client.post('/admin/buchhaltung/veroeffentlichung/freigeben',
                data={'jahr': '2026', 'eigene_frei': '1', 'vorschau_sha': e['vorschau_sha'], 'bestaetigt': '1',
                      'zeilen': 'einnahmen', 'aus': ''})
    s = FinVeroeffentlichung.query.one()
    assert 'einnahmen' not in json.loads(s.oeffentlich)['zeilen']


def test_csrf_liste_enthaelt_die_neuen_routen():
    from test_csrf import AENDERNDE_ADMIN_ROUTEN
    text_ = ' '.join(map(str, AENDERNDE_ADMIN_ROUTEN))
    for r in ('veroeffentlichung/freigeben', 'zurueckziehen'):
        assert r in text_


def test_einstellungsseite_wert_schalter_braucht_grundlage(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    from test_sporist_stufe_a import _formular
    r = client.post('/admin/einstellungen', data=_formular(el_wert_oeffentlich='1', el_wert_grundlage=''))
    assert r.status_code == 400 and E.wert('el_wert_oeffentlich') is False
    r = client.post('/admin/einstellungen', data=_formular(el_wert_oeffentlich='1',
                                                           el_wert_grundlage='Auskunft Steuerberatung vom 01.02.2027'))
    assert r.status_code == 302 and E.wert('el_wert_oeffentlich') is True
    assert 'Grundlage: Auskunft Steuerberatung' in AdminAudit.query.filter_by(aktion='einstellung_geaendert').all()[-1].ziel
