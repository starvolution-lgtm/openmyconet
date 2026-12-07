"""Eigenleistungsdokumentation Stufe EL2a (06.12.2026): Entwicklungsergebnisse, Versionen, Schutzrechte. Laeuft auf
SQLite und PostgreSQL (parallel: test_eigenleistung_parallel_pg.py).

Spezifikation V2.2 Abschnitte 6, 16.4, 16.5, 16.8; Umsetzungsplan EL2 (freigegeben 06.12.2026):
- Entwurf -> festgeschrieben ER-JJJJ-NNNN (Jahr = Datum des Ergebnisses), unveraenderbar (Trigger);
- spaetere Aenderungen nur als datierte Vorgaenge; Stand zu jedem Zeitpunkt rekonstruierbar;
- eine Ergebnis-Kette ueber jedes Ereignis (Festschreiben, Vorgang, Fundstelle, Storno);
- Vorgaenger festgeschrieben, kreisfrei, Verzweigungen erlaubt; Ergebnisse vor dem Projektbeginn erlaubt;
- Fundstellen-Dateien bis 20 MB gespeichert, sonst nur Name + SHA-256;
- Pflicht: Ergebnisse lassen Finanzen und alle EL1-Daten (Eintragskette, BW) byte-gleich.
"""
import hashlib
import io
import os
from datetime import date, datetime, timezone

import pytest
from conftest import eingeloggt
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_eigenleistung_el1a import _entwurf, _fest

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_ergebnisse as ER
from omn import sporist
from omn.extensions import db
from omn.models import (AdminAudit, ElErgebnis, ElErgebnisKette, ElErgebnisVorgang, ElFundstelle, ElVerknuepfung,
                        ElVerknuepfungWiderruf)

HEUTE = date(2026, 12, 6)
PDF = b'%PDF-1.4\n% Schaltplan Rev 4\n'
ZIP = b'PK\x03\x04' + b'\x00' * 26 + b'gerber'
COMMIT = '3f1b2c4d5e6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c'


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


class _Datei(io.BytesIO):
    def __init__(self, inhalt, name):
        super().__init__(inhalt)
        self.filename = name


def _ergebnis(rt, **kw):
    werte = dict(rechtstraeger_id=rt.id, status='entwurf', typ='hardware', bezeichnung='BioComm Node', version='Rev 4',
                 datum=date(2026, 11, 20), lizenz='CERN-OHL-S-2.0', stufe='intern', erfasst_am=EL.jetzt(),
                 erfasst_von='test')
    werte.update(kw)
    er = ElErgebnis(**werte)
    ER.pruefen(er)
    db.session.add(er)
    db.session.commit()
    return er


def _er_fest(er):
    ER.festschreiben(er, 'test')
    db.session.commit()
    return er


def _schutzrecht(rt, **kw):
    werte = dict(typ='schutzrecht', bezeichnung='Messverfahren Myzel-Impedanz', version=None, lizenz='keine',
                 sr_art='patent', sr_amt='dpma', sr_status='angemeldet', sr_anmeldedatum=date(2026, 6, 1),
                 sr_aktenzeichen='10 2026 000 001.2', sr_inhaber='Robert Jank', datum=date(2026, 6, 1))
    werte.update(kw)
    return _ergebnis(rt, **werte)


def _fehler(fn, *a, **kw):
    with pytest.raises(ER.ErgebnisFehler) as f:
        fn(*a, **kw)
    db.session.rollback()
    return str(f.value)


def _abgelehnt(sql):
    with pytest.raises(DBAPIError, match=r'unveraenderbar|festgeschrieben|Nachtrag'):
        db.session.execute(text(sql))
        db.session.flush()
    db.session.rollback()


def _ohne_schutz(tabelle, trigger, sql):
    """Manipulation an den Triggern vorbei (Gegenprobe der Ergebnis-Kette)."""
    if db.session.connection().dialect.name == 'postgresql':
        db.session.execute(text(f'ALTER TABLE {tabelle} DISABLE TRIGGER {trigger}'))
        db.session.execute(text(sql))
        db.session.execute(text(f'ALTER TABLE {tabelle} ENABLE TRIGGER {trigger}'))
    else:
        db.session.execute(text(f'DROP TRIGGER {trigger}'))
        db.session.execute(text(f'DROP TRIGGER IF EXISTS {trigger}_loeschen'))
        db.session.execute(text(sql))
        from omn.eigenleistung_schutz import schutz_anlegen
        schutz_anlegen(db.session.connection())
    db.session.commit()


def _punkte(rt):
    return {titel: (zustand, meldungen) for titel, zustand, meldungen in ER.pruefung(rt)[2]}


# --------------------------------------------------------------------------------------------------------------
# Entwurf pruefen
# --------------------------------------------------------------------------------------------------------------

