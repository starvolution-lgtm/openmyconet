"""Finanzverwaltung Stufe B3b (05.12.2026): Exporte (CSV/ZIP/internes PDF), Verfahrensdokumentation (B11),
Wiederherstellungstest (V2.11 + V2.15 Nr. 4). Laeuft auf SQLite und PostgreSQL (ein Ende-zu-Ende-Test nur SQLite).

Robbys Vorgaben (05.12.2026), je mit Nachweis:
- abgeschlossenes Jahr -> Exporte aus dem eingefrorenen Stand (auch nach Umbenennen + spaeterer Korrektur gleich);
- tatsaechliches Zahlungsdatum, Buchungsdatum und Ursprungsjahr als eigene Spalten;
- steuerliche Jahreszuordnung offen (Hinweis, keine Festlegung);
- ungueltig erklaerte Abgleiche sichtbar (Abgleich UND Widerruf);
- Zahlungsfreigabe bleibt aus.
"""
import csv
import hashlib
import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import eingeloggt
from test_buchhaltung_b3a import _abgleichen, _alle, _fest, _jahr_2026, _kat, _konto, _kopie, _tag

from omn import buchhaltung as B
from omn import einstellungen as E
from omn import finanz_export as X
from omn import finanz_wiederherstellung as W
from omn import jahresabschluss as J
from omn import kontenabgleich as K
from omn import verfahrensdoku
from omn.extensions import db
from omn.models import AdminAudit, Beleg, Buchung, FinBereich, FinKategorie, FinKategorieVersion

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def rt(app):
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    return B.rechtstraeger()


def _zeilen(text):
    assert text.startswith('﻿')
    return list(csv.DictReader(io.StringIO(text[1:]), delimiter=';'))


def _abgeschlossen_2026(rt, monkeypatch):
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    return a


def _umbenennen():
    """Konto, Bereich und Kategorie (neue Version) nach dem Abschluss umbenennen."""
    FinBereich.query.filter_by(name='Hardware BioComm').one().name = 'Hardware (umbenannt)'
    _konto('bank').name = 'Girokonto NEU'
    kat = FinKategorie.query.filter_by(schluessel='bauteile').one()
    alt = B.aktuelle_version(kat)
    kat.version += 1
    db.session.add(FinKategorieVersion(kategorie_id=kat.id, version=kat.version, namen=json.dumps({'de': 'Teile NEU'}),
                                       finanzierungsart=alt.finanzierungsart, umsatz=alt.umsatz, balken=alt.balken,
                                       gueltig_ab=B.jetzt(), von='test'))
    db.session.commit()


def _ohne_spaeter(text):
    """CSV ohne die getrennt gekennzeichneten Zeilen „nach dem Abschluss gebucht“."""
    return [z for z in _zeilen(text) if not z['Hinweis'].startswith('NACH DEM ABSCHLUSS')]


# --------------------------------------------------------------------------------------------------------------
# 1. Eingefrorener Stand
# --------------------------------------------------------------------------------------------------------------

def test_abgeschlossenes_jahr_export_bleibt_eingefroren(rt, monkeypatch):
    """Vorgabe 1: Export 2026 vor und nach Umbenennungen + Korrektur in 2027 identisch, mit den damaligen Namen."""
    a = _abgeschlossen_2026(rt, monkeypatch)
    st = X.stand(rt, 2026)
    assert st.eingefroren and st.abschluss.id == a.id and len(st.buchungen) == 4 and st.hinweise == []
    vorher = {'buchungen': _zeilen(X.buchungen_csv(st)), 'uebersicht': X.uebersicht_csv(st),
              'abgleiche': X.abgleiche_csv(st)}
    assert {z['Konto'] for z in vorher['buchungen']} >= {'Bank', 'Privat'}
    assert 'Hardware BioComm' in {z['Bereich'] for z in vorher['buchungen']}
    assert 'EINGEFROREN' in vorher['uebersicht'] and a.pruefsumme in vorher['uebersicht']

    _umbenennen()
    ausgabe = Buchung.query.filter_by(vorgang='ausgabe').one()
    B.stornieren(ausgabe, 'Bereich falsch', 'test', berichtigung=_kopie(ausgabe, bereich_id=None))
    db.session.commit()
    _fest(rt, 'einnahme', 777, date(2027, 1, 10))                     # neues Jahr, neue Buchung

    st2 = X.stand(rt, 2026)
    assert _ohne_spaeter(X.buchungen_csv(st2)) == vorher['buchungen']
    assert X.uebersicht_csv(st2) == vorher['uebersicht']
    text = json.dumps(_ohne_spaeter(X.buchungen_csv(st2)), ensure_ascii=False) + X.uebersicht_csv(st2)
    assert 'Girokonto NEU' not in text and 'Hardware (umbenannt)' not in text and 'Teile NEU' not in text
    # die Korrektur steht getrennt, gekennzeichnet, nicht in den Zahlen
    spaeter = [z for z in _zeilen(X.buchungen_csv(st2)) if z['Hinweis'].startswith('NACH DEM ABSCHLUSS')]
    assert [z['Vorgang'] for z in spaeter] == ['Storno', 'Ausgabe'] and all('2027' in z['Nummer'] for z in spaeter)
    assert [z['Betrifft Jahr (Ursprung)'] for z in spaeter] == ['2026', '2026']
    assert spaeter[1]['Kategorie'] == 'Teile NEU'          # die Berichtigung traegt ihre eigene (neue) Version
    # das laufende Jahr zeigt die heutigen Namen (vorlaeufig)
    st27 = X.stand(rt, 2027)
    assert not st27.eingefroren and 'Girokonto NEU' in X.buchungen_csv(st27)
    assert 'VORLÄUFIG' in X.uebersicht_csv(st27)


