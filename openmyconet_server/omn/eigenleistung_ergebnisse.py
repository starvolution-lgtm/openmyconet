"""eigenleistung_ergebnisse.py -- Stufe EL2a (06.12.2026): Entwicklungsergebnisse, Versionen, Schutzrechte.

Spezifikation V2.2 (Kontrollzentrum 03_Website_Backend/Buchhaltung/Arbeitsleistung), Abschnitte 6, 16.4, 16.5, 16.8;
Umsetzungsplan EL2 (freigegeben 06.12.2026). Oberflaeche: omn/admin/eigenleistung_ergebnisse.py. Kurzfassung:
- Ein Ergebnis ist zuerst Entwurf, dann festgeschrieben: ER-JJJJ-NNNN, lueckenlos je Rechtstraeger und Jahr des
  Ergebnis-Datums, unveraenderbar (Trigger).
- Kern + ANFANGSWERTE (Lizenz, Stufe, Schutzrecht-Angaben, Fundstellen) stehen im Ergebnis. Spaetere Aenderungen nur
  als datierter Vorgang (el_ergebnis_vorgang: Feld, Wert, gueltig ab, Grund). Der Stand zu jedem Zeitpunkt wird aus
  Anfangswerten + Vorgaengen berechnet (stand()); nichts wird ueberschrieben.
- Eine eigene Ergebnis-Kette (el_ergebnis_kette) nimmt JEDES Ereignis auf: Festschreiben, Vorgang (auch Storno und
  nachgetragene Fundstelle), Verknuepfung und Widerruf (EL2b). Getrennt von Eintrags-, Bewertungs- und Buchungskette.
- Korrektur: Storno = Vorgang 'storniert' mit Grund; Berichtigung = neues Ergebnis (ersetzt_id), das Storno des alten
  entsteht beim Festschreiben in derselben Transaktion.
- Vorgaenger: hoechstens einer, festgeschrieben, gleicher Rechtstraeger -> Kreise unmoeglich; Verzweigungen erlaubt.
- Ergebnisse vor dem Projektbeginn sind erlaubt (Robby 06.12.2026), mit Hinweis.
- Nur Tatsachen: keine Fristenberechnung, keine rechtliche Bewertung von Schutzrechten oder Lizenzen.
Kalkulatorisch: nichts hier liest oder schreibt Finanztabellen (ausser der gemeinsamen Rechtstraeger-Sperre).
"""
import hashlib
import json
import os
import re
from collections import defaultdict
from datetime import date

from flask import current_app

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn.extensions import db
from omn.models import (ElErgebnis, ElErgebnisKette, ElErgebnisVorgang, ElFundstelle, ElVerknuepfung,
                        ElVerknuepfungWiderruf, Rechtstraeger)

TYPEN = (('hardware', 'Hardware-Revision'), ('firmware', 'Firmware-Version'),
         ('software', 'Software-/Plattform-Version'), ('dokumentation', 'Dokumentation'),
         ('datensatz', 'Datensatz/Auswertung'), ('publikation', 'Publikation'), ('schutzrecht', 'Schutzrecht'),
         ('sonstiges', 'Sonstiges'))
LIZENZEN = (('CERN-OHL-S-2.0', 'CERN-OHL-S-2.0 (Hardware, stark reziprok)'),
            ('CERN-OHL-W-2.0', 'CERN-OHL-W-2.0 (Hardware, schwach reziprok)'),
            ('CERN-OHL-P-2.0', 'CERN-OHL-P-2.0 (Hardware, permissiv)'),
            ('GPL-3.0-or-later', 'GPL-3.0-or-later'), ('AGPL-3.0-or-later', 'AGPL-3.0-or-later'),
            ('LGPL-3.0-or-later', 'LGPL-3.0-or-later'), ('MIT', 'MIT'), ('Apache-2.0', 'Apache-2.0'),
            ('CC-BY-4.0', 'CC BY 4.0'), ('CC-BY-SA-4.0', 'CC BY-SA 4.0'), ('CC0-1.0', 'CC0 1.0'),
            ('keine', 'keine offene Lizenz (alle Rechte vorbehalten)'), ('offen', 'noch nicht festgelegt'),
            ('andere', 'andere (bitte angeben)'))
SR_ARTEN = (('patent', 'Patent'), ('gebrauchsmuster', 'Gebrauchsmuster'), ('design', 'Design'), ('marke', 'Marke'))
AEMTER = (('dpma', 'DPMA'), ('epa', 'EPA'), ('euipo', 'EUIPO'), ('wipo', 'WIPO'), ('anderes', 'anderes Amt'))
SR_STATUS = (('vorbereitung', 'in Vorbereitung'), ('angemeldet', 'angemeldet'),
             ('offengelegt', 'offengelegt/veröffentlicht'), ('erteilt', 'erteilt/eingetragen'),
             ('zurueckgenommen', 'zurückgenommen'), ('zurueckgewiesen', 'zurückgewiesen'), ('erloschen', 'erloschen'))
SR_MIT_ANMELDUNG = ('angemeldet', 'offengelegt', 'erteilt', 'zurueckgenommen', 'zurueckgewiesen', 'erloschen')
FUNDSTELLEN = (('commit', 'Git-Commit'), ('tag', 'Git-Tag'), ('release', 'Release (Link)'), ('doi', 'DOI'),
               ('link', 'Link'), ('datei', 'Datei (hier gespeichert)'),
               ('datei_extern', 'Datei außerhalb (nur Name + SHA-256)'))
DATEI_ENDUNGEN = {**B.BELEG_ENDUNGEN, 'zip': 'application/zip'}
# Datierte Vorgaenge (16.5). Schutzrecht-Felder nur bei Typ 'schutzrecht'.
FELDER_TEXT = {'lizenz': 'Lizenz', 'stufe': 'Stufe', 'sr_status': 'Status', 'sr_aktenzeichen': 'Aktenzeichen',
               'sr_anmeldedatum': 'Anmeldedatum', 'sr_erteilungsdatum': 'Erteilungsdatum', 'sr_inhaber': 'Inhaber',
               'fundstelle_hinzu': 'Fundstelle nachgetragen', 'fundstelle_zurueck': 'Fundstelle zurückgezogen',
               'storniert': 'Storno'}
SR_FELDER = ('sr_status', 'sr_aktenzeichen', 'sr_anmeldedatum', 'sr_erteilungsdatum', 'sr_inhaber')
DATUMSFELDER = ('sr_anmeldedatum', 'sr_erteilungsdatum')
HINWEIS_RECHT = ('Nur Tatsachen: keine Fristenberechnung und keine rechtliche Bewertung von Schutzrechten oder '
                 'Lizenzen – das ist Sache der Beratung.')
HINWEIS_AUFWAND = 'Zahlen je Ergebnis messen den Aufwand, nicht den Marktwert.'