def test_entwurf_pflichtangaben(rt):
    def er(**kw):
        werte = dict(rechtstraeger_id=rt.id, status='entwurf', typ='firmware', bezeichnung='Firmware',
                     datum=date(2026, 3, 1), lizenz='GPL-3.0-or-later', stufe='intern')
        werte.update(kw)
        return ElErgebnis(**werte)
    assert 'Art' in _fehler(ER.pruefen, er(typ='rakete'))
    assert 'Bezeichnung' in _fehler(ER.pruefen, er(bezeichnung='x'))
    assert 'Datum' in _fehler(ER.pruefen, er(datum=None))
    assert 'Zukunft' in _fehler(ER.pruefen, er(datum=date(2026, 12, 7)))
    assert 'Lizenz' in _fehler(ER.pruefen, er(lizenz='WTFPL'))
    assert 'welche' in _fehler(ER.pruefen, er(lizenz='andere'))
    assert '„andere“' in _fehler(ER.pruefen, er(lizenz='MIT', lizenz_text='frei'))
    assert 'stufe' in _fehler(ER.pruefen, er(stufe='geheim'))
    assert 'nur bei der Art „Schutzrecht“' in _fehler(ER.pruefen, er(sr_status='angemeldet'))
    ER.pruefen(er(lizenz='andere', lizenz_text='Solderpad 2.1'))
    ER.pruefen(er(lizenz='offen'))                                    # „noch nicht festgelegt“ ist erlaubt


def test_schutzrecht_regeln(rt):
    sr = dict(typ='schutzrecht', lizenz='keine', datum=date(2026, 6, 1))
    assert 'Art wählen' in _fehler(_ergebnis, rt, **sr, sr_amt='dpma', sr_status='vorbereitung')
    assert 'Amt wählen' in _fehler(_ergebnis, rt, **sr, sr_art='patent', sr_status='vorbereitung')
    assert 'andere Amt' in _fehler(_ergebnis, rt, **sr, sr_art='marke', sr_amt='anderes', sr_status='vorbereitung')
    assert 'Status' in _fehler(_ergebnis, rt, **sr, sr_art='patent', sr_amt='dpma')
    assert 'Anmeldedatum' in _fehler(_ergebnis, rt, **sr, sr_art='patent', sr_amt='dpma', sr_status='angemeldet')
    assert 'Erteilungsdatum' in _fehler(_ergebnis, rt, **sr, sr_art='patent', sr_amt='dpma', sr_status='erteilt',
                                        sr_anmeldedatum=date(2025, 1, 1))
    assert 'vor dem Anmeldedatum' in _fehler(_ergebnis, rt, **sr, sr_art='patent', sr_amt='dpma', sr_status='erteilt',
                                             sr_anmeldedatum=date(2026, 1, 1), sr_erteilungsdatum=date(2025, 1, 1))
    assert 'Zukunft' in _fehler(_ergebnis, rt, **sr, sr_art='patent', sr_amt='dpma', sr_status='angemeldet',
                                sr_anmeldedatum=date(2027, 1, 1))
    _ergebnis(rt, **sr, sr_art='patent', sr_amt='dpma', sr_status='vorbereitung')      # ohne Anmeldung: ok
    _ergebnis(rt, **sr, sr_art='marke', sr_amt='anderes', sr_amt_text='USPTO', sr_status='angemeldet',
              sr_anmeldedatum=date(2026, 5, 1))


def test_vor_projektbeginn_erlaubt_mit_hinweis(rt):
    alt = _er_fest(_ergebnis(rt, version='Rev 3.6', datum=date(2024, 8, 1)))
    assert ER.nummer(alt) == 'ER-2024-0001'
    assert any('vor dem Projektbeginn' in h for h in ER.hinweise(alt))
    zustand, meldungen = _punkte(rt)['Hinweise zu Ergebnissen']
    assert zustand == 'hinweis' and 'vor dem Projektbeginn' in meldungen[0]


# --------------------------------------------------------------------------------------------------------------
# Festschreiben, Nummern, Kette, Trigger
# --------------------------------------------------------------------------------------------------------------

def test_festschreiben_nummer_je_jahr_des_datums_und_kette(rt):
    a = _er_fest(_ergebnis(rt, datum=date(2025, 4, 1), version='Rev 3'))
    b = _er_fest(_ergebnis(rt, datum=date(2026, 2, 1), version='Rev 3.6'))
    c = _er_fest(_ergebnis(rt, datum=date(2025, 9, 1), typ='firmware', bezeichnung='Firmware', version='v0.9',
                           lizenz='GPL-3.0-or-later'))
    assert [ER.nummer(x) for x in (a, b, c)] == ['ER-2025-0001', 'ER-2026-0001', 'ER-2025-0002']
    glieder = ER.kette(rt)
    assert [(g.kette_nr, g.ereignis, g.ergebnis_id) for g in glieder] == [(1, 'ergebnis', a.id), (2, 'ergebnis', b.id),
                                                                           (3, 'ergebnis', c.id)]
    assert ER.kette_pruefen(rt) == [] and ER.nummern_pruefen(rt) == []
    assert 'bereits festgeschrieben' in _fehler(ER.festschreiben, a, 'test')


