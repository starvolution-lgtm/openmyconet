#!/usr/bin/env python3
"""pruefen.py -- Pruefprogramm einer Nachweismappe (Eigenleistung, OpenMycoNet). Mappenformat 1, Verfahren 1.

NUR PYTHON-STANDARDBIBLIOTHEK, KEINE NETZVERBINDUNG, KEIN ZUGRIFF AUF DEN SERVER. Offen lesbar: Jede Pruefung steht
hier im Klartext. Aufruf im entpackten Ordner der Mappe:

    python pruefen.py                      Pruefung 1 + 2; Pruefung 3 bleibt „nicht geprueft“
    python pruefen.py --anker DATEI        zusaetzlich Abgleich mit einer unabhaengigen Ankerkopie (Wochenmail als
                                           Text, Ablage des MCC als .jsonl oder die Ausgabe von `flask anker-ausgeben`)
    python pruefen.py --wurzel HEX [--blattzahl N]   Abgleich mit einer Wurzel, die Sie unabhaengig erhalten haben
    python pruefen.py --manifest HEX       SHA-256 der Datei pruefsummen.sha256 mit einem getrennt erhaltenen Wert
                                           vergleichen
    python pruefen.py --blatt SCHLUESSEL   ein Blatt Schritt fuer Schritt nachrechnen (wie in der Pruefanleitung)

Drei Aussagen, ausdruecklich getrennt (so auch in der Pruefanleitung):
  1. Manifestpruefung -- jede Datei passt zu pruefsummen.sha256. Ein Manifest kann jeder neu berechnen.
  2. Inhalt <-> Mappen-Wurzel -- jeder offengelegte Baustein ergibt ueber seinen Pfad die Wurzel; die CSV-Dateien,
     die Nachweis- und Fundstellendateien und die gefilterten Summen stimmen mit den offengelegten Bausteinen ueberein.
  3. Wurzel <-> unabhaengiger Anker -- nur mit einer Ankerkopie, die NICHT aus dieser Mappe stammt. Ohne sie:
     „nicht geprueft“, nie „bestanden“.

Exit-Code: 0 = alle DURCHGEFUEHRTEN Pruefungen bestanden; 2 = 1 und 2 bestanden, 3 nicht geprueft; 1 = mindestens ein
Fehler. Exit-Code 0 beweist weder die Vollstaendigkeit der Auswahl noch die sachliche Richtigkeit der Angaben.

Je CSV-Zeile drei Stufen (Spalte „Nachweis ueber die Mappen-Wurzel“): bestaetigt (Baustein kryptografisch bestaetigt,
abgeleitete Angaben nachgerechnet) / teilweise bestaetigt (Baustein bestaetigt, einzelne Angaben nicht nachrechenbar) /
nicht bestaetigt (Baustein nicht offengelegt, Angaben nur als Text).

Verfahren 1 der Mappen-Wurzel (identisch mit dem Server, omn/mappen_baum.py):
  kanonisch(x) = JSON, Schluessel sortiert, Trenner ',' und ':' ohne Leerzeichen, Nicht-ASCII unveraendert (UTF-8)
  Blatt  = SHA-256( 0x00 ‖ Salz (32 Byte) ‖ UTF-8(kanonisch({"v":1,"art":…,"schluessel":…,"inhalt":{…}})) )
  Knoten = SHA-256( 0x01 ‖ links (32 Byte) ‖ rechts (32 Byte) )
  Baum nach RFC 6962 2.1 (ungerade Blattzahl: kein Verdoppeln), Pfadpruefung nach RFC 9162 2.1.3.2.

Der Server erzeugt die CSV-Dateien mit den Spaltendefinitionen dieser Datei (SPALTEN) -- Mappe und Pruefprogramm
koennen dadurch nicht auseinanderlaufen.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
from datetime import date, datetime, timedelta

FORMAT = 1
VERFAHREN = 1
MANIFEST = 'pruefsummen.sha256'
BAUM = 'baum.json'
NACHWEIS_SPALTE = 'Nachweis über die Mappen-Wurzel (keine Aussage zur Vollständigkeit der Auswahl)'
VOLL = 'bestätigt: Baustein über die Mappen-Wurzel, abgeleitete Angaben nachgerechnet'
TEIL = 'teilweise bestätigt: Baustein über die Mappen-Wurzel; nicht nachrechenbar, weil '
NICHT = 'nicht bestätigt: '
# Aussagekraft -- gleichlautend in Pruefprogramm, Pruefanleitung, lies_mich.txt und Bericht (PDF)
AUSSAGEKRAFT = (
    'Kryptografisch bestätigt sind nur die offengelegten Bausteine: Jeder ergibt über seinen Pfad die '
    'Mappen-Wurzel (Prüfung 2); dass diese Wurzel echt ist, zeigt der Abgleich mit einer unabhängigen Ankerkopie '
    '(Prüfung 3).',
    'Rechnerisch geprüft sind die abgeleiteten Angaben (Wert, Satz, Abstand, Stufen, Zustände, gefilterte Summen): '
    'Sie werden aus den offengelegten Bausteinen nachgerechnet.',
    'Nicht nachweisbar ist die Vollständigkeit der Auswahl: Ein Hash-Baum beweist nicht, dass es keine weiteren '
    'Bausteine gibt, und die Liste der nicht offengelegten Bausteine in baum.json ist selbst nicht geschützt. '
    '„bestätigt“ in einer CSV-Zeile heißt deshalb nie „vollständig“.',
    'Exit-Code 0 bedeutet ausschließlich, dass die durchgeführten Prüfungen bestanden wurden. Er beweist weder die '
    'Vollständigkeit der Auswahl noch die sachliche Richtigkeit der Angaben.',
)
ANZEIGE = 'Anzeigeangabe – nicht über die Mappen-Wurzel nachweisbar'
AUSWAHL = 'Auswahlangabe – nicht geprüft'
LINEAR = 'lineare Kette – nur auf dem Server nachrechenbar'
TAGE_KLASSEN = (('bis_30', 'bis 30 Tage', 30), ('bis_365', 'bis 1 Jahr (365 Tage)', 365),
                ('laenger', 'länger als 1 Jahr', None))
BEWERTET = ('eigen', 'ki')


# ==============================================================================================================
# Verfahren 1 (identisch mit omn/mappen_baum.py -- ein Test auf dem Server erzwingt die Gleichheit)
# ==============================================================================================================

def kanonisch(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def blatt_bytes(art, schluessel, inhalt):
    return kanonisch({'v': VERFAHREN, 'art': art, 'schluessel': schluessel, 'inhalt': inhalt}).encode('utf-8')


def blatt(salz_hex, art, schluessel, inhalt):
    salz = bytes.fromhex(salz_hex)
    if len(salz) != 32:
        raise ValueError('Salz muss 32 Byte lang sein.')
    return hashlib.sha256(b'\x00' + salz + blatt_bytes(art, schluessel, inhalt)).hexdigest()


def knoten(links_hex, rechts_hex):
    return hashlib.sha256(b'\x01' + bytes.fromhex(links_hex) + bytes.fromhex(rechts_hex)).hexdigest()


def _k(n):
    k = 1
    while k * 2 < n:
        k *= 2
    return k


def wurzel(blaetter):
    if not blaetter:
        return hashlib.sha256(b'').hexdigest()
    return _wurzel(blaetter, 0, len(blaetter))


def _wurzel(b, von, bis):
    if bis - von == 1:
        return b[von]
    k = _k(bis - von)
    return knoten(_wurzel(b, von, von + k), _wurzel(b, von + k, bis))


def wurzel_aus_pfad(blatt_hex, m, n, pfad_hex):
    """RFC 9162 2.1.3.2: Wurzel aus Blatt m (von n) und Pfad; None, wenn der Pfad nicht zur Baumgroesse passt."""
    if not 0 <= m < n:
        return None
    fn, sn, r = m, n - 1, blatt_hex
    for p in pfad_hex:
        if sn == 0:
            return None
        if fn % 2 == 1 or fn == sn:
            r = knoten(p, r)
            if fn % 2 == 0:
                while fn % 2 == 0 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            r = knoten(r, p)
        fn >>= 1
        sn >>= 1
    return r if sn == 0 else None


# ==============================================================================================================
# Deutsche Zeit ohne Zeitzonendatenbank (EU-Regel seit 1996: Sommerzeit vom letzten Sonntag im Maerz 01:00 UTC bis
# zum letzten Sonntag im Oktober 01:00 UTC = UTC+2, sonst UTC+1)
# ==============================================================================================================

def _letzter_sonntag(jahr, monat):
    d = date(jahr, monat, 31)
    return d - timedelta(days=(d.weekday() - 6) % 7)


def berlin_datum(utc_text):
    """'2026-12-06T22:30:00' (UTC, wie in den Bausteinen) -> Kalendertag deutscher Zeit."""
    t = datetime.fromisoformat(utc_text.replace('Z', ''))
    if t.tzinfo is not None:
        raise ValueError('Zeitpunkt ohne Zeitzone erwartet (UTC).')
    anfang = datetime.combine(_letzter_sonntag(t.year, 3), datetime.min.time()) + timedelta(hours=1)
    ende = datetime.combine(_letzter_sonntag(t.year, 10), datetime.min.time()) + timedelta(hours=1)
    return (t + timedelta(hours=2 if anfang <= t < ende else 1)).date()


def abstand_tage(bis_iso, festgeschrieben_utc):
    """Kalendertage von „bis“ (letzter Tag der Arbeit) bis zum Festschreiben (deutsche Zeit)."""
    return (berlin_datum(festgeschrieben_utc) - date.fromisoformat(bis_iso)).days


def tage_klasse(tage):
    for schluessel, _, grenze in TAGE_KLASSEN:
        if grenze is None or tage <= grenze:
            return schluessel
    return TAGE_KLASSEN[-1][0]


# ==============================================================================================================
# Zellen: ein Wert -> der Text in der CSV-Datei (Server und Pruefprogramm benutzen dieselbe Funktion)
# ==============================================================================================================

_FORMEL = re.compile(r'^[=+\-@\t\r]')


def zelle(wert):
    if wert is None:
        return ''
    if isinstance(wert, bool):
        return 'ja' if wert else 'nein'
    if isinstance(wert, (dict, list)):
        return kanonisch(wert)
    return str(wert)


def geschrieben(text):
    """So steht ein Zellentext in der Datei: Tabellenprogramme fuehren Texte mit = + - @ am Anfang sonst als Formel
    aus, deshalb wird dann ein Apostroph vorangestellt (wie bei allen Exporten der Finanzverwaltung)."""
    return "'" + text if _FORMEL.match(text) else text


def _feld(inhalt, pfad):
    x = inhalt
    for teil in pfad.split('.'):
        if not isinstance(x, dict):
            return None
        x = x.get(teil)
    return x


# ==============================================================================================================
# Spalten der CSV-Dateien: (Titel, Herkunft, Feld). Herkunft: 'schluessel' (fachlicher Schluessel = Blatt),
# 'blatt' (Feld des Blattinhalts, wird verglichen), 'abgeleitet' (aus Blaettern nachgerechnet, wird verglichen),
# 'angabe' (Anzeige-, Auswahl- oder Zusammenstellungsangabe -- ausdruecklich nicht geprueft)
# ==============================================================================================================

SPALTEN = {
    'eintraege.csv': ('eintrag', (
        ('Eintrag', 'schluessel', None),
        ('Gehört zu', 'abgeleitet', 'gruppe'),
        ('Jahresteil (Angaben)', 'blatt', 'teil'),
        ('Art des Zeitraums', 'blatt', 'zeitraum_art'),
        ('Von', 'blatt', 'von'),
        ('Bis', 'blatt', 'bis'),
        ('Uhrzeit von (Minuten ab 0 Uhr)', 'blatt', 'uhr_von'),
        ('Uhrzeit bis (Minuten ab 0 Uhr)', 'blatt', 'uhr_bis'),
        ('Minuten', 'blatt', 'minuten'),
        ('Erfassungsart', 'blatt', 'erfassungsart'),
        ('Umfang belegt', 'blatt', 'umfang_belegt'),
        ('Quelle', 'blatt', 'quelle'),
        ('Methode', 'blatt', 'methode'),
        ('Schätzgrundlage', 'blatt', 'schaetzgrundlage'),
        ('Herkunft', 'blatt', 'herkunft'),
        ('KI-Werkzeug', 'blatt', 'ki_werkzeug'),
        ('KI-Art', 'blatt', 'ki_art'),
        ('Beitragsart', 'blatt', 'beitragsart'),
        ('Person-Art', 'blatt', 'person_art'),
        ('Tätigkeitsart', 'blatt', 'taetigkeitsart.schluessel'),
        ('Tätigkeitsart-Version', 'blatt', 'taetigkeitsart.version'),
        ('Tätigkeitsart (Namen dieser Version)', 'blatt', 'taetigkeitsart.namen'),
        ('Tätigkeit', 'blatt', 'taetigkeit'),
        ('Aufteilung von Hand', 'blatt', 'aufteilung'),
        ('Erfasst am (UTC)', 'blatt', 'erfasst_am'),
        ('Festgeschrieben am (UTC)', 'blatt', 'festgeschrieben_am'),
        ('Ketten-Nr.', 'blatt', 'kette_nr'),
        ('Abstand Arbeit → Festschreiben (Tage)', 'abgeleitet', 'abstand'),
        ('Abstand-Klasse', 'abgeleitet', 'klasse'),
        ('Begründungen zu Rückfragen', 'abgeleitet', 'begruendungen'),
        ('Grundlage', 'angabe', 'Zusammenstellung'),
        ('BW', 'angabe', 'Zusammenstellung'),
        ('Satz (Cent/h)', 'abgeleitet', 'satz'),
        ('Kalk. Wert (Cent)', 'abgeleitet', 'wert'),
        ('Verknüpfte Ergebnisse', 'abgeleitet', 'verknuepft'),
        (f'Person ({ANZEIGE})', 'angabe', ANZEIGE),
        (f'Bereich ({ANZEIGE})', 'angabe', ANZEIGE),
        (f'Stufe heute ({AUSWAHL})', 'angabe', AUSWAHL),
        (f'Ketten-Prüfsumme ({LINEAR})', 'angabe', LINEAR),
        (NACHWEIS_SPALTE, 'angabe', 'Status'),
    )),
    'nachweise_pruefsummen.csv': ('nachweis', (
        ('Nachweis', 'schluessel', None),
        ('Eintrag', 'blatt', 'eintrag'),
        ('Art', 'blatt', 'art'),
        ('Originalname', 'blatt', 'original_name'),
        ('MIME', 'blatt', 'mime'),
        ('Größe (Byte)', 'blatt', 'groesse'),
        ('SHA-256', 'blatt', 'sha256'),
        ('Verweis', 'blatt', 'verweis'),
        ('Beschreibung', 'blatt', 'beschreibung'),
        ('Aus der Zeit', 'blatt', 'aus_der_zeit'),
        ('Stufe beim Hochladen', 'blatt', 'stufe_anfang'),
        ('Nachgereicht', 'blatt', 'nachgereicht'),
        ('Hochgeladen am (UTC)', 'blatt', 'hochgeladen_am'),
        ('Stufe laut Anker', 'abgeleitet', 'stufe'),
        (f'Stufe heute ({AUSWAHL})', 'angabe', AUSWAHL),
        ('Datei in der Mappe', 'angabe', 'Datei'),
        (NACHWEIS_SPALTE, 'angabe', 'Status'),
    )),
    'ergebnisse.csv': ('glied', (
        ('Glied', 'schluessel', None),
        ('Ergebnis', 'blatt', 'ergebnis.nummer'),
        ('Typ', 'blatt', 'ergebnis.typ'),
        ('Bezeichnung', 'blatt', 'ergebnis.bezeichnung'),
        ('Version', 'blatt', 'ergebnis.version'),
        ('Datum', 'blatt', 'ergebnis.datum'),
        ('Beschreibung', 'blatt', 'ergebnis.beschreibung'),
        ('Vorgänger', 'blatt', 'ergebnis.vorgaenger'),
        ('Ersetzt', 'blatt', 'ergebnis.ersetzt'),
        ('Korrekturgrund', 'blatt', 'ergebnis.korrektur_grund'),
        ('Schutzrecht-Art', 'blatt', 'ergebnis.sr_art'),
        ('Amt', 'blatt', 'ergebnis.sr_amt'),
        ('Amt (Text)', 'blatt', 'ergebnis.sr_amt_text'),
        ('Erfasst am (UTC)', 'blatt', 'ergebnis.erfasst_am'),
        ('Festgeschrieben am (UTC)', 'blatt', 'ergebnis.festgeschrieben_am'),
        ('Angaben zum', 'angabe', 'Parameter'),
        ('Ergebnis-Kette bis', 'angabe', 'Parameter'),
        ('Lizenz', 'abgeleitet', 'lizenz'),
        ('Lizenz (Text)', 'abgeleitet', 'lizenz_text'),
        ('Stufe (Angaben zum Datum)', 'abgeleitet', 'stufe'),
        ('Schutzrecht-Status', 'abgeleitet', 'sr_status'),
        ('Aktenzeichen', 'abgeleitet', 'sr_aktenzeichen'),
        ('Anmeldedatum', 'abgeleitet', 'sr_anmeldedatum'),
        ('Erteilungsdatum', 'abgeleitet', 'sr_erteilungsdatum'),
        ('Inhaber', 'abgeleitet', 'sr_inhaber'),
        ('Storniert', 'abgeleitet', 'storniert'),
        ('Fundstellen', 'abgeleitet', 'fundstellen'),
        ('Grundlage', 'angabe', 'Zusammenstellung'),
        (f'Stufe heute ({AUSWAHL})', 'angabe', AUSWAHL),
        (NACHWEIS_SPALTE, 'angabe', 'Status'),
    )),
    'fundstellen.csv': ('fundstelle', (
        ('Fundstelle', 'schluessel', None),
        ('Ergebnis', 'blatt', 'ergebnis'),
        ('Art', 'blatt', 'art'),
        ('Wert/Adresse', 'blatt', 'wert'),
        ('Beschreibung', 'blatt', 'beschreibung'),
        ('Dateiname', 'blatt', 'original_name'),
        ('MIME', 'blatt', 'mime'),
        ('Größe (Byte)', 'blatt', 'groesse'),
        ('SHA-256', 'blatt', 'sha256'),
        ('Nachgetragen', 'blatt', 'nachgetragen'),
        ('Angelegt am (UTC)', 'blatt', 'angelegt_am'),
        ('Zustand', 'angabe', 'Erläuterung'),
        ('Datei in der Mappe', 'angabe', 'Datei'),
        (NACHWEIS_SPALTE, 'angabe', 'Status'),
    )),
    'verknuepfungen.csv': ('glied', (
        ('Glied', 'schluessel', None),
        ('Eintrag', 'blatt', 'verknuepfung.eintrag'),
        ('Ergebnis', 'blatt', 'verknuepfung.ergebnis'),
        ('Herkunft', 'blatt', 'verknuepfung.herkunft'),
        ('Nachträglich', 'blatt', 'verknuepfung.nachtraeglich'),
        ('Übernommen von', 'blatt', 'verknuepfung.uebernommen_von'),
        ('Grund', 'blatt', 'verknuepfung.grund'),
        ('Am (UTC)', 'blatt', 'verknuepfung.am'),
        ('Grundlage', 'angabe', 'Zusammenstellung'),
        ('Ergebnis-Kette bis', 'angabe', 'Parameter'),
        ('Zustand', 'abgeleitet', 'zustand'),
        (NACHWEIS_SPALTE, 'angabe', 'Status'),
    )),
    'jahresstaende.csv': ('jahresstand', (
        ('Stand', 'schluessel', None),
        ('Jahr', 'blatt', 'jahr'),
        ('Art', 'blatt', 'art'),
        ('Nr.', 'blatt', 'nr'),
        ('Stichtag', 'blatt', 'stichtag'),
        ('Ketten-Nr.', 'blatt', 'kette_nr'),
        ('Vorgänger', 'blatt', 'vorgaenger'),
        ('Eintragskette bis', 'blatt', 'eintrag_kette_bis'),
        ('Ergebnis-Kette bis', 'blatt', 'ergebnis_kette_bis'),
        ('BW-Nr.', 'blatt', 'bw_nr'),
        ('Schnappschuss SHA-256', 'blatt', 'schnappschuss_sha'),
        ('Eingefroren am (UTC)', 'blatt', 'angelegt_am'),
        (f'Prüfsumme ({LINEAR})', 'angabe', LINEAR),
        (NACHWEIS_SPALTE, 'angabe', 'Status'),
    )),
    'bewertung.csv': ('bewertung', (
        ('Bewertungsversion', 'schluessel', None),
        ('Nr.', 'blatt', 'nr'),
        ('Grund', 'blatt', 'grund'),
        ('Angelegt am (UTC)', 'blatt', 'angelegt_am'),
        ('Sätze', 'blatt', 'saetze'),
        (NACHWEIS_SPALTE, 'angabe', 'Status'),
    )),
    'saetze.csv': ('stundensatz', (
        ('Satzversion', 'schluessel', None),
        ('Nr.', 'blatt', 'nr'),
        ('Tätigkeitsart', 'blatt', 'taetigkeitsart'),
        ('Gültig ab', 'blatt', 'gueltig_ab'),
        ('Cent pro Stunde', 'blatt', 'cent_pro_stunde'),
        ('Begründung', 'blatt', 'begruendung'),
        ('Angelegt am (UTC)', 'blatt', 'angelegt_am'),
        (NACHWEIS_SPALTE, 'angabe', 'Status'),
    )),
}
SUMMEN_FELDER = ('gesamt', 'eigen', 'ki', 'dritter', 'dokumentiert', 'rekonstruiert', 'geschaetzt',
                 'unbekannt_eintraege', 'wert_cent', 'bis_30', 'bis_365', 'laenger')
SUMMEN_SPALTEN = ('Zeile', 'Grundlage', 'Summen-Modus',
                  *(f'{f} (Minuten)' if f not in ('unbekannt_eintraege', 'wert_cent') else f for f in SUMMEN_FELDER))
GESAMTSUMME = 'Gesamtsumme der eingefrorenen Jahresstände'


def kopf(datei):
    return [t for t, _, _ in SPALTEN[datei][1]]


# ==============================================================================================================
# Ableitungen aus offengelegten Bausteinen (dieselben Regeln wie auf dem Server)
# ==============================================================================================================

def satz_fuer(saetze, art_schluessel, stichtag_iso):
    """Satz der Bewertungsversion fuer Taetigkeitsart + Stichtag (erster Tag des Eintrags): spezifisch vor
    einheitlich, innerhalb die spaeteste Version (gueltig ab, dann Satznummer)."""
    passend = [s for s in saetze if s['gueltig_ab'] <= stichtag_iso]
    for auswahl in ([s for s in passend if s['taetigkeitsart'] == art_schluessel],
                    [s for s in passend if s['taetigkeitsart'] is None]):
        if auswahl:
            return max(auswahl, key=lambda s: (s['gueltig_ab'], int(s['satz'][3:])))
    return None


def wert_und_satz(eintrag, bw):
    """(cent, satz_cent) oder (None, None) -- nur eigene Arbeit (eigen + KI-unterstuetzt) mit bekanntem Umfang;
    Rundung je Eintrag (Jahresteil) auf ganze Cent."""
    if bw is None or eintrag['herkunft'] not in BEWERTET or eintrag['minuten'] is None:
        return None, None
    s = satz_fuer(bw['saetze'], (eintrag.get('taetigkeitsart') or {}).get('schluessel'), eintrag['von'])
    if s is None:
        return None, None
    return (eintrag['minuten'] * s['cent_pro_stunde'] + 30) // 60, s['cent_pro_stunde']


def _gnr(schluessel):
    return int(schluessel[1:])


def ergebnis_angaben(start, vorgaenge, fundstellen, angaben_zum, bis):
    """Angaben eines Ergebnisses: Anfangswerte aus dem Glied „ergebnis“, dann jeder Vorgang (Glied „vorgang“) mit
    gueltig ab <= angaben_zum und Kettennummer <= bis, geordnet nach (gueltig ab, Kettennummer). storniert = es gibt
    einen Storno-Vorgang bis zum Glied bis (unabhaengig vom Datum, wie im Jahresstand). fundstellen = Fundstellen-
    Bausteine dieses Ergebnisses {schluessel: inhalt}."""
    s = {f: start.get(f) for f in ('lizenz', 'lizenz_text', 'stufe', 'sr_status', 'sr_aktenzeichen',
                                   'sr_anmeldedatum', 'sr_erteilungsdatum', 'sr_inhaber')}
    fund = {k for k, f in fundstellen.items() if not f.get('nachgetragen')}
    storniert = False
    liste = []
    for g_schluessel, g in vorgaenge:
        v = g['vorgang']
        if _gnr(g_schluessel) > bis:
            continue
        if v['feld'] == 'storniert':
            storniert = True
        if v['gueltig_ab'] is None or v['gueltig_ab'] <= angaben_zum:
            liste.append((v['gueltig_ab'] or '', _gnr(g_schluessel), v))
    for _, _, v in sorted(liste, key=lambda x: (x[0], x[1])):
        if v['feld'] == 'lizenz':
            s['lizenz'], s['lizenz_text'] = v['wert'], v['wert_text']
        elif v['feld'] in s:
            s[v['feld']] = v['wert']
        elif v['feld'] == 'fundstelle_hinzu':
            fund.add(v['fundstelle'])
        elif v['feld'] == 'fundstelle_zurueck':
            fund.discard(v['fundstelle'])
    s['storniert'] = storniert
    s['fundstellen'] = fundstellen_text(fund)
    return s


def fundstellen_text(schluessel):
    return ', '.join(sorted(schluessel, key=lambda k: (k.rsplit('/F', 1)[0], int(k.rsplit('/F', 1)[1]))))


def verknuepfung_zustand(g_schluessel, widerrufe, storno_bis_glied, bis):
    """Zustand einer Verknuepfung zur Kettenposition bis: widerrufen (Widerruf bis bis), ergebnis_storniert (Storno-
    Vorgang des Ergebnisses bis bis) oder aktiv."""
    if any(_gnr(w) <= bis for w in widerrufe.get(g_schluessel, ())):
        return 'widerrufen'
    if storno_bis_glied is not None and storno_bis_glied <= bis:
        return 'ergebnis_storniert'
    return 'aktiv'


def nachweis_stufe(nachweis, stufen):
    """Stufe laut Anker: letzter Stufen-Vorgang (nach laufender Nummer), sonst die Stufe beim Hochladen."""
    return max(stufen, key=lambda v: v['nr'])['stufe'] if stufen else nachweis['stufe_anfang']


def summen(zeilen):
    """zeilen: [{'gruppe', 'minuten', 'herkunft', 'erfassungsart', 'wert', 'klasse'}]. „gesamt“ und die
    Erfassungsarten nur eigene Arbeit (eigen + KI-unterstuetzt); Dritte getrennt; unbekannter Umfang zaehlt nie als 0,
    sondern als Anzahl Eintragsgruppen; Abstand-Klassen ueber die eigene Arbeitszeit."""
    s = {f: 0 for f in SUMMEN_FELDER}
    unbekannt = set()
    for z in zeilen:
        if z['minuten'] is None:
            unbekannt.add(z['gruppe'])
            continue
        s[z['herkunft']] += z['minuten']
        if z['herkunft'] != 'dritter':
            s['gesamt'] += z['minuten']
            s[z['erfassungsart']] += z['minuten']
            s[z['klasse']] += z['minuten']
        s['wert_cent'] += z['wert'] or 0
    s['unbekannt_eintraege'] = len(unbekannt)
    return s


# ==============================================================================================================
# Pruefung
# ==============================================================================================================

class Bericht:
    def __init__(self):
        self.abschnitte = {1: [], 2: [], 3: []}

    def fehler(self, nr, text):
        self.abschnitte[nr].append(('FEHLER', text))

    def ok(self, nr, text):
        self.abschnitte[nr].append(('ok', text))

    def hinweis(self, nr, text):
        self.abschnitte[nr].append(('Hinweis', text))

    def hat_fehler(self, nr=None):
        nrn = [nr] if nr else (1, 2, 3)
        return any(a == 'FEHLER' for n in nrn for a, _ in self.abschnitte[n])


def _sha_datei(pfad):
    h = hashlib.sha256()
    with open(pfad, 'rb') as f:
        for stueck in iter(lambda: f.read(1 << 16), b''):
            h.update(stueck)
    return h.hexdigest()


def _alle_dateien(ordner):
    erg = []
    for wurzel_, _, dateien in os.walk(ordner):
        for d in dateien:
            erg.append(os.path.relpath(os.path.join(wurzel_, d), ordner).replace(os.sep, '/'))
    return sorted(erg)


def manifest_pruefen(ordner, b, manifest_soll=None):
    pfad = os.path.join(ordner, MANIFEST)
    if not os.path.exists(pfad):
        b.fehler(1, f'{MANIFEST} fehlt.')
        return
    sha_manifest = _sha_datei(pfad)
    eintraege = {}
    with open(pfad, encoding='utf-8') as f:
        for nr, zeile in enumerate(f, 1):
            zeile = zeile.rstrip('\n')
            m = re.fullmatch(r'([0-9a-f]{64})  (\S.*)', zeile)
            if not m:
                b.fehler(1, f'{MANIFEST} Zeile {nr} ist nicht lesbar.')
                continue
            if m.group(2) in eintraege:
                b.fehler(1, f'{MANIFEST}: {m.group(2)} steht zweimal.')
            eintraege[m.group(2)] = m.group(1)
    vorhanden = set(_alle_dateien(ordner)) - {MANIFEST}
    for name, soll in sorted(eintraege.items()):
        if '..' in name.split('/') or name.startswith('/'):
            b.fehler(1, f'{MANIFEST}: unzulässiger Pfad {name}.')
            continue
        if name not in vorhanden:
            b.fehler(1, f'{name} fehlt (steht im Manifest).')
        elif _sha_datei(os.path.join(ordner, name)) != soll:
            b.fehler(1, f'{name} passt nicht zu seiner Zeile im Manifest – verändert.')
    for name in sorted(vorhanden - set(eintraege)):
        b.hinweis(1, f'{name} steht nicht im Manifest und gehört nicht zur Mappe (nicht geprüft).')
    if not b.hat_fehler(1):
        b.ok(1, f'{len(eintraege)} Dateien passen zu {MANIFEST}.')
    b.hinweis(1, f'SHA-256 von {MANIFEST}: {sha_manifest}')
    if manifest_soll:
        if manifest_soll.lower() == sha_manifest:
            b.ok(1, 'Das Manifest stimmt mit dem getrennt erhaltenen Wert überein.')
        else:
            b.fehler(1, 'Das Manifest stimmt NICHT mit dem getrennt erhaltenen Wert überein.')
    b.hinweis(1, 'Ein Manifest kann jeder neu berechnen: Wer Dateien ändert und das Manifest neu erzeugt, besteht '
                 'diese Prüfung ebenfalls. Sie zeigt nur, dass die Mappe seit dem Erstellen des Manifests unverändert '
                 'ist.')


def _csv_lesen(ordner, datei, b):
    pfad = os.path.join(ordner, datei)
    if not os.path.exists(pfad):
        b.fehler(2, f'{datei} fehlt.')
        return None
    with open(pfad, encoding='utf-8-sig', newline='') as f:
        zeilen = list(csv.reader(f, delimiter=';'))
    if not zeilen or zeilen[0] != kopf(datei):
        b.fehler(2, f'{datei}: Spaltenköpfe entsprechen nicht dem Mappenformat {FORMAT}.')
        return None
    return [dict(zip(zeilen[0], z, strict=False)) for z in zeilen[1:] if any(z)]


def baum_laden(ordner, b):
    try:
        with open(os.path.join(ordner, BAUM), encoding='utf-8') as f:
            baum = json.load(f)
    except (OSError, ValueError) as fehler:
        b.fehler(2, f'{BAUM} nicht lesbar ({type(fehler).__name__}).')
        return None
    if baum.get('format') != FORMAT or baum.get('verfahren') != VERFAHREN:
        b.fehler(2, f'{BAUM}: unbekanntes Format/Verfahren – dieses Prüfprogramm kennt Format {FORMAT}, Verfahren '
                    f'{VERFAHREN}.')
        return None
    return baum


def blaetter_pruefen(baum, b):
    """Jedes offengelegte Blatt: neu berechnen, ueber seinen Pfad zur Wurzel des Ankers. {(art, schluessel): inhalt}"""
    a = baum.get('anker') or {}
    w, n = a.get('wurzel'), a.get('blatt_anzahl')
    if not (isinstance(w, str) and re.fullmatch(r'[0-9a-f]{64}', w) and isinstance(n, int) and n > 0):
        b.fehler(2, f'{BAUM}: Wurzel oder Blattzahl des Ankers fehlt.')
        return {}
    erg, positionen, falsch = {}, set(), 0
    for x in baum.get('blaetter') or []:
        try:
            neu = blatt(x['salz'], x['art'], x['schluessel'], x['inhalt'])
            ok = wurzel_aus_pfad(neu, x['position'], n, x['pfad']) == w
        except (KeyError, TypeError, ValueError):
            neu, ok = None, False
        if not ok:
            falsch += 1
            b.fehler(2, f'Baustein {x.get("art")} {x.get("schluessel")}: ergibt über seinen Pfad NICHT die '
                        'Mappen-Wurzel – Inhalt, Salz, Position oder Pfad verändert.')
            continue
        k = (x['art'], x['schluessel'])
        if k in erg or x['position'] in positionen:
            b.fehler(2, f'Baustein {x["art"]} {x["schluessel"]} doppelt.')
        erg[k] = x['inhalt']
        positionen.add(x['position'])
    if erg and not falsch:
        b.ok(2, f'Kryptografisch bestätigt: {len(erg)} offengelegte Bausteine ergeben über ihren Pfad die '
                f'Mappen-Wurzel des Ankers vom {a.get("datum")} ({n} Bausteine).')
    return erg


class _Abgleich:
    """Vergleicht die CSV-Dateien mit den offengelegten Bausteinen."""

    def __init__(self, ordner, baum, blaetter, b):
        self.ordner, self.baum, self.bl, self.b = ordner, baum, blaetter, b
        self.geprueft = self.teilweise = self.nicht = 0
        self.daten = {}

    def _blatt(self, art, schluessel):
        return self.bl.get((art, schluessel))

    def _art(self, art):
        return {k: v for (a, k), v in self.bl.items() if a == art}

    def datei(self, datei, ableiten=None):
        art, spalten = SPALTEN[datei]
        zeilen = _csv_lesen(self.ordner, datei, self.b)
        if zeilen is None:
            return []
        self.daten[datei] = zeilen
        schluessel_titel = spalten[0][0]
        gesehen = set()
        for z in zeilen:
            k = z.get(schluessel_titel, '')
            status = z.get(NACHWEIS_SPALTE, '')
            voll = status == VOLL
            teil = status.startswith(TEIL)
            if not voll and not teil and not status.startswith(NICHT):
                self.b.fehler(2, f'{datei} {k}: Spalte „{NACHWEIS_SPALTE}“ unbekannt.')
            inhalt = self._blatt(art, k)
            gesehen.add(k)
            if inhalt is None and (voll or teil):
                self.b.fehler(2, f'{datei} {k}: als bestätigt ausgewiesen, aber kein offengelegter Baustein.')
            abgeleitet = ableiten(z, inhalt) if ableiten else {}
            for titel, herkunft, feld in spalten[1:]:
                if herkunft == 'blatt' and inhalt is not None:
                    self._vergleich(datei, k, titel, z.get(titel), _feld(inhalt, feld))
                elif herkunft == 'abgeleitet':
                    if feld in abgeleitet and abgeleitet[feld] is not _UNBEKANNT:
                        self._vergleich(datei, k, titel, z.get(titel), abgeleitet[feld])
                    elif voll:
                        self.b.fehler(2, f'{datei} {k}: „{titel}“ lässt sich aus den offengelegten Bausteinen nicht '
                                         'nachrechnen, obwohl die Zeile als bestätigt (alles nachgerechnet) '
                                         'ausgewiesen ist.')
            if inhalt is None:
                self.nicht += 1
            elif voll:
                self.geprueft += 1
            else:
                self.teilweise += 1
        for (a, k), inhalt in self.bl.items():
            if a == art and k not in gesehen and ZEILE_JE_BLATT[datei](inhalt):
                self.b.fehler(2, f'Baustein {art} {k} ist offengelegt, fehlt aber in {datei}.')
        return zeilen

    def _vergleich(self, datei, k, titel, ist, soll):
        if ist is None:
            self.b.fehler(2, f'{datei} {k}: Spalte „{titel}“ fehlt.')
        elif ist != geschrieben(zelle(soll)):
            self.b.fehler(2, f'{datei} {k}: „{titel}“ weicht vom nachgewiesenen Baustein ab (Datei: {ist[:60]!r}, '
                             f'nachgewiesen: {zelle(soll)[:60]!r}).')


_UNBEKANNT = object()
# Welche offengelegten Bausteine eine eigene Zeile haben muessen (Vorgaenge, Widerrufe, Stufen-Vorgaenge und
# Rueckfrage-Begruendungen gehen nur in Ableitungen ein)
ZEILE_JE_BLATT = {
    'eintraege.csv': lambda i: True, 'nachweise_pruefsummen.csv': lambda i: True, 'fundstellen.csv': lambda i: True,
    'jahresstaende.csv': lambda i: True, 'bewertung.csv': lambda i: True, 'saetze.csv': lambda i: True,
    'ergebnisse.csv': lambda i: i.get('ereignis') == 'ergebnis',
    'verknuepfungen.csv': lambda i: i.get('ereignis') == 'verknuepfung',
}


def _int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def inhalt_pruefen(ordner, baum, blaetter, b):
    ab = _Abgleich(ordner, baum, blaetter, b)
    bws = ab._art('bewertung')
    saetze = ab._art('stundensatz')
    glieder = ab._art('glied')
    fund = ab._art('fundstelle')
    stufen = ab._art('stufe')

    # Bewertungsversionen und Saetze: jeder Satz einer offengelegten Bewertungsversion muss als Satzversion
    # offengelegt sein und dieselben Werte tragen
    for bk, bw in bws.items():
        for s in bw.get('saetze') or []:
            sv = saetze.get(s.get('satz'))
            if sv is None:
                b.fehler(2, f'{bk}: Satzversion {s.get("satz")} ist nicht offengelegt.')
            elif (sv.get('taetigkeitsart'), sv.get('gueltig_ab'), sv.get('cent_pro_stunde')) != (
                    s.get('taetigkeitsart'), s.get('gueltig_ab'), s.get('cent_pro_stunde')):
                b.fehler(2, f'{bk}: Satz {s.get("satz")} weicht von seiner Satzversion ab.')
    ab.datei('bewertung.csv')
    ab.datei('saetze.csv')
    ab.datei('jahresstaende.csv')

    # Ergebnisse: Anfangswerte + Vorgaenge (beide als Glieder der Ergebnis-Kette)
    vorgaenge, storno_glied, widerrufe = {}, {}, {}
    for gk, g in sorted(glieder.items(), key=lambda x: _gnr(x[0])):
        if g.get('ereignis') == 'vorgang':
            v = g['vorgang']
            vorgaenge.setdefault(v['ergebnis'], []).append((gk, g))
            if v['feld'] == 'storniert':
                storno_glied.setdefault(v['ergebnis'], _gnr(gk))
        elif g.get('ereignis') == 'widerruf':
            widerrufe.setdefault(g['widerruf']['verknuepfung'], []).append(gk)

    def ergebnis(z, inhalt):
        if inhalt is None or inhalt.get('ereignis') != 'ergebnis':
            return {}
        e = inhalt['ergebnis']
        bis = _int(z.get('Ergebnis-Kette bis'))
        if bis is None or not z.get('Angaben zum'):
            return {}
        eigene = {k: f for k, f in fund.items() if f.get('ergebnis') == e['nummer']}
        return ergebnis_angaben(e, vorgaenge.get(e['nummer'], []), eigene, z['Angaben zum'], bis)
    ab.datei('ergebnisse.csv', ergebnis)
    ab.datei('fundstellen.csv')

    def verknuepfung(z, inhalt):
        if inhalt is None or inhalt.get('ereignis') != 'verknuepfung':
            return {}
        bis = _int(z.get('Ergebnis-Kette bis'))
        if bis is None:
            return {}
        return {'zustand': verknuepfung_zustand(z['Glied'], widerrufe,
                                                storno_glied.get(inhalt['verknuepfung']['ergebnis']), bis)}
    verkn = ab.datei('verknuepfungen.csv', verknuepfung)
    aktiv = {}
    for z in verkn:
        if z.get('Zustand') == 'aktiv':
            aktiv.setdefault((z.get('Grundlage'), z.get('Eintrag')), []).append(z.get('Ergebnis'))

    rueckfragen = ab._art('rueckfrage')
    # laut baum.json vorhandene, aber nicht offengelegte Bausteine: eine Zeile, die von ihnen abhaengt, kann nicht
    # „vollstaendig“ sein (das Fehlen eines Bausteins selbst beweist ein Hash-Baum nicht -- siehe Pruefanleitung)
    verborgen = {(x.get('art'), x.get('schluessel')) for x in baum.get('nicht_offengelegt') or []
                 if isinstance(x, dict)}

    def eintrag(z, inhalt):
        if inhalt is None:
            return {}
        teil = inhalt.get('teil') or {}
        d = {'gruppe': teil.get('teil_von') or inhalt['nummer'],
             'verknuepft': ', '.join(sorted(aktiv.get((z.get('Grundlage'), inhalt['nummer']), [])))}
        try:
            d['abstand'] = abstand_tage(inhalt['bis'], inhalt['festgeschrieben_am'])
            d['klasse'] = tage_klasse(d['abstand'])
        except (TypeError, ValueError, KeyError):
            pass
        r = rueckfragen.get(inhalt['nummer'] + '/R')
        d['begruendungen'] = r['begruendungen'] if r is not None else (_UNBEKANNT if z.get(
            'Begründungen zu Rückfragen') or ('rueckfrage', inhalt['nummer'] + '/R') in verborgen else None)
        bw_k = z.get('BW') or ''
        if not bw_k:
            d['satz'], d['wert'] = None, None
        elif bw_k in bws:
            d['wert'], d['satz'] = wert_und_satz(inhalt, bws[bw_k])
        return d
    eintraege = ab.datei('eintraege.csv', eintrag)

    # Nachweise: Stufe laut Anker aus den Stufen-Vorgaengen, Datei gegen das Blatt
    je_nachweis = {}
    for v in stufen.values():
        je_nachweis.setdefault(v['nachweis'], []).append(v)

    def nachweis(z, inhalt):
        if inhalt is None:
            return {}
        if any(a == 'stufe' and k.startswith(z['Nachweis'] + '/S') for a, k in verborgen):
            return {'stufe': _UNBEKANNT}             # ein Stufen-Vorgang ist zurueckgehalten
        return {'stufe': nachweis_stufe(inhalt, je_nachweis.get(z['Nachweis'], []))}
    nachweise = ab.datei('nachweise_pruefsummen.csv', nachweis)

    # Dateien in nachweise/ und fundstellen/: jede gehoert zu genau einer Zeile, SHA-256 = Baustein
    beigelegt, nicht_nachweisbar = set(), 0
    for datei, zeilen, art in (('nachweise_pruefsummen.csv', nachweise, 'nachweis'),
                               ('fundstellen.csv', ab.daten.get('fundstellen.csv', []), 'fundstelle')):
        for z in zeilen:
            name = z.get('Datei in der Mappe') or ''
            if not name:
                continue
            k = z[SPALTEN[datei][1][0][0]]
            inhalt = blaetter.get((art, k))
            pfad = os.path.join(ordner, *name.split('/'))
            if not name.startswith(('nachweise/', 'fundstellen/')) or '..' in name or not os.path.isfile(pfad):
                b.fehler(2, f'{datei} {k}: Datei {name} fehlt.')
                continue
            beigelegt.add(name)
            ist = _sha_datei(pfad)
            if ist != z.get('SHA-256'):
                b.fehler(2, f'{name}: Inhalt passt nicht zur SHA-256 in {datei} ({k}).')
            elif inhalt is None:
                nicht_nachweisbar += 1                    # Zeile ist als nicht nachweisbar gekennzeichnet
            elif ist != inhalt.get('sha256'):
                b.fehler(2, f'{name}: Inhalt passt nicht zum nachgewiesenen Baustein {k} (SHA-256).')
    for name in _alle_dateien(ordner):
        if name.startswith(('nachweise/', 'fundstellen/')) and name not in beigelegt:
            b.fehler(2, f'{name} gehört zu keiner Zeile der Mappe.')
    if beigelegt and not b.hat_fehler(2):
        b.ok(2, f'{len(beigelegt) - nicht_nachweisbar} beigelegte Datei(en) passen zu ihren nachgewiesenen '
                'Bausteinen (SHA-256).')
    if nicht_nachweisbar:
        b.hinweis(2, f'{nicht_nachweisbar} beigelegte Datei(en) passen zu ihrer CSV-Zeile, ihr Baustein ist aber '
                     'nicht offengelegt (nicht über die Mappen-Wurzel nachweisbar).')

    _summen_pruefen(ordner, eintraege, b)
    if not b.hat_fehler(2):
        b.ok(2, f'Rechnerisch geprüft – CSV-Zeilen mit den offengelegten Bausteinen abgeglichen: {ab.geprueft} '
                f'bestätigt (Baustein + nachgerechnete Angaben), {ab.teilweise} teilweise bestätigt, {ab.nicht} nicht '
                'bestätigt (Grund in der Spalte „Nachweis über die Mappen-Wurzel“).')
    b.hinweis(2, 'Nicht maschinell geprüft: bericht.pdf, lies_mich.txt, pruefanleitung.txt, inhaltsuebersicht.csv, '
                 'platzhalter.csv, anker.csv sowie alle Spalten, die als Anzeige-, Auswahl- oder '
                 'Zusammenstellungsangabe gekennzeichnet sind (z. B. Personen- und Bereichsnamen).')
    b.hinweis(2, 'Vollständigkeit der Auswahl: NICHT nachweisbar. ' + AUSSAGEKRAFT[2])


def _summen_pruefen(ordner, eintraege, b):
    pfad = os.path.join(ordner, 'summen.csv')
    if not os.path.exists(pfad):
        b.fehler(2, 'summen.csv fehlt.')
        return
    with open(pfad, encoding='utf-8-sig', newline='') as f:
        zeilen = list(csv.reader(f, delimiter=';'))
    if not zeilen or tuple(zeilen[0]) != SUMMEN_SPALTEN:
        b.fehler(2, 'summen.csv: Spaltenköpfe entsprechen nicht dem Mappenformat.')
        return
    je = {}
    for z in eintraege:
        try:
            je.setdefault(z['Grundlage'], []).append({
                'gruppe': z['Gehört zu'], 'minuten': _int(z['Minuten']) if z['Minuten'] else None,
                'herkunft': z['Herkunft'], 'erfassungsart': z['Erfassungsart'], 'wert': _int(z['Kalk. Wert (Cent)']),
                'klasse': z['Abstand-Klasse'], 'bw': z['BW']})
        except KeyError:
            b.fehler(2, 'eintraege.csv: Spalten für die Summen fehlen.')
            return
    geprueft, nicht = 0, 0
    gesamt_soll = {f: 0 for f in SUMMEN_FELDER}
    for z in zeilen[1:]:
        if not any(z):
            continue
        d = dict(zip(SUMMEN_SPALTEN, z, strict=False))
        if d['Summen-Modus'] != 'gefiltert':
            nicht += 1
            continue
        if d['Zeile'] == GESAMTSUMME:
            soll = gesamt_soll
        else:
            soll = summen(je.get(d['Grundlage'], []))
            if d['Zeile'] == 'Jahresstand':
                for f in SUMMEN_FELDER:
                    gesamt_soll[f] += soll[f]
        for f, titel in zip(SUMMEN_FELDER, SUMMEN_SPALTEN[3:], strict=True):
            erwartet = str(soll[f])
            if f == 'wert_cent' and d['Zeile'] != GESAMTSUMME:
                quelle = je.get(d['Grundlage'], [])
                if not any(z['bw'] for z in quelle):
                    # Teil ohne Bewertungsversion: Wert leer (ohne enthaltene Zeilen nicht entscheidbar: leer oder 0)
                    if d[titel] == '' or (not quelle and d[titel] == '0'):
                        continue
                    erwartet = ''
            if d[titel] != erwartet:
                b.fehler(2, f'summen.csv {d["Zeile"]} {d["Grundlage"]}: {titel} = {d[titel]!r}, aus den Einträgen '
                            f'nachgerechnet {erwartet!r}.')
        geprueft += 1
    if geprueft and not b.hat_fehler(2):
        b.ok(2, f'{geprueft} Summenzeile(n) aus den Einträgen nachgerechnet (gefilterte Summen).')
    if nicht:
        b.hinweis(2, f'{nicht} Summenzeile(n) mit vollständigen Stand-Summen: aus der Mappe nicht nachrechenbar (sie '
                     'umfassen nicht enthaltene Einträge).')


# ==============================================================================================================
# Ankerkopie
# ==============================================================================================================

def _anker_aus_json(obj, erg):
    if isinstance(obj, dict):
        if ('datum' in obj and isinstance(obj.get('wurzel'), str)
                and re.fullmatch(r'[0-9a-f]{64}', obj['wurzel'])):
            erg.append(obj)
        for v in obj.values():
            _anker_aus_json(v, erg)
    elif isinstance(obj, list):
        for v in obj:
            _anker_aus_json(v, erg)


def anker_lesen(pfad):
    """Alle Anker mit Mappen-Wurzel aus einer Kopie: JSON, JSON-Zeilen (MCC-Ablage) oder Text der Wochenmail."""
    with open(pfad, encoding='utf-8-sig') as f:
        text = f.read()
    erg = []
    try:
        _anker_aus_json(json.loads(text), erg)
    except ValueError:
        for zeile in text.splitlines():
            try:
                _anker_aus_json(json.loads(zeile), erg)
            except ValueError:
                pass
    if not erg:                                           # Text der Wochenmail
        stand = None
        for zeile in text.splitlines():
            m = re.search(r'Eigenleistung \(kalkulatorisch\), Stand (\d\d)\.(\d\d)\.(\d{4})', zeile)
            if m:
                stand = f'{m.group(3)}-{m.group(2)}-{m.group(1)}'
                continue
            m = re.search(r'Mappen-Wurzel \(Verfahren (\d+), (\d+) Bausteine\): ([0-9a-f]{64})', zeile)
            if m and stand:
                erg.append({'datum': stand, 'wurzel_verfahren': int(m.group(1)), 'blatt_anzahl': int(m.group(2)),
                            'wurzel': m.group(3)})
    return erg


def anker_pruefen(baum, b, wurzel_=None, blattzahl=None, kopie=None):
    a = baum.get('anker') or {}
    if wurzel_ is None and kopie is None:
        b.hinweis(3, 'NICHT GEPRÜFT – keine unabhängige Ankerkopie angegeben (--anker DATEI oder --wurzel HEX). '
                     'Ohne sie ist nur die innere Stimmigkeit der Mappe gezeigt; das gilt nie als bestanden.')
        return None
    if wurzel_ is not None:
        if wurzel_.lower() != a.get('wurzel'):
            b.fehler(3, 'Die angegebene Wurzel stimmt NICHT mit der Mappen-Wurzel dieser Mappe überein.')
        elif blattzahl is not None and blattzahl != a.get('blatt_anzahl'):
            b.fehler(3, 'Die angegebene Blattzahl stimmt NICHT mit dem Anker dieser Mappe überein.')
        else:
            b.ok(3, f'Die unabhängig erhaltene Wurzel stimmt mit der Mappen-Wurzel überein (Anker vom '
                    f'{a.get("datum")}).')
    if kopie is not None:
        try:
            liste = anker_lesen(kopie)
        except (OSError, UnicodeDecodeError) as fehler:
            b.fehler(3, f'Ankerkopie nicht lesbar ({type(fehler).__name__}).')
            return False
        passend = [x for x in liste if x.get('datum') == a.get('datum')]
        if not passend:
            b.fehler(3, f'Die Ankerkopie enthält keinen Anker mit Mappen-Wurzel vom {a.get("datum")}.')
            return False
        for x in passend:
            if x.get('wurzel') != a.get('wurzel') or x.get('blatt_anzahl') != a.get('blatt_anzahl'):
                b.fehler(3, f'Anker vom {a.get("datum")}: Mappen-Wurzel oder Blattzahl der Kopie weicht ab.')
                return False
            abweichend = [f for f in ('wurzel', 'blatt_anzahl', 'wurzel_verfahren', 'eintrag_nr',
                                      'eintrag_pruefsumme', 'ergebnis_nr', 'ergebnis_pruefsumme', 'bw_nr',
                                      'bw_pruefsumme', 'stand_nr', 'stand_pruefsumme', 'nachweis_bis',
                                      'nachweis_liste', 'stufe_bis', 'stufe_liste')
                          if f in x and f in a and x[f] != a[f]]
            if abweichend:
                b.fehler(3, f'Anker vom {a.get("datum")}: Kopie weicht ab bei {", ".join(abweichend)}.')
                return False
        b.ok(3, f'Die Mappen-Wurzel stimmt mit der unabhängigen Ankerkopie überein (Anker vom {a.get("datum")}, '
                f'{a.get("blatt_anzahl")} Bausteine).')
    return not b.hat_fehler(3)


# ==============================================================================================================
# Ein Blatt Schritt fuer Schritt
# ==============================================================================================================

def blatt_erklaeren(baum, schluessel):
    x = next((x for x in baum.get('blaetter') or [] if x.get('schluessel') == schluessel), None)
    if x is None:
        return f'Kein offengelegter Baustein „{schluessel}“ in {BAUM}.'
    roh = blatt_bytes(x['art'], x['schluessel'], x['inhalt'])
    b_hex = blatt(x['salz'], x['art'], x['schluessel'], x['inhalt'])
    zeilen = [f'Baustein {x["art"]} {schluessel}, Position {x["position"]} von {baum["anker"]["blatt_anzahl"]}',
              f'1. Blattinhalt kanonisch (UTF-8, {len(roh)} Byte):', '   ' + roh.decode('utf-8'),
              f'2. Salz: {x["salz"]}',
              f'3. Blatt = SHA-256(00 ‖ Salz ‖ Blattinhalt) = {b_hex}']
    r, fn, sn = b_hex, x['position'], baum['anker']['blatt_anzahl'] - 1
    for i, p in enumerate(x['pfad'], 4):
        if fn % 2 == 1 or fn == sn:
            r_neu = knoten(p, r)
            zeilen.append(f'{i}. Knoten = SHA-256(01 ‖ {p[:16]}… ‖ {r[:16]}…) = {r_neu}')
            if fn % 2 == 0:
                while fn % 2 == 0 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            r_neu = knoten(r, p)
            zeilen.append(f'{i}. Knoten = SHA-256(01 ‖ {r[:16]}… ‖ {p[:16]}…) = {r_neu}')
        r = r_neu
        fn >>= 1
        sn >>= 1
    zeilen.append(f'Ergebnis {r} – Mappen-Wurzel des Ankers {baum["anker"]["wurzel"]}: '
                  + ('gleich.' if r == baum['anker']['wurzel'] else 'VERSCHIEDEN.'))
    return '\n'.join(zeilen)


# ==============================================================================================================
# Aufruf
# ==============================================================================================================

TITEL = {1: '1. Manifestprüfung (interne Datenintegrität der Mappe)',
         2: '2. Inhalt ↔ Mappen-Wurzel (kryptografischer Nachweis der offengelegten Inhalte)',
         3: '3. Mappen-Wurzel ↔ unabhängige Ankerkopie'}


def pruefen(ordner, wurzel_=None, blattzahl=None, kopie=None, manifest_soll=None):
    """(Bericht, Exit-Code)."""
    b = Bericht()
    manifest_pruefen(ordner, b, manifest_soll)
    baum = baum_laden(ordner, b)
    if baum is not None:
        blaetter = blaetter_pruefen(baum, b)
        inhalt_pruefen(ordner, baum, blaetter, b)
        anker_pruefen(baum, b, wurzel_, blattzahl, kopie)
    if b.hat_fehler():
        return b, 1
    return b, (0 if any(a == 'ok' for a, _ in b.abschnitte[3]) else 2)


def ausgabe(b, code):
    zeilen = ['Prüfung der Nachweismappe (Prüfprogramm Format 1, Verfahren 1)', '']
    for nr in (1, 2, 3):
        zeilen.append(TITEL[nr])
        for art, text in b.abschnitte[nr]:
            zeilen.append(f'  [{art}] {text}')
        zeilen.append('')
    zeilen.append('GESAMT: ' + {0: 'alle drei durchgeführten Prüfungen bestanden (Exit-Code 0).',
                                2: 'Prüfungen 1 und 2 bestanden; Prüfung 3 (unabhängiger Anker) NICHT GEPRÜFT '
                                   '(Exit-Code 2).',
                                1: 'FEHLER gefunden – siehe oben (Exit-Code 1).'}[code])
    if code != 1:
        zeilen.append(AUSSAGEKRAFT[3])
    zeilen.append('Was diese Prüfung nicht beweist (Beweiskraft), steht in pruefanleitung.txt, Teil 2.')
    return '\n'.join(zeilen)


def main(argv=None):
    p = argparse.ArgumentParser(description='Prüft eine Nachweismappe (Eigenleistung).')
    p.add_argument('--ordner', default=os.path.dirname(os.path.abspath(__file__)))
    p.add_argument('--anker', help='unabhängige Ankerkopie (Mail-Text, .jsonl der MCC-Ablage oder JSON)')
    p.add_argument('--wurzel', help='unabhängig erhaltene Mappen-Wurzel (64 Hex-Zeichen)')
    p.add_argument('--blattzahl', type=int, help='zur Wurzel gehörende Zahl der Bausteine')
    p.add_argument('--manifest', help='getrennt erhaltene SHA-256 von pruefsummen.sha256')
    p.add_argument('--blatt', help='einen offengelegten Baustein Schritt für Schritt nachrechnen')
    a = p.parse_args(argv)
    if a.blatt:
        b = Bericht()
        baum = baum_laden(a.ordner, b)
        print(blatt_erklaeren(baum, a.blatt) if baum else b.abschnitte[2][0][1])
        return 0 if baum else 1
    b, code = pruefen(a.ordner, a.wurzel, a.blattzahl, a.anker, a.manifest)
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except (OSError, ValueError):
            pass
    print(ausgabe(b, code))
    return code


if __name__ == '__main__':
    sys.exit(main())
