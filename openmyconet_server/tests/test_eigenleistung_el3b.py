"""Eigenleistungsdokumentation Stufe EL3b (07.12.2026): Jahres- und Gesamtexport mit Inhaltsuebersicht und Stufen.
Laeuft auf SQLite und PostgreSQL.

Umsetzungsplan EL3 3.3 und Auflagen:
- A3/A10: massgeblich ist die HEUTE geltende Stufe; eingefrorene Staende bleiben byte-gleich;
- A5: datei_extern getrennt ausgewiesen und gezaehlt;
- A6: Summe des Gesamtexports aus den Jahresstaenden, nicht neu gerechnet; unbekannter Umfang nie 0 h;
- A9: paketweiter Vertraulichkeitsschutz -- nichts Ausgeschlossenes in JSON, CSV, PDF, Anleitung, Manifest,
  Versionsbeziehungen, Dateinamen, Metadaten;
- A11/A12: Grenzen der Pruefsummen benannt; interne Integritaet und externer Anker getrennt.

Nachbesserung nach Robbys Durchsicht (07.12.2026): Summen gefiltert (Voreinstellung) oder ausdruecklich vollstaendig
mit Warnung -- fuer alle Summen-, Aenderungs- und Aufschluesselungszeilen; Platzhalter ohne Einzel-Pruefsummen und
ohne indirekte Verweise; drei Pruefaussagen getrennt; Sperre (Paralleltest in test_eigenleistung_parallel_pg.py);
Beschriftung „Gesamtsumme der eingefrorenen Jahresstaende“.
"""
import hashlib
import io
import json
import re
import zipfile
import zlib
from datetime import date

import pytest
from conftest import eingeloggt
from sqlalchemy import text
from test_eigenleistung_el1a import _Datei, _entwurf, _fest, _nachweis
from test_eigenleistung_el2a import _er_fest, _ergebnis
from test_eigenleistung_el2b import _verknuepfen
from test_eigenleistung_el3a import EXTERN_SHA, HEUTE, _einfrieren, _fehler, _jahr_2025

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_export as EX
from omn import eigenleistung_jahresstand as JS
from omn import sporist
from omn.extensions import db
from omn.models import AdminAudit, ElErgebnisKette, ElJahresstand, ElMappe, ElNachweis

GEHEIM = 'GEHEIMPROJEKT-Kappa'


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


# --------------------------------------------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------------------------------------------

def _ue(rt, umfang='jahr', jahr=2025, quelle=None):
    g = EX.grundlage(rt, umfang, jahr, quelle)
    return g, EX.uebersicht(g)


def _alle_mit(ue):
    """Haken wie in der Oberflaeche vorbelegt: intern an, vertraulich aus."""
    return [k for k, p in EX.alle_punkte(ue).items() if p['heute'] == 'intern']


def _export(rt, umfang='jahr', jahr=2025, quelle=None, mit=None, zweck=None, bestaetigt=False, summen='gefiltert'):
    _, ue = _ue(rt, umfang, jahr, quelle)
    daten, name, mappe = EX.erzeugen(rt, umfang, jahr, quelle, ue['sha'], _alle_mit(ue) if mit is None else mit,
                                     zweck, bestaetigt, 'test', summen=summen)
    db.session.commit()
    return daten, name, mappe


def _dateien(daten):
    with zipfile.ZipFile(io.BytesIO(daten)) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


def _pdf_klartext(pdf):
    """Alle (entpackten) Inhaltsstroeme + Metadaten des PDF als Text -- fuer die Suche nach Ausgeschlossenem."""
    teile = [pdf]
    for m in re.finditer(rb'(?<!end)stream\r?\n', pdf):
        # Ab dem Stream-Anfang entpacken, bis der zlib-Strom selbst endet. Vorher wurde per Suchmuster bis
        # „\r?\nendstream“ ausgeschnitten: endeten die gepackten Bytes zufaellig auf \r, fehlte ein Byte, das
        # Entpacken scheiterte und Text im PDF wurde uebersehen (Test wackelte, je nach Zufallsinhalt).
        d = zlib.decompressobj()
        try:
            inhalt = d.decompress(pdf[m.end():])
            if d.eof:
                teile.append(inhalt)
                continue
        except zlib.error:
            pass
        teile.append(pdf[m.end():pdf.find(b'endstream', m.end())])
    return b'\n'.join(teile).decode('latin-1')


def _alles_als_text(daten, name=''):
    """Paket komplett als Text: Dateiname, ZIP-Verzeichnis, jede Datei (PDF entpackt)."""
    teile = [name, daten.decode('latin-1')]
    for n, inhalt in _dateien(daten).items():
        teile.append(n)
        teile.append(_pdf_klartext(inhalt) if n.endswith('.pdf') else inhalt.decode('utf-8'))
    return '\n'.join(teile)


def _stand_vertraulich(rt):
    """2025 mit Jahresstand 1; danach (heute) wird ein Nachweis und ein Ergebnis vertraulich."""
    d = _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    return d, js


def _snapshot_bytes():
    return [(js.id, js.schnappschuss, js.schnappschuss_sha, js.pruefsumme)
            for js in ElJahresstand.query.order_by(ElJahresstand.id)]


# --------------------------------------------------------------------------------------------------------------
# Grundlage
# --------------------------------------------------------------------------------------------------------------

def test_jahresexport_aus_stand_nennt_jahr_und_standnummer(rt):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    daten, name, mappe = _export(rt, quelle=f'stand-{js.id}')
    assert name == 'eigenleistung_2025_stand1.zip'
    f = _dateien(daten)
    assert set(f) == set(EX.DATEIEN['jahr'])
    inh = json.loads(f['inhalt.json'])
    assert inh['titel'] == 'Jahresexport 2025 · Stand 1' and not inh['aktuell']
    assert inh['teile'][0]['stand']['pruefsumme'] == js.pruefsumme
    # Alles enthalten: gefilterte Summen = die eingefrorenen Kennzahlen
    k = JS.daten(js)['kennzahlen']
    assert inh['summen_modus'] == 'gefiltert' and mappe.summen == 'gefiltert'
    assert inh['teile'][0]['summen']['gesamt'] == k['summen']['gesamt']
    assert inh['teile'][0]['wert_cent'] == k['wert']['cent']
    assert mappe.art == 'export' and mappe.umfang == 'jahr' and mappe.stand_id == js.id and not mappe.aktuell
    assert mappe.paket_sha == hashlib.sha256(daten).hexdigest()
    assert mappe.manifest_sha == hashlib.sha256(f['pruefsummen.sha256']).hexdigest()