def test_trigger_schuetzen_alle_ergebnis_tabellen(rt):
    er = _ergebnis(rt)
    ER.fundstelle_entwurf(er, 'test', art='commit', wert=COMMIT)
    db.session.commit()
    _er_fest(er)
    ER.lizenz_aendern(er, 'CERN-OHL-W-2.0', '', date(2026, 12, 1), 'Lizenz gelockert für Kooperation', 'test')
    db.session.commit()
    e = _fest(_entwurf(rt))[0]
    db.session.add(ElVerknuepfung(eintrag_id=e.id, ergebnis_id=er.id, am=EL.jetzt(), von='test'))
    db.session.commit()
    k = ElVerknuepfung.query.one()
    db.session.add(ElVerknuepfungWiderruf(verknuepfung_id=k.id, grund='Test Widerruf', am=EL.jetzt(), von='test'))
    db.session.commit()
    _abgelehnt(f"UPDATE el_ergebnis SET bezeichnung = 'X' WHERE id = {er.id}")
    _abgelehnt(f"DELETE FROM el_ergebnis WHERE id = {er.id}")
    _abgelehnt("UPDATE el_fundstelle SET wert = 'x'")
    _abgelehnt("DELETE FROM el_fundstelle")
    _abgelehnt("UPDATE el_ergebnis_vorgang SET wert = 'MIT'")
    _abgelehnt("DELETE FROM el_ergebnis_vorgang")
    _abgelehnt("UPDATE el_ergebnis_kette SET pruefsumme = 'x'")
    _abgelehnt("DELETE FROM el_ergebnis_kette")
    _abgelehnt("UPDATE el_verknuepfung SET grund = 'x'")
    _abgelehnt("DELETE FROM el_verknuepfung_widerruf")
    # Fundstelle an ein festes Ergebnis nur als Nachtrag (der Trigger blockt das „Unterschieben“)
    _abgelehnt(f"INSERT INTO el_fundstelle (ergebnis_id, art, wert, nachgetragen, angelegt_am) VALUES "
               f"({er.id}, 'tag', 'v9', {'false' if db.engine.dialect.name == 'postgresql' else 0}, "
               "CURRENT_TIMESTAMP)")
    # Entwurf bleibt frei aenderbar
    d = _ergebnis(rt, version='Rev 5')
    db.session.execute(text(f"UPDATE el_ergebnis SET version = 'Rev 5a' WHERE id = {d.id}"))
    db.session.commit()


def test_kette_erkennt_manipulation(rt):
    er = _ergebnis(rt)
    ER.fundstelle_entwurf(er, 'test', art='commit', wert=COMMIT)
    db.session.commit()
    _er_fest(er)
    ER.stufe_aendern(er, 'oeffentlich', date(2026, 12, 1), 'Veröffentlicht auf GitHub', 'test')
    db.session.commit()
    assert ER.kette_pruefen(rt) == []
    _ohne_schutz('el_ergebnis', 'el_ergebnis_fest_schutz', f"UPDATE el_ergebnis SET version = 'Rev 5' WHERE id = {er.id}")
    assert any('Glied 1' in f for f in ER.kette_pruefen(rt))
    _ohne_schutz('el_ergebnis', 'el_ergebnis_fest_schutz', f"UPDATE el_ergebnis SET version = 'Rev 4' WHERE id = {er.id}")
    assert ER.kette_pruefen(rt) == []
    _ohne_schutz('el_ergebnis_vorgang', 'el_ergebnis_vorgang_schutz', "UPDATE el_ergebnis_vorgang SET wert = 'intern'")
    assert any('Glied 2' in f for f in ER.kette_pruefen(rt))
    _ohne_schutz('el_ergebnis_vorgang', 'el_ergebnis_vorgang_schutz',
                 "UPDATE el_ergebnis_vorgang SET wert = 'oeffentlich'")
    _ohne_schutz('el_fundstelle', 'el_fundstelle_fest_schutz', f"UPDATE el_fundstelle SET wert = '{'0' * 40}'")
    assert any('Glied 1' in f for f in ER.kette_pruefen(rt))
    _ohne_schutz('el_fundstelle', 'el_fundstelle_fest_schutz', f"UPDATE el_fundstelle SET wert = '{COMMIT}'")
    assert ER.kette_pruefen(rt) == []
    _ohne_schutz('el_ergebnis_kette', 'el_ergebnis_kette_schutz', 'DELETE FROM el_ergebnis_kette WHERE kette_nr = 2')
    fehler = ER.kette_pruefen(rt)
    assert any('Kettenglieder statt genau einem' in f for f in fehler)
    assert _punkte(rt)['Ergebnis-Kette vollständig und unverändert'][0] == 'fehler'


# --------------------------------------------------------------------------------------------------------------
# Vorgaenger + Versionsketten
# --------------------------------------------------------------------------------------------------------------

def test_vorgaenger_regeln_und_versionsbaum(rt):
    r36 = _er_fest(_ergebnis(rt, version='Rev 3.6', datum=date(2026, 3, 1)))
    entwurf = _ergebnis(rt, version='Rev 3.7')
    assert 'festgeschriebenes Ergebnis' in _fehler(_ergebnis, rt, vorgaenger_id=entwurf.id)
    r4 = _er_fest(_ergebnis(rt, version='Rev 4', vorgaenger_id=r36.id))
    variante = _er_fest(_ergebnis(rt, version='Rev 4-lite', vorgaenger_id=r36.id, datum=date(2026, 11, 25)))
    fw = _er_fest(_ergebnis(rt, typ='firmware', bezeichnung='Firmware', version='v1.0', lizenz='GPL-3.0-or-later',
                            vorgaenger_id=r4.id, datum=date(2026, 2, 1)))
    hinweise = ER.hinweise(fw)
    assert any('andere Art' in h for h in hinweise) and any('vor dem Datum des Vorgängers' in h for h in hinweise)
    baum = [(ER.nummer(e), t) for e, t in ER.versionsbaum(rt)]
    assert baum[0] == (ER.nummer(r36), 0)
    assert (ER.nummer(r4), 1) in baum and (ER.nummer(variante), 1) in baum and (ER.nummer(fw), 2) in baum
    assert [v.id for v in ER.vorgaengerkette(fw)] == [r4.id, r36.id]
    assert {n.id for n in ER.nachfolger(r36)} == {r4.id, variante.id}
    assert _punkte(rt)['Versionsketten: Vorgänger festgeschrieben und kreisfrei'][0] == 'ok'
    # storniert: als neuer Vorgaenger gesperrt, bestehende Nachfolger -> Hinweis
    ER.stornieren(r36, 'Revision doppelt angelegt', 'test')
    db.session.commit()
    assert 'storniert' in _fehler(_ergebnis, rt, version='Rev 5', vorgaenger_id=r36.id)
    assert any('Vorgänger' in m and 'storniert' in m for m in _punkte(rt)['Hinweise zu Ergebnissen'][1])