class ErgebnisFehler(EL.ElFehler):
    pass


def nummer(er):
    return f'ER-{er.jahr}-{er.nr:04d}' if er is not None and er.status == 'fest' and er.nr else '–'


def wahl_text(liste, wert):
    return EL.wahl_text(liste, wert)


def titel(er):
    return f'{er.bezeichnung}{" " + er.version if er.version else ""}'


def lizenz_text(lizenz, text=None):
    return text if lizenz == 'andere' and text else wahl_text(LIZENZEN, lizenz)


def amt_text(amt, text=None):
    return text if amt == 'anderes' and text else wahl_text(AEMTER, amt)


def _text(roh, laenge):
    return ' '.join((roh or '').split())[:laenge] or None


# --------------------------------------------------------------------------------------------------------------
# Lesen
# --------------------------------------------------------------------------------------------------------------

def ergebnisse(rt, status='', typ='', stufe=''):
    q = ElErgebnis.query.filter_by(rechtstraeger_id=rt.id)
    if status in ('entwurf', 'fest'):
        q = q.filter_by(status=status)
    if typ in dict(TYPEN):
        q = q.filter_by(typ=typ)
    erg = q.order_by(ElErgebnis.status.desc(), ElErgebnis.datum.desc(), ElErgebnis.id.desc()).all()
    if stufe in dict(EL.STUFEN):
        erg = [e for e in erg if stand(e)['stufe'] == stufe]
    return erg


def feste(rt):
    return (ElErgebnis.query.filter_by(rechtstraeger_id=rt.id, status='fest')
            .order_by(ElErgebnis.datum, ElErgebnis.id).all())


def fundstellen(er):
    return ElFundstelle.query.filter_by(ergebnis_id=er.id).order_by(ElFundstelle.id).all() if er.id else []


def vorgaenge(er):
    return (ElErgebnisVorgang.query.filter_by(ergebnis_id=er.id).order_by(ElErgebnisVorgang.id).all()
            if er.id else [])


def storno_vorgang(er):
    return ElErgebnisVorgang.query.filter_by(ergebnis_id=er.id, feld='storniert').first() if er.id else None


def ist_storniert(er):
    return storno_vorgang(er) is not None


def berichtigung_von(er):
    """Festgeschriebene Berichtigung dieses Ergebnisses (oder None)."""
    return ElErgebnis.query.filter_by(ersetzt_id=er.id, status='fest').first()


def berichtigung_entwurf(er):
    return ElErgebnis.query.filter_by(ersetzt_id=er.id, status='entwurf').first()


def nachfolger(er):
    return (ElErgebnis.query.filter_by(vorgaenger_id=er.id, status='fest')
            .order_by(ElErgebnis.datum, ElErgebnis.id).all())


def vorgaengerkette(er):
    """[Vorgaenger, dessen Vorgaenger, ...] -- bricht bei einem Kreis ab (der kann nur durch Manipulation entstehen)."""
    erg, gesehen = [], {er.id}
    v = db.session.get(ElErgebnis, er.vorgaenger_id) if er.vorgaenger_id else None
    while v is not None and v.id not in gesehen:
        erg.append(v)
        gesehen.add(v.id)
        v = db.session.get(ElErgebnis, v.vorgaenger_id) if v.vorgaenger_id else None
    return erg


def _vorgang_wert(v):
    if v.feld in DATUMSFELDER:
        return date.fromisoformat(v.wert) if v.wert else None
    return v.wert


def stand(er, stichtag=None, erfasst_bis=None, bis_glied=None, erfasst_vor=None):
    """Angaben eines Ergebnisses zu einem Zeitpunkt (16.5): Anfangswerte + Vorgaenge, geordnet nach „gueltig ab“, dann
    Anlage. stichtag (date): nur Vorgaenge, die bis dahin gelten. erfasst_bis (datetime, sekundengenau): nur Vorgaenge,
    die bis dahin erfasst waren (Stand „wie damals bekannt“). bis_glied (kette_nr): nur Vorgaenge bis zu diesem Glied
    der Ergebnis-Kette -- exakt, auch innerhalb derselben Sekunde (Grundlage der Jahresstaende in EL3).
    erfasst_vor (datetime, EXKLUSIV): nur Vorgaenge, die davor erfasst waren („Stand am“ = Grenze aus
    eigenleistung_verknuepfung.stichtag_grenze, Tagesende Europe/Berlin; EL2b).
    Ohne Angabe: heute bekannt + gueltig."""
    s = {'lizenz': er.lizenz, 'lizenz_text': er.lizenz_text, 'stufe': er.stufe,
         **{f: getattr(er, f) for f in SR_FELDER},
         'fundstellen': [f for f in fundstellen(er) if not f.nachgetragen], 'storniert': None}
    if er.status != 'fest':
        return s
    glied = ({g.vorgang_id: g.kette_nr for g in ElErgebnisKette.query.filter_by(ergebnis_id=er.id, ereignis='vorgang')}
             if bis_glied is not None else {})
    liste = [v for v in vorgaenge(er)
             if (stichtag is None or v.gueltig_ab <= stichtag)
             and (erfasst_bis is None or B._utc_text(v.am) <= B._utc_text(erfasst_bis))
             and (erfasst_vor is None or B._utc_text(v.am) < B._utc_text(erfasst_vor))
             and (bis_glied is None or glied.get(v.id, bis_glied + 1) <= bis_glied)]
    for v in sorted(liste, key=lambda v: (v.gueltig_ab, v.id)):
        if v.feld == 'lizenz':
            s['lizenz'], s['lizenz_text'] = v.wert, v.wert_text
        elif v.feld == 'stufe':
            s['stufe'] = v.wert
        elif v.feld in SR_FELDER:
            s[v.feld] = _vorgang_wert(v)
        elif v.feld == 'fundstelle_hinzu':
            s['fundstellen'].append(db.session.get(ElFundstelle, v.fundstelle_id))
        elif v.feld == 'fundstelle_zurueck':
            s['fundstellen'] = [f for f in s['fundstellen'] if f.id != v.fundstelle_id]
        elif v.feld == 'storniert':
            s['storniert'] = v
    return s


# --------------------------------------------------------------------------------------------------------------
# Pruefen (Entwurf + Stand)
# --------------------------------------------------------------------------------------------------------------