def test_einzelbuchungen_genau_die_des_abschlusses(rt, monkeypatch):
    """Die Einzelposten eines abgeschlossenen Jahres sind auf die Ketten-Nr. des Abschlusses begrenzt; passt die Anzahl
    nicht (Manipulation), steht ein Hinweis im Export statt einer stillen Neuberechnung."""
    a = _abgeschlossen_2026(rt, monkeypatch)
    st = X.stand(rt, 2026)
    assert max(b.kette_nr for b in st.buchungen) <= json.loads(a.kennzahlen)['meta']['kette_nr']
    assert [B.nummer(b) for b in st.buchungen] == ['B-2026-0001', 'B-2026-0002', 'B-2026-0003', 'B-2026-0004']
    # an allen Sperren vorbei eingeschleuste „feste“ Buchung mit Datum im abgeschlossenen Jahr -> nicht im Export
    db.session.add(Buchung(rechtstraeger_id=rt.id, status='fest', jahr=2026, nr=5, kette_nr=99, vorgang='ausgabe',
                           belegdatum=date(2026, 12, 30), zahlungsdatum=date(2026, 12, 30), betrag_cent=1,
                           konto_id=_konto('bank').id, kategorie_id=_kat('bauteile'), beschreibung='eingeschleust',
                           erfasst_am=B.jetzt()))
    db.session.commit()
    st = X.stand(rt, 2026)
    assert len(st.buchungen) == 4 and 'eingeschleust' not in X.buchungen_csv(st)
    assert J.pruefen(rt)                                                  # die Pruefung meldet sie
    monkeypatch.setattr(J, 'reproduziert', lambda rt, a: False)
    st = X.stand(rt, 2026)
    assert any('andere Zahlen' in h for h in st.hinweise) and 'ACHTUNG' in X.lies_mich(st)


# --------------------------------------------------------------------------------------------------------------
# 2. Drei Daten + steuerliche Zuordnung offen
# --------------------------------------------------------------------------------------------------------------

def test_drei_daten_in_eigenen_spalten(rt, monkeypatch):
    _abgeschlossen_2026(rt, monkeypatch)
    einnahme = Buchung.query.filter_by(vorgang='einnahme').one()
    s, n = B.stornieren(einnahme, 'Kategorie: es waren Fördermittel', 'test',
                        berichtigung=_kopie(einnahme, kategorie_id=_kat('foerdermittel')))
    db.session.commit()
    zeilen = {z['Nummer']: z for z in _zeilen(X.buchungen_csv(X.stand(rt, 2027)))}
    for b in (s, n):
        z = zeilen[B.nummer(b)]
        assert (z['Buchungsdatum'], z['Tatsächliches Zahlungsdatum'], z['Betrifft Jahr (Ursprung)']) == (
            '10.01.2027', '02.03.2026', '2026')
        assert 'steuerliche Jahreszuordnung offen' in z['Hinweis']
    # normale Buchung: tatsaechlich = Zahlungsdatum, kein Ursprungsjahr; Storno im offenen Jahr: kein Zahlungsdatum
    alt = {z['Nummer']: z for z in _zeilen(X.buchungen_csv(X.stand(rt, 2026)))}
    z = alt['B-2026-0001']
    assert (z['Buchungsdatum'], z['Tatsächliches Zahlungsdatum'], z['Betrifft Jahr (Ursprung)'], z['Hinweis']) == (
        '02.03.2026', '02.03.2026', '', '')
    _tag(monkeypatch, date(2027, 2, 1))
    o = _fest(rt, 'ausgabe', 1500, date(2027, 1, 20))
    st = B.stornieren(o, 'doppelt erfasst', 'test', berichtigung=_kopie(o, beschreibung='richtig'))[0]
    db.session.commit()
    z = {z['Nummer']: z for z in _zeilen(X.buchungen_csv(X.stand(rt, 2027)))}[B.nummer(st)]
    assert z['Tatsächliches Zahlungsdatum'] == '' and z['Bezug (Nummer)'] == B.nummer(o)
    # Hinweis in Lies-mich und PDF, keine Festlegung
    lm = X.lies_mich(X.stand(rt, 2027))
    assert 'steuerliche Jahreszuordnung' in lm and 'keine Steuerberatung' in lm


# --------------------------------------------------------------------------------------------------------------
# 3. Ungueltig erklaerte Abgleiche
# --------------------------------------------------------------------------------------------------------------