def test_vorgaenger_kreis_wird_in_der_pruefung_rot(rt):
    a = _er_fest(_ergebnis(rt, version='A'))
    b = _er_fest(_ergebnis(rt, version='B', vorgaenger_id=a.id))
    _ohne_schutz('el_ergebnis', 'el_ergebnis_fest_schutz', f'UPDATE el_ergebnis SET vorgaenger_id = {b.id} WHERE id = {a.id}')
    assert _punkte(rt)['Versionsketten: Vorgänger festgeschrieben und kreisfrei'][0] == 'fehler'
    assert len(ER.versionsbaum(rt)) == 2                                      # trotzdem jedes genau einmal


# --------------------------------------------------------------------------------------------------------------
# Datierte Vorgaenge + Stand zu jedem Zeitpunkt (16.5)
# --------------------------------------------------------------------------------------------------------------

def test_lizenz_und_stufe_als_datierte_vorgaenge(rt, monkeypatch):
    er = _er_fest(_ergebnis(rt, datum=date(2026, 3, 1)))
    uhr = iter(datetime(2026, 12, 6, 10, m, tzinfo=timezone.utc) for m in range(60))
    monkeypatch.setattr(B, 'jetzt', lambda: next(uhr))                       # jede Aktion eine eigene Minute
    assert 'Entwürfe' in _fehler(ER.lizenz_aendern, _ergebnis(rt), 'MIT', '', date(2026, 4, 1), 'Grund lang', 't')
    assert 'schon' in _fehler(ER.lizenz_aendern, er, 'CERN-OHL-S-2.0', '', date(2026, 4, 1), 'Grund lang', 't')
    assert 'Zukunft' in _fehler(ER.lizenz_aendern, er, 'MIT', '', date(2026, 12, 7), 'Grund lang', 't')
    assert 'Grund' in _fehler(ER.lizenz_aendern, er, 'MIT', '', date(2026, 4, 1), 'kurz', 't')
    ER.lizenz_aendern(er, 'CERN-OHL-W-2.0', '', date(2026, 9, 1), 'Lizenz für Kooperation gelockert', 'test')
    db.session.commit()
    vor_erfassung = ElErgebnisVorgang.query.one().am                       # Stand direkt nach der Lizenz
    ER.stufe_aendern(er, 'oeffentlich', date(2026, 10, 1), 'Auf GitHub veröffentlicht', 'test')
    db.session.commit()
    assert er.lizenz == 'CERN-OHL-S-2.0' and er.stufe == 'intern'           # Anfangswerte unveraendert
    assert ER.stand(er)['lizenz'] == 'CERN-OHL-W-2.0' and ER.stand(er)['stufe'] == 'oeffentlich'
    assert ER.stand(er, stichtag=date(2026, 8, 31))['lizenz'] == 'CERN-OHL-S-2.0'
    assert ER.stand(er, stichtag=date(2026, 9, 1))['lizenz'] == 'CERN-OHL-W-2.0'
    assert ER.stand(er, stichtag=date(2026, 9, 30))['stufe'] == 'intern'
    assert ER.stand(er, erfasst_bis=vor_erfassung)['stufe'] == 'intern'     # „wie damals bekannt“
    assert ER.stand(er, erfasst_bis=vor_erfassung)['lizenz'] == 'CERN-OHL-W-2.0'
    assert ER.stand(er, bis_glied=2)['stufe'] == 'intern' and ER.stand(er, bis_glied=2)['lizenz'] == 'CERN-OHL-W-2.0'
    assert ER.stand(er, bis_glied=1)['lizenz'] == 'CERN-OHL-S-2.0'           # exakt je Kettenglied
    # nachtraeglich mit frueherem „gueltig ab“: ordnet sich nach dem Datum ein
    ER.lizenz_aendern(er, 'CERN-OHL-P-2.0', '', date(2026, 6, 1), 'Zwischenstand nachgetragen', 'test')
    db.session.commit()
    assert ER.stand(er, stichtag=date(2026, 7, 1))['lizenz'] == 'CERN-OHL-P-2.0'
    assert ER.stand(er)['lizenz'] == 'CERN-OHL-W-2.0'
    assert [g.ereignis for g in ER.kette(rt)] == ['ergebnis', 'vorgang', 'vorgang', 'vorgang']
    assert ER.kette_pruefen(rt) == []