def test_manifest_passt_zu_jeder_datei(rt):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    f = _dateien(_export(rt, quelle=f'stand-{js.id}')[0])
    zeilen = f['pruefsummen.sha256'].decode().splitlines()
    assert len(zeilen) == len(f) - 1
    for z in zeilen:
        h, n = z.split('  ')
        assert hashlib.sha256(f[n]).hexdigest() == h
    assert f['eintraege.csv'].startswith('﻿'.encode()) and b'\r\n' in f['eintraege.csv']


def test_aktueller_stand_nur_ausdruecklich_und_beschriftet(rt):
    _jahr_2025(rt)
    assert 'eingefrorenen Stand' in _fehler(EX.grundlage, rt, 'jahr', 2025, None)
    assert 'eingefrorenen Stand' in _fehler(EX.grundlage, rt, 'jahr', 2025, 'stand-999')
    daten, name, mappe = _export(rt, quelle='aktuell')
    assert name == 'eigenleistung_2025_aktuell_2026-12-06.zip' and mappe.aktuell
    f = _dateien(daten)
    assert 'NOCH NICHT EINGEFROREN' in f['lies_mich.txt'].decode()
    assert json.loads(f['inhalt.json'])['aktuell'] is True
    assert 'noch nicht eingefroren' in _pdf_klartext(f['bericht.pdf'])


def test_stand_eines_anderen_jahres_abgelehnt(rt):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    assert 'eingefrorenen Stand' in _fehler(EX.grundlage, rt, 'jahr', 2026, f'stand-{js.id}')


# --------------------------------------------------------------------------------------------------------------
# Inhaltsuebersicht + Auswahlregeln (16.4)
# --------------------------------------------------------------------------------------------------------------

def test_uebersicht_zeigt_jede_gruppe_nachweis_ergebnis_mit_stufe(rt):
    d = _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    _, ue = _ue(rt, quelle=f'stand-{js.id}')
    assert {gr['nummer'] for gr in ue['gruppen']} == {EL.nummer(d[k]) for k in ('e1', 'e2', 'e3', 'e4')}
    assert sum(len(gr['nachweise']) for gr in ue['gruppen']) == ElNachweis.query.count()
    assert [x['nummer'] for x in ue['ergebnisse']] == [ER.nummer(d['er'])]
    assert all(p['heute'] == 'intern' for p in EX.alle_punkte(ue).values())
    assert ue['zaehlung']['eintrag']['intern'] == 4


def test_vertraulich_ohne_haken_nie_enthalten_nur_platzhalter(rt):
    d, js = _stand_vertraulich(rt)
    n = ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first()
    EL.stufe_aendern(n, 'vertraulich', 'Lieferantenangebot, vertraulich', 'test')
    db.session.commit()
    daten, _, mappe = _export(rt, quelle=f'stand-{js.id}')
    f = _dateien(daten)
    inh = json.loads(f['inhalt.json'])
    nummern = [e['nummer'] for e in inh['eintraege']]
    assert EL.nummer(d['e1']) not in nummern                    # Eintrag erbt „vertraulich“ -> ausgeschlossen
    # nur der Eintrag als Platzhalter -- sein Nachweis bekommt keinen eigenen (waere ein Verweis auf den Eintrag)
    assert inh['platzhalter'] == [{'platzhalter': 'P1', 'art': 'Eintrag', 'stufe_heute': 'vertraulich',
                                   'hinweis': 'vertraulich, nicht angehakt'}]
    assert mappe.vertraulich_anzahl == 0 and mappe.platzhalter_anzahl == len(inh['platzhalter'])
    # Die damalige Stufe im Schnappschuss bleibt „intern“
    assert JS.daten(db.session.get(ElJahresstand, js.id))['eintraege'][0]['nachweise'][0]['stufe'] == 'intern'


def test_vertraulich_nur_mit_haken_zweck_und_bestaetigung(rt):
    d, js = _stand_vertraulich(rt)
    ER.stufe_aendern(d['er'], 'vertraulich', date(2026, 12, 1), 'Patentanmeldung vorbereitet', 'test')
    db.session.commit()
    _, ue = _ue(rt, quelle=f'stand-{js.id}')
    mit = [*_alle_mit(ue), 'R:' + ER.nummer(d['er'])]
    assert 'Zweck' in _fehler(EX.erzeugen, rt, 'jahr', 2025, f'stand-{js.id}', ue['sha'], mit, 'kurz', True, 't')
    assert 'bestätigen' in _fehler(EX.erzeugen, rt, 'jahr', 2025, f'stand-{js.id}', ue['sha'], mit,
                                   'Förderantrag Land, Anlage 3', False, 't')
    assert ElMappe.query.count() == 0
    daten, _, mappe = _export(rt, quelle=f'stand-{js.id}', mit=mit, zweck='Förderantrag Land, Anlage 3',
                              bestaetigt=True)
    assert mappe.vertraulich_anzahl == 1 and mappe.vertraulich_bestaetigt and mappe.zweck.startswith('Förder')
    inh = json.loads(_dateien(daten)['inhalt.json'])
    assert [r['nummer'] for r in inh['ergebnisse']] == [ER.nummer(d['er'])]
    assert inh['ergebnisse'][0]['stufe_damals'] == 'intern' and inh['ergebnisse'][0]['stufe_heute'] == 'vertraulich'
    assert inh['vertraulich_enthalten'] == 1


def test_intern_abwaehlbar(rt):
    d, js = _stand_vertraulich(rt)
    _, ue = _ue(rt, quelle=f'stand-{js.id}')
    ohne = [k for k in _alle_mit(ue) if k != 'E:' + EL.nummer(d['e2'])]
    inh = json.loads(_dateien(_export(rt, quelle=f'stand-{js.id}', mit=ohne)[0])['inhalt.json'])
    assert EL.nummer(d['e2']) not in [e['nummer'] for e in inh['eintraege']]
    assert any(p['hinweis'].startswith('intern, abgewählt') for p in inh['platzhalter'])