def test_widerrufener_abgleich_im_export(rt, monkeypatch):
    _abgeschlossen_2026(rt, monkeypatch)
    bank = next(x for x in K.abgleiche(_konto('bank').id) if x.stichtag == date(2026, 12, 31))
    K.ungueltig_erklaeren(rt, bank, 'Auszug gehörte zu einem anderen Konto', 'test', jahr_bestaetigt='2026')
    db.session.commit()
    st = X.stand(rt, 2026)
    zeilen = {int(z['Abgleich-ID']): z for z in _zeilen(X.abgleiche_csv(st))}
    z = zeilen[bank.id]
    assert z['Ergebnis'] == 'abgestimmt' and z['Im Jahresabschluss verwendet'] == 'ja'   # Abgleich bleibt
    assert z['Grund der Ungültigkeit'] == 'Auszug gehörte zu einem anderen Konto'         # Widerruf daneben
    assert z['Widerruf nach Abschluss von'] == '2026' and z['Heute gültig'] == 'nein' and z['Für ungültig erklärt am']
    assert len(zeilen) == 3
    assert 'Abgleich nach dem Abschluss für ungültig erklärt' in X.uebersicht_csv(st)
    assert 'für ungültig erklärt' in X.lies_mich(st)


# --------------------------------------------------------------------------------------------------------------
# 4. Offenes Jahr, ZIP, PDF, Formelschutz
# --------------------------------------------------------------------------------------------------------------

def test_offenes_jahr_vorlaeufig_ohne_entwuerfe(rt, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'einnahme', 10000, date(2026, 11, 3))
    db.session.add(Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang='ausgabe', belegdatum=date(2026, 12, 5),
                           zahlungsdatum=date(2026, 12, 5), betrag_cent=990, konto_id=_konto('bank').id,
                           kategorie_id=_kat('gebuehren'), beschreibung='Entwurf', erfasst_am=B.jetzt()))
    db.session.commit()
    st = X.stand(rt, 2026)
    assert not st.eingefroren and len(st.buchungen) == 1 and len(st.entwuerfe) == 1
    assert [z['Beschreibung'] for z in _zeilen(X.buchungen_csv(st))] == ['einnahme 10000']
    assert '1 Entwurf/Entwürfe über 9,90 € sind nicht eingerechnet' in X.lies_mich(st)
    assert X.dateiname(st, 'paket.zip') == 'finanzen_rj-privat_2026_vorlaeufig.zip'
    assert X.dateiname(st, 'buchungen.csv') == 'finanzen_rj-privat_2026_buchungen_vorlaeufig.csv'


def test_zip_paket_mit_belegen_und_pruefsummen(rt, monkeypatch, app):
    _abgeschlossen_2026(rt, monkeypatch)
    st = X.stand(rt, 2026)
    with zipfile.ZipFile(X.zip_erzeugen(st)) as z:
        namen = set(z.namelist())
        assert {'lies_mich.txt', 'buchungen.csv', 'belege.csv', 'kontenabgleiche.csv', 'uebersicht.csv', 'bericht.pdf',
                'verfahrensdokumentation.pdf', 'pruefsummen.sha256'} <= namen
        belege = [n for n in namen if n.startswith('belege/')]
        auszuege = [n for n in namen if n.startswith('kontenabgleiche/')]
        assert len(belege) == 3 and len(auszuege) == 2                  # 3 Rechnungen, Auszug Bank + PayPal
        for zeile in z.read('pruefsummen.sha256').decode().splitlines():
            summe, pfad = zeile.split('  ', 1)
            assert hashlib.sha256(z.read(pfad)).hexdigest() == summe
        assert z.read('bericht.pdf').startswith(b'%PDF') and z.read('verfahrensdokumentation.pdf').startswith(b'%PDF')
        zeilen = _zeilen(z.read('belege.csv').decode('utf-8'))
        assert {r['Zustand der Datei'] for r in zeilen} == {'ok'} and len(zeilen) == 5
    # Gegenprobe: eine Belegdatei wurde veraendert -> nicht im Paket, Zustand in belege.csv
    beleg = Beleg.query.filter(Beleg.buchung_id.isnot(None)).first()
    pfad = B.beleg_pfad_absolut(beleg)
    os.chmod(pfad, stat.S_IWRITE | stat.S_IREAD)
    with open(pfad, 'ab') as f:
        f.write(b'x')
    with zipfile.ZipFile(X.zip_erzeugen(X.stand(rt, 2026))) as z:
        zeilen = {int(r['Beleg-ID']): r for r in _zeilen(z.read('belege.csv').decode('utf-8'))}
        assert zeilen[beleg.id]['Zustand der Datei'] == 'Prüfsumme abweichend' and zeilen[beleg.id]['Datei im ZIP'] == ''
        assert not any(n.startswith('belege/') and f'_{beleg.id}_' in n for n in z.namelist())