def test_schutzrecht_status_verlauf(rt):
    sr = _er_fest(_schutzrecht(rt))
    assert 'nur bei der Art' in _fehler(ER.schutzrecht_aendern, _er_fest(_ergebnis(rt)), {'sr_status': 'erteilt'},
                                        date(2026, 12, 1), 'Grund lang', 't')
    assert 'Erteilungsdatum' in _fehler(ER.schutzrecht_aendern, sr, {'sr_status': 'erteilt'}, date(2026, 12, 1),
                                        'Erteilung mitgeteilt', 't')
    assert 'Keine Änderung' in _fehler(ER.schutzrecht_aendern, sr, {'sr_status': 'angemeldet'}, date(2026, 12, 1),
                                       'Erteilung mitgeteilt', 't')
    neu = ER.schutzrecht_aendern(sr, {'sr_status': 'erteilt', 'sr_erteilungsdatum': date(2026, 11, 30)},
                                 date(2026, 11, 30), 'Erteilungsbeschluss DPMA', 'test')
    db.session.commit()
    assert [v.feld for v in neu] == ['sr_status', 'sr_erteilungsdatum']
    s = ER.stand(sr)
    assert s['sr_status'] == 'erteilt' and s['sr_erteilungsdatum'] == date(2026, 11, 30)
    assert ER.stand(sr, stichtag=date(2026, 11, 29))['sr_status'] == 'angemeldet'
    assert sr.sr_status == 'angemeldet'                                          # Anfangswert bleibt
    assert _punkte(rt)['Angaben stimmig (Anfangswerte + Vorgänge)'][0] == 'ok'


def test_storno_sperrt_weitere_vorgaenge(rt):
    er = _er_fest(_ergebnis(rt))
    ER.stornieren(er, 'doppelt angelegt', 'test')
    db.session.commit()
    assert 'storniert' in _fehler(ER.stufe_aendern, er, 'oeffentlich', date(2026, 12, 1), 'Veröffentlicht', 't')
    assert 'storniert' in _fehler(ER.stornieren, er, 'noch einmal', 't')
    assert ER.stand(er)['storniert'] is not None
    assert ER.stand(er, stichtag=date(2026, 12, 5))['storniert'] is None


# --------------------------------------------------------------------------------------------------------------
# Fundstellen
# --------------------------------------------------------------------------------------------------------------

def test_fundstellen_arten_pruefen(rt):
    er = _ergebnis(rt)
    assert '40 Zeichen' in _fehler(ER.fundstelle_entwurf, er, 't', art='commit', wert='abc123')
    assert 'Leerzeichen' in _fehler(ER.fundstelle_entwurf, er, 't', art='tag', wert='v 1')
    assert 'Link' in _fehler(ER.fundstelle_entwurf, er, 't', art='link', wert='www.example.org')
    assert 'DOI' in _fehler(ER.fundstelle_entwurf, er, 't', art='doi', wert='zenodo 123')
    assert 'SHA-256' in _fehler(ER.fundstelle_entwurf, er, 't', art='datei_extern', name='gross.zip', sha256='abc')
    assert 'Datei auswählen' in _fehler(ER.fundstelle_entwurf, er, 't', art='datei')
    assert 'erlaubt sind' in _fehler(ER.fundstelle_entwurf, er, 't', art='datei', datei=_Datei(b'MZ\x00', 'x.exe'))
    assert 'erlaubt sind' in _fehler(ER.fundstelle_entwurf, er, 't', art='datei', datei=_Datei(PDF, 'tarnung.zip'))
    f = ER.fundstelle_entwurf(er, 't', art='doi', wert='https://doi.org/10.5281/zenodo.123456')
    assert f.wert == '10.5281/zenodo.123456'
    ER.fundstelle_entwurf(er, 't', art='commit', wert=COMMIT.upper())
    assert 'schon eingetragen' in _fehler(ER.fundstelle_entwurf, er, 't', art='commit', wert=COMMIT)


def test_fundstelle_datei_und_zip_gespeichert(rt, app):
    er = _ergebnis(rt)
    pdf = ER.fundstelle_entwurf(er, 't', art='datei', datei=_Datei(PDF, 'Schaltplan.pdf'))
    z = ER.fundstelle_entwurf(er, 't', art='datei', datei=_Datei(ZIP, 'Gerber_Rev4.zip'))
    leer = ER.fundstelle_entwurf(er, 't', art='datei', datei=_Datei(b'PK' + bytes([5, 6]) + bytes(18), 'leer.zip'))
    db.session.commit()
    assert leer.mime == 'application/zip'
    assert z.mime == 'application/zip' and z.sha256 == hashlib.sha256(ZIP).hexdigest()
    for f in (pdf, z):
        with open(ER.fundstelle_pfad_absolut(f), 'rb') as d:
            assert hashlib.sha256(d.read()).hexdigest() == f.sha256
    assert 'ergebnisse' in z.pfad
    gross = _Datei(b'%PDF' + b'0' * (B.BELEG_MAX + 1), 'riesig.pdf')
    assert 'außerhalb' in _fehler(ER.fundstelle_entwurf, er, 't', art='datei', datei=gross)
    extern = ER.fundstelle_entwurf(er, 't', art='datei_extern', name='Rohdaten_2026.tar', sha256='a' * 64)
    db.session.commit()
    assert extern.pfad is None
    _er_fest(er)
    assert ER.fundstellen_dateien_pruefen(rt) == []
    os.chmod(ER.fundstelle_pfad_absolut(z), 0o644)
    os.remove(ER.fundstelle_pfad_absolut(z))
    assert any('Datei fehlt' in m for m in ER.fundstellen_dateien_pruefen(rt))