def test_oeffentlich_immer_enthalten(rt):
    d, js = _stand_vertraulich(rt)
    ER.stufe_aendern(d['er'], 'oeffentlich', date(2026, 12, 1), 'Veröffentlicht auf GitHub', 'test')
    db.session.commit()
    inh = json.loads(_dateien(_export(rt, quelle=f'stand-{js.id}', mit=[])[0])['inhalt.json'])
    assert [r['nummer'] for r in inh['ergebnisse']] == [ER.nummer(d['er'])]
    assert inh['eintraege'] == []                                # intern ohne Haken -> abgewählt


def test_nachweis_nur_mit_seinem_eintrag(rt):
    d, js = _stand_vertraulich(rt)
    n = ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first()
    _, ue = _ue(rt, quelle=f'stand-{js.id}')
    mit = [k for k in _alle_mit(ue) if k != 'E:' + EL.nummer(d['e1'])]
    assert f'N:{n.id}' in mit
    daten, _, mappe = _export(rt, quelle=f'stand-{js.id}', mit=mit)
    inh = json.loads(_dateien(daten)['inhalt.json'])
    assert inh['nachweise'] == []
    # auch die Auswahl selbst (Protokoll) fuehrt den Nachweis nicht als enthalten
    assert f'N:{n.id}' not in json.loads(mappe.auswahl)
    punkte = {z[0]: z for z in json.loads(mappe.uebersicht)['punkte']}
    assert punkte[f'N:{n.id}'][3] is False
    assert [p['art'] for p in inh['platzhalter']] == ['Eintrag']          # kein Nachweis-Platzhalter
    assert 'gehört zu' not in json.dumps(inh, ensure_ascii=False)


def test_uebersicht_geaendert_wird_abgelehnt(rt):
    """Der Haken wurde gesetzt, als der Nachweis noch intern war; inzwischen ist er vertraulich. Auch mit Zweck und
    Bestaetigung (fuer etwas anderes gedacht) darf er so nicht ins Paket -- die Uebersicht muss neu geladen werden."""
    d, js = _stand_vertraulich(rt)
    _, ue = _ue(rt, quelle=f'stand-{js.id}')
    n = ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first()
    EL.stufe_aendern(n, 'vertraulich', 'inzwischen vertraulich', 'test')
    db.session.commit()
    meldung = _fehler(EX.erzeugen, rt, 'jahr', 2025, f'stand-{js.id}', ue['sha'], _alle_mit(ue),
                      'Förderantrag Land, Anlage 3', True, 't')
    assert 'geändert' in meldung and ElMappe.query.count() == 0


# --------------------------------------------------------------------------------------------------------------
# A9: paketweit -- nichts Ausgeschlossenes in irgendeiner Datei
# --------------------------------------------------------------------------------------------------------------

def _geheimes_jahr(rt):
    """Ein vertraulicher Eintrag mit Datei + Verweis, ein vertrauliches Ergebnis als Vorgaenger eines internen,
    verknuepft mit einem internen Eintrag; Jahresstand 1."""
    d = _jahr_2025(rt)
    e5 = _entwurf(rt, von=date(2025, 8, 1), bis=date(2025, 8, 1), minuten=45, taetigkeit=f'{GEHEIM} Messung')
    n5 = _nachweis(e5, inhalt=b'%PDF-1.4 Angebot Lieferant, eigener Inhalt', name=f'{GEHEIM}_angebot.pdf')
    _fest(e5)
    er_geheim = _ergebnis(rt, datum=date(2025, 7, 1), bezeichnung=f'{GEHEIM} Sensor', version='v0')
    db.session.commit()
    _er_fest(er_geheim)
    er_nach = _ergebnis(rt, datum=date(2025, 9, 1), bezeichnung='Sensor öffentlich', version='v1',
                        vorgaenger_id=er_geheim.id)
    db.session.commit()
    _er_fest(er_nach)
    _verknuepfen(d['e2'], er_geheim)
    _verknuepfen(e5, er_nach)
    js = _einfrieren(rt, 2025)
    EL.stufe_aendern(n5, 'vertraulich', 'Angebot eines Lieferanten', 'test')
    ER.stufe_aendern(er_geheim, 'vertraulich', date(2026, 12, 1), 'Patent in Vorbereitung', 'test')
    db.session.commit()
    return d, e5, n5, er_geheim, er_nach, js


def test_a9_nichts_ausgeschlossenes_in_irgendeiner_datei(rt):
    d, e5, n5, er_geheim, er_nach, js = _geheimes_jahr(rt)
    vorher = _snapshot_bytes()
    daten, name, _ = _export(rt, quelle=f'stand-{js.id}')
    alles = _alles_als_text(daten, name)
    for verboten in (GEHEIM, ER.nummer(er_geheim), EL.nummer(e5), n5.original_name):
        assert verboten not in alles, verboten
    inh = json.loads(_dateien(daten)['inhalt.json'])
    # Versionsbeziehung zum ausgeschlossenen Vorgaenger weggelassen, Verknuepfung zum ausgeschlossenen Ergebnis auch
    r = next(r for r in inh['ergebnisse'] if r['nummer'] == ER.nummer(er_nach))
    assert r['vorgaenger'] is None
    e2 = next(e for e in inh['eintraege'] if e['nummer'] == EL.nummer(d['e2']))
    assert e2['ergebnisse'] == []
    # Platzhalter ohne jede Einzel-Pruefsumme (Punkt 2): weder SHA-256 der Datei noch Ketten-Pruefsummen
    assert [(p['art'], p['stufe_heute']) for p in inh['platzhalter']] == [('Eintrag', 'vertraulich'),
                                                                         ('Ergebnis', 'vertraulich')]
    assert all(set(p) == {'platzhalter', 'art', 'stufe_heute', 'hinweis'} for p in inh['platzhalter'])
    glied = ElErgebnisKette.query.filter_by(ergebnis_id=er_geheim.id, ereignis='ergebnis').one().pruefsumme
    for verboten in (n5.sha256, e5.pruefsumme, glied):
        assert verboten not in alles
    # gefilterte Summen: genau die enthaltenen Eintraege (die 45 min des vertraulichen fehlen)
    t = inh['teile'][0]
    assert t['summen']['gesamt'] == sum(e['minuten'] or 0 for e in inh['eintraege'] if e['herkunft'] != 'dritter')
    assert JS.daten(js)['kennzahlen']['summen']['gesamt'] - t['summen']['gesamt'] == 45
    assert _snapshot_bytes() == vorher                                      # A10: Staende unveraendert