def _pdf_mit_text(monkeypatch, erzeugen):
    """PDF erzeugen und den hineingeschriebenen Text mitschneiden (aller Text laeuft durch finanz_export.pdf_text;
    kein PDF-Leser noetig -- pypdf ist keine Abhaengigkeit des Projekts). -> (bytes, text, seitenzahl)"""
    import re
    texte = []
    original = X.pdf_text
    monkeypatch.setattr(X, 'pdf_text', lambda s: (texte.append(str(s)), original(s))[1])
    daten = bytes(erzeugen())
    assert daten.startswith(b'%PDF-') and daten.rstrip().endswith(b'%%EOF')
    seiten = len(re.findall(rb'/Type\s*/Page(?![s\w])', daten))      # Seitenobjekte sind nicht komprimiert
    return daten, '\n'.join(texte), seiten


def test_bericht_pdf_enthaelt_stand_und_hinweise(rt, monkeypatch):
    a = _abgeschlossen_2026(rt, monkeypatch)
    _, text, seiten = _pdf_mit_text(monkeypatch, lambda: X.bericht_pdf(X.stand(rt, 2026)))
    assert seiten >= 1
    assert 'Mittelverwendung 2026' in text and 'EINGEFROREN' in text and a.pruefsumme[:20] in text.replace('\n', '')
    assert 'B-2026-0004' in text and 'Gegenüberstellung' in text and 'nicht zur Veröffentlichung' in text
    assert 'steuerliche Jahreszuordnung' in text.replace('\n', ' ')


def test_csv_ohne_formel_einschleusung(rt, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'einnahme', 1000, date(2026, 12, 1), gegenpartei='=HYPERLINK("http://x","klick")',
          beschreibung='+1+1')
    z = _zeilen(X.buchungen_csv(X.stand(rt, 2026)))[0]
    assert z['Gegenpartei'] == '\'=HYPERLINK("http://x","klick")' and z['Beschreibung'] == "'+1+1"
    assert z['Betrag EUR'] == '10,00'


def test_csv_negative_zahlen_bleiben_numerisch(rt, monkeypatch):
    """Auflage 05.12.2026: der Formelschutz darf regulaere negative Zahlen nicht in Text verwandeln. Alle Betrags-,
    Datums- und Nummernspalten sind „roh“ (vom Programm erzeugt, nie Freitext) und bleiben unveraendert; ein `'`
    gibt es nur in Textspalten. Geprueft an allen vier CSV-Dateien eines Jahres mit negativen Werten."""
    import re
    _jahr_2026(rt, monkeypatch)
    _abgleichen(rt, 'bank', date(2026, 11, 30), cent=1)                  # Auszug 0,01 -> Differenz negativ
    _alle(rt, date(2026, 12, 31))
    J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    st = X.stand(rt, 2026)
    kopf = {'buchungen': X.BUCHUNG_KOPF, 'kontenabgleiche': X.ABGLEICH_KOPF,
            'uebersicht': (('Abschnitt', 'text'), ('Posten', 'text'), ('Betrag EUR', 'roh'), ('Zusatz', 'text'))}
    texte = {'buchungen': X.buchungen_csv(st), 'kontenabgleiche': X.abgleiche_csv(st),
             'uebersicht': X.uebersicht_csv(st), 'belege': X.belege_csv(st)}
    zahl = re.compile(r'^-?\d+,\d{2}$')
    negativ = 0
    for name, sp in kopf.items():
        for z in _zeilen(texte[name]):
            for titel, art in sp:
                wert = z[titel]
                if art == 'roh':
                    assert not wert.startswith("'"), (name, titel, wert)
                if art == 'roh' and 'EUR' in titel and wert:
                    assert zahl.match(wert), (name, titel, wert)
                    float(wert.replace(',', '.'))                      # als Zahl importierbar
                    negativ += wert.startswith('-')
    assert negativ >= 2                                                # D · Projektausgaben + Differenz
    diff = [z['Differenz EUR'] for z in _zeilen(texte['kontenabgleiche']) if z['Ergebnis'] == 'differenz']
    assert diff and diff[0].startswith('-') and float(diff[0].replace(',', '.')) < 0
    d = next(z for z in _zeilen(texte['uebersicht']) if z['Posten'] == 'D · Projektausgaben')
    assert d['Betrag EUR'].startswith('-') and float(d['Betrag EUR'].replace(',', '.')) < 0
    # nirgends ein geschuetzter Zahlenwert („'-12,00“)
    for name, text in texte.items():
        assert not re.search(r"(^|;)'-?\d", text, re.M), name


# --------------------------------------------------------------------------------------------------------------
# 5. Oberflaeche + Rechte + Audit + Freigabe bleibt aus
# --------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def admin(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.get('/admin/buchhaltung').status_code == 200
    return client