def test_fundstelle_nachtragen_und_zurueckziehen(rt):
    er = _ergebnis(rt)
    ER.fundstelle_entwurf(er, 't', art='commit', wert=COMMIT)
    tag = ER.fundstelle_entwurf(er, 't', art='tag', wert='node-rev4')
    db.session.commit()
    ER.fundstelle_entfernen(tag)                                                  # Entwurf: entfernen erlaubt
    db.session.commit()
    _er_fest(er)
    assert 'nachtragen' in _fehler(ER.fundstelle_entwurf, er, 't', art='tag', wert='v2')
    assert 'zurückziehen' in _fehler(ER.fundstelle_entfernen, ER.fundstellen(er)[0])
    v = ER.fundstelle_nachtragen(er, date(2026, 11, 25), 'Release veröffentlicht', 'test', art='release',
                                 wert='https://github.com/openmyconet/hardware/releases/tag/node-rev4')[0]
    db.session.commit()
    neu = db.session.get(ElFundstelle, v.fundstelle_id)
    assert neu.nachgetragen and len(ER.stand(er)['fundstellen']) == 2
    assert len(ER.stand(er, stichtag=date(2026, 11, 24))['fundstellen']) == 1
    erst = ER.fundstellen(er)[0]
    ER.fundstelle_zurueckziehen(er, erst, date(2026, 12, 1), 'Commit war falsch zugeordnet', 'test')
    db.session.commit()
    assert [f.id for f in ER.stand(er)['fundstellen']] == [neu.id]
    assert len(ER.fundstellen(er)) == 2                                           # nichts geloescht
    assert 'nicht (mehr)' in _fehler(ER.fundstelle_zurueckziehen, er, erst, date(2026, 12, 2), 'nochmal weg', 't')
    assert [g.ereignis for g in ER.kette(rt)] == ['ergebnis', 'vorgang', 'vorgang']
    assert ER.kette_pruefen(rt) == [] and _punkte(rt)['Angaben stimmig (Anfangswerte + Vorgänge)'][0] == 'ok'


# --------------------------------------------------------------------------------------------------------------
# Korrektur
# --------------------------------------------------------------------------------------------------------------

def test_berichtigung_storniert_in_derselben_transaktion(rt):
    alt = _ergebnis(rt, datum=date(2026, 11, 2))
    ER.fundstelle_entwurf(alt, 't', art='commit', wert=COMMIT)
    db.session.commit()
    _er_fest(alt)
    ER.lizenz_aendern(alt, 'CERN-OHL-W-2.0', '', date(2026, 12, 1), 'Lizenz gelockert', 'test')
    db.session.commit()
    assert 'Grund' in _fehler(ER.berichtigung_anlegen, alt, 'kurz', 't')
    d = ER.berichtigung_anlegen(alt, 'Datum war falsch (Freigabe erst 20.11.)', 'test')
    db.session.commit()
    assert (d.lizenz, len(ER.fundstellen(d))) == ('CERN-OHL-W-2.0', 1)         # heute geltender Stand
    assert not ER.korrigierbar(alt)[0] and not ER.ist_storniert(alt)
    d.datum = date(2026, 11, 20)
    db.session.commit()
    _er_fest(d)
    assert ER.ist_storniert(alt) and ER.berichtigung_von(alt).id == d.id
    assert ER.nummer(d) == 'ER-2026-0002'
    assert [g.ereignis for g in ER.kette(rt)][-2:] == ['vorgang', 'ergebnis']    # Storno + Berichtigung
    assert ER.kette_pruefen(rt) == []
    zweite = ElErgebnis(**{c: getattr(d, c) for c in ('rechtstraeger_id', 'typ', 'bezeichnung', 'version', 'datum',
                                                     'lizenz', 'stufe')},
                        status='entwurf', ersetzt_id=alt.id, korrektur_grund='zweiter Tab', erfasst_am=EL.jetzt())
    db.session.add(zweite)
    db.session.commit()
    assert 'bereits storniert' in _fehler(ER.festschreiben, zweite, 'test')


def test_entwurf_loeschen_nur_entwurf(rt):
    er = _ergebnis(rt)
    ER.fundstelle_entwurf(er, 't', art='tag', wert='v1')
    db.session.commit()
    ER.entwurf_loeschen(er)
    db.session.commit()
    assert ElErgebnis.query.count() == 0 and ElFundstelle.query.count() == 0
    fest = _er_fest(_ergebnis(rt))
    assert 'Nur Entwürfe' in _fehler(ER.entwurf_loeschen, fest)


# --------------------------------------------------------------------------------------------------------------
# Pruefung, Pflichttest, Oberflaeche
# --------------------------------------------------------------------------------------------------------------

def test_pruefung_sauber_gruen(rt):
    a = _ergebnis(rt, version='Rev 3.6', datum=date(2026, 3, 1))
    ER.fundstelle_entwurf(a, 't', art='commit', wert=COMMIT)
    db.session.commit()
    _er_fest(a)
    b = _er_fest(_ergebnis(rt, vorgaenger_id=a.id))
    _er_fest(_schutzrecht(rt))
    ER.stufe_aendern(b, 'oeffentlich', date(2026, 12, 1), 'Veröffentlicht', 'test')
    db.session.commit()
    punkte = {t: z for g, _, p in EL.pruefung(rt) if g != 'Jahresstände und Kettenanker' for t, z, _ in p}
    assert all(z == 'ok' for z in punkte.values()), punkte     # EL3a-Gruppe: eigene Tests (frisch = Hinweise)
    assert 'Ergebnis-Kette vollständig und unverändert' in punkte


