"""Eigenleistungsdokumentation Stufe EL3c2 (08.12.2026): Nachweismappe mit Pruefprogramm.

EL3c-Umsetzungsplan Abschnitte 3, 4, 8 (freigegeben 07.12.2026 mit P1-P5) und Auflagen 8.5:
- jede erzeugte Mappe besteht das Pruefprogramm -- isoliert (`python -I`) in einem leeren Ordner, nur Standard-
  bibliothek; ohne Ankerkopie Exit-Code 2 („nicht geprueft“), mit Ankerkopie 0;
- jede gezielte Veraenderung faellt durch (Byte in einer Datei, Feld eines Eintrags im Baum, CSV-Feld bei neu
  berechnetem Manifest (P3), Salz, Pfad-Knoten, Manifestzeile, Summe, Wurzel in der Ankerkopie);
- Vertraulichkeit paketweit (V1/V3, A9): Ausgeschlossenes fehlt in allen Dateien, Salze ausgeschlossener Blaetter nie;
- 8.5.1: Blaetter mit Verweisen auf Ausgeschlossenes werden nicht offengelegt (je Verweisart eine Gegenprobe);
- 8.5.2: Anzeigeangaben (Personen, Bereiche) in Pruefanleitung, lies_mich.txt und PDF gekennzeichnet;
- Zweck bei jeder Mappe Pflicht, Fundstellen-Dateien einzeln waehlbar, Protokoll el_mappe (art 'mappe').
"""
import ast
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from conftest import eingeloggt
from test_eigenleistung_el1a import _entwurf, _fest
from test_eigenleistung_el2a import ZIP, _er_fest, _ergebnis
from test_eigenleistung_el3b import _alles_als_text, _pdf_klartext
from test_eigenleistung_el3c1 import HEUTE, _voll

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_export as EX
from omn import eigenleistung_mappe as MP
from omn import mappen_baum as MB
from omn import nachweismappe_pruefen as PR
from omn import sporist
from omn.extensions import db
from omn.models import AdminAudit, ElBlatt, ElMappe, ElNachweis

ZWECK = 'Gespräch mit dem Testpartner'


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

def _alle_mit(ue):
    return [k for k, p in EX.alle_punkte(ue).items() if p['heute'] == 'intern']


def _ue(rt, umfang='jahr', jahr=2025, quelle='aktuell', filt=None, anker=None):
    a = anker or MP.anker_mit_wurzel(rt)[0]
    g = MP.grundlage(rt, umfang, jahr, quelle, a.id, filt)
    return a, g, MP.uebersicht(g)


def _mappe(rt, umfang='jahr', jahr=2025, quelle='aktuell', filt=None, mit=None, zweck=ZWECK, bestaetigt=False,
           summen='gefiltert', dateien=(), anker=None, stufen=()):
    a, _, ue = _ue(rt, umfang, jahr, quelle, filt, anker)
    daten, _, m = MP.erzeugen(rt, umfang, jahr, quelle, a.id, filt, ue['mappe_sha'],
                              _alle_mit(ue) if mit is None else mit, zweck, bestaetigt, 'test', summen, dateien,
                              stufen)
    db.session.commit()
    return daten, m


def _dateien(daten):
    with zipfile.ZipFile(io.BytesIO(daten)) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


def _entpacken(daten, ordner):
    os.makedirs(ordner, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(daten)) as z:
        z.extractall(ordner)
    return str(ordner)