def test_export_routen_audit_und_rechte(admin, app, monkeypatch):
    rt = B.rechtstraeger()
    _abgeschlossen_2026(rt, monkeypatch)
    seite = admin.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)
    assert 'Exporte 2026' in seite and 'eingefrorenen Abschluss' in seite and 'export/paket.zip' in seite
    assert 'Vorläufig' in admin.get('/admin/buchhaltung/jahr/2027').get_data(as_text=True)
    for art, anfang in (('buchungen.csv', b'\xef\xbb\xbfNummer;'), ('belege.csv', b'\xef\xbb\xbfBeleg-ID;'),
                        ('kontenabgleiche.csv', b'\xef\xbb\xbfAbgleich-ID;'), ('uebersicht.csv', b'\xef\xbb\xbfAbschnitt;'),
                        ('bericht.pdf', b'%PDF'), ('paket.zip', b'PK')):
        r = admin.get(f'/admin/buchhaltung/jahr/2026/export/{art}')
        assert r.status_code == 200 and r.data.startswith(anfang), art
        assert 'attachment' in r.headers['Content-Disposition'] and 'finanzen_rj-privat_2026' in r.headers['Content-Disposition']
        assert 'no-store' in r.headers.get('Cache-Control', '')
    assert AdminAudit.query.filter_by(aktion='finanz_export').count() == 6
    assert 'eingefroren' in AdminAudit.query.filter_by(aktion='finanz_export').first().ziel
    assert admin.get('/admin/buchhaltung/jahr/2026/export/geheim.txt').status_code == 404
    assert admin.get('/admin/buchhaltung/jahr/2031/export/buchungen.csv').status_code == 404
    r = admin.get('/admin/buchhaltung/verfahrensdokumentation.pdf')
    assert r.status_code == 200 and r.data.startswith(b'%PDF')
    seite = admin.get('/admin/buchhaltung/pruefung').get_data(as_text=True)
    assert 'Wiederherstellungstest' in seite and 'Noch kein Ergebnis' in seite
    assert E.wert('zahlungen_freigegeben') is False                     # Vorgabe: Freigabe bleibt aus