def test_unique_kettennummer_je_rechtstraeger(rt):
    _er_fest(_ergebnis(rt))
    g = ER.kette(rt)[0]
    db.session.add(ElErgebnisKette(rechtstraeger_id=rt.id, kette_nr=g.kette_nr, ereignis='ergebnis',
                                   ergebnis_id=g.ergebnis_id, am=EL.jetzt(), pruefsumme='x' * 64))
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_pflicht_ergebnisse_lassen_finanzen_und_el1_byte_gleich(app, client, superadmin, monkeypatch):
    """Viele Ergebnisse, Vorgaenge, Fundstellen, Storni und Berichtigungen: Finanzzahlen, Finanz-Exporte, Buchungskette
    UND alle EL1-Daten (Eintraege, Nachweise, Eintragskette, Saetze, Bewertungsversionen, Uebersichten) byte-gleich."""
    from test_buchhaltung_b3a import _alle, _jahr_2026
    from test_eigenleistung_el1b import _finanzstand, _viel_eigenleistung

    from omn import eigenleistung_bewertung as BW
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

    def el1_stand():
        erg = _finanzstand(client, rt)
        for t in db.metadata.sorted_tables:
            if t.name.startswith('el_') and t.name not in ER_TABELLEN:
                zeilen = db.session.execute(t.select().order_by(*t.primary_key.columns)).all()
                erg[f'tabelle_{t.name}'] = repr([tuple(z) for z in zeilen])
        bw = BW.aktuelle_bewertung(rt)
        erg['el_kette'] = repr(EL.kette_pruefen(rt))
        erg['bw_kette'] = repr(BW.bw_kette_pruefen(rt))
        erg['seit'] = repr(BW.seit_projektbeginn(rt, bw))
        for jahr in (2025, 2026):
            erg[f'el_jahr{jahr}'] = repr(BW.jahresauswertung(rt, jahr, bw))
        return erg

    vorher = el1_stand()
    gesehen = []
    for i in range(40):
        er = _ergebnis(rt, typ=('hardware', 'firmware', 'software', 'dokumentation')[i % 4], version=f'v{i}',
                       datum=date(2025 + i % 2, 1 + i % 12, 1 + i % 27), lizenz='GPL-3.0-or-later',
                       vorgaenger_id=gesehen[-1].id if gesehen and i % 3 else None)
        ER.fundstelle_entwurf(er, 't', art='tag', wert=f'tag-{i}')
        db.session.commit()
        _er_fest(er)
        if i % 9:
            gesehen.append(er)                                     # stornierte nie als Vorgaenger
        if i % 4 == 0:
            ER.stufe_aendern(er, 'oeffentlich', date(2026, 12, 1), 'Veröffentlicht', 'test')
        if i % 5 == 0:
            ER.fundstelle_nachtragen(er, date(2026, 12, 1), 'Release nachgetragen', 'test', art='doi',
                                     wert=f'10.5281/zenodo.{1000 + i}')
        if i % 9 == 0:
            ER.stornieren(er, 'Testweise storniert', 'test')
        db.session.commit()
    sr = _er_fest(_schutzrecht(rt))
    ER.schutzrecht_aendern(sr, {'sr_status': 'offengelegt'}, date(2026, 12, 1), 'Offenlegung', 'test')
    db.session.commit()
    # auch ueber die Oberflaeche
    for pfad in ('/admin/eigenleistung/ergebnisse', f'/admin/eigenleistung/ergebnis/{sr.id}',
                 '/admin/eigenleistung/pruefung', '/admin/eigenleistung', '/admin/eigenleistung/jahr/2026'):
        assert client.get(pfad).status_code == 200, pfad
    assert ER.kette_pruefen(rt) == [] and len(ER.kette(rt)) > 60
    nachher = el1_stand()
    assert nachher.keys() == vorher.keys()
    for schluessel in vorher:
        assert nachher[schluessel] == vorher[schluessel], schluessel


ER_TABELLEN = ('el_ergebnis', 'el_fundstelle', 'el_ergebnis_vorgang', 'el_verknuepfung', 'el_verknuepfung_widerruf',
               'el_ergebnis_kette')