def test_a9_keine_db_ids_und_feste_dateinamen(rt):
    js = _geheimes_jahr(rt)[-1]
    daten, name, _ = _export(rt, quelle=f'stand-{js.id}')
    f = _dateien(daten)
    assert set(f) == set(EX.DATEIEN['jahr'])
    inh = f['inhalt.json'].decode()
    assert '"id"' not in inh and 'ergebnis_id' not in inh and 'person_id' not in inh
    assert GEHEIM not in name


# --------------------------------------------------------------------------------------------------------------
# A5, Personen, Grenzen, A12
# --------------------------------------------------------------------------------------------------------------

def test_a5_extern_getrennt_gezaehlt(rt):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    f = _dateien(_export(rt, quelle=f'stand-{js.id}')[0])
    inh = json.loads(f['inhalt.json'])
    assert inh['zaehlung']['fundstellen'] == {'datei': 1, 'datei_extern': 1, 'verweis': 0}
    fs = f['fundstellen.csv'].decode('utf-8')
    assert 'externe Datei – nur Prüfsumme hinterlegt, Inhalt nicht geprüft' in fs and EXTERN_SHA in fs
    assert '1 externe Datei(en) – nur Prüfsumme hinterlegt, Inhalt nicht geprüft' in f['lies_mich.txt'].decode()


def test_dritte_ohne_einwilligung_anonymisiert(rt):
    d = _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    f = _dateien(_export(rt, quelle=f'stand-{js.id}')[0])
    e3 = next(e for e in json.loads(f['inhalt.json'])['eintraege'] if e['nummer'] == EL.nummer(d['e3']))
    assert e3['person'] == EX.ANONYM
    assert 'Werkstatt' not in f['eintraege.csv'].decode('utf-8').split('Werkstatt lötet')[0]


def test_a11_a12_drei_pruefaussagen_getrennt(rt):
    """Punkt 3: Manifestpruefung, externer Ankervergleich und kryptografischer Nachweis der Verbindung konkreter
    Exportinhalte zum Anker ausdruecklich unterschieden -- und die Grenze schon in EL3b benannt."""
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    f = _dateien(_export(rt, quelle=f'stand-{js.id}')[0])
    lies = ' '.join(f['lies_mich.txt'].decode().split())          # Zeilenumbrueche der Anleitung egal
    inh = json.loads(f['inhalt.json'])
    grenze = ('Ein unveränderter Anker zusammen mit einem neu berechneten Manifest beweist nicht die Unverändertheit '
              'der exportierten Inhalte.')
    for frage in ('1. Manifestprüfung (interne Datenintegrität)', '2. Externer Ankervergleich',
                  '3. Kryptografischer Nachweis der Verbindung konkreter Exportinhalte zum Anker'):
        assert frage in lies and frage in [a['frage'] for a in inh['pruefaussagen']]
    assert grenze in lies and grenze in json.dumps(inh, ensure_ascii=False)
    assert 'Ein Manifest kann jeder neu berechnen' in lies and 'NICHT kryptografisch nachgewiesen' in lies
    assert 'sind die ANKERWERTE echt' in lies and 'verrät den Inhalt' in lies
    pdf = _pdf_klartext(f['bericht.pdf'])
    for teil in ('1. Manifestpr', '2. Externer Ankervergleich', '3. Kryptografischer Nachweis der Verbindung',
                 'beweist nicht die Unver'):
        assert teil in pdf, teil


# --------------------------------------------------------------------------------------------------------------
# Gesamtexport
# --------------------------------------------------------------------------------------------------------------

def test_gesamtexport_summe_aus_jahresstaenden_nicht_neu_gerechnet(rt):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    # danach: Nachtrag fuer 2025 (nicht im Stand) und laufendes Jahr 2026
    _fest(_entwurf(rt, von=date(2025, 11, 3), bis=date(2025, 11, 3), minuten=30, taetigkeit='Nachtrag 2025'))
    _fest(_entwurf(rt, von=date(2026, 2, 3), bis=date(2026, 2, 3), minuten=60, taetigkeit='Arbeit 2026'))
    daten, name, mappe = _export(rt, umfang='gesamt', jahr=None, summen='vollstaendig')
    assert name == 'eigenleistung_gesamt_2026-12-06.zip' and mappe.umfang == 'gesamt' and mappe.aktuell
    assert mappe.summen == 'vollstaendig'
    f = _dateien(daten)
    assert set(f) == set(EX.DATEIEN['gesamt'])
    inh = json.loads(f['inhalt.json'])
    k = JS.daten(js)['kennzahlen']
    assert inh['summe']['gesamt'] == k['summen']['gesamt'] and inh['summe']['jahre'] == [2025]
    assert inh['summe']['wert_cent'] == k['wert']['cent']
    t25 = next(t for t in inh['teile'] if t['jahr'] == 2025)
    assert t25['aenderung']['minuten']['gesamt'] == 30
    t26 = next(t for t in inh['teile'] if t['jahr'] == 2026)
    assert t26['aktuell'] and t26['stand'] is None
    jahre = f['jahre.csv'].decode('utf-8')
    # Punkt 5: Beschriftung
    assert 'Gesamtsumme der eingefrorenen Jahresstände (vollständig, einschließlich nicht enthaltener Einträge)' in jahre
    assert 'Summe seit Projektbeginn' not in _alles_als_text(daten)
    assert 'seit dem letzten Stand geändert (vollständig, einschließlich nicht enthaltener Einträge; nicht in der ' \
           'Gesamtsumme)' in jahre
    assert 'noch nicht eingefroren (nicht in der Gesamtsumme)' in jahre
    pdf = _pdf_klartext(f['bericht.pdf'])
    assert 'eingefrorene Jahresst' in pdf and 'Summen je Jahr - eingefrorene Jahresstände und noch nicht eingefrorene Jahre' in pdf
    # gefiltert (Voreinstellung): der Nachtrag 2025 ist kein enthaltener Eintrag -> keine Aenderungszeile
    inh_g = json.loads(_dateien(_export(rt, umfang='gesamt', jahr=None)[0])['inhalt.json'])
    assert next(t for t in inh_g['teile'] if t['jahr'] == 2025)['aenderung'] is None
    assert inh_g['summe']['gesamt'] == k['summen']['gesamt']            # alles enthalten -> gleich
    # Nachtrag-Eintrag 2025 kommt nicht aus dem Stand -> nicht in den Eintraegen; 2026 schon (aktuell)
    nummern = {e['taetigkeit'] for e in inh['eintraege']}
    assert 'Arbeit 2026' in nummern and 'Nachtrag 2025' not in nummern