def test_export_nur_superadmin(client, app, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    for pfad in ('/admin/buchhaltung/jahr/2026/export/paket.zip', '/admin/buchhaltung/jahr/2026/export/buchungen.csv',
                 '/admin/buchhaltung/verfahrensdokumentation.pdf'):
        assert client.get(pfad).status_code in (302, 403)
    assert AdminAudit.query.filter_by(aktion='finanz_export').count() == 0


# --------------------------------------------------------------------------------------------------------------
# 6. Verfahrensdokumentation (B11)
# --------------------------------------------------------------------------------------------------------------

def test_verfahrensdoku_version_im_kopf_wie_historie():
    """Die Version im Kopf ist die der letzten Zeile der Aenderungshistorie (Hinweis Robby 05.12.2026)."""
    import re
    md = verfahrensdoku.text()
    kopf = re.search(r'^Stand (\S+) · Version (\S+) ·', md, re.M)
    zeilen = re.findall(r'^\| (\d\d\.\d\d\.\d{4}) \| ([\d.]+) \|', md, re.M)
    assert kopf and zeilen
    assert (kopf.group(1), kopf.group(2)) == zeilen[-1]


def test_verfahrensdoku_deckt_b11_ab(monkeypatch):
    md = verfahrensdoku.text()
    for thema in ('Zweck', 'Rechtsträger', 'Wer bucht', 'Vorgänge', 'Kategorien', 'Belegablage', 'Aufbewahrung',
                  'Festschreibung', 'Korrektur', 'Jahresabschluss', 'Automatik', 'Doppelschutz', 'Prüfungen',
                  'Datensicherung', 'Wiederherstellung', 'Zugriffsschutz', 'Zwei-Faktor', 'Audit-Log',
                  'Änderungshistorie', 'steuerlich'):
        assert thema.lower() in md.lower(), thema
    arten = [a for a, _ in verfahrensdoku.bloecke(md)]
    assert arten[:2] == ['h1', 'unter'] and arten.count('h2') == 13 and 'tabelle' in arten and 'liste' in arten
    _, text, seiten = _pdf_mit_text(monkeypatch, verfahrensdoku.pdf)
    assert 3 <= seiten <= 7
    assert '13. Änderungshistorie' in text and '8. Datensicherung und Wiederherstellung' in text


# --------------------------------------------------------------------------------------------------------------
# 7. Wiederherstellungstest
# --------------------------------------------------------------------------------------------------------------

def _kopie_belege(app, ziel):
    import shutil
    quelle = os.path.join(app.instance_path, 'belege')
    shutil.copytree(quelle, ziel)
    for wurzel, _, dateien in os.walk(ziel):
        for d in dateien:
            os.chmod(os.path.join(wurzel, d), stat.S_IWRITE | stat.S_IREAD)
    return ziel


def test_wiederherstellung_ok_und_gegenproben(rt, monkeypatch, app, tmp_path):
    from omn import zahlungseingang as Z
    a = _abgeschlossen_2026(rt, monkeypatch)
    Z.kettenanker_speichern(rt)
    monkeypatch.setattr(Z, '_admin_mail_direkt', lambda *x, **k: None)
    Z.kettenanker_mailen(rt)
    kenn = W.kennzahlen_schreiben(str(tmp_path / 'k.json'))
    k = kenn['rechtstraeger']['rj-privat']
    assert (k['anzahl'], k['nummer'], k['abschluesse']) == (4, 'B-2026-0004', {'2026': a.pruefsumme})
    assert k['anker_versendet']['kette_nr'] == 4 and len(kenn['belege']) == 5
    wurzel = _kopie_belege(app, str(tmp_path / 'belege'))

    e = W.pruefen(kenn, wurzel)
    assert e['ok'] and e['fehler'] == [] and e['zahlen']['belegdateien_ok'] == 5

    # nach der Kennzahl-Datei kam eine Buchung dazu (Dump ist neuer) -> ok + Hinweis
    _tag(monkeypatch, date(2027, 1, 12))
    _fest(rt, 'einnahme', 500, date(2027, 1, 12))
    wurzel2 = _kopie_belege(app, str(tmp_path / 'belege2'))
    e = W.pruefen(kenn, wurzel2)
    assert e['ok'] and any('zwischen Kennzahl-Datei und Dump' in h for h in e['hinweise'])

    def fehler(kenn_neu, wurzel=wurzel2, **kw):
        return W.pruefen(kenn_neu, wurzel, **kw)['fehler']

    def mit(**aenderung):
        k2 = json.loads(json.dumps(kenn))
        k2['rechtstraeger']['rj-privat'].update(aenderung)
        return k2
    # Gegenproben: Wiederherstellung kleiner/anders als gesichert
    assert any('Buchungen bis Kette Nr. 5' in f for f in fehler(mit(kette_nr=5, anzahl=5, summe_cent=k['summe_cent'] + 1)))
    assert any('Summe der Buchungen' in f for f in fehler(mit(summe_cent=k['summe_cent'] + 1)))
    assert any('Kettenende' in f for f in fehler(mit(pruefsumme='0' * 64)))
    assert any('Jahresabschluss 2026' in f for f in fehler(mit(abschluesse={'2026': 'x' * 64})))
    assert any('Kontenabgleiche fehlen' in f for f in fehler(mit(abgleiche=[*k['abgleiche'], 999])))
    assert any('Kettenanker' in f for f in fehler(mit(anker_versendet={**k['anker_versendet'], 'pruefsumme': '1' * 64})))
    assert any('Kennzahl-Datei der Sicherung fehlt' in f for f in fehler(None))
    # Belegdatei fehlt / veraendert
    beleg = Beleg.query.order_by(Beleg.id).first()
    os.remove(os.path.join(wurzel2, beleg.pfad))
    assert any(f'Beleg {beleg.id}' in f and 'Datei fehlt' in f for f in fehler(kenn))
    with open(os.path.join(wurzel, beleg.pfad), 'ab') as f:
        f.write(b'!')
    assert any('andere Prüfsumme' in f for f in W.pruefen(kenn, wurzel)['fehler'])
    # Anker aus der Mail (von Hand)
    letzte = Buchung.query.filter_by(kette_nr=4).one()
    wurzel3 = _kopie_belege(app, str(tmp_path / 'belege3'))
    assert W.pruefen(kenn, wurzel3, anker=f'4:{letzte.pruefsumme}')['ok']
    assert not W.pruefen(kenn, wurzel3, anker='4:' + 'a' * 64)['ok']
    assert any('neuer als diese Sicherung' in h for h in W.pruefen(kenn, wurzel3, anker='99:' + 'a' * 64)['hinweise'])


def test_wiederherstellung_erkennt_manipulierte_kette(rt, monkeypatch, app, tmp_path):
    """Gegenprobe gegen die Datenbank selbst: Inhalt einer festgeschriebenen Buchung an Trigger und Pruefsumme
    vorbei geaendert (wie eine beschaedigte Sicherung) -> Kette rot."""
    _abgeschlossen_2026(rt, monkeypatch)
    kenn = W.kennzahlen()
    wurzel = _kopie_belege(app, str(tmp_path / 'belege'))
    pg = db.engine.dialect.name == 'postgresql'
    db.session.execute(db.text('DROP TRIGGER buchung_fest_schutz ON buchung' if pg else 'DROP TRIGGER buchung_fest_schutz'))
    db.session.execute(db.text("UPDATE buchung SET beschreibung = 'manipuliert' WHERE nr = 2"))
    db.session.commit()
    db.session.expire_all()
    f = W.pruefen(kenn, wurzel)['fehler']
    assert any('Prüfsumme stimmt nicht' in x for x in f)


def test_gleichzeitige_buchung_waehrend_sicherung(rt, monkeypatch, app, tmp_path):
    """Auflage 05.12.2026 Punkt 1: Kennzahl-Datei, Dump und Belegdateien muessen zusammenpassen. Nachgestellt wird
    der echte Ablauf von backup_storagebox.sh: (1) Kennzahl-Datei, dann waehrend der Sicherung eine neue Buchung
    MIT neuer Belegdatei, ein neuer Abgleich + Ungueltigerklaerung, ein neuer Kettenanker, (2) „Dump“ = DB-Stand,
    (3) „borg“ = Dateien danach. Ergebnis: ok, nur Hinweis „kam dazu“ -- keine scheinbare Abweichung."""
    from werkzeug.datastructures import FileStorage

    from omn import zahlungseingang as Z
    _abgeschlossen_2026(rt, monkeypatch)
    kenn = W.kennzahlen_schreiben(str(tmp_path / 'k.json'))                    # (1)
    _tag(monkeypatch, date(2027, 1, 12))
    b = _fest(rt, 'ausgabe', 2500, date(2027, 1, 12), kat='bauteile', beleg=False)
    B.beleg_speichern(b, FileStorage(io.BytesIO(b'%PDF-1.4 neue Rechnung waehrend der Sicherung'),
                                     filename='neu.pdf'), 'eingangsrechnung', 'test')
    db.session.commit()
    a = _abgleich_bank(rt, date(2027, 1, 12))
    K.ungueltig_erklaeren(rt, a, 'Auszug falsch', 'test')
    db.session.commit()
    Z.kettenanker_speichern(rt)
    db.session.commit()
    wurzel = _kopie_belege(app, str(tmp_path / 'belege'))                      # (2) + (3)
    e = W.pruefen(kenn, wurzel)
    assert e['ok'], e['fehler']
    assert any('1 Buchung(en) kamen zwischen Kennzahl-Datei und Dump' in h for h in e['hinweise'])
    assert e['zahlen']['belegdateien_ok'] == len(kenn['belege']) + 2          # Rechnung + Auszug

    # Einziges Zeitfenster: Beleg nach Fristablauf zwischen Dump und borg geloescht (Zeile im Dump noch ohne
    # Loeschvermerk, Datei schon weg) -> Hinweis, kein Fehler. Vor Fristablauf bleibt dasselbe ein Fehler.
    neu = Beleg.query.filter_by(original_name='neu.pdf').one()
    os.remove(os.path.join(wurzel, neu.pfad))
    assert any(f'Beleg {neu.id}' in f and 'Datei fehlt' in f for f in W.pruefen(kenn, wurzel)['fehler'])
    _tag(monkeypatch, neu.aufbewahren_bis + timedelta(days=1))
    e = W.pruefen(kenn, wurzel)
    assert e['ok'] and any(f'Beleg {neu.id}' in h and 'Aufbewahrungsfrist' in h for h in e['hinweise'])


def _abgleich_bank(rt, tag):
    from werkzeug.datastructures import FileStorage
    a = K.speichern(rt, _konto('bank').id, tag, B.kontostaende(rt, tag).get(_konto('bank').id, 0),
                    FileStorage(io.BytesIO(b'%PDF-1.4 Auszug waehrend der Sicherung'), filename='auszug.pdf'), 'test')
    db.session.commit()
    return a


@pytest.mark.skipif(not (os.getenv('DATABASE_URL') or '').strip(), reason='nur PostgreSQL (Isolationsstufe)')
def test_kennzahlen_ein_schnappschuss_pg(rt, monkeypatch, app, tmp_path):
    """Die Kennzahl-Datei liest in EINEM Schnappschuss (REPEATABLE READ, READ ONLY): ein Commit einer anderen
    Verbindung mitten im Lesen ist fuer die Kennzahl-Datei unsichtbar."""
    db.session.execute(db.text('CREATE TABLE IF NOT EXISTS schnappschuss_test (x int)'))
    db.session.commit()
    gesehen = {}

    def kennzahlen_mit_parallelem_commit():
        gesehen['stufe'] = db.session.execute(db.text('SHOW transaction_isolation')).scalar()
        gesehen['nur_lesen'] = db.session.execute(db.text('SHOW transaction_read_only')).scalar()
        gesehen['vorher'] = db.session.execute(db.text('SELECT count(*) FROM schnappschuss_test')).scalar()
        with db.engine.connect() as andere:                       # parallele Buchung waehrend der Sicherung
            andere.execute(db.text('INSERT INTO schnappschuss_test VALUES (1)'))
            andere.commit()
        gesehen['nachher'] = db.session.execute(db.text('SELECT count(*) FROM schnappschuss_test')).scalar()
        return {'format': W.FORMAT}
    monkeypatch.setattr(W, 'kennzahlen', kennzahlen_mit_parallelem_commit)
    try:
        W.kennzahlen_schreiben(str(tmp_path / 'k.json'))
        assert gesehen == {'stufe': 'repeatable read', 'nur_lesen': 'on', 'vorher': 0, 'nachher': 0}
        # danach wieder normale Verbindung
        assert db.session.execute(db.text('SELECT count(*) FROM schnappschuss_test')).scalar() == 1
        assert db.session.execute(db.text('SHOW transaction_isolation')).scalar() == 'read committed'
    finally:
        db.session.rollback()
        db.session.execute(db.text('DROP TABLE schnappschuss_test'))
        db.session.commit()


def test_kein_rechtstraeger_ist_kein_fehler(app, tmp_path):
    kenn = W.kennzahlen()
    assert kenn['rechtstraeger'] == {} and kenn['belege'] == []
    e = W.pruefen(kenn, str(tmp_path))
    assert e['ok']


def test_cli_kennzahlen(app, rt, monkeypatch, tmp_path):
    _abgeschlossen_2026(rt, monkeypatch)
    ziel = tmp_path / 'k.json'
    out = app.test_cli_runner().invoke(args=['finanzen-kennzahlen', str(ziel)]).output
    assert 'rj-privat 4 Buchungen bis B-2026-0004' in out and '5 Belege' in out
    assert json.loads(ziel.read_text(encoding='utf-8'))['rechtstraeger']['rj-privat']['anzahl'] == 4


@pytest.mark.skipif(bool((os.getenv('DATABASE_URL') or '').strip()), reason='Ende-zu-Ende mit SQLite-Kopie')
def test_werkzeug_ende_zu_ende(rt, monkeypatch, app, tmp_path):
    """tools/buchhaltung_wiederherstellen_pruefen.py als eigener Prozess gegen eine KOPIE der Datenbank
    (wie gegen die Wegwerf-DB des Restore-Checks): Exit 0 + Ergebnisdatei; nach Manipulation der Kopie Exit 1."""
    _abgeschlossen_2026(rt, monkeypatch)
    kenn = tmp_path / 'k.json'
    W.kennzahlen_schreiben(str(kenn))
    db.session.commit()
    kopie = tmp_path / 'wieder.db'
    quelle = sqlite3.connect(app.config['SQLALCHEMY_DATABASE_URI'].removeprefix('sqlite:///'))
    ziel = sqlite3.connect(kopie)
    quelle.backup(ziel)
    quelle.close()
    ziel.close()
    wurzel = _kopie_belege(app, str(tmp_path / 'belege'))
    ergebnis = tmp_path / 'ergebnis.json'

    def laufen():
        return subprocess.run([sys.executable, str(ROOT / 'tools' / 'buchhaltung_wiederherstellen_pruefen.py'),
                               '--db', f'sqlite:///{kopie.as_posix()}', '--belege', wurzel, '--kennzahlen', str(kenn),
                               '--ergebnis', str(ergebnis), '--archiv', 'omn-test'],
                              capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path), timeout=120,
                              env={**os.environ, 'SECRET_KEY': 'x' * 32})
    r = laufen()
    assert r.returncode == 0, r.stdout + r.stderr
    e = json.loads(ergebnis.read_text(encoding='utf-8'))
    assert e['ok'] and e['archiv'] == 'omn-test' and e['zahlen']['rj-privat']['buchungen'] == 4
    # Gegenprobe: in der Kopie fehlt die letzte Buchung (Trigger der Kopie umgangen)
    c = sqlite3.connect(kopie)
    for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='buchung'").fetchall():
        c.execute(f'DROP TRIGGER "{name}"')
    c.execute('DELETE FROM buchung WHERE kette_nr = 4')
    c.commit()
    c.close()
    r = laufen()
    assert r.returncode == 1 and 'Buchungen bis Kette Nr. 4 wiederhergestellt' in r.stdout
    assert not json.loads(ergebnis.read_text(encoding='utf-8'))['ok']