def test_admin_ablauf(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    for pfad in ('/admin/eigenleistung/ergebnisse', '/admin/eigenleistung/ergebnisse/neu'):
        antwort = client.get(pfad)
        assert antwort.status_code == 200 and EL.HINWEIS in antwort.get_data(as_text=True), pfad
    antwort = client.post('/admin/eigenleistung/ergebnisse/neu', data={
        'typ': 'hardware', 'bezeichnung': 'BioComm Node', 'version': 'Rev 4', 'datum': '2026-11-20',
        'lizenz': 'CERN-OHL-S-2.0', 'stufe': 'intern', 'fs_art': 'datei',
        'fs_datei': (io.BytesIO(ZIP), 'Gerber_Rev4.zip')}, content_type='multipart/form-data')
    assert antwort.status_code == 302
    er = ElErgebnis.query.one()
    assert er.status == 'entwurf' and ER.fundstellen(er)[0].mime == 'application/zip'
    seite = client.get(f'/admin/eigenleistung/ergebnis/{er.id}').get_data(as_text=True)
    assert 'Gerber_Rev4.zip' in seite and 'Festschreiben' in seite
    assert client.get(f'/admin/eigenleistung/fundstelle/{ER.fundstellen(er)[0].id}').status_code == 200
    assert client.post(f'/admin/eigenleistung/ergebnis/{er.id}/festschreiben').status_code == 302
    assert db.session.get(ElErgebnis, er.id).status == 'fest'
    assert 'ER-2026-0001' in client.get('/admin/eigenleistung/ergebnisse').get_data(as_text=True)
    client.post(f'/admin/eigenleistung/ergebnis/{er.id}/lizenz', data={
        'lizenz': 'CERN-OHL-W-2.0', 'gueltig_ab': '2026-12-01', 'grund': 'Kooperation mit Labor'})
    client.post(f'/admin/eigenleistung/ergebnis/{er.id}/fundstelle', data={
        'fs_art': 'commit', 'fs_wert': COMMIT, 'gueltig_ab': '2026-12-02', 'grund': 'Commit nachgetragen'})
    client.post(f'/admin/eigenleistung/ergebnis/{er.id}/stufe', data={
        'stufe': 'vertraulich', 'gueltig_ab': '2026-12-05', 'grund': 'x'})                    # Grund zu kurz
    assert [v.feld for v in ElErgebnisVorgang.query.order_by(ElErgebnisVorgang.id)] == ['lizenz', 'fundstelle_hinzu']
    seite = client.get(f'/admin/eigenleistung/ergebnis/{er.id}').get_data(as_text=True)
    assert 'CERN-OHL-W-2.0' in seite and 'anfangs: CERN-OHL-S-2.0' in seite and 'gültig ab 01.12.2026' in seite
    # Schutzrecht ueber die Oberflaeche
    antwort = client.post('/admin/eigenleistung/ergebnisse/neu', data={
        'typ': 'schutzrecht', 'bezeichnung': 'Impedanzmessung', 'datum': '2026-06-01', 'lizenz': 'keine',
        'stufe': 'vertraulich', 'sr_art': 'patent', 'sr_amt': 'dpma', 'sr_status': 'angemeldet',
        'sr_anmeldedatum': '2026-06-01'})
    assert antwort.status_code == 302
    sr = ElErgebnis.query.filter_by(typ='schutzrecht').one()
    client.post(f'/admin/eigenleistung/ergebnis/{sr.id}/festschreiben')
    client.post(f'/admin/eigenleistung/ergebnis/{sr.id}/schutzrecht', data={
        'sr_aktenzeichen': '10 2026 000 001.2', 'gueltig_ab': '2026-06-15', 'grund': 'Eingangsbestätigung DPMA'})
    assert ER.stand(db.session.get(ElErgebnis, sr.id))['sr_aktenzeichen'] == '10 2026 000 001.2'
    # Korrektur
    assert client.get(f'/admin/eigenleistung/ergebnis/{er.id}/korrigieren').status_code == 200
    antwort = client.post(f'/admin/eigenleistung/ergebnis/{er.id}/korrigieren', data={
        'aktion': 'berichtigen', 'grund': 'Version falsch eingetragen'})
    assert antwort.status_code == 302
    d = ElErgebnis.query.filter_by(ersetzt_id=er.id).one()
    assert client.get(f'/admin/eigenleistung/ergebnis/{d.id}/bearbeiten').status_code == 200
    client.post(f'/admin/eigenleistung/ergebnis/{d.id}/festschreiben')
    assert ER.ist_storniert(db.session.get(ElErgebnis, er.id))
    assert client.get('/admin/eigenleistung/pruefung').status_code == 200
    aktionen = {a.aktion for a in AdminAudit.query}
    assert {'eigenleistung_ergebnis_entwurf', 'eigenleistung_ergebnis_festgeschrieben',
            'eigenleistung_ergebnis_vorgang', 'eigenleistung_ergebnis_storniert',
            'eigenleistung_ergebnis_berichtigung'} <= aktionen
    assert ER.kette_pruefen(rt) == []


def test_formular_behaelt_datei_bei_fehler(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.post('/admin/eigenleistung/ergebnisse/neu', data={
        'typ': 'hardware', 'bezeichnung': 'x', 'datum': '2026-11-20', 'lizenz': 'MIT', 'stufe': 'intern',
        'fs_art': 'datei', 'fs_datei': (io.BytesIO(PDF), 'Schaltplan.pdf')},
        content_type='multipart/form-data').get_data(as_text=True)
    assert 'Bezeichnung' in seite and 'Gewählt: Schaltplan.pdf' in seite
    assert ElErgebnis.query.count() == 0


def test_nur_superadmin(app, client, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    assert client.get('/admin/eigenleistung/ergebnisse').status_code in (302, 403)


def test_keine_finanztabelle_kennt_die_ergebnisse(app):
    from sqlalchemy import inspect
    insp = inspect(db.engine)
    for tabelle in ('buchung', 'beleg', 'fin_abgleich', 'fin_jahresabschluss', 'el_eintrag', 'el_bewertung'):
        assert not [f for f in insp.get_foreign_keys(tabelle)
                    if f['referred_table'] in ER_TABELLEN], tabelle