def test_gesamtexport_unbekannter_umfang_nie_null(rt):
    _jahr_2025(rt)
    _einfrieren(rt, 2025)
    inh = json.loads(_dateien(_export(rt, umfang='gesamt', jahr=None)[0])['inhalt.json'])
    assert inh['summe']['unbekannt_eintraege'] == 1


def test_gesamtexport_nimmt_nie_zwischenstand(rt):
    _fest(_entwurf(rt, von=date(2026, 2, 3), bis=date(2026, 2, 3), minuten=60, taetigkeit='Arbeit 2026'))
    JS.einfrieren(rt, 2026, None, 'test', 'zwischenstand')
    db.session.commit()
    inh = json.loads(_dateien(_export(rt, umfang='gesamt', jahr=None)[0])['inhalt.json'])
    assert [t['aktuell'] for t in inh['teile']] == [True] and inh['summe']['jahre'] == []


def test_gesamtexport_versionskette_nur_zwischen_enthaltenen(rt):
    _, _, _, er_geheim, er_nach, _ = _geheimes_jahr(rt)
    er3 = _ergebnis(rt, datum=date(2025, 10, 1), bezeichnung='Sensor v2', version='v2', vorgaenger_id=er_nach.id)
    db.session.commit()
    _er_fest(er3)
    JS.einfrieren(rt, 2025, f'{GEHEIM}: v2 nachgetragen', 'test')        # Folgestand 2 enthaelt v2
    db.session.commit()
    daten, name, _ = _export(rt, umfang='gesamt', jahr=None)
    inh = json.loads(_dateien(daten)['inhalt.json'])
    r = {x['nummer']: x for x in inh['ergebnisse']}
    assert r[ER.nummer(er_nach)]['vorgaenger'] is None
    assert r[ER.nummer(er_nach)]['nachfolger'] == [ER.nummer(er3)]
    assert r[ER.nummer(er3)]['vorgaenger'] == ER.nummer(er_nach)
    alles = _alles_als_text(daten, name)
    assert GEHEIM not in alles and ER.nummer(er_geheim) not in alles


# --------------------------------------------------------------------------------------------------------------
# Protokoll, Schutz, Byte-Gleichheit
# --------------------------------------------------------------------------------------------------------------

def test_mappe_nie_update_delete(rt):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    _, _, mappe = _export(rt, quelle=f'stand-{js.id}')
    for sql in ('UPDATE el_mappe SET zweck = :z WHERE id = :i', 'DELETE FROM el_mappe WHERE id = :i'):
        with pytest.raises(Exception, match='unveraenderbar'):
            db.session.execute(text(sql), {'z': 'x', 'i': mappe.id})
        db.session.rollback()