def _schutzrecht_pruefen(typ, sr_art, sr_amt, sr_amt_text, s):
    """Regeln fuer Schutzrecht-Angaben -- fuer den Entwurf (Anfangswerte) und fuer jeden Stand nach Vorgaengen."""
    if typ != 'schutzrecht':
        if sr_art or sr_amt or any(s.get(f) for f in SR_FELDER):
            raise ErgebnisFehler('Schutzrecht-Angaben gibt es nur bei der Art „Schutzrecht“.')
        return
    if sr_art not in dict(SR_ARTEN):
        raise ErgebnisFehler('Schutzrecht: bitte die Art wählen (Patent, Gebrauchsmuster, Design, Marke).')
    if sr_amt not in dict(AEMTER):
        raise ErgebnisFehler('Schutzrecht: bitte das Amt wählen.')
    if sr_amt == 'anderes' and not (sr_amt_text or '').strip():
        raise ErgebnisFehler('Schutzrecht: bitte das andere Amt angeben.')
    if s.get('sr_status') not in dict(SR_STATUS):
        raise ErgebnisFehler('Schutzrecht: bitte den Status wählen.')
    for feld in DATUMSFELDER:
        if s.get(feld) and s[feld] > EL.heute():
            raise ErgebnisFehler(f'Schutzrecht: {FELDER_TEXT[feld]} liegt in der Zukunft.')
    if s['sr_status'] in SR_MIT_ANMELDUNG and not s.get('sr_anmeldedatum'):
        raise ErgebnisFehler(f'Schutzrecht mit Status „{wahl_text(SR_STATUS, s["sr_status"])}“: bitte das '
                             'Anmeldedatum angeben.')
    if s['sr_status'] == 'erteilt' and not s.get('sr_erteilungsdatum'):
        raise ErgebnisFehler('Schutzrecht „erteilt/eingetragen“: bitte das Erteilungsdatum angeben.')
    if s.get('sr_erteilungsdatum') and s.get('sr_anmeldedatum') and s['sr_erteilungsdatum'] < s['sr_anmeldedatum']:
        raise ErgebnisFehler('Schutzrecht: das Erteilungsdatum liegt vor dem Anmeldedatum.')


def _lizenz_pruefen(lizenz, text):
    if lizenz not in dict(LIZENZEN):
        raise ErgebnisFehler('Bitte die Lizenz wählen (auch „noch nicht festgelegt“ ist möglich).')
    if lizenz == 'andere' and len((text or '').strip()) < 2:
        raise ErgebnisFehler('Lizenz „andere“: bitte angeben, welche.')
    if lizenz != 'andere' and text:
        raise ErgebnisFehler('Ein Lizenz-Freitext gibt es nur bei „andere“.')


def pruefen(er):
    """Prueft einen Entwurf. Wirft ErgebnisFehler mit lesbarem Text."""
    rt = db.session.get(Rechtstraeger, er.rechtstraeger_id)
    if er.typ not in dict(TYPEN):
        raise ErgebnisFehler('Bitte die Art des Ergebnisses wählen.')
    if len((er.bezeichnung or '').strip()) < 2:
        raise ErgebnisFehler('Bitte die Bezeichnung angeben (z. B. „BioComm Node“).')
    if er.datum is None:
        raise ErgebnisFehler('Bitte das Datum angeben (Freigabe, Veröffentlichung bzw. Anmeldung).')
    if er.datum > EL.heute():
        raise ErgebnisFehler('Das Datum liegt in der Zukunft – dokumentiert werden nur entstandene Ergebnisse.')
    _lizenz_pruefen(er.lizenz, er.lizenz_text)
    if er.stufe not in dict(EL.STUFEN):
        raise ErgebnisFehler('Bitte die Vertraulichkeitsstufe wählen.')
    _schutzrecht_pruefen(er.typ, er.sr_art, er.sr_amt, er.sr_amt_text, {f: getattr(er, f) for f in SR_FELDER})
    if er.vorgaenger_id is not None:
        v = db.session.get(ElErgebnis, er.vorgaenger_id)
        if v is None or v.rechtstraeger_id != rt.id or v.status != 'fest' or (er.id and v.id == er.id):
            raise ErgebnisFehler('Vorgänger: bitte ein festgeschriebenes Ergebnis desselben Rechtsträgers wählen.')
        if ist_storniert(v):
            b = berichtigung_von(v)
            raise ErgebnisFehler(f'Vorgänger {nummer(v)} ist storniert'
                                 + (f' – bitte die Berichtigung {nummer(b)} wählen.' if b else '.'))
    if er.ersetzt_id is not None and len((er.korrektur_grund or '').strip()) < 5:
        raise ErgebnisFehler('Bitte den Grund der Korrektur angeben (mindestens 5 Zeichen).')


def hinweise(er):
    """Hinweise ohne Sperre (Vorschau und Detailseite)."""
    erg = []
    rt = db.session.get(Rechtstraeger, er.rechtstraeger_id)
    beginn = EL.projektbeginn(rt)
    if beginn and er.datum and er.datum < beginn:
        erg.append(f'Das Ergebnis liegt vor dem Projektbeginn ({beginn:%d.%m.%Y}). Das ist erlaubt (z. B. als '
                   'Vorgänger); Einträge vor dem Projektbeginn gibt es aber nicht.')
    v = db.session.get(ElErgebnis, er.vorgaenger_id) if er.vorgaenger_id else None
    if v is not None:
        if v.typ != er.typ:
            erg.append(f'Der Vorgänger {nummer(v)} hat eine andere Art ({wahl_text(TYPEN, v.typ)}).')
        if er.datum and er.datum < v.datum:
            erg.append(f'Das Datum liegt vor dem Datum des Vorgängers {nummer(v)} ({v.datum:%d.%m.%Y}).')
    s = stand(er)
    if not s['fundstellen'] and not s['storniert']:
        erg.append('Noch keine Fundstelle (Commit, Tag, DOI, Datei …).')
    if er.typ == 'schutzrecht' and s['sr_status'] in SR_MIT_ANMELDUNG and not s['sr_aktenzeichen']:
        erg.append('Schutzrecht ohne Aktenzeichen.')
    return erg


# --------------------------------------------------------------------------------------------------------------
# Fundstellen
# --------------------------------------------------------------------------------------------------------------

def _datei_wurzel():
    return os.path.join(current_app.instance_path, 'eigenleistung')


def fundstelle_pfad_absolut(f):
    return os.path.join(_datei_wurzel(), f.pfad)