def test_server_ampel_wiederherstellung(app, monkeypatch, tmp_path):
    from omn import kontrollzentrum
    from omn.kontrollzentrum import check_finanzen_wiederherstellung
    pfad = os.path.join(app.instance_path, W.ERGEBNIS_DATEI)
    # lokal / Staging (kein Staging-Verzeichnis bzw. OMN_ENV != prod): noch nie gelaufen -> keine Kachel
    assert check_finanzen_wiederherstellung() is None
    monkeypatch.setattr(kontrollzentrum, 'STAGING_DIR', str(tmp_path))          # wie auf dem Prod-Server
    monkeypatch.setenv('OMN_ENV', 'staging')
    assert check_finanzen_wiederherstellung() is None
    # Prod-Server, noch nie gelaufen -> ausdruecklich gelb „Erstpruefung ausstehend“ (Auflage 05.12.2026)
    monkeypatch.setenv('OMN_ENV', 'prod')
    status, text = check_finanzen_wiederherstellung()
    assert status == 'warnung' and text.startswith('Erstprüfung ausstehend')
    from omn.mcc.server import ampel_kurz
    monkeypatch.setitem(kontrollzentrum._cache, 'ergebnisse', [{'status': 'ok'}, {'status': 'warnung'}])
    monkeypatch.setitem(kontrollzentrum._cache, 'zeitpunkt', __import__('time').time())
    assert ampel_kurz() == {'fehler': 0, 'warnung': 1, 'gesamt': 2}

    def schreiben(**w):
        with open(pfad, 'w', encoding='utf-8') as f:
            json.dump({'ok': True, 'fehler': [], 'hinweise': [], 'archiv': 'omn-x',
                       'zeitpunkt': datetime.now(timezone.utc).isoformat(), **w}, f)
    schreiben()
    assert check_finanzen_wiederherstellung()[0] == 'ok'
    schreiben(ok=False, fehler=['Beleg 3: Datei fehlt'])
    assert check_finanzen_wiederherstellung() == ('fehler', 'Beleg 3: Datei fehlt')
    schreiben(zeitpunkt=(datetime.now(timezone.utc) - timedelta(days=10)).isoformat())
    assert check_finanzen_wiederherstellung()[0] == 'fehler'