def _lauf(ordner, *args):
    """pruefen.py isoliert (python -I) im entpackten Ordner -- wie beim Empfaenger."""
    r = subprocess.run([sys.executable, '-I', 'pruefen.py', *args], cwd=ordner, capture_output=True, timeout=120,
                       encoding='utf-8', errors='replace', env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    return r.returncode, r.stdout + r.stderr


def _kopie(rt, pfad):
    """Unabhaengige Ankerkopie wie in der MCC-Ablage (eine JSON-Zeile je Anker)."""
    with open(pfad, 'w', encoding='utf-8') as f:
        for a in EA.anker(rt):
            f.write(json.dumps(EA.ausgabe(a), ensure_ascii=False, sort_keys=True) + '\n')
    return str(pfad)


def _daten(rt):
    d = _voll(rt)
    EA.anker_speichern(rt)
    return d


# --------------------------------------------------------------------------------------------------------------
# Grundfall: Mappe besteht das Pruefprogramm
# --------------------------------------------------------------------------------------------------------------

def test_mappe_besteht_pruefprogramm(rt, tmp_path):
    _daten(rt)
    daten, m = _mappe(rt)
    ordner = _entpacken(daten, tmp_path / 'mappe')
    code, aus = _lauf(ordner)
    assert code == 2, aus
    assert 'NICHT GEPRÜFT' in aus and 'FEHLER' not in aus
    code, aus = _lauf(ordner, '--anker', _kopie(rt, tmp_path / 'kopie.jsonl'))
    assert code == 0, aus
    assert m.art == 'mappe' and m.zweck == ZWECK


# --------------------------------------------------------------------------------------------------------------
# Gegenproben: jede gezielte Veraenderung faellt durch
# --------------------------------------------------------------------------------------------------------------

def _manifest_neu(ordner):
    """Rechnet das Manifest nach einer Veraenderung neu -- wie ein Faelscher, der die Pruefsummen mitzieht (P3)."""
    namen = []
    for wurzel_, _, dateien in os.walk(ordner):
        for d in dateien:
            namen.append(os.path.relpath(os.path.join(wurzel_, d), ordner).replace(os.sep, '/'))
    zeilen = []
    for n in sorted(namen):
        if n == PR.MANIFEST:
            continue
        with open(os.path.join(ordner, n), 'rb') as f:
            zeilen.append(f'{hashlib.sha256(f.read()).hexdigest()}  {n}\n')
    with open(os.path.join(ordner, PR.MANIFEST), 'w', encoding='utf-8', newline='') as f:
        f.write(''.join(zeilen))


def _csv_lesen(ordner, datei):
    with open(os.path.join(ordner, datei), encoding='utf-8-sig', newline='') as f:
        return list(csv.reader(f, delimiter=';'))


def _csv_schreiben(ordner, datei, zeilen):
    puffer = io.StringIO()
    csv.writer(puffer, delimiter=';', quoting=csv.QUOTE_MINIMAL, lineterminator='\r\n').writerows(zeilen)
    with open(os.path.join(ordner, datei), 'w', encoding='utf-8', newline='') as f:
        f.write('﻿' + puffer.getvalue())


def _zelle_aendern(ordner, datei, spalte, neu, zeile=1):
    z = _csv_lesen(ordner, datei)
    i = z[0].index(spalte)
    assert z[zeile][i] != neu
    z[zeile][i] = neu
    _csv_schreiben(ordner, datei, z)


def _baum_aendern(ordner, fn):
    pfad = os.path.join(ordner, 'baum.json')
    with open(pfad, encoding='utf-8') as f:
        baum = json.load(f)
    fn(baum)
    with open(pfad, 'w', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(baum, ensure_ascii=False, sort_keys=True, indent=1) + '\n')


def _offen(baum, art):
    return next(x for x in baum['blaetter'] if x['art'] == art)


def _salz_aendern(baum):
    x = _offen(baum, 'eintrag')
    x['salz'] = ('0' if x['salz'][0] != '0' else '1') + x['salz'][1:]


def _pfad_aendern(baum):
    x = next(x for x in baum['blaetter'] if x['pfad'])
    x['pfad'][0] = '11' * 32


def _minuten_aendern(baum):
    x = _offen(baum, 'eintrag')
    x['inhalt']['minuten'] = (x['inhalt']['minuten'] or 0) + 60


def _wurzel_aendern(baum):
    baum['anker']['wurzel'] = '00' * 32


def _blatt_wegnehmen(baum):
    baum['blaetter'] = baum['blaetter'][1:]


def _byte(ordner, datei):
    pfad = os.path.join(ordner, datei)
    with open(pfad, 'rb') as f:
        daten = bytearray(f.read())
    daten[len(daten) // 2] ^= 0x01
    with open(pfad, 'wb') as f:
        f.write(bytes(daten))


MANIPULATIONEN = {
    # (Aenderung, Manifest neu gerechnet?)
    'byte_bericht_pdf': (lambda o: _byte(o, 'bericht.pdf'), False),
    'byte_nachweisdatei': (lambda o: _byte(o, 'nachweise/N01.pdf'), False),
    'byte_nachweisdatei_manifest_neu': (lambda o: _byte(o, 'nachweise/N01.pdf'), True),
    'manifestzeile': (lambda o: _zeile_manifest(o), False),
    'csv_minuten_manifest_neu': (lambda o: _zelle_aendern(o, 'eintraege.csv', 'Minuten', '999'), True),
    'csv_taetigkeit_manifest_neu': (lambda o: _zelle_aendern(o, 'eintraege.csv', 'Tätigkeit', 'erfunden'), True),
    'csv_wert_manifest_neu': (lambda o: _zelle_aendern(o, 'eintraege.csv', 'Kalk. Wert (Cent)', '1'), True),
    'csv_abstand_manifest_neu': (lambda o: _zelle_aendern(
        o, 'eintraege.csv', 'Abstand Arbeit → Festschreiben (Tage)', '0'), True),
    'csv_nachweis_sha_manifest_neu': (lambda o: _zelle_aendern(o, 'nachweise_pruefsummen.csv', 'SHA-256', 'ab' * 32),
                                      True),
    'csv_status_manifest_neu': (lambda o: _status_faelschen(o, 'extern bestätigt'), True),
    'csv_zeile_weg_manifest_neu': (lambda o: _zeile_weg(o, 'eintraege.csv'), True),
    'summe_manifest_neu': (lambda o: _summe_aendern(o), True),
    'baum_feld_manifest_neu': (lambda o: _baum_aendern(o, _minuten_aendern), True),
    'baum_salz_manifest_neu': (lambda o: _baum_aendern(o, _salz_aendern), True),
    'baum_pfad_manifest_neu': (lambda o: _baum_aendern(o, _pfad_aendern), True),
    'baum_wurzel_manifest_neu': (lambda o: _baum_aendern(o, _wurzel_aendern), True),
    'baum_blatt_weg_manifest_neu': (lambda o: _baum_aendern(o, _blatt_wegnehmen), True),
    'datei_weg': (lambda o: os.remove(os.path.join(o, 'ergebnisse.csv')), False),
    'manifest_weg': (lambda o: os.remove(os.path.join(o, PR.MANIFEST)), False),
}


def _zeile_manifest(ordner):
    pfad = os.path.join(ordner, PR.MANIFEST)
    with open(pfad, encoding='utf-8') as f:
        zeilen = f.readlines()
    zeilen[0] = ('0' if zeilen[0][0] != '0' else '1') + zeilen[0][1:]
    with open(pfad, 'w', encoding='utf-8', newline='') as f:
        f.writelines(zeilen)


def _status_faelschen(ordner, ziel=PR.VOLL):
    """Erste Zeile irgendeiner CSV, deren Status nicht ziel ist, auf ziel setzen."""
    for datei in sorted(PR.SPALTEN):
        z = _csv_lesen(ordner, datei)
        i = z[0].index(PR.NACHWEIS_SPALTE)
        nr = next((n for n, r in enumerate(z[1:], 1) if r[i] != ziel), None)
        if nr is not None:
            return _zelle_aendern(ordner, datei, PR.NACHWEIS_SPALTE, ziel, nr)
    raise AssertionError('keine passende Zeile')


def _zeile_weg(ordner, datei):
    z = _csv_lesen(ordner, datei)
    _csv_schreiben(ordner, datei, z[:1] + z[2:])


def _summe_aendern(ordner):
    z = _csv_lesen(ordner, 'summen.csv')
    i = z[0].index(PR.SUMMEN_SPALTEN[3])
    z[-1][i] = str(int(z[-1][i] or 0) + 60)
    _csv_schreiben(ordner, 'summen.csv', z)


@pytest.fixture()
def mappe_ordner(rt, tmp_path):
    _daten(rt)
    daten, _ = _mappe(rt)
    return _entpacken(daten, tmp_path / 'mappe'), _kopie(rt, tmp_path / 'kopie.jsonl')


@pytest.mark.parametrize('was', sorted(MANIPULATIONEN))
def test_gegenprobe_veraenderung_faellt_durch(mappe_ordner, was):
    ordner, kopie = mappe_ordner
    b, code = PR.pruefen(ordner, kopie=kopie)
    assert code == 0, PR.ausgabe(b, code)
    fn, manifest_neu = MANIPULATIONEN[was]
    fn(ordner)
    if manifest_neu:
        _manifest_neu(ordner)
    b, code = PR.pruefen(ordner, kopie=kopie)
    assert code == 1, PR.ausgabe(b, code)
    if manifest_neu and was != 'baum_wurzel_manifest_neu':
        assert not b.hat_fehler(1), 'Manifest neu gerechnet: Pruefung 1 muss bestehen, der Fehler kommt aus 2'
        assert b.hat_fehler(2), PR.ausgabe(b, code)


def test_gegenprobe_wurzel_neu_gerechnet_faellt_nur_mit_ankerkopie_durch(mappe_ordner):
    """Wer Blatt, Pfade und Wurzel konsistent neu rechnet, besteht Pruefung 1+2 -- die unabhaengige Ankerkopie
    (Pruefung 3) zeigt die Faelschung."""
    ordner, kopie = mappe_ordner

    def neu(baum):
        x = _offen(baum, 'eintrag')
        x['inhalt']['minuten'] = (x['inhalt']['minuten'] or 0) + 60
        # der Faelscher rechnet seinen Ast bis zur Wurzel neu und traegt sie als Anker ein
        b0 = PR.blatt(x['salz'], x['art'], x['schluessel'], x['inhalt'])
        baum['anker']['wurzel'] = PR.wurzel_aus_pfad(b0, x['position'], baum['anker']['blatt_anzahl'], x['pfad'])
    _baum_aendern(ordner, neu)
    _manifest_neu(ordner)
    b, code = PR.pruefen(ordner)
    assert code == 1                         # die anderen Pfade passen nicht mehr zur neuen Wurzel
    b, code = PR.pruefen(ordner, kopie=kopie)
    assert code == 1 and b.hat_fehler(3)


def test_falsche_wurzel_und_blattzahl_als_kommandozeile(mappe_ordner):
    ordner, _ = mappe_ordner
    with open(os.path.join(ordner, 'baum.json'), encoding='utf-8') as f:
        a = json.load(f)['anker']
    assert _lauf(ordner, '--wurzel', a['wurzel'], '--blattzahl', str(a['blatt_anzahl']))[0] == 0
    code, aus = _lauf(ordner, '--wurzel', '00' * 32)
    assert code == 1 and 'NICHT' in aus
    assert _lauf(ordner, '--wurzel', a['wurzel'], '--blattzahl', str(a['blatt_anzahl'] + 1))[0] == 1


def test_ankerkopie_ohne_wurzel_oder_mit_anderer_wurzel_rot(mappe_ordner, tmp_path):
    ordner, kopie = mappe_ordner
    with open(kopie, encoding='utf-8') as f:
        zeilen = [json.loads(z) for z in f]
    ohne = tmp_path / 'ohne.jsonl'
    ohne.write_text(''.join(json.dumps({**z, 'wurzel': None}) + '\n' for z in zeilen), encoding='utf-8')
    b, code = PR.pruefen(ordner, kopie=str(ohne))
    assert code == 1 and b.hat_fehler(3)
    anders = tmp_path / 'anders.jsonl'
    anders.write_text(''.join(json.dumps({**z, 'wurzel': 'ab' * 32}) + '\n' for z in zeilen), encoding='utf-8')
    b, code = PR.pruefen(ordner, kopie=str(anders))
    assert code == 1 and b.hat_fehler(3)


def test_ankerkopie_als_mailtext(rt, mappe_ordner, tmp_path):
    ordner, _ = mappe_ordner
    a = MP.anker_mit_wurzel(rt)[0]
    mail = tmp_path / 'mail.txt'
    mail.write_text('Guten Tag,\n\n' + '\n'.join(EA.mail_zeilen(rt, a)) + '\n', encoding='utf-8')
    b, code = PR.pruefen(ordner, kopie=str(mail))
    assert code == 0, PR.ausgabe(b, code)


def test_getrennt_erhaltene_manifest_pruefsumme(rt, mappe_ordner):
    ordner, kopie = mappe_ordner
    m = ElMappe.query.filter_by(art='mappe').one()
    assert PR.pruefen(ordner, kopie=kopie, manifest_soll=m.manifest_sha)[1] == 0
    b, code = PR.pruefen(ordner, kopie=kopie, manifest_soll='ab' * 32)
    assert code == 1 and b.hat_fehler(1)


def test_fremde_zusatzdatei_nur_hinweis(mappe_ordner):
    ordner, kopie = mappe_ordner
    with open(os.path.join(ordner, 'notiz.txt'), 'w', encoding='utf-8') as f:
        f.write('von Hand dazugelegt')
    b, code = PR.pruefen(ordner, kopie=kopie)
    assert code == 0 and 'notiz.txt' in PR.ausgabe(b, code)


def test_blatt_schritt_fuer_schritt(mappe_ordner):
    ordner, _ = mappe_ordner
    with open(os.path.join(ordner, 'baum.json'), encoding='utf-8') as f:
        x = _offen(json.load(f), 'eintrag')
    code, aus = _lauf(ordner, '--blatt', x['schluessel'])
    assert code == 0 and x['salz'] in aus and x['schluessel'] in aus
    assert _lauf(ordner, '--blatt', 'EL-1999-0001')[1].startswith('Kein offengelegter Baustein')


# --------------------------------------------------------------------------------------------------------------
# Vertraulichkeit paketweit (V1/V3) und Offenlegung (P2, Auflage 8.5.1)
# --------------------------------------------------------------------------------------------------------------

def _baum(dateien):
    return json.loads(dateien['baum.json'].decode('utf-8'))


def _zeilen(dateien, datei):
    return list(csv.DictReader(io.StringIO(dateien[datei].decode('utf-8-sig')), delimiter=';'))


def _offengelegt(dateien):
    return {x['schluessel'] for x in _baum(dateien)['blaetter']}


def _csv_text(dateien):
    return '\n'.join(v.decode('utf-8-sig') for k, v in dateien.items() if k.endswith('.csv'))


def _invariante(dateien):
    """8.5.1 allgemein: kein offengelegter Baustein verweist auf etwas, das nicht in der Mappe steht; nie auf eine
    Buchung. Jede als „vollstaendig“ ausgewiesene Zeile hat ihren Baustein im Baum."""
    csvs = _csv_text(dateien)
    for x in _baum(dateien)['blaetter']:
        text = MB.kanonisch(x['inhalt'])
        assert not MP._BUCHUNG.search(text), x['schluessel']
        for nr in MP._NUMMER.findall(text):
            assert nr in csvs, (x['schluessel'], nr)


def _vertraulich_fehlt(rt, daten, eintrag):
    """Nichts vom ausgeschlossenen Eintrag steht irgendwo im Paket: Nummer, Taetigkeit, Nachweise, Salze, Blaetter."""
    text = _alles_als_text(daten)
    assert EL.nummer(eintrag) not in text
    assert eintrag.taetigkeit not in text
    for n in ElNachweis.query.filter_by(eintrag_id=eintrag.id):
        assert n.sha256 not in text
    # Salze nie; der (gesalzene) Blattwert darf als Geschwister-Knoten in Pfaden stehen -- er verraet nichts
    for b in ElBlatt.query.filter_by(rechtstraeger_id=rt.id):
        if (b.art == 'eintrag' and b.bezug_id == eintrag.id) or (
                b.art == 'nachweis' and db.session.get(ElNachweis, b.bezug_id).eintrag_id == eintrag.id):
            assert b.salz not in text


def test_vertraulicher_eintrag_fehlt_in_allen_dateien(rt):
    d = _daten(rt)
    _, _, ue = _ue(rt)
    assert EX.alle_punkte(ue)['E:' + EL.nummer(d['e1'])]['heute'] == 'vertraulich'
    daten, m = _mappe(rt)
    _vertraulich_fehlt(rt, daten, d['e1'])
    dateien = _dateien(daten)
    _invariante(dateien)
    assert m.platzhalter_anzahl >= 1 and m.vertraulich_anzahl == 0
    # die Verknuepfung e1 -> Ergebnis ist ausgeschlossen (verweist auf e1): weder Zeile noch Blatt
    assert not _zeilen(dateien, 'verknuepfungen.csv')
    assert not any(x['art'] == 'glied' and x['inhalt']['ereignis'] == 'verknuepfung'
                   for x in _baum(dateien)['blaetter'])


def test_gegenprobe_vertraulich_einzeln_gewaehlt_wird_offengelegt(rt, tmp_path):
    d = _daten(rt)
    _, _, ue = _ue(rt)
    k = 'E:' + EL.nummer(d['e1'])
    with pytest.raises(EX.ExportFehler):
        _mappe(rt, mit=[*_alle_mit(ue), k])                               # ohne Bestaetigung abgelehnt
    db.session.rollback()
    daten, m = _mappe(rt, mit=[*_alle_mit(ue), k], bestaetigt=True)
    dateien = _dateien(daten)
    assert EL.nummer(d['e1']) in _offengelegt(dateien) and m.vertraulich_anzahl == 1
    v = _zeilen(dateien, 'verknuepfungen.csv')
    assert len(v) == 1 and v[0][PR.NACHWEIS_SPALTE] == PR.VOLL
    _invariante(dateien)
    ordner = _entpacken(daten, tmp_path / 'm')
    assert PR.pruefen(ordner, kopie=_kopie(rt, tmp_path / 'k.jsonl'))[1] == 0


def test_rueckfrage_mit_bezug_auf_ausgeschlossenen_eintrag_nicht_offengelegt(rt, tmp_path):
    """Die Begruendung von Messung B nennt Messung A (gemeinsamer Nachweis). Ohne A: Begruendung + Blatt fehlen,
    Zeile von B „nicht nachweisbar“; die Faelschung „vollstaendig“ faellt durch."""
    d = _daten(rt)
    _, _, ue = _ue(rt)
    ohne_a = [k for k in _alle_mit(ue) if k != 'E:' + EL.nummer(d['a'])]
    daten, _ = _mappe(rt, mit=ohne_a)
    dateien = _dateien(daten)
    text = _alles_als_text(daten)
    assert 'Eine Zeiterfassung belegt beide Messungen.' not in text and EL.nummer(d['a']) not in text
    assert EL.nummer(d['b']) + '/R' not in _offengelegt(dateien)
    zeile = next(z for z in _zeilen(dateien, 'eintraege.csv') if z['Eintrag'] == EL.nummer(d['b']))
    assert zeile['Begründungen zu Rückfragen'] == '' and zeile[PR.NACHWEIS_SPALTE] == PR.TEIL + MP.GRUND_RUECKFRAGE_TEIL
    _invariante(dateien)
    ordner = _entpacken(daten, tmp_path / 'm')
    kopie = _kopie(rt, tmp_path / 'k.jsonl')
    assert PR.pruefen(ordner, kopie=kopie)[1] == 0
    zeilen = _csv_lesen(ordner, 'eintraege.csv')
    i, nr = zeilen[0].index(PR.NACHWEIS_SPALTE), [r[0] for r in zeilen].index(EL.nummer(d['b']))
    assert i >= 0
    _zelle_aendern(ordner, 'eintraege.csv', PR.NACHWEIS_SPALTE, PR.VOLL, nr)
    _manifest_neu(ordner)
    b, code = PR.pruefen(ordner, kopie=kopie)
    assert code == 1 and b.hat_fehler(2)
    # Grenze (in der Pruefanleitung genannt): wer auch den Eintrag in „nicht_offengelegt“ entfernt, ist nicht zu
    # erkennen -- ein Hash-Baum beweist nicht, dass es KEINEN weiteren Baustein gibt
    _baum_aendern(ordner, lambda bm: bm.update(nicht_offengelegt=[
        x for x in bm['nicht_offengelegt'] if x['schluessel'] != EL.nummer(d['b']) + '/R']))
    _manifest_neu(ordner)
    assert PR.pruefen(ordner, kopie=kopie)[1] == 0
    assert 'nicht offengelegte Begründung zu einer Rückfrage' in _dateien(daten)['pruefanleitung.txt'].decode()


def test_gegenprobe_rueckfrage_mit_enthaltenem_bezug_offengelegt(rt):
    d = _daten(rt)
    dateien = _dateien(_mappe(rt)[0])
    assert EL.nummer(d['b']) + '/R' in _offengelegt(dateien)
    zeile = next(z for z in _zeilen(dateien, 'eintraege.csv') if z['Eintrag'] == EL.nummer(d['b']))
    assert 'Eine Zeiterfassung belegt beide Messungen.' in zeile['Begründungen zu Rückfragen']
    assert zeile[PR.NACHWEIS_SPALTE] == PR.VOLL


def _er2(rt, d):
    er2 = _ergebnis(rt, datum=date(2025, 8, 1), version='Rev 3', vorgaenger_id=d['er'].id)
    return _er_fest(er2)


def test_ergebnis_mit_nicht_enthaltenem_vorgaenger_nicht_offengelegt(rt, tmp_path):
    d = _voll(rt)
    er2 = _er2(rt, d)
    EA.anker_speichern(rt)
    n2, n1 = ER.nummer(er2), ER.nummer(d['er'])
    daten, _ = _mappe(rt, filt={'ergebnisse': [n2]})
    dateien = _dateien(daten)
    r = _zeilen(dateien, 'ergebnisse.csv')
    assert [z['Ergebnis'] for z in r] == [n2]
    assert r[0][PR.NACHWEIS_SPALTE].startswith(PR.NICHT)
    assert not any(x['art'] == 'glied' and x['inhalt'].get('ereignis') == 'ergebnis' for x in _baum(dateien)['blaetter'])
    _invariante(dateien)
    assert PR.pruefen(_entpacken(daten, tmp_path / 'm'), kopie=_kopie(rt, tmp_path / 'k.jsonl'))[1] == 0
    # Gegenprobe: mit Vorgaengerkette sind beide enthalten und offengelegt
    daten, _ = _mappe(rt, filt={'ergebnisse': [n2], 'vorgaenger': True})
    dateien = _dateien(daten)
    r = {z['Ergebnis']: z for z in _zeilen(dateien, 'ergebnisse.csv')}
    assert set(r) == {n1, n2} and r[n2][PR.NACHWEIS_SPALTE] == PR.VOLL
    _invariante(dateien)


def test_berichtigtes_ergebnis_ohne_original_nicht_offengelegt(rt):
    d = _voll(rt)
    neu = ER.berichtigung_anlegen(d['er'], 'Version war falsch angegeben', 'test')
    neu.version = 'Rev 2b'
    db.session.commit()
    _er_fest(neu)
    EA.anker_speichern(rt)
    dateien = _dateien(_mappe(rt, filt={'ergebnisse': [ER.nummer(neu)]})[0])
    r = _zeilen(dateien, 'ergebnisse.csv')
    assert [z['Ergebnis'] for z in r] == [ER.nummer(neu)] and r[0][PR.NACHWEIS_SPALTE].startswith(PR.NICHT)
    _invariante(dateien)


def test_berichtigter_eintrag_verweist_auf_storniertes_original(rt):
    """Strenge Regel: die Berichtigung nennt das stornierte Original (nicht in der Mappe) -> nicht offengelegt."""
    d = _voll(rt)
    neu = EL.berichtigung_anlegen(d['e2'], 'Minuten waren falsch', 'test')
    neu.minuten = 105
    db.session.commit()
    _fest(neu)
    EA.anker_speichern(rt)
    daten, _ = _mappe(rt)
    dateien = _dateien(daten)
    nr = EL.nummer(neu)
    zeile = next(z for z in _zeilen(dateien, 'eintraege.csv') if z['Eintrag'] == nr)
    assert EL.nummer(d['e2']) not in _alles_als_text(daten)               # storniertes Original nicht enthalten
    assert nr not in _offengelegt(dateien) and zeile[PR.NACHWEIS_SPALTE] == PR.NICHT + MP.GRUND_VERWEIS
    assert zeile['Minuten'] == '105'                                       # die Angaben stehen als Text drin
    _invariante(dateien)


def _of(rt):
    a = MP.anker_mit_wurzel(rt)[0]
    of = MP.Offenlegung.__new__(MP.Offenlegung)
    of.rt, of.a, of.n = rt, a, a.blatt_anzahl
    of.erlaubt = {'EL-2025-0002', 'ER-2025-0001'}
    of.pos, of.inhalt = {}, {}
    return of


@pytest.mark.parametrize('inhalt, art, offen', [
    ({'bezug': 'EL-2025-0002'}, 'eintrag', True),
    ({'bezug': 'EL-2025-0001'}, 'eintrag', False),
    ({'ersetzt': 'EL-2025-0001'}, 'eintrag', False),
    ({'teil': {'teil_von': 'EL-2025-0009'}}, 'eintrag', False),
    ({'taetigkeit': 'siehe EL-2025-0001'}, 'eintrag', False),               # Nummer im Freitext
    ({'taetigkeit': 'Abrechnung B-2025-0003'}, 'eintrag', False),          # Buchung nie
    ({'buchung': 'x'}, 'eintrag', False),
    ({'begruendungen': [{'bezug': 'EL-2025-0002', 'text': 'ok'}]}, 'rueckfrage', True),
    ({'begruendungen': [{'bezug': 'EL-2025-0001', 'text': 'ok'}]}, 'rueckfrage', False),
    ({'begruendungen': [{'bezug': 'Gesamtzeit Mai', 'text': 'ok'}]}, 'rueckfrage', False),    # ohne Nummer: nie
    ({'ereignis': 'verknuepfung', 'verknuepfung': {'eintrag': 'EL-2025-0002', 'ergebnis': 'ER-2025-0001',
                                                    'uebernommen_von': 'G7'}}, 'glied', False),
    ({'ereignis': 'verknuepfung', 'verknuepfung': {'eintrag': 'EL-2025-0002', 'ergebnis': 'ER-2025-0001',
                                                    'uebernommen_von': None}}, 'glied', True),
    ({'ereignis': 'vorgang', 'vorgang': {'ergebnis': 'ER-2025-0001', 'fundstelle': None, 'feld': 'storniert',
                                         'wert': 'ER-2025-0002'}}, 'glied', False),
    ({'ereignis': 'ergebnis', 'ergebnis': {'vorgaenger': 'ER-2024-0001', 'ersetzt': None}}, 'glied', False),
    ({'ereignis': 'widerruf', 'widerruf': {'verknuepfung': 'G3'}}, 'glied', False),
])
def test_verweisarten_einzeln(rt, inhalt, art, offen):
    _daten(rt)
    of = _of(rt)
    verweise, buchung = of._verweise(art, inhalt)
    ergebnis = not buchung and all(x in of.erlaubt for x in verweise)
    assert ergebnis is offen, (verweise, buchung)


def test_jahresteil_ueber_jahreswechsel_offengelegt(rt):
    """Der 2025-Teil eines Eintrags ueber den Jahreswechsel verweist auf seinen Teil 2026 -- die Teilnummern der
    Gruppe sind erlaubt (sie verraten nichts Vertrauliches), der Teil ist nachweisbar."""
    d = _daten(rt)
    dateien = _dateien(_mappe(rt)[0])
    teile = [EL.nummer(x) for x in EL.gruppe(d['e4'])]
    zeilen = [z for z in _zeilen(dateien, 'eintraege.csv') if z['Eintrag'] in teile]
    assert zeilen and all(z[PR.NACHWEIS_SPALTE] == PR.VOLL for z in zeilen)
    _invariante(dateien)


# --------------------------------------------------------------------------------------------------------------
# Auswahl, Zweck, Fundstellen-Dateien, Grundlagen
# --------------------------------------------------------------------------------------------------------------

def test_zweck_bei_jeder_mappe_pflicht_und_nur_im_protokoll(rt):
    _daten(rt)
    for zweck in ('', '  ', 'kurz'):
        with pytest.raises(MP.MappeFehler, match='Zweck'):
            _mappe(rt, zweck=zweck)
        db.session.rollback()
    assert ElMappe.query.filter_by(art='mappe').count() == 0
    daten, m = _mappe(rt)
    assert ZWECK not in _alles_als_text(daten) and m.zweck == ZWECK


def test_uebersicht_veraltet_wird_abgelehnt(rt):
    _daten(rt)
    a, _, ue = _ue(rt)
    with pytest.raises(MP.MappeFehler, match='geändert'):
        MP.erzeugen(rt, 'jahr', 2025, 'aktuell', a.id, None, 'ab' * 32, _alle_mit(ue), ZWECK, False, 'test')
    db.session.rollback()
    with pytest.raises(MP.MappeFehler, match='geändert'):         # anderer Filter -> andere Uebersicht
        MP.erzeugen(rt, 'jahr', 2025, 'aktuell', a.id, {'herkuenfte': ['eigen']}, ue['mappe_sha'], _alle_mit(ue),
                    ZWECK, False, 'test')
    db.session.rollback()


def test_anker_ohne_wurzel_oder_fremd_abgelehnt(rt):
    _daten(rt)
    a = MP.anker_mit_wurzel(rt)[0]
    for x in (None, 'x', a.id + 999):
        with pytest.raises(MP.MappeFehler, match='Mappen-Wurzel'):
            MP.grundlage(rt, 'jahr', 2025, 'aktuell', x)


def test_fundstellen_dateien_einzeln_waehlbar(rt, tmp_path):
    d = _daten(rt)
    _, _, ue = _ue(rt)
    fd = ue['fundstellen_dateien']
    assert [x['name'] for x in fd] == ['gerber_rev2.zip']
    daten, _ = _mappe(rt)
    assert not any(n.startswith('fundstellen/') for n in _dateien(daten))
    daten, m = _mappe(rt, dateien=[fd[0]['schluessel']])
    dateien = _dateien(daten)
    assert dateien['fundstellen/F01.zip'] == ZIP
    f = next(z for z in _zeilen(dateien, 'fundstellen.csv') if z['Fundstelle'] == fd[0]['schluessel'])
    assert f['Datei in der Mappe'] == 'fundstellen/F01.zip' and f['Dateiname'] == 'gerber_rev2.zip'
    assert json.loads(m.auswahl)['fundstellen_dateien'] == [fd[0]['schluessel']]
    ordner = _entpacken(daten, tmp_path / 'm')
    assert PR.pruefen(ordner, kopie=_kopie(rt, tmp_path / 'k.jsonl'))[1] == 0
    _byte(ordner, 'fundstellen/F01.zip')
    _manifest_neu(ordner)
    assert PR.pruefen(ordner)[1] == 1
    # unbekannte / nicht enthaltene Fundstelle abgelehnt
    with pytest.raises(MP.MappeFehler, match='Fundstellen-Dateien'):
        _mappe(rt, dateien=['ER-2099-0001/F1'])
    db.session.rollback()
    ohne_er = [k for k in _alle_mit(ue) if not k.startswith('R:')]
    with pytest.raises(MP.MappeFehler, match='Fundstellen-Dateien'):
        _mappe(rt, mit=ohne_er, dateien=[fd[0]['schluessel']])
    db.session.rollback()
    assert d['er'] is not None


def test_fundstellen_datei_vertrauliches_ergebnis_nur_mit_bestaetigung(rt):
    d = _daten(rt)
    ER.stufe_aendern(d['er'], 'vertraulich', EL.heute(), 'Vertragsverhandlung', 'test')
    db.session.commit()
    EA.anker_speichern(rt, heute=EL.heute() + timedelta(days=1))
    a = MP.anker_mit_wurzel(rt)[0]
    _, _, ue = _ue(rt, anker=a)
    daten, _ = _mappe(rt, anker=a)
    text = _alles_als_text(daten)
    assert ER.nummer(d['er']) not in text and 'gerber_rev2.zip' not in text
    with pytest.raises(MP.MappeFehler, match='Fundstellen-Dateien'):
        _mappe(rt, anker=a, dateien=[ue['fundstellen_dateien'][0]['schluessel']])
    db.session.rollback()


@pytest.mark.parametrize('summen', ['gefiltert', 'vollstaendig'])
def test_gesamt_und_eingefrorener_stand_bestehen(rt, tmp_path, summen):
    _daten(rt)
    kopie = _kopie(rt, tmp_path / 'k.jsonl')
    a = MP.anker_mit_wurzel(rt)[0]
    stand = next(q for q in MP.quellen(rt, 2025, a) if q['js'] is not None)
    for i, (umfang, quelle) in enumerate((('gesamt', 'aktuell'), ('jahr', f'stand-{stand["js"].id}'))):
        daten, _ = _mappe(rt, umfang=umfang, quelle=quelle, summen=summen)
        b, code = PR.pruefen(_entpacken(daten, tmp_path / f'm{i}'), kopie=kopie)
        assert code == 0, PR.ausgabe(b, code)
        _invariante(_dateien(daten))


def test_filter_herkunft_und_zeitraum(rt, tmp_path):
    d = _daten(rt)
    daten, _ = _mappe(rt, filt={'herkuenfte': ['ki']})
    dateien = _dateien(daten)
    assert [z['Eintrag'] for z in _zeilen(dateien, 'eintraege.csv')] == [EL.nummer(d['e2'])]
    assert 'Herkunft: ' in dateien['lies_mich.txt'].decode('utf-8')
    assert PR.pruefen(_entpacken(daten, tmp_path / 'm'), kopie=_kopie(rt, tmp_path / 'k.jsonl'))[1] == 0
    daten, _ = _mappe(rt, filt={'von': date(2025, 5, 1), 'bis': date(2025, 5, 31)})
    assert [z['Eintrag'] for z in _zeilen(_dateien(daten), 'eintraege.csv')] == [EL.nummer(d['e3'])]
    with pytest.raises(MP.MappeFehler, match='keine Einträge'):
        MP.grundlage(rt, 'jahr', 2025, 'aktuell', MP.anker_mit_wurzel(rt)[0].id,
                     {'von': date(2025, 1, 1), 'bis': date(2025, 1, 2)})
    with pytest.raises(MP.MappeFehler, match='von'):
        MP.grundlage(rt, 'jahr', 2025, 'aktuell', MP.anker_mit_wurzel(rt)[0].id,
                     {'von': date(2025, 2, 1), 'bis': date(2025, 1, 2)})


# --------------------------------------------------------------------------------------------------------------
# Kennzeichnung (8.5.2), Pruefprogramm eigenstaendig, Protokoll
# --------------------------------------------------------------------------------------------------------------

def test_anzeigeangaben_gekennzeichnet(rt):
    _daten(rt)
    dateien = _dateien(_mappe(rt)[0])
    for datei in ('lies_mich.txt', 'pruefanleitung.txt'):
        t = dateien[datei].decode('utf-8')
        assert 'Anzeigeangaben' in t and 'nicht über die' in t and 'Benutzernamen' in t, datei
    pdf = _pdf_klartext(dateien['bericht.pdf'])
    assert 'Anzeigeangabe' in pdf
    kopf = _zeilen(dateien, 'eintraege.csv')[0]
    assert f'Person ({PR.ANZEIGE})' in kopf and f'Bereich ({PR.ANZEIGE})' in kopf
    for x in _baum(dateien)['blaetter']:
        assert x['inhalt'].get('erfasst_von') != 'test'


def test_p4_nie_extern_bestaetigt(rt):
    _daten(rt)
    text = _alles_als_text(_mappe(rt)[0]).lower()
    assert 'extern bestätigt' not in text.replace('nicht extern bestätigt', '').replace('nie „extern bestätigt“', '')


def test_pruefprogramm_nur_standardbibliothek_und_wie_mappen_baum():
    with open(MP.PRUEFPROGRAMM, encoding='utf-8') as f:
        baum = ast.parse(f.read())
    module = set()
    for k in ast.walk(baum):
        if isinstance(k, ast.Import):
            module |= {a.name.split('.')[0] for a in k.names}
        elif isinstance(k, ast.ImportFrom):
            assert k.level == 0
            module.add(k.module.split('.')[0])
    assert module <= set(sys.stdlib_module_names), module - set(sys.stdlib_module_names)
    salz = '00' * 31 + '01'
    for inhalt in ({'minuten': 120}, {'t': 'Schaltplan „Rev 2“', 'x': None, 'l': [1, True]}):
        assert PR.blatt(salz, 'eintrag', 'EL-2025-0001', inhalt) == MB.blatt(salz, 'eintrag', 'EL-2025-0001', inhalt)
    b = [hashlib.sha256(bytes([i])).hexdigest() for i in range(11)]
    for m in range(11):
        assert PR.wurzel_aus_pfad(b[m], m, 11, MB.pfad(b, m)) == MB.wurzel(b)


def test_berliner_datum_ohne_tzdata_wie_zoneinfo():
    berlin = ZoneInfo('Europe/Berlin')
    t = datetime(2024, 1, 1, tzinfo=timezone.utc)
    while t < datetime(2027, 1, 1, tzinfo=timezone.utc):
        for s in (0, 59):
            x = t + timedelta(minutes=s)
            assert PR.berlin_datum(x.replace(tzinfo=None).isoformat()) == x.astimezone(berlin).date(), x
        t += timedelta(hours=1, minutes=7)


def test_protokoll_mappe(rt):
    _daten(rt)
    daten, m = _mappe(rt)
    a = MP.anker_mit_wurzel(rt)[0]
    ausw = MP.protokoll_auswahl(m)
    assert ausw['anker'] == {'datum': a.datum.isoformat(), 'wurzel': a.wurzel, 'blatt_anzahl': a.blatt_anzahl}
    assert ausw['offengelegt'] > 0 and m.paket_sha == hashlib.sha256(daten).hexdigest()
    assert [x.id for x in MP.protokoll(rt)] == [m.id]
    assert m.manifest_sha == hashlib.sha256(_dateien(daten)[PR.MANIFEST]).hexdigest()


# --------------------------------------------------------------------------------------------------------------
# Admin-Seiten
# --------------------------------------------------------------------------------------------------------------

def test_seiten_ohne_anker_mit_wurzel(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get('/admin/eigenleistung/mappen').get_data(as_text=True)
    assert 'Noch kein Anker mit Mappen-Wurzel' in seite and 'Nachweismappe' in seite
    r = client.get('/admin/eigenleistung/mappe/uebersicht?umfang=jahr&jahr=2025&quelle=aktuell&anker=1')
    assert r.status_code == 302


def test_seiten_und_erzeugen_per_post(rt, client, superadmin, tmp_path):
    d = _daten(rt)
    a = MP.anker_mit_wurzel(rt)[0]
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get('/admin/eigenleistung/mappen').get_data(as_text=True)
    assert a.wurzel[:16] in seite and 'nicht vom Server versandt' in seite and 'extern bestätigt' in seite
    adr = f'/admin/eigenleistung/mappe/uebersicht?umfang=jahr&jahr=2025&quelle=aktuell&anker={a.id}'
    seite = client.get(adr).get_data(as_text=True)
    assert 'Inhaltsübersicht' in seite and 'gerber_rev2.zip' in seite and EL.nummer(d['e2']) in seite
    _, _, ue = _ue(rt)
    basis = {'anker': a.id, 'umfang': 'jahr', 'jahr': '2025', 'quelle': 'aktuell', 'mappe_sha': ue['mappe_sha'],
             'mit': _alle_mit(ue), 'zweck': 'kurz', 'herkunft': sorted(MP.HERKUNFT_TEXT)}
    r = client.post('/admin/eigenleistung/mappe/erzeugen', data=basis)          # Zweck zu kurz -> zurueck
    assert r.status_code == 302 and 'mappe/uebersicht' in r.headers['Location']
    assert ElMappe.query.count() == 0
    r = client.post('/admin/eigenleistung/mappe/erzeugen', data={**basis, 'zweck': ZWECK,
                                                                 'datei': [ue['fundstellen_dateien'][0]['schluessel']]})
    assert r.status_code == 200 and r.mimetype == 'application/zip'
    ordner = _entpacken(r.data, tmp_path / 'm')
    assert os.path.exists(os.path.join(ordner, 'fundstellen', 'F01.zip'))
    assert PR.pruefen(ordner, kopie=_kopie(rt, tmp_path / 'k.jsonl'))[1] == 0
    m = ElMappe.query.filter_by(art='mappe').one()
    assert m.zweck == ZWECK and m.angelegt_von == 'superadmin_test'
    audit = AdminAudit.query.filter_by(aktion='eigenleistung_mappe').one()
    assert m.manifest_sha[:12] in audit.ziel and a.datum.isoformat() in audit.ziel and ZWECK not in audit.ziel
    seite = client.get('/admin/eigenleistung/mappen').get_data(as_text=True)
    assert ZWECK in seite and m.manifest_sha[:12] in seite
    # Filter wird mitgegeben
    seite = client.get(adr + '&herkunft=ki&von=2025-01-01&bis=2025-12-31').get_data(as_text=True)
    assert 'Herkunft: ' in seite and 'Zeitraum der Arbeit 01.01.2025' in seite
    # falsches Datum -> freundlich zurueck, keine Ausnahme
    r = client.get(adr + '&von=gestern')
    assert r.status_code == 302


def test_mappenseite_nicht_ohne_superadmin(rt, client):
    assert client.get('/admin/eigenleistung/mappen').status_code in (302, 401, 403)
    assert client.post('/admin/eigenleistung/mappe/erzeugen').status_code in (302, 401, 403)


def test_vertraulicher_vorgaenger_wird_nirgends_genannt(rt):
    """Vorgaenger ausserhalb der Auswahl (intern) darf als Nummer in der Zeile stehen; ein VERTRAULICHER Vorgaenger
    fehlt in allen Dateien (EL3b-Regel, paketweit)."""
    d = _voll(rt)
    er2 = _er2(rt, d)
    ER.stufe_aendern(d['er'], 'vertraulich', EL.heute(), 'Vertragsverhandlung', 'test')
    db.session.commit()
    EA.anker_speichern(rt)
    daten, _ = _mappe(rt, filt={'ergebnisse': [ER.nummer(er2)], 'vorgaenger': True})
    dateien = _dateien(daten)
    r = _zeilen(dateien, 'ergebnisse.csv')
    assert [z['Ergebnis'] for z in r] == [ER.nummer(er2)]
    assert r[0]['Vorgänger'] == '' and r[0][PR.NACHWEIS_SPALTE].startswith(PR.NICHT)
    assert ER.nummer(d['er']) not in _alles_als_text(daten)
    _invariante(dateien)


# --------------------------------------------------------------------------------------------------------------
# Nachbesserung 08.12.2026 (Robby): 1 Freitexte, 2 Stufen-Vorgaenge, 3 Aussagekraft
# --------------------------------------------------------------------------------------------------------------

def _eintrag_2025(rt, taetigkeit, **kw):
    e = _entwurf(rt, von=date(2025, 8, 1), bis=date(2025, 8, 1), taetigkeit=taetigkeit, **kw)
    _fest(e)
    return db.session.get(type(e), e.id)


def _fest_neu(rt, taetigkeit):
    _eintrag_2025(rt, taetigkeit)
    return next(e for e in EL.aktive(rt) if e.taetigkeit == taetigkeit)


def _flach(text):
    return ' '.join(text.split())


def test_freitext_mit_nummer_und_beschreibung_eines_vertraulichen_eintrags_ganz_unterdrueckt(rt, tmp_path):
    """Punkt 1, gezielte Gegenprobe: ein enthaltener Eintrag nennt in seinem Freitext Nummer UND Beschreibung des
    ausgeschlossenen vertraulichen Eintrags e1. Der Text fehlt im ganzen Paket (CSV, PDF, Texte), ist neutral
    gekennzeichnet; die Originaldaten bleiben unveraendert."""
    d = _voll(rt)
    text = f'Fortsetzung von {EL.nummer(d["e1"])}: {d["e1"].taetigkeit}'
    x = _fest_neu(rt, text)
    EA.anker_speichern(rt)
    daten, m = _mappe(rt)
    alles = _alles_als_text(daten)
    assert EL.nummer(d['e1']) not in alles and d['e1'].taetigkeit not in alles and text not in alles
    dateien = _dateien(daten)
    zeile = next(z for z in _zeilen(dateien, 'eintraege.csv') if z['Eintrag'] == EL.nummer(x))
    assert zeile['Tätigkeit'] == MP.FREITEXT_NEUTRAL
    assert zeile[PR.NACHWEIS_SPALTE].startswith(PR.NICHT)
    assert EL.nummer(x) not in _offengelegt(dateien)
    assert 'Text nicht in der Mappe' in _pdf_klartext(dateien['bericht.pdf'])
    assert json.loads(m.auswahl)['freitexte_ersetzt'] >= 1
    db.session.expire_all()
    assert db.session.get(type(x), x.id).taetigkeit == text                   # Original unveraendert
    _invariante(dateien)
    assert PR.pruefen(_entpacken(daten, tmp_path / 'm'), kopie=_kopie(rt, tmp_path / 'k.jsonl'))[1] == 0


def test_gegenprobe_freitext_bleibt_wenn_der_genannte_eintrag_enthalten_ist(rt):
    d = _voll(rt)
    text = f'Fortsetzung von {EL.nummer(d["e1"])}: {d["e1"].taetigkeit}'
    x = _fest_neu(rt, text)
    EA.anker_speichern(rt)
    _, _, ue = _ue(rt)
    daten, _ = _mappe(rt, mit=[*_alle_mit(ue), 'E:' + EL.nummer(d['e1'])], bestaetigt=True)
    dateien = _dateien(daten)
    zeile = next(z for z in _zeilen(dateien, 'eintraege.csv') if z['Eintrag'] == EL.nummer(x))
    assert zeile['Tätigkeit'] == text and zeile[PR.NACHWEIS_SPALTE] == PR.VOLL
    assert EL.nummer(x) in _offengelegt(dateien)


def test_freitext_mit_buchungsnummer_immer_unterdrueckt(rt):
    _voll(rt)
    x = _fest_neu(rt, 'Material laut Rechnung B-2025-0007 verbaut')
    EA.anker_speichern(rt)
    daten, _ = _mappe(rt)
    assert 'B-2025-0007' not in _alles_als_text(daten)
    zeile = next(z for z in _zeilen(_dateien(daten), 'eintraege.csv') if z['Eintrag'] == EL.nummer(x))
    assert zeile['Tätigkeit'] == MP.FREITEXT_NEUTRAL


def test_freitexte_ueberall_nur_enthaltene_nummern(rt):
    """Allgemein: keine Nummer EL-/ER- im ganzen Paket (ausser pruefen.py), die nicht als Zeile in der Mappe steht."""
    d = _voll(rt)
    _fest_neu(rt, f'siehe {EL.nummer(d["e1"])}')
    EA.anker_speichern(rt)
    dateien = _dateien(_mappe(rt)[0])
    enthalten = ({z['Eintrag'] for z in _zeilen(dateien, 'eintraege.csv')}
                 | {z['Ergebnis'] for z in _zeilen(dateien, 'ergebnisse.csv')})
    for e in _zeilen(dateien, 'eintraege.csv'):
        enthalten |= set(MP._NUMMER.findall(e['Jahresteil (Angaben)'] or ''))
    for name, inhalt in dateien.items():
        if name == 'pruefen.py' or not name.endswith(('.csv', '.txt', '.json', '.pdf')):
            continue
        text = _pdf_klartext(inhalt) if name.endswith('.pdf') else inhalt.decode('utf-8-sig')
        for nr in MP._NUMMER.findall(text):
            assert nr in enthalten, (name, nr)


def _umgestuft(rt, d, grund='Kunde Müller hat der Weitergabe zugestimmt'):
    EL.stufe_aendern(d['n2'], 'oeffentlich', grund, 'test')
    db.session.commit()
    EA.anker_speichern(rt)
    return grund


def test_stufen_vorgang_ohne_auswahl_zurueckgehalten(rt, tmp_path):
    """Punkt 2: Begruendungen von Stufen-Vorgaengen nie automatisch -- die Nachweis-Zeile ist dann „teilweise
    bestaetigt“, in baum.json steht nur Schluessel + Grund der Zurueckhaltung."""
    d = _voll(rt)
    grund = _umgestuft(rt, d)
    daten, m = _mappe(rt)
    assert grund not in _alles_als_text(daten)
    dateien = _dateien(daten)
    nk = next(z for z in _zeilen(dateien, 'nachweise_pruefsummen.csv') if z['SHA-256'] == d['n2'].sha256)
    assert nk[PR.NACHWEIS_SPALTE] == PR.TEIL + MP.GRUND_STUFE
    zurueck = [x for x in _baum(dateien)['nicht_offengelegt'] if x['art'] == 'stufe']
    assert [x['schluessel'] for x in zurueck] == [nk['Nachweis'] + '/S1'] and zurueck[0]['grund'] == MP.GRUND_STUFE_BAUM
    assert not any(x['art'] == 'stufe' for x in _baum(dateien)['blaetter'])
    assert json.loads(m.auswahl)['stufen_offengelegt'] == []
    ordner = _entpacken(daten, tmp_path / 'm')
    kopie = _kopie(rt, tmp_path / 'k.jsonl')
    b, code = PR.pruefen(ordner, kopie=kopie)
    assert code == 0, PR.ausgabe(b, code)
    assert '1 teilweise bestätigt' in PR.ausgabe(b, code)
    # Gegenprobe: die Zeile als „bestaetigt“ ausgeben faellt durch (Stufe laut Anker nicht nachrechenbar)
    zeilen = _csv_lesen(ordner, 'nachweise_pruefsummen.csv')
    nr = [r[0] for r in zeilen].index(nk['Nachweis'])
    _zelle_aendern(ordner, 'nachweise_pruefsummen.csv', PR.NACHWEIS_SPALTE, PR.VOLL, nr)
    _manifest_neu(ordner)
    b, code = PR.pruefen(ordner, kopie=kopie)
    assert code == 1 and b.hat_fehler(2)


def test_stufen_vorgang_gezielt_ausgewaehlt_offengelegt(rt, tmp_path):
    d = _voll(rt)
    grund = _umgestuft(rt, d)
    _, _, ue = _ue(rt)
    sv = [x for x in ue['stufen_vorgaenge'] if x['grund'] == grund]
    assert len(sv) == 1
    daten, m = _mappe(rt, stufen=[sv[0]['schluessel']])
    dateien = _dateien(daten)
    assert sv[0]['schluessel'] in _offengelegt(dateien) and grund in _alles_als_text(daten)
    nk = next(z for z in _zeilen(dateien, 'nachweise_pruefsummen.csv') if z['SHA-256'] == d['n2'].sha256)
    assert nk[PR.NACHWEIS_SPALTE] == PR.VOLL and nk['Stufe laut Anker'] == 'oeffentlich'
    assert json.loads(m.auswahl)['stufen_offengelegt'] == [sv[0]['schluessel']]
    assert PR.pruefen(_entpacken(daten, tmp_path / 'm'), kopie=_kopie(rt, tmp_path / 'k.jsonl'))[1] == 0
    # nur zu enthaltenen Nachweisen; unbekannte Schluessel abgelehnt
    with pytest.raises(MP.MappeFehler, match='Stufen-Vorgänge'):
        _mappe(rt, stufen=['EL-2099-0001/N1/S1'])
    db.session.rollback()
    # oeffentliche Nachweise sind immer enthalten -> n2 wieder intern stufen, dann abwaehlen
    EL.stufe_aendern(d['n2'], 'intern', 'Rueckstufung zum Test', 'test')
    db.session.commit()
    EA.anker_speichern(rt)
    _, _, ue = _ue(rt)
    ohne_n2 = [k for k in _alle_mit(ue) if k != sv[0]['nachweis']]
    assert len(ohne_n2) < len(_alle_mit(ue))
    with pytest.raises(MP.MappeFehler, match='Stufen-Vorgänge'):
        _mappe(rt, mit=ohne_n2, stufen=[sv[0]['schluessel']])
    db.session.rollback()


def test_stufen_vorgang_ausgewaehlt_aber_begruendung_nennt_ausgeschlossenes(rt):
    """Vollstaendig zulaessig heisst auch: die Begruendung nennt nichts Ausgeschlossenes -- sonst bleibt der
    Vorgang trotz Auswahl zu (Vertraulichkeit vor Nachweisbarkeit)."""
    d = _voll(rt)
    grund = _umgestuft(rt, d, f'wie bei {EL.nummer(d["e1"])} vereinbart')
    _, _, ue = _ue(rt)
    sv = next(x for x in ue['stufen_vorgaenge'] if x['grund'] == grund)
    daten, _ = _mappe(rt, stufen=[sv['schluessel']])
    assert grund not in _alles_als_text(daten) and EL.nummer(d['e1']) not in _alles_als_text(daten)
    dateien = _dateien(daten)
    assert sv['schluessel'] not in _offengelegt(dateien)
    nk = next(z for z in _zeilen(dateien, 'nachweise_pruefsummen.csv') if z['SHA-256'] == d['n2'].sha256)
    assert nk[PR.NACHWEIS_SPALTE].startswith(PR.TEIL)


def test_aussagekraft_einheitlich(rt, tmp_path):
    """Punkt 3: drei Stufen statt „vollstaendig“; Exit-Code 0 = nur die durchgefuehrten Pruefungen -- gleichlautend
    in Pruefprogramm, CSV, PDF, Pruefanleitung und lies_mich.txt."""
    _daten(rt)
    daten, _ = _mappe(rt)
    dateien = _dateien(daten)
    satz = PR.AUSSAGEKRAFT[3]
    for datei in ('pruefanleitung.txt', 'lies_mich.txt'):
        t = _flach(dateien[datei].decode('utf-8'))
        assert all(_flach(x) in t for x in PR.AUSSAGEKRAFT), datei
    pdf = _flach(' '.join(re.findall(r'\((.*?)\) Tj', _pdf_klartext(dateien['bericht.pdf'])))
                 ).replace('\\(', '(').replace('\\)', ')')
    assert all(_flach(x).replace('„', '"').replace('“', '"') in pdf for x in PR.AUSSAGEKRAFT)
    for datei in PR.SPALTEN:
        z = _zeilen(dateien, datei)
        if z:
            assert PR.NACHWEIS_SPALTE in z[0] and 'keine Aussage zur Vollständigkeit' in PR.NACHWEIS_SPALTE
            assert all(x[PR.NACHWEIS_SPALTE] == PR.VOLL or x[PR.NACHWEIS_SPALTE].startswith((PR.TEIL, PR.NICHT))
                       for x in z)
            assert all(x[PR.NACHWEIS_SPALTE] != 'vollständig' for x in z)
    ordner = _entpacken(daten, tmp_path / 'm')
    for args, code_soll in (((), 2), (('--anker', _kopie(rt, tmp_path / 'k.jsonl')), 0)):
        code, aus = _lauf(ordner, *args)
        assert code == code_soll and _flach(satz) in _flach(aus), aus
        assert 'Vollständigkeit der Auswahl: NICHT nachweisbar' in aus
        assert 'vollständig nachgewiesen' not in aus and 'Kryptografisch bestätigt' in aus
        assert 'Rechnerisch geprüft' in aus


def test_stufen_auswahl_und_datei_hinweis_ueber_die_routen(rt, client, superadmin, tmp_path):
    """Oberflaeche: Stufen-Vorgang als Haken (Voreinstellung aus), Datei-Hinweis sichtbar; POST ohne Haken haelt die
    Begruendung zurueck, mit Haken legt er sie offen."""
    d = _voll(rt)
    grund = _umgestuft(rt, d)
    a = MP.anker_mit_wurzel(rt)[0]
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get(f'/admin/eigenleistung/mappe/uebersicht?umfang=jahr&jahr=2025&quelle=aktuell&anker={a.id}'
                       ).get_data(as_text=True)
    _, _, ue = _ue(rt)
    sv = next(x for x in ue['stufen_vorgaenge'] if x['grund'] == grund)
    assert 'eingebettete Metadaten' in seite and 'Stufen-Vorgänge offenlegen' in seite
    assert f'name="stufe" value="{sv["schluessel"]}">' in seite                     # nicht vorangehakt
    basis = {'anker': a.id, 'umfang': 'jahr', 'jahr': '2025', 'quelle': 'aktuell', 'mappe_sha': ue['mappe_sha'],
             'mit': _alle_mit(ue), 'zweck': ZWECK, 'herkunft': sorted(MP.HERKUNFT_TEXT)}
    for haken, sichtbar in (([], False), ([sv['schluessel']], True)):
        r = client.post('/admin/eigenleistung/mappe/erzeugen', data={**basis, 'stufe': haken})
        assert r.status_code == 200 and r.mimetype == 'application/zip'
        assert (grund in _alles_als_text(r.data)) is sichtbar
        assert PR.pruefen(_entpacken(r.data, tmp_path / str(sichtbar)), kopie=_kopie(rt, tmp_path / 'k.jsonl'))[1] == 0