def _fundstelle_datei(er, datei):
    name = os.path.basename((datei.filename or '').replace('\\', '/'))[:255] or 'datei'
    endung = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    inhalt = datei.read(B.BELEG_MAX + 1)
    if len(inhalt) > B.BELEG_MAX:
        raise ErgebnisFehler(f'„{name}“ ist größer als 20 MB – bitte als „Datei außerhalb“ mit Name und SHA-256 '
                             'eintragen.')
    if not inhalt:
        raise ErgebnisFehler(f'„{name}“ ist leer.')
    # ZIP: lokaler Dateikopf, leeres Archiv (Ende-Kennung) bzw. geteiltes Archiv
    art = 'zip' if inhalt[:4] in (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08') else B._art_erkennen(inhalt[:16], endung)
    if art is None or endung not in DATEI_ENDUNGEN or DATEI_ENDUNGEN[endung] != DATEI_ENDUNGEN[art]:
        raise ErgebnisFehler(f'„{name}“: erlaubt sind PDF, JPG, PNG, WebP, HEIC und ZIP (z. B. Gerber-Paket).')
    sha = hashlib.sha256(inhalt).hexdigest()
    rt = db.session.get(Rechtstraeger, er.rechtstraeger_id)
    relativ = f'{rt.kurz}/ergebnisse/{sha}.{art}'
    ziel = os.path.join(_datei_wurzel(), relativ)
    if not os.path.exists(ziel):
        os.makedirs(os.path.dirname(ziel), exist_ok=True)
        tmp = ziel + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(inhalt)
        os.replace(tmp, ziel)
        os.chmod(ziel, 0o444)
    return dict(original_name=name, mime=DATEI_ENDUNGEN[art], groesse=len(inhalt), sha256=sha, pfad=relativ)


def fundstelle_lesen(er, art, wert='', beschreibung='', datei=None, name='', sha256=''):
    """Prueft die Angaben und liefert die Spalten einer neuen Fundstelle (ohne sie anzulegen)."""
    wert = (wert or '').strip()
    daten = {'art': art, 'beschreibung': _text(beschreibung, 300)}
    if art == 'commit':
        wert = wert.lower()
        if not re.fullmatch(r'[0-9a-f]{40}', wert):
            raise ErgebnisFehler('Git-Commit: bitte den vollständigen Hash (40 Zeichen 0–9/a–f) angeben.')
        daten['wert'] = wert
    elif art == 'tag':
        if not re.fullmatch(r'\S{1,100}', wert):
            raise ErgebnisFehler('Git-Tag: bitte den Namen ohne Leerzeichen angeben (z. B. v1.2.0).')
        daten['wert'] = wert
    elif art in ('release', 'link'):
        if not re.fullmatch(r'https?://\S{3,490}', wert):
            raise ErgebnisFehler('Bitte einen vollständigen Link angeben (https://…).')
        daten['wert'] = wert
    elif art == 'doi':
        wert = re.sub(r'^(https?://(dx\.)?doi\.org/|doi:\s*)', '', wert, flags=re.IGNORECASE)
        if not re.fullmatch(r'10\.\d{4,9}/\S{1,200}', wert):
            raise ErgebnisFehler('DOI: bitte in der Form 10.1234/abcd angeben.')
        daten['wert'] = wert
    elif art == 'datei':
        if datei is None:
            raise ErgebnisFehler('Bitte eine Datei auswählen.')
        daten.update(_fundstelle_datei(er, datei))
    elif art == 'datei_extern':
        name = os.path.basename((name or '').replace('\\', '/')).strip()[:255]
        sha256 = (sha256 or '').strip().lower()
        if len(name) < 2 or not re.fullmatch(r'[0-9a-f]{64}', sha256):
            raise ErgebnisFehler('Datei außerhalb: bitte Dateiname und SHA-256 (64 Zeichen 0–9/a–f) angeben.')
        daten.update(original_name=name, sha256=sha256)
    else:
        raise ErgebnisFehler('Bitte die Art der Fundstelle wählen.')
    for f in stand(er)['fundstellen']:
        if f.art == art and ((daten.get('wert') and f.wert == daten.get('wert'))
                             or (daten.get('sha256') and f.sha256 == daten.get('sha256'))):
            raise ErgebnisFehler('Diese Fundstelle ist beim Ergebnis schon eingetragen.')
    return daten


def fundstelle_entwurf(er, von, **angaben):
    """Fundstelle an einen Entwurf haengen (ohne Commit)."""
    if er.status != 'entwurf':
        raise ErgebnisFehler('Am festgeschriebenen Ergebnis bitte „Fundstelle nachtragen“ verwenden.')
    f = ElFundstelle(ergebnis_id=er.id, nachgetragen=False, angelegt_am=EL.jetzt(), angelegt_von=von,
                     **fundstelle_lesen(er, **angaben))
    db.session.add(f)
    db.session.flush()
    return f


def fundstelle_entfernen(f):
    er = db.session.get(ElErgebnis, f.ergebnis_id)
    if er.status != 'entwurf':
        raise ErgebnisFehler('Fundstellen festgeschriebener Ergebnisse werden nie entfernt – bitte „zurückziehen“.')
    db.session.delete(f)


def fundstellen_dateien_pruefen(rt):
    fehler = []
    for f in (ElFundstelle.query.join(ElErgebnis, ElErgebnis.id == ElFundstelle.ergebnis_id)
              .filter(ElErgebnis.rechtstraeger_id == rt.id, ElFundstelle.art == 'datei')):
        pfad = fundstelle_pfad_absolut(f)
        if not os.path.exists(pfad):
            fehler.append(f'Fundstelle {f.id} „{f.original_name}“: Datei fehlt.')
            continue
        h = hashlib.sha256()
        with open(pfad, 'rb') as d:
            for stueck in iter(lambda: d.read(1 << 20), b''):
                h.update(stueck)
        if h.hexdigest() != f.sha256:
            fehler.append(f'Fundstelle {f.id} „{f.original_name}“: Prüfsumme der Datei stimmt nicht.')
    return fehler


# --------------------------------------------------------------------------------------------------------------
# Ergebnis-Kette
# --------------------------------------------------------------------------------------------------------------

def _datum(d):
    return d.isoformat() if d else None


def _fundstelle_inhalt(f):
    return {'id': f.id, 'art': f.art, 'wert': f.wert, 'beschreibung': f.beschreibung, 'original_name': f.original_name,
            'mime': f.mime, 'groesse': f.groesse, 'sha256': f.sha256, 'nachgetragen': bool(f.nachgetragen),
            'angelegt_am': B._utc_text(f.angelegt_am), 'angelegt_von': f.angelegt_von}


ER_FELDER = ('id', 'rechtstraeger_id', 'jahr', 'nr', 'typ', 'bezeichnung', 'version', 'beschreibung', 'vorgaenger_id',
             'ersetzt_id', 'korrektur_grund', 'lizenz', 'lizenz_text', 'stufe', 'sr_art', 'sr_amt', 'sr_amt_text',
             'sr_status', 'sr_aktenzeichen', 'sr_inhaber', 'erfasst_von', 'festgeschrieben_von')


def _ergebnis_inhalt(er):
    inhalt = {f: getattr(er, f) for f in ER_FELDER}
    for f in ('datum', 'sr_anmeldedatum', 'sr_erteilungsdatum'):
        inhalt[f] = _datum(getattr(er, f))
    inhalt['erfasst_am'] = B._utc_text(er.erfasst_am)
    inhalt['festgeschrieben_am'] = B._utc_text(er.festgeschrieben_am)
    inhalt['fundstellen'] = [_fundstelle_inhalt(f) for f in
                             ElFundstelle.query.filter_by(ergebnis_id=er.id, nachgetragen=False)
                             .order_by(ElFundstelle.id)]
    return inhalt


def _vorgang_inhalt(v):
    inhalt = {'id': v.id, 'ergebnis_id': v.ergebnis_id, 'feld': v.feld, 'wert': v.wert, 'wert_text': v.wert_text,
              'fundstelle_id': v.fundstelle_id, 'gueltig_ab': _datum(v.gueltig_ab), 'grund': v.grund,
              'am': B._utc_text(v.am), 'von': v.von}
    if v.fundstelle_id:
        inhalt['fundstelle'] = _fundstelle_inhalt(db.session.get(ElFundstelle, v.fundstelle_id))
    return inhalt


def _verknuepfung_inhalt(k):
    return {'id': k.id, 'eintrag_id': k.eintrag_id, 'ergebnis_id': k.ergebnis_id,
            'nachtraeglich': bool(k.nachtraeglich), 'herkunft': k.herkunft,
            'uebernommen_von_id': k.uebernommen_von_id, 'grund': k.grund, 'am': B._utc_text(k.am), 'von': k.von}


def _widerruf_inhalt(w):
    return {'id': w.id, 'verknuepfung_id': w.verknuepfung_id, 'grund': w.grund, 'am': B._utc_text(w.am),
            'von': w.von}


def _inhalt(g):
    if g.ereignis == 'ergebnis':
        return _ergebnis_inhalt(db.session.get(ElErgebnis, g.ergebnis_id))
    if g.ereignis == 'vorgang':
        return _vorgang_inhalt(db.session.get(ElErgebnisVorgang, g.vorgang_id))
    if g.ereignis == 'verknuepfung':
        return _verknuepfung_inhalt(db.session.get(ElVerknuepfung, g.verknuepfung_id))
    if g.ereignis == 'widerruf':
        return _widerruf_inhalt(db.session.get(ElVerknuepfungWiderruf, g.widerruf_id))
    raise ErgebnisFehler(f'Unbekanntes Ereignis „{g.ereignis}“.')


def glied_pruefsumme(g, vorige):
    roh = json.dumps({'rechtstraeger_id': g.rechtstraeger_id, 'kette_nr': g.kette_nr, 'ereignis': g.ereignis,
                      'ergebnis_id': g.ergebnis_id, 'vorgang_id': g.vorgang_id, 'verknuepfung_id': g.verknuepfung_id,
                      'widerruf_id': g.widerruf_id, 'am': B._utc_text(g.am), 'inhalt': _inhalt(g),
                      'vorige': vorige or ''}, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(roh.encode('utf-8')).hexdigest()


def kette(rt):
    return ElErgebnisKette.query.filter_by(rechtstraeger_id=rt.id).order_by(ElErgebnisKette.kette_nr).all()


def glied_anlegen(rt, ereignis, zeitpunkt, **bezug):
    """Neues Kettenglied (nach B._sperren(rt) aufrufen). bezug: ergebnis_id / vorgang_id / verknuepfung_id /
    widerruf_id. Die Ergebnis-ID steht bei jedem Ereignis dabei (fuer die Verlaufsanzeige)."""
    letzte = (ElErgebnisKette.query.filter_by(rechtstraeger_id=rt.id)
              .order_by(ElErgebnisKette.kette_nr.desc()).first())
    g = ElErgebnisKette(rechtstraeger_id=rt.id, kette_nr=(letzte.kette_nr if letzte else 0) + 1, ereignis=ereignis,
                        am=zeitpunkt, **bezug)
    with db.session.no_autoflush:
        g.pruefsumme = glied_pruefsumme(g, letzte.pruefsumme if letzte else None)
    db.session.add(g)
    db.session.flush()
    return g


def kette_pruefen(rt):
    """Kette lueckenlos, jede Pruefsumme stimmt, jedes feste Ergebnis und jeder Vorgang hat genau ein Glied."""
    fehler, vorige = [], None
    glieder = kette(rt)
    for i, g in enumerate(glieder, 1):
        if g.kette_nr != i:
            fehler.append(f'Ergebnis-Kette: an Stelle {i} steht Glied {g.kette_nr}.')
        try:
            if glied_pruefsumme(g, vorige) != g.pruefsumme:
                fehler.append(f'Ergebnis-Kette Glied {g.kette_nr} ({g.ereignis}): Prüfsumme stimmt nicht – Inhalt '
                              'wurde nach dem Festschreiben verändert.')
        except (ErgebnisFehler, AttributeError):
            fehler.append(f'Ergebnis-Kette Glied {g.kette_nr}: der Bezug fehlt.')
        vorige = g.pruefsumme
    je_ergebnis = defaultdict(int)
    je_vorgang = defaultdict(int)
    for g in glieder:
        if g.ereignis == 'ergebnis':
            je_ergebnis[g.ergebnis_id] += 1
        elif g.ereignis == 'vorgang':
            je_vorgang[g.vorgang_id] += 1
    for er in feste(rt):
        if je_ergebnis.get(er.id, 0) != 1:
            fehler.append(f'{nummer(er)}: {je_ergebnis.get(er.id, 0)} Kettenglieder statt genau einem.')
    for v in (ElErgebnisVorgang.query.join(ElErgebnis, ElErgebnis.id == ElErgebnisVorgang.ergebnis_id)
              .filter(ElErgebnis.rechtstraeger_id == rt.id)):
        if je_vorgang.get(v.id, 0) != 1:
            fehler.append(f'Vorgang {v.id} ({FELDER_TEXT.get(v.feld, v.feld)}): {je_vorgang.get(v.id, 0)} '
                          'Kettenglieder statt genau einem.')
    from omn.eigenleistung_verknuepfung import verknuepfungs_glieder_pruefen
    return fehler + verknuepfungs_glieder_pruefen(rt, glieder)


def nummern_pruefen(rt):
    fehler = []
    je_jahr = defaultdict(list)
    for er in feste(rt):
        je_jahr[er.jahr].append(er.nr)
        if er.jahr != er.datum.year:
            fehler.append(f'{nummer(er)}: Nummernjahr passt nicht zum Datum {er.datum:%d.%m.%Y}.')
    for jahr, nrn in sorted(je_jahr.items()):
        if sorted(nrn) != list(range(1, len(nrn) + 1)):
            fehler.append(f'Ergebnis-Nummern {jahr} nicht lückenlos.')
    return fehler


# --------------------------------------------------------------------------------------------------------------
# Festschreiben, Vorgaenge, Korrektur
# --------------------------------------------------------------------------------------------------------------

def _vorgang(er, rt, feld, gueltig_ab, grund, von, zeitpunkt, wert=None, wert_text=None, fundstelle_id=None):
    if ist_storniert(er):        # nach der Sperre erneut: ein paralleler Vorgang kann gerade storniert haben
        raise ErgebnisFehler(f'{nummer(er)} ist bereits storniert.')
    v = ElErgebnisVorgang(ergebnis_id=er.id, feld=feld, wert=wert, wert_text=wert_text, fundstelle_id=fundstelle_id,
                          gueltig_ab=gueltig_ab, grund=grund[:300], am=zeitpunkt, von=von)
    db.session.add(v)
    db.session.flush()
    glied_anlegen(rt, 'vorgang', zeitpunkt, ergebnis_id=er.id, vorgang_id=v.id)
    return v


def _grund(grund, was='den Grund'):
    grund = ' '.join((grund or '').split())
    if len(grund) < 5:
        raise ErgebnisFehler(f'Bitte {was} angeben (mindestens 5 Zeichen).')
    return grund


def festschreiben(er, von, uebertragung_abgewaehlt=frozenset()):
    """Schreibt einen Entwurf fest (Aufrufer committet; bei ErgebnisFehler rollback). Bei einer Berichtigung wird das
    alte Ergebnis in derselben Transaktion storniert, und seine aktiven Verknuepfungen werden auf das neue uebertragen
    (neue Verknuepfung + Widerruf der alten), ausser den abgewaehlten Eintragsgruppen ({'<wurzel_id>'}, EL2b).
    Liefert die Liste der neuen Kettenglieder (das letzte ist das des Ergebnisses; Uebertragungen folgen danach)."""
    rt = B._sperren(db.session.get(Rechtstraeger, er.rechtstraeger_id))
    stand_db = db.session.query(ElErgebnis.status).filter_by(id=er.id).scalar()
    if er.status != 'entwurf' or stand_db != 'entwurf':
        raise ErgebnisFehler(f'{nummer(er) if er.nr else "Dieses Ergebnis"} ist bereits festgeschrieben.')
    pruefen(er)
    zeitpunkt = EL.jetzt()
    glieder = []
    if er.ersetzt_id:
        alt = db.session.get(ElErgebnis, er.ersetzt_id)
        if alt is None or alt.status != 'fest' or alt.rechtstraeger_id != rt.id:
            raise ErgebnisFehler('Das zu berichtigende Ergebnis ist nicht festgeschrieben.')
        if ist_storniert(alt):
            raise ErgebnisFehler(f'{nummer(alt)} ist bereits storniert – die Korrektur ist schon erfolgt.')
        v = _vorgang(alt, rt, 'storniert', EL.heute(), er.korrektur_grund.strip(), von, zeitpunkt,
                     wert=str(er.id))
        glieder.append(v)
    er.jahr = er.datum.year
    er.nr = (db.session.query(db.func.max(ElErgebnis.nr))
             .filter_by(rechtstraeger_id=rt.id, jahr=er.jahr, status='fest').scalar() or 0) + 1
    er.festgeschrieben_am = zeitpunkt
    er.festgeschrieben_von = von
    er.status = 'fest'          # ab dem Flush mit status 'fest' lehnt der Trigger jede Aenderung ab
    db.session.flush()
    glieder.append(glied_anlegen(rt, 'ergebnis', zeitpunkt, ergebnis_id=er.id))
    if er.ersetzt_id:
        from omn.eigenleistung_verknuepfung import bei_ergebnis_berichtigung
        bei_ergebnis_berichtigung(rt, er, alt, von, zeitpunkt, uebertragung_abgewaehlt)
    return glieder


def _fest_und_aktiv(er):
    if er.status != 'fest':
        raise ErgebnisFehler('Entwürfe werden direkt bearbeitet.')
    if ist_storniert(er):
        raise ErgebnisFehler(f'{nummer(er)} ist storniert – Änderungen nur an der Berichtigung.')


def _gueltig_ab(gueltig_ab):
    if not isinstance(gueltig_ab, date):
        raise ErgebnisFehler('Bitte „gültig ab“ angeben.')
    if gueltig_ab > EL.heute():
        raise ErgebnisFehler('„Gültig ab“ liegt in der Zukunft – eingetragen wird nur, was schon gilt.')
    return gueltig_ab


def lizenz_aendern(er, lizenz, text, gueltig_ab, grund, von):
    _fest_und_aktiv(er)
    text = _text(text, 200) if lizenz == 'andere' else None
    _lizenz_pruefen(lizenz, text)
    gueltig_ab, grund = _gueltig_ab(gueltig_ab), _grund(grund)
    jetzt_stand = stand(er)
    if (jetzt_stand['lizenz'], jetzt_stand['lizenz_text']) == (lizenz, text):
        raise ErgebnisFehler('Das Ergebnis hat diese Lizenz schon.')
    rt = B._sperren(db.session.get(Rechtstraeger, er.rechtstraeger_id))
    return [_vorgang(er, rt, 'lizenz', gueltig_ab, grund, von, EL.jetzt(), wert=lizenz, wert_text=text)]


def stufe_aendern(er, stufe, gueltig_ab, grund, von):
    _fest_und_aktiv(er)
    if stufe not in dict(EL.STUFEN):
        raise ErgebnisFehler('Unbekannte Stufe.')
    gueltig_ab, grund = _gueltig_ab(gueltig_ab), _grund(grund)
    if stand(er)['stufe'] == stufe:
        raise ErgebnisFehler('Das Ergebnis hat diese Stufe schon.')
    rt = B._sperren(db.session.get(Rechtstraeger, er.rechtstraeger_id))
    return [_vorgang(er, rt, 'stufe', gueltig_ab, grund, von, EL.jetzt(), wert=stufe)]


def schutzrecht_aendern(er, aenderungen, gueltig_ab, grund, von):
    """aenderungen: {feld: neuer wert} fuer Status, Aktenzeichen, Anmelde-/Erteilungsdatum, Inhaber. Je geaendertem Feld
    ein Vorgang; der Stand danach muss die Schutzrecht-Regeln erfuellen. Liefert die neuen Vorgaenge."""
    _fest_und_aktiv(er)
    if er.typ != 'schutzrecht':
        raise ErgebnisFehler('Schutzrecht-Angaben gibt es nur bei der Art „Schutzrecht“.')
    gueltig_ab, grund = _gueltig_ab(gueltig_ab), _grund(grund)
    jetzt_stand = stand(er)
    neu = {f: w for f, w in aenderungen.items() if f in SR_FELDER and w != jetzt_stand[f]}
    if not neu:
        raise ErgebnisFehler('Keine Änderung gegenüber dem aktuellen Stand.')
    if any(w is None for w in neu.values()):
        raise ErgebnisFehler('Angaben werden nicht gelöscht – bitte einen neuen Wert eintragen.')
    _schutzrecht_pruefen(er.typ, er.sr_art, er.sr_amt, er.sr_amt_text, {**jetzt_stand, **neu})
    rt = B._sperren(db.session.get(Rechtstraeger, er.rechtstraeger_id))
    zeitpunkt = EL.jetzt()
    return [_vorgang(er, rt, feld, gueltig_ab, grund, von, zeitpunkt,
                     wert=_datum(w) if feld in DATUMSFELDER else str(w)[:200])
            for feld, w in sorted(neu.items(), key=lambda x: SR_FELDER.index(x[0]))]


def fundstelle_nachtragen(er, gueltig_ab, grund, von, **angaben):
    """Neue Fundstelle am festen Ergebnis: Zeile (nachgetragen) + Vorgang 'fundstelle_hinzu' + Kettenglied."""
    _fest_und_aktiv(er)
    gueltig_ab, grund = _gueltig_ab(gueltig_ab), _grund(grund)
    daten = fundstelle_lesen(er, **angaben)
    rt = B._sperren(db.session.get(Rechtstraeger, er.rechtstraeger_id))
    zeitpunkt = EL.jetzt()
    f = ElFundstelle(ergebnis_id=er.id, nachgetragen=True, angelegt_am=zeitpunkt, angelegt_von=von, **daten)
    db.session.add(f)
    db.session.flush()
    return [_vorgang(er, rt, 'fundstelle_hinzu', gueltig_ab, grund, von, zeitpunkt, fundstelle_id=f.id)]


def fundstelle_zurueckziehen(er, f, gueltig_ab, grund, von):
    _fest_und_aktiv(er)
    if f.ergebnis_id != er.id or f.id not in {x.id for x in stand(er)['fundstellen']}:
        raise ErgebnisFehler('Diese Fundstelle gilt beim Ergebnis nicht (mehr).')
    gueltig_ab, grund = _gueltig_ab(gueltig_ab), _grund(grund)
    rt = B._sperren(db.session.get(Rechtstraeger, er.rechtstraeger_id))
    return [_vorgang(er, rt, 'fundstelle_zurueck', gueltig_ab, grund, von, EL.jetzt(), fundstelle_id=f.id)]


def korrigierbar(er):
    if er.status != 'fest':
        return False, 'Entwürfe werden direkt bearbeitet.'
    if ist_storniert(er):
        return False, 'Bereits storniert.'
    if berichtigung_entwurf(er) is not None:
        return False, 'Es gibt schon einen Berichtigungs-Entwurf – bitte diesen bearbeiten oder löschen.'
    return True, ''


def stornieren(er, grund, von):
    ok, warum = korrigierbar(er)
    if not ok:
        raise ErgebnisFehler(warum)
    grund = _grund(grund)
    rt = B._sperren(db.session.get(Rechtstraeger, er.rechtstraeger_id))
    if ist_storniert(er):
        raise ErgebnisFehler('Bereits storniert – das Ergebnis wurde gerade an anderer Stelle korrigiert.')
    return [_vorgang(er, rt, 'storniert', EL.heute(), grund, von, EL.jetzt())]


def berichtigung_anlegen(er, grund, von):
    """Berichtigungs-Entwurf mit dem AKTUELLEN Stand als Anfangswerten; geltende Fundstellen werden uebernommen
    (Dateien bleiben, wo sie sind). Das Storno des alten Ergebnisses entsteht erst beim Festschreiben."""
    ok, warum = korrigierbar(er)
    if not ok:
        raise ErgebnisFehler(warum)
    grund = _grund(grund, 'den Grund der Korrektur')
    s = stand(er)
    d = ElErgebnis(**{f: getattr(er, f) for f in ('rechtstraeger_id', 'typ', 'bezeichnung', 'version', 'datum',
                                                  'beschreibung', 'vorgaenger_id', 'sr_art', 'sr_amt', 'sr_amt_text')},
                   status='entwurf', lizenz=s['lizenz'], lizenz_text=s['lizenz_text'], stufe=s['stufe'],
                   **{f: s[f] for f in SR_FELDER}, ersetzt_id=er.id, korrektur_grund=grund[:300],
                   erfasst_am=EL.jetzt(), erfasst_von=von)
    db.session.add(d)
    db.session.flush()
    for f in s['fundstellen']:
        db.session.add(ElFundstelle(**{k: getattr(f, k) for k in ('art', 'wert', 'beschreibung', 'original_name',
                                                                   'mime', 'groesse', 'sha256', 'pfad')},
                                    ergebnis_id=d.id, nachgetragen=False, angelegt_am=EL.jetzt(), angelegt_von=von))
    db.session.flush()
    return d


def entwurf_loeschen(er):
    if er.status != 'entwurf':
        raise ErgebnisFehler('Nur Entwürfe können gelöscht werden.')
    for f in fundstellen(er):
        db.session.delete(f)
    db.session.flush()          # erst die Fundstellen (Fremdschluessel), sonst ordnet PostgreSQL falsch
    db.session.delete(er)


# --------------------------------------------------------------------------------------------------------------
# Versionsketten, Verlauf
# --------------------------------------------------------------------------------------------------------------

def versionsbaum(rt):
    """[(ergebnis, tiefe)] ueber alle festen Ergebnisse: Wurzeln (ohne Vorgaenger) nach Datum, darunter eingerueckt die
    Nachfolger (Verzweigungen moeglich). Jedes Ergebnis erscheint genau einmal."""
    alle = feste(rt)
    kinder = defaultdict(list)
    for er in alle:
        kinder[er.vorgaenger_id].append(er)
    erg, gesehen = [], set()

    def ablaufen(er, tiefe):
        if er.id in gesehen:
            return
        gesehen.add(er.id)
        erg.append((er, tiefe))
        for k in kinder.get(er.id, []):
            ablaufen(k, tiefe + 1)

    for er in kinder.get(None, []):
        ablaufen(er, 0)
    for er in alle:                       # nur bei Manipulation (Kreis): trotzdem zeigen
        ablaufen(er, 0)
    return erg


def _wert_text(v):
    if v.feld == 'lizenz':
        return lizenz_text(v.wert, v.wert_text)
    if v.feld == 'stufe':
        return wahl_text(EL.STUFEN, v.wert)
    if v.feld == 'sr_status':
        return wahl_text(SR_STATUS, v.wert)
    if v.feld in DATUMSFELDER:
        return date.fromisoformat(v.wert).strftime('%d.%m.%Y')
    if v.feld in ('fundstelle_hinzu', 'fundstelle_zurueck'):
        return fundstelle_text(db.session.get(ElFundstelle, v.fundstelle_id))
    return v.wert or ''


def fundstelle_text(f):
    if f.art in ('datei', 'datei_extern'):
        return f'{f.original_name} (SHA-256 {f.sha256[:8]}…)'
    return f'{wahl_text(FUNDSTELLEN, f.art)} {f.wert}'


def verlauf(er):
    """[(zeitpunkt, gueltig_ab oder None, text, art, ziel_oder_None)] fuer die Detailseite."""
    erg = [(er.erfasst_am, None, f'erfasst von {er.erfasst_von or "?"}', 'neutral', None)]
    if er.status == 'fest':
        erg.append((er.festgeschrieben_am, None, f'{nummer(er)} festgeschrieben', 'gut', None))
    if er.ersetzt_id:
        alt = db.session.get(ElErgebnis, er.ersetzt_id)
        erg.append((er.festgeschrieben_am or er.erfasst_am, None,
                    f'berichtigt {nummer(alt)} – Grund: „{er.korrektur_grund}“', 'gut', alt))
    for v in vorgaenge(er):
        if v.feld == 'storniert':
            neu = berichtigung_von(er)
            erg.append((v.am, v.gueltig_ab, f'storniert – Grund: „{v.grund}“'
                        + (f' · berichtigt durch {nummer(neu)}' if neu else ''), 'rot', neu))
        else:
            erg.append((v.am, v.gueltig_ab, f'{FELDER_TEXT.get(v.feld, v.feld)}: {_wert_text(v)} – Grund: '
                        f'„{v.grund}“', 'neutral', None))
    return sorted(erg, key=lambda z: B._utc_text(z[0]) or '')


# --------------------------------------------------------------------------------------------------------------
# Pruefung
# --------------------------------------------------------------------------------------------------------------

def _versionsketten_pruefen(rt):
    fehler = []
    glied_nr = {g.ergebnis_id: g.kette_nr for g in kette(rt) if g.ereignis == 'ergebnis'}
    for er in feste(rt):
        if er.vorgaenger_id is None:
            continue
        v = db.session.get(ElErgebnis, er.vorgaenger_id)
        if v is None or v.status != 'fest' or v.rechtstraeger_id != rt.id:
            fehler.append(f'{nummer(er)}: Vorgänger nicht festgeschrieben oder anderer Rechtsträger.')
        elif glied_nr.get(v.id, 0) >= glied_nr.get(er.id, 0):
            fehler.append(f'{nummer(er)}: Vorgänger {nummer(v)} wurde nicht vorher festgeschrieben (Kreis möglich).')
    return fehler


def _angaben_pruefen(rt):
    """Jeder Stand (heute) erfuellt die Regeln; nach einem Storno kein weiterer Vorgang; Vorgangswerte gueltig;
    jede nachgetragene Fundstelle hat genau einen Vorgang 'fundstelle_hinzu'."""
    fehler = []
    for er in feste(rt):
        s = stand(er)
        try:
            _lizenz_pruefen(s['lizenz'], s['lizenz_text'])
            _schutzrecht_pruefen(er.typ, er.sr_art, er.sr_amt, er.sr_amt_text, s)
            if s['stufe'] not in dict(EL.STUFEN):
                raise ErgebnisFehler('unbekannte Stufe.')
        except ErgebnisFehler as f:
            fehler.append(f'{nummer(er)}: {f}')
        storno = storno_vorgang(er)
        if storno is not None and any(v.id > storno.id for v in vorgaenge(er)):
            fehler.append(f'{nummer(er)}: Vorgang nach dem Storno.')
        if sum(v.feld == 'storniert' for v in vorgaenge(er)) > 1:
            fehler.append(f'{nummer(er)}: mehrfach storniert.')
        hinzu = defaultdict(int)
        for v in vorgaenge(er):
            if v.feld == 'fundstelle_hinzu':
                hinzu[v.fundstelle_id] += 1
        for f in fundstellen(er):
            if f.nachgetragen and hinzu.get(f.id, 0) != 1:
                fehler.append(f'{nummer(er)}: nachgetragene Fundstelle {f.id} ohne genau einen Vorgang.')
    return fehler


def _hinweise_pruefung(rt):
    erg = []
    beginn = EL.projektbeginn(rt)
    for er in feste(rt):
        if beginn and er.datum < beginn:
            erg.append(f'{nummer(er)} „{titel(er)}“ liegt vor dem Projektbeginn – erlaubt.')
        v = db.session.get(ElErgebnis, er.vorgaenger_id) if er.vorgaenger_id else None
        if v is not None and ist_storniert(v) and not ist_storniert(er):
            b = berichtigung_von(v)
            erg.append(f'{nummer(er)}: Vorgänger {nummer(v)} ist storniert'
                       + (f' (berichtigt durch {nummer(b)}).' if b else '.'))
    return erg


def pruefung(rt):
    """Gruppe fuer die Pruefseite der Eigenleistung: (titel, erklaerung, punkte)."""
    def punkt(titel_, fehler, hinweis=False):
        return (titel_, ('hinweis' if hinweis else 'fehler') if fehler else 'ok', fehler)

    alt = [f'Ergebnis-Entwurf „{titel(er)}“ ist seit über {EL.ENTWURF_MAHNEN_TAGE} Tagen offen.'
           for er in ElErgebnis.query.filter_by(rechtstraeger_id=rt.id, status='entwurf')
           if (EL.heute() - date.fromisoformat(B._utc_text(er.erfasst_am)[:10])).days > EL.ENTWURF_MAHNEN_TAGE]
    return ('Ergebnisse und Schutzrechte', 'Eigene Ergebnis-Kette über jedes Ereignis (Festschreiben, Vorgänge, '
            'Fundstellen, Storno, Verknüpfungen, Widerrufe), lückenlose Nummern je Jahr, Versionsketten, '
            'Fundstellen-Dateien und Verknüpfungen mit Einträgen.',
            [punkt('Ergebnis-Kette vollständig und unverändert', kette_pruefen(rt)),
             punkt('Ergebnis-Nummern je Jahr lückenlos', nummern_pruefen(rt)),
             punkt('Versionsketten: Vorgänger festgeschrieben und kreisfrei', _versionsketten_pruefen(rt)),
             punkt('Angaben stimmig (Anfangswerte + Vorgänge)', _angaben_pruefen(rt)),
             punkt('Fundstellen-Dateien vorhanden, Prüfsummen stimmen', fundstellen_dateien_pruefen(rt)),
             punkt('Hinweise zu Ergebnissen', _hinweise_pruefung(rt), hinweis=True),
             punkt('Keine alten Ergebnis-Entwürfe', alt, hinweis=True)]
            + [punkt(t, f, h) for t, f, h in _verknuepfung_pruefpunkte(rt)])


def _verknuepfung_pruefpunkte(rt):
    from omn.eigenleistung_verknuepfung import pruefpunkte
    return pruefpunkte(rt)