def _tabellen_bytes():
    namen = [r[0] for r in db.session.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table'" if db.session.connection().dialect.name == 'sqlite'
        else "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))]
    erg = {}
    for n in sorted(namen):
        if n in ('el_mappe', 'admin_audit', 'alembic_version'):
            continue
        if n.startswith(('fin_', 'el_', 'buchung', 'rechtstraeger')):
            erg[n] = sorted(repr(tuple(z)) for z in db.session.execute(text(f'SELECT * FROM {n}')))  # nosec B608
    return erg


def test_finanzen_und_el_daten_byte_gleich_nach_exporten(rt):
    _geheimes_jahr(rt)
    js = ElJahresstand.query.first()
    vorher = _tabellen_bytes()
    _export(rt, quelle=f'stand-{js.id}')
    _export(rt, quelle='aktuell')
    _export(rt, umfang='gesamt', jahr=None)
    assert _tabellen_bytes() == vorher
    assert ElMappe.query.count() == 3


def test_admin_seiten_und_erzeugen_mit_audit(rt, client, superadmin):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    c = client
    eingeloggt(c, 'superadmin_test', 'sehr-geheim-123')
    seite = c.get('/admin/eigenleistung/exporte').get_data(as_text=True)
    assert 'Jahresexport' in seite and 'Gesamtexport' in seite
    r = c.get(f'/admin/eigenleistung/export/uebersicht?umfang=jahr&jahr=2025&quelle=stand-{js.id}')
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'Inhaltsübersicht' in html
    sha = re.search(r'name="uebersicht_sha" value="([0-9a-f]{64})"', html).group(1)
    mit = re.findall(r'name="mit" value="([^"]+)" checked', html)
    assert mit
    r = c.post('/admin/eigenleistung/export/erzeugen', data={'umfang': 'jahr', 'jahr': '2025',
                                                             'quelle': f'stand-{js.id}', 'uebersicht_sha': sha,
                                                             'mit': mit})
    assert r.status_code == 200 and r.mimetype == 'application/zip'
    assert 'eigenleistung_2025_stand1.zip' in r.headers['Content-Disposition']
    assert ElMappe.query.count() == 1
    a = AdminAudit.query.filter_by(aktion='eigenleistung_export').one()
    assert 'Stand 1' in a.ziel and ElMappe.query.one().manifest_sha[:12] in a.ziel
    # Protokoll auf der Seite
    assert ElMappe.query.one().manifest_sha[:12] in c.get('/admin/eigenleistung/exporte').get_data(as_text=True)


def test_admin_alter_uebersicht_wird_abgelehnt(rt, client, superadmin):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    c = client
    eingeloggt(c, 'superadmin_test', 'sehr-geheim-123')
    r = c.post('/admin/eigenleistung/export/erzeugen', data={'umfang': 'jahr', 'jahr': '2025',
                                                             'quelle': f'stand-{js.id}', 'uebersicht_sha': '0' * 64},
               follow_redirects=True)
    assert 'geändert' in r.get_data(as_text=True) and ElMappe.query.count() == 0


def test_anker_des_zeitraums(rt, monkeypatch):
    """Jahresexport: Anker des Jahres + der erste Anker, der den Stand umfasst (stand_nr >= Ketten-Nr.)."""
    _jahr_2025(rt)
    EA.anker_speichern(rt, date(2025, 12, 30))                  # vor dem Stand
    EA.anker_speichern(rt, date(2026, 3, 1))                    # weder im Jahr noch nach dem Stand
    js = _einfrieren(rt, 2025)
    EA.anker_speichern(rt, date(2026, 12, 6))                   # umfasst Stand 1
    EA.anker_speichern(rt, date(2026, 12, 7))                   # spaeter -- nicht noetig
    inh = json.loads(_dateien(_export(rt, quelle=f'stand-{js.id}')[0])['inhalt.json'])
    assert [(a['datum'], a['stand_nr']) for a in inh['anker']] == [('2025-12-30', 0), ('2026-12-06', 1)]
    inh = json.loads(_dateien(_export(rt, umfang='gesamt', jahr=None)[0])['inhalt.json'])
    assert len(inh['anker']) == 4


# --------------------------------------------------------------------------------------------------------------
# Randfaelle
# --------------------------------------------------------------------------------------------------------------

def test_jahresexport_aus_zwischenstand(rt):
    _fest(_entwurf(rt, von=date(2026, 2, 3), bis=date(2026, 2, 3), minuten=60, taetigkeit='Arbeit 2026'))
    zs = JS.einfrieren(rt, 2026, 'Förderantrag', 'test', 'zwischenstand')
    db.session.commit()
    assert [q['schluessel'] for q in EX.quellen(rt, 2026)] == [f'stand-{zs.id}', 'aktuell']
    daten, name, mappe = _export(rt, jahr=2026, quelle=f'stand-{zs.id}')
    assert name == 'eigenleistung_2026_zwischenstand1.zip' and mappe.stand_id == zs.id and not mappe.aktuell
    inh = json.loads(_dateien(daten)['inhalt.json'])
    assert inh['titel'] == 'Jahresexport 2026 · Zwischenstand 1 (Stand 06.12.2026)'


def test_a10_heute_milder_wirkt_ebenfalls(rt):
    """Damals vertraulich, heute oeffentlich: massgeblich ist heute -- enthalten, ohne Haken; Stand unveraendert."""
    d = _jahr_2025(rt)
    n = ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first()
    EL.stufe_aendern(n, 'vertraulich', 'zunächst vertraulich', 'test')
    db.session.commit()
    js = _einfrieren(rt, 2025)
    vorher = _snapshot_bytes()
    EL.stufe_aendern(n, 'oeffentlich', 'inzwischen veröffentlicht', 'test')
    db.session.commit()
    _, ue = _ue(rt, quelle=f'stand-{js.id}')
    gr = next(gr for gr in ue['gruppen'] if gr['nummer'] == EL.nummer(d['e1']))
    assert (gr['damals'], gr['nachweise'][0]['damals'], gr['nachweise'][0]['heute']) == (
        'vertraulich', 'vertraulich', 'oeffentlich')
    inh = json.loads(_dateien(_export(rt, quelle=f'stand-{js.id}')[0])['inhalt.json'])
    nw = next(x for x in inh['nachweise'] if x['eintrag'] == EL.nummer(d['e1']))
    assert (nw['stufe_damals'], nw['stufe_heute']) == ('vertraulich', 'oeffentlich')
    assert _snapshot_bytes() == vorher


def test_nachgereichter_vertraulicher_nachweis_macht_gruppe_heute_vertraulich(rt):
    """Der Eintrag erbt die strengste HEUTIGE Stufe -- auch eines erst nach dem Stand nachgereichten Nachweises."""
    d = _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    EL.nachweis_datei_speichern(d['e2'], _Datei(b'%PDF-1.4 spaet', 'spaet.pdf'),
                                'test', stufe='vertraulich', nachgereicht=True)
    db.session.commit()
    _, ue = _ue(rt, quelle=f'stand-{js.id}')
    gr = next(gr for gr in ue['gruppen'] if gr['nummer'] == EL.nummer(d['e2']))
    assert (gr['damals'], gr['heute']) == ('intern', 'vertraulich')
    inh = json.loads(_dateien(_export(rt, quelle=f'stand-{js.id}')[0])['inhalt.json'])
    assert EL.nummer(d['e2']) not in [e['nummer'] for e in inh['eintraege']]


def test_dritte_mit_einwilligung_namentlich(rt):
    p = EL.externe_person(rt, neuer_name='Labor Offen', einwilligung=True, von='test')
    e = _entwurf(rt, person_id=p.id, herkunft='dritter', beitragsart='unentgeltlich', minuten=60,
                 von=date(2025, 5, 6), bis=date(2025, 5, 6), taetigkeit='Labor misst')
    _fest(e)
    js = _einfrieren(rt, 2025)
    inh = json.loads(_dateien(_export(rt, quelle=f'stand-{js.id}')[0])['inhalt.json'])
    assert inh['eintraege'][0]['person'] == 'Labor Offen'


def test_admin_uebersicht_zeigt_damals_und_heute(rt, client, superadmin):
    d, js = _stand_vertraulich(rt)
    ER.stufe_aendern(d['er'], 'vertraulich', date(2026, 12, 1), 'Patentanmeldung vorbereitet', 'test')
    db.session.commit()
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get(f'/admin/eigenleistung/export/uebersicht?umfang=jahr&jahr=2025&quelle=stand-{js.id}'
                      ).get_data(as_text=True)
    assert 'damals intern ·</span> heute <span class="e-stufe e-stufe-vertraulich">vertraulich' in html
    assert f'name="mit" value="R:{ER.nummer(d["er"])}" class="e-vertraulich-haken">' in html     # nicht vorbelegt
    assert client.get('/admin/eigenleistung/export/uebersicht?umfang=jahr&jahr=2025&quelle=stand-999'
                      ).status_code == 302
    assert client.get('/admin/eigenleistung/export/uebersicht?umfang=quatsch').status_code == 404
    assert ElMappe.query.count() == 0                                         # GET aendert nichts


# --------------------------------------------------------------------------------------------------------------
# Nachbesserung nach der Durchsicht (07.12.2026): Summen, Platzhalter, Beschriftung
# --------------------------------------------------------------------------------------------------------------

GEHEIM_MINUTEN = 435                     # unverwechselbar: 7,25 h (Viertelstunden wegen „geschaetzt“)


def _klartext(daten):
    """Lesbarer Text aller Dateien (PDF: nur die Textstuecke, ohne Koordinaten), Pruefsummen (Hex) entfernt -- darin
    wird nach Zahlen gesucht."""
    teile = []
    for n, inhalt in _dateien(daten).items():
        if n.endswith('.pdf'):
            teile += [t.replace('\\(', '(').replace('\\)', ')')
                      for t in re.findall(r'\(((?:\\.|[^\\)])*)\) Tj', _pdf_klartext(inhalt))]
        else:
            teile.append(inhalt.decode('utf-8'))
    return re.sub(r'[0-9a-f]{16,}', '#', '\n'.join(teile))


def _formen_minuten(m):
    return [EX._stunden_csv(m), EL.stunden(m)]


def _formen_cent(c):
    return [EX._euro_csv(c), B.euro(c).rsplit(' ', 1)[0]]


def _ein_vertraulicher(rt):
    """Genau EIN ausgeschlossener vertraulicher Eintrag (435 min, eigene Taetigkeitsart, verknuepft mit dem
    enthaltenen Ergebnis); alles andere intern und enthalten."""
    d = _jahr_2025(rt)
    eg = _entwurf(rt, von=date(2025, 8, 4), bis=date(2025, 8, 4), minuten=GEHEIM_MINUTEN, art_schluessel='forschung',
                  taetigkeit=f'{GEHEIM} Labor')
    ng = _nachweis(eg, inhalt=b'%PDF-1.4 vertrauliches Protokoll', name='protokoll.pdf')
    _fest(eg)
    _verknuepfen(eg, d['er'])
    js = _einfrieren(rt, 2025)
    EL.stufe_aendern(ng, 'vertraulich', 'Laborprotokoll eines Partners', 'test')
    db.session.commit()
    zeile = next(e for e in JS.daten(js)['eintraege'] if e['nummer'] == EL.nummer(eg))
    return d, eg, js, zeile


@pytest.mark.parametrize('umfang', ['jahr', 'gesamt'])
def test_differenzbildung_ein_ausgeschlossener_vertraulicher_eintrag(rt, umfang):
    """Punkt 1, gezielter Test: Im gefilterten Paket duerfen Arbeitszeit und Wert des einen ausgeschlossenen
    vertraulichen Eintrags nicht durch Differenzbildung rekonstruierbar sein -- keine Zahl im Paket (Summen-,
    Aenderungs-, Aufschluesselungs-, Ergebniszeilen) enthaelt ihn, und keine vollstaendige Summe steht darin."""
    d, eg, js, zeile = _ein_vertraulicher(rt)
    k = JS.daten(js)['kennzahlen']
    w = zeile['wert_cent']
    assert zeile['minuten'] == GEHEIM_MINUTEN and w and k['wert']['cent']
    if umfang == 'jahr':
        daten, name, mappe = _export(rt, quelle=f'stand-{js.id}')
    else:
        daten, name, mappe = _export(rt, umfang='gesamt', jahr=None)
    assert mappe.summen == 'gefiltert' and mappe.vertraulich_anzahl == 0
    inh = json.loads(_dateien(daten)['inhalt.json'])
    text_ = _klartext(daten)
    assert EL.nummer(eg) not in text_ and GEHEIM not in _alles_als_text(daten, name)

    # 1) Jede Zahl des Pakets ist aus den enthaltenen Eintraegen gebildet
    for t in inh['teile']:
        zeilen = [e for e in inh['eintraege'] if e['jahr'] == t['jahr']]
        eigen = [e for e in zeilen if e['herkunft'] != 'dritter']
        assert t['summen']['gesamt'] == sum(e['minuten'] or 0 for e in eigen)
        assert t['summen']['geschaetzt'] == sum(e['minuten'] or 0 for e in eigen if e['erfassungsart'] == 'geschaetzt')
        if t['wert_cent'] is not None:
            assert t['wert_cent'] == sum(e['wert_cent'] or 0 for e in zeilen)
    if inh['summe']:
        assert inh['summe']['gesamt'] == sum(t['summen']['gesamt'] for t in inh['teile'] if not t['aktuell'])
    gesamt_enthalten = sum(e['minuten'] or 0 for e in inh['eintraege'] if e['herkunft'] != 'dritter')
    assert sum(x['gesamt'] for x in inh['aufschluesselung']['taetigkeitsart']) == gesamt_enthalten
    assert sum(x['gesamt'] for x in inh['aufschluesselung']['bereich']) == gesamt_enthalten
    sicht = next(x for x in inh['aufschluesselung']['ergebnis'] if x['name'] == ER.nummer(d['er']))
    assert sicht['gesamt'] == d['e1'].minuten                    # ohne den verknuepften vertraulichen Eintrag
    assert 'Forschung' not in json.dumps(inh['aufschluesselung'], ensure_ascii=False)
    assert all(t['aenderung'] is None for t in inh['teile'])

    # 2) Weder der Eintrag selbst noch eine vollstaendige Summe stehen irgendwo -- in keiner Schreibweise
    verboten = {'Minuten des Eintrags': GEHEIM_MINUTEN, 'volle Summe gesamt': k['summen']['gesamt'],
                'volle Summe eigen': k['summen']['eigen'], 'volle Summe geschaetzt': k['summen']['geschaetzt']}
    # Zusaetzlich ohne jeden Leerraum gesucht: ein im PDF umbrochener Wert („7 h 15“ / „min“) faellt sonst durch.
    dicht = re.sub(r'\s+', '', text_)
    for was, m in verboten.items():
        assert not re.search(rf'(?<![\d,.]){m}(?![\d,])', text_), was
        for form in _formen_minuten(m):
            assert form not in text_ and form.replace(' ', '') not in dicht, (was, form)
    for was, c in {'Wert des Eintrags': w, 'voller Wert': k['wert']['cent']}.items():
        for form in _formen_cent(c):
            assert form not in text_ and form.replace(' ', '') not in dicht, (was, form)
    # Gegenkontrolle: die gefilterten Zahlen stehen sehr wohl darin (die Suche greift)
    t0 = inh['teile'][0]
    h = EL.stunden(t0['summen']['gesamt'])
    assert h.replace(' ', '') in dicht, (h, [z for z in text_.splitlines() if h.split(' ')[0] in z][:20])
    assert EX._euro_csv(t0['wert_cent']) in text_
    assert EX.HINWEIS_GEFILTERT[:60] in text_


def test_summen_vollstaendig_nur_ausdruecklich_mit_warnung(rt):
    _, eg, js, _ = _ein_vertraulicher(rt)
    k = JS.daten(js)['kennzahlen']
    vorher = _snapshot_bytes()
    daten, _, mappe = _export(rt, quelle=f'stand-{js.id}', summen='vollstaendig')
    f = _dateien(daten)
    inh = json.loads(f['inhalt.json'])
    assert mappe.summen == 'vollstaendig' and inh['summen_modus'] == 'vollstaendig'
    t = inh['teile'][0]
    assert t['summen']['gesamt'] == k['summen']['gesamt'] and t['wert_cent'] == k['wert']['cent']
    enthalten = sum(e['minuten'] or 0 for e in inh['eintraege'] if e['herkunft'] != 'dritter')
    assert t['summen']['gesamt'] - enthalten == GEHEIM_MINUTEN           # genau das, wovor gewarnt wird
    for text_ in (' '.join(f['lies_mich.txt'].decode().split()), json.dumps(inh, ensure_ascii=False)):
        assert EX.WARNUNG_VOLLSTAENDIG in text_
    assert 'Differenzbildung' in _klartext(daten) and 'Vollst' in _klartext(daten)
    # Aufschluesselung vollstaendig, aber die nur beim Ausgeschlossenen vorkommende Taetigkeitsart wird nicht genannt
    arten = {x['name']: x['gesamt'] for x in inh['aufschluesselung']['taetigkeitsart']}
    assert arten[EX.NUR_AUSGESCHLOSSEN] == GEHEIM_MINUTEN and 'Forschung' not in arten
    assert GEHEIM not in _alles_als_text(daten) and EL.nummer(eg) not in _alles_als_text(daten)
    assert _snapshot_bytes() == vorher                                     # Staende unveraendert
    # unbekannter Modus abgelehnt
    _, ue = _ue(rt, quelle=f'stand-{js.id}')
    assert 'Summen' in _fehler(EX.erzeugen, rt, 'jahr', 2025, f'stand-{js.id}', ue['sha'], _alle_mit(ue), None,
                               False, 't', summen='alles')


def test_beschriftung_summen_je_grundlage(rt):
    """Punkt 5: Ueberschrift sagt eingefroren / nicht eingefroren und gefiltert / vollstaendig."""
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    _fest(_entwurf(rt, von=date(2026, 2, 3), bis=date(2026, 2, 3), minuten=60, taetigkeit='Arbeit 2026'))
    faelle = (
        (dict(quelle=f'stand-{js.id}'), 'Summen des eingefrorenen Stands (nur enthaltene Einträge)'),
        (dict(jahr=2026, quelle='aktuell'), 'Summen des aktuellen, noch nicht eingefrorenen Stands (nur enthaltene '
                                            'Einträge)'),
        (dict(umfang='gesamt', jahr=None, summen='vollstaendig'),
         'Summen je Jahr – eingefrorene Jahresstände und noch nicht eingefrorene Jahre (vollständig, einschließlich '
         'nicht enthaltener Einträge)'),
    )
    for kw, erwartet in faelle:
        daten = _export(rt, **kw)[0]
        inh = json.loads(_dateien(daten)['inhalt.json'])
        assert EX.summen_ueberschrift(inh) == erwartet
        assert erwartet.replace('–', '-') in _klartext(daten).replace('\n', ' ')
    assert 'Summe seit Projektbeginn' not in _klartext(daten)


def test_admin_summen_voreinstellung_gefiltert(rt, client, superadmin):
    _jahr_2025(rt)
    js = _einfrieren(rt, 2025)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get(f'/admin/eigenleistung/export/uebersicht?umfang=jahr&jahr=2025&quelle=stand-{js.id}'
                      ).get_data(as_text=True)
    assert 'name="summen" value="gefiltert" checked' in html
    assert 'name="summen" value="vollstaendig">' in html and 'Differenzbildung' in html
    sha = re.search(r'name="uebersicht_sha" value="([0-9a-f]{64})"', html).group(1)
    mit = re.findall(r'name="mit" value="([^"]+)" checked', html)
    basis = {'umfang': 'jahr', 'jahr': '2025', 'quelle': f'stand-{js.id}', 'uebersicht_sha': sha, 'mit': mit}
    assert client.post('/admin/eigenleistung/export/erzeugen', data=basis).status_code == 200
    assert client.post('/admin/eigenleistung/export/erzeugen', data={**basis, 'summen': 'vollstaendig'}
                       ).status_code == 200
    assert [m.summen for m in ElMappe.query.order_by(ElMappe.id)] == ['gefiltert', 'vollstaendig']
    ziele = [a.ziel for a in AdminAudit.query.filter_by(aktion='eigenleistung_export').order_by(AdminAudit.id)]
    assert 'Summen gefiltert' in ziele[0] and 'Summen vollstaendig' in ziele[1]
    seite = client.get('/admin/eigenleistung/exporte').get_data(as_text=True)
    assert 'Summen vollständig' in seite and 'Summen gefiltert' in seite
