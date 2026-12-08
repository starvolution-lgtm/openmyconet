"""eigenleistung.py -- Eigenleistungsdokumentation, Stufe EL1a (06.12.2026). Oberflaeche: omn/admin/eigenleistung.py.

Spezifikation: Kontrollzentrum 03_Website_Backend/Buchhaltung/Arbeitsleistung/
Spezifikation_Eigenleistungsdokumentation_V2_2026-12-05.md (V2.1 + Abschnitt 16 = V2.2; Abschnitt 16 gilt vorrangig).
Umsetzungsplan EL1 im selben Ordner. Kurzfassung:
- Kalkulatorisch: nie in buchung, Geldbestand, Abgleich, Jahresabschluss oder Finanzkette. Dieses Modul schreibt
  ausschliesslich in el_*-Tabellen; eine Buchung wird hoechstens gelesen (Verweis bei „beauftragt“).
- Der Eintrag enthaelt KEINEN Wert (16.3); Bewertung folgt in EL1b als eigene Bewertungsversionen.
- Entwurf -> festschreiben (EL-JJJJ-NNNN lueckenlos je Rechtstraeger + Jahr, eigene Kette mit Pruefsumme, Trigger
  omn/eigenleistung_schutz.py). Jahresuebergreifend: Teile je Jahr (4.3). Korrektur = Storno (+ berichtigter
  Eintrag, der beim Festschreiben die Storni in derselben Transaktion erzeugt).
- Doppelzaehlung (4.4 + 16.2): Sperre nur bei gleichem Eintrag, tagesgenau > 24 h oder ueberlappenden Uhrzeiten;
  Rueckfrage mit gespeicherter Begruendung bei gleichem Nachweis bzw. grob + fein; rechnerische Verteilung von
  Wochen-/Monatseintraegen ist hoechstens ein Hinweis („rechnerisch angenommen“).
- Wortwahl: „Dokumentation der Eigenleistung“ (15.4). Keine Rechts- oder Steuerberatung.
"""
import calendar
import hashlib
import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from flask import current_app

from omn import buchhaltung as B
from omn import einstellungen as E
from omn.extensions import db
from omn.models import (Buchung, ElEintrag, ElNachweis, ElPerson, ElRahmen, ElStufeVorgang, ElTaetigkeitsart,
                        ElTaetigkeitsartVersion, ElVormerkung, FinBereich, Rechtstraeger)

HINWEIS = 'Kalkulatorisch – kein Geldfluss, keine Verbindlichkeit, nicht in den Finanzzahlen.'
SPRACHEN = B.SPRACHEN

ZEITRAUM_ARTEN = (('tag', 'Tag'), ('woche', 'Woche (Mo–So)'), ('monat', 'Monat'), ('frei', 'frei von–bis'))
ERFASSUNGSARTEN = (('dokumentiert', 'zeitlich dokumentiert'), ('rekonstruiert', 'nachvollziehbar rekonstruiert'),
                   ('geschaetzt', 'geschätzt'))
HERKUENFTE = (('eigen', 'Eigene Arbeitsleistung'), ('ki', 'Eigene Arbeitsleistung, KI-unterstützt'),
              ('dritter', 'Beitrag Dritter'))
KI_ARTEN = (('entwurf', 'Entwurf'), ('code', 'Code'), ('auswertung', 'Auswertung'), ('pruefung', 'Prüfung'),
            ('uebersetzung', 'Übersetzung'))
BEITRAGSARTEN = (('unentgeltlich', 'unentgeltlich'), ('beauftragt', 'beauftragt (bezahlt)'),
                 ('kooperation', 'Kooperation'))
STUFEN = (('oeffentlich', 'öffentlich'), ('intern', 'intern'), ('vertraulich', 'vertraulich'))
STUFE_STRENGE = {'oeffentlich': 0, 'intern': 1, 'vertraulich': 2}
MAX_TAGE = 366
ENTWURF_MAHNEN_TAGE = 10
MONATE = ('Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November',
          'Dezember')

TAETIGKEITSARTEN_START = (
    ('hardware', {'de': 'Hardware-Entwicklung', 'en': 'Hardware development', 'nl': 'Hardwareontwikkeling',
                  'fr': 'Développement matériel', 'es': 'Desarrollo de hardware'}),
    ('firmware', {'de': 'Firmware', 'en': 'Firmware', 'nl': 'Firmware', 'fr': 'Micrologiciel', 'es': 'Firmware'}),
    ('software', {'de': 'Software und Plattform', 'en': 'Software and platform', 'nl': 'Software en platform',
                  'fr': 'Logiciel et plateforme', 'es': 'Software y plataforma'}),
    ('forschung', {'de': 'Forschung und Auswertung', 'en': 'Research and analysis', 'nl': 'Onderzoek en analyse',
                   'fr': 'Recherche et analyse', 'es': 'Investigación y análisis'}),
    ('dokumentation', {'de': 'Dokumentation', 'en': 'Documentation', 'nl': 'Documentatie', 'fr': 'Documentation',
                       'es': 'Documentación'}),
    ('organisation', {'de': 'Organisation und Kommunikation', 'en': 'Organisation and communication',
                      'nl': 'Organisatie en communicatie', 'fr': 'Organisation et communication',
                      'es': 'Organización y comunicación'}),
    ('sonstiges', {'de': 'Sonstiges', 'en': 'Other', 'nl': 'Overig', 'fr': 'Autre', 'es': 'Otros'}),
)


class ElFehler(ValueError):
    """Lesbarer Fehler fuer die Oberflaeche."""


# --------------------------------------------------------------------------------------------------------------
# Hilfen: Zahlen, Zeitraeume, Texte
# --------------------------------------------------------------------------------------------------------------

def jetzt():
    return B.jetzt()


def heute():
    return B.heute()


def nummer(e):
    return f'EL-{e.jahr}-{e.nr:04d}' if e.status == 'fest' and e.nr else '–'


def stunden(minuten):
    """75 -> '1,25 h'; 67 -> '1 h 7 min' (minutengenau, nie gerundet); None -> 'Umfang unbekannt'."""
    if minuten is None:
        return 'Umfang unbekannt'
    ganz, rest = divmod(int(minuten), 60)
    if rest == 0:
        return f'{ganz:,} h'.replace(',', '.')
    if rest % 15:
        return f'{ganz:,} h {rest} min'.replace(',', '.') if ganz else f'{rest} min'
    text = f'{minuten / 60:.2f}'.rstrip('0').replace('.', ',')
    return f'{text} h'


def minuten_lesen(roh, pflicht=True):
    """'1,25' / '1.5' / '1:15' / '2' / '1:07' -> ganze Minuten. Ob minutengenau erlaubt ist, entscheidet pruefen()
    (nur bei „zeitlich dokumentiert“, sonst Viertelstunden). Wirft ElFehler."""
    roh = (roh or '').strip().replace(' ', '').lower().removesuffix('h')
    if not roh:
        if pflicht:
            raise ElFehler('Bitte die Stunden angeben (z. B. 1,25 oder 1:15).')
        return None
    m = re.fullmatch(r'(\d{1,4}):([0-5]\d)', roh)
    if m:
        minuten = int(m.group(1)) * 60 + int(m.group(2))
    else:
        m = re.fullmatch(r'(\d{1,4})(?:[.,](\d{1,2}))?', roh)
        if not m:
            raise ElFehler(f'Stunden „{roh}“ nicht lesbar (Beispiel: 1,25 oder 1:15).')
        bruch = m.group(2) or '0'
        zaehler = int(bruch) * 60
        if zaehler % (10 ** len(bruch)):
            raise ElFehler(f'Stunden „{roh}“ ergeben keine ganzen Minuten – bitte als Stunden:Minuten (z. B. 1:07).')
        minuten = int(m.group(1)) * 60 + zaehler // (10 ** len(bruch))
    if minuten <= 0:
        raise ElFehler('Die Stunden müssen größer als 0 sein.')
    return minuten


def uhr_lesen(roh):
    """'09:30' -> 570; '' -> None; '24:00' erlaubt (Tagesende)."""
    roh = (roh or '').strip()
    if not roh:
        return None
    m = re.fullmatch(r'(\d{1,2})[:.](\d{2})', roh)
    if not m or int(m.group(2)) > 59 or int(m.group(1)) > 24 or (int(m.group(1)) == 24 and int(m.group(2))):
        raise ElFehler(f'Uhrzeit „{roh}“ nicht lesbar (Beispiel: 09:30).')
    return int(m.group(1)) * 60 + int(m.group(2))


def uhr_text(minuten):
    return '' if minuten is None else f'{minuten // 60:02d}:{minuten % 60:02d}'


def monatsende(d):
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def datum_lesen(roh, was='Datum'):
    try:
        return B.datum_lesen(roh, was=was)
    except B.BuchungsFehler as f:
        raise ElFehler(str(f)) from None


def zeitraum_bestimmen(art, datum_roh='', monat_roh='', von_roh='', bis_roh=''):
    """Formularwerte -> (von, bis). Woche = Mo–So der Woche des Datums, Monat = 'JJJJ-MM'."""
    if art == 'tag':
        d = datum_lesen(datum_roh, was='das Datum')
        return d, d
    if art == 'woche':
        d = datum_lesen(datum_roh, was='einen Tag der Woche')
        montag = d - timedelta(days=d.weekday())
        return montag, montag + timedelta(days=6)
    if art == 'monat':
        roh = (monat_roh or '').strip()
        m = re.fullmatch(r'(\d{4})-(\d{1,2})', roh) or re.fullmatch(r'(\d{1,2})[./](\d{4})', roh)
        if not m:
            raise ElFehler('Bitte den Monat angeben (z. B. 2026-03).')
        jahr, monat = (int(m.group(1)), int(m.group(2))) if len(m.group(1)) == 4 else (int(m.group(2)),
                                                                                       int(m.group(1)))
        if not 1 <= monat <= 12:
            raise ElFehler(f'Monat „{roh}“ nicht lesbar.')
        return date(jahr, monat, 1), monatsende(date(jahr, monat, 1))
    if art == 'frei':
        von = datum_lesen(von_roh, was='„von“')
        bis = datum_lesen(bis_roh, was='„bis“')
        return von, bis
    raise ElFehler('Bitte die Art des Zeitraums wählen.')


def zeitraum_text(e, gesamt=False):
    von, bis = (e.gesamt_von or e.von, e.gesamt_bis or e.bis) if gesamt else (e.von, e.bis)
    art = e.zeitraum_art
    if von == bis:
        return von.strftime('%d.%m.%Y')
    if art == 'woche' and (bis - von).days == 6 and von.weekday() == 0:
        kw = von.isocalendar()
        return f'KW {kw[1]}/{kw[0]} ({von.strftime("%d.%m.")}–{bis.strftime("%d.%m.%Y")})'
    if art == 'monat' and von.day == 1 and bis == monatsende(von):
        return f'{MONATE[von.month - 1]} {von.year}'
    return f'{von.strftime("%d.%m.%Y")}–{bis.strftime("%d.%m.%Y")}'


def tage(von, bis):
    return (bis - von).days + 1


def _norm(text):
    return ' '.join((text or '').split()).casefold()


def wahl_text(liste, wert):
    return dict(liste).get(wert, wert or '–')


# --------------------------------------------------------------------------------------------------------------
# Grunddaten: Taetigkeitsarten, Personen, Projektbeginn
# --------------------------------------------------------------------------------------------------------------

def grunddaten_sicherstellen(rt, von='system'):
    """Taetigkeitsarten (Startliste) und dich als interne Person anlegen, falls noch nicht da. True = angelegt
    (Aufrufer committet + protokolliert)."""
    angelegt = False
    if ElTaetigkeitsart.query.first() is None:
        for i, (schluessel, namen) in enumerate(TAETIGKEITSARTEN_START):
            art = ElTaetigkeitsart(schluessel=schluessel, version=1, sort=i)
            db.session.add(art)
            db.session.flush()
            db.session.add(ElTaetigkeitsartVersion(taetigkeitsart_id=art.id, version=1,
                                                   namen=json.dumps(namen, ensure_ascii=False), von=von))
        angelegt = True
    if ElPerson.query.filter_by(rechtstraeger_id=rt.id, art='intern').first() is None:
        name = rt.name.split(' – ')[0].strip() or rt.name
        db.session.add(ElPerson(rechtstraeger_id=rt.id, name=name, art='intern',
                                admin_username=von if von != 'system' else None, erstellt_von=von))
        angelegt = True
    db.session.flush()
    return angelegt


def projektbeginn(rt):
    r = db.session.get(ElRahmen, rt.id)
    return r.projektbeginn if r else None


def vor_projektbeginn(rt, datum):
    """Festgeschriebene, nicht stornierte Eintraege, die vor `datum` beginnen (bei Verlegung nach hinten melden)."""
    storniert = stornierte_ids(rt)
    return [e for e in ElEintrag.query.filter(ElEintrag.rechtstraeger_id == rt.id, ElEintrag.status == 'fest',
                                              ElEintrag.art == 'eintrag', ElEintrag.von < datum)
            .order_by(ElEintrag.von, ElEintrag.id) if e.id not in storniert]


def projektbeginn_setzen(rt, datum, von, bestaetigt=False):
    """Setzt/aendert den Projektbeginn (Aufrufer committet + protokolliert). Liefert (alt, betroffene). Bei einer
    Verlegung nach hinten mit betroffenen Eintraegen ist eine Bestaetigung noetig -- die Eintraege bleiben gueltig
    und werden in der Pruefung gemeldet, nie still entfernt (Spezifikation 3)."""
    if datum > heute():
        raise ElFehler('Der Projektbeginn kann nicht in der Zukunft liegen.')
    r = db.session.get(ElRahmen, rt.id)
    alt = r.projektbeginn if r else None
    betroffene = vor_projektbeginn(rt, datum) if alt is None or datum > alt else []
    if betroffene and not bestaetigt:
        raise ElFehler(f'{len(betroffene)} festgeschriebene(r) Eintrag/Einträge liegen vor dem {datum:%d.%m.%Y}. '
                       'Sie bleiben gültig und werden in der Prüfung gemeldet – bitte die Verlegung bestätigen.')
    if r is None:
        r = ElRahmen(rechtstraeger_id=rt.id, projektbeginn=datum)
        db.session.add(r)
    r.projektbeginn = datum
    r.gesetzt_am = jetzt()
    r.gesetzt_von = von
    return alt, betroffene


def interne_person(rt):
    return ElPerson.query.filter_by(rechtstraeger_id=rt.id, art='intern').order_by(ElPerson.id).first()


def externe_personen(rt):
    return ElPerson.query.filter_by(rechtstraeger_id=rt.id, art='extern').order_by(ElPerson.name, ElPerson.id).all()


def gleichnamige(rt, name):
    """Vorhandene Dritte mit gleichem Namen (ohne Gross-/Kleinschreibung) -- nur zur Anzeige, nie zum Zusammenfuehren."""
    return [p for p in externe_personen(rt) if _norm(p.name) == _norm(name)]


def person_auswahl_text(p, personen):
    """Name; bei gleichnamigen Personen mit Nummer und Anlagedatum, damit sie in der Auswahl unterscheidbar sind."""
    if sum(_norm(o.name) == _norm(p.name) for o in personen) > 1:
        return f'{p.name} (Nr. {p.id}, angelegt {date.fromisoformat(_utc_text(p.erstellt_am)[:10]):%d.%m.%Y})'
    return p.name


def externe_person(rt, person_id=None, neuer_name='', einwilligung=False, von=None):
    """Dritte werden beim Erfassen angelegt (Entscheidung 06.12.2026): Auswahl einer vorhandenen Person oder neuer
    Name. Ein neuer Name legt IMMER eine neue Person an -- auch bei gleichem Namen wird nie automatisch
    zusammengefuehrt (Robby 06.12.2026: verschiedene Personen koennen gleich heissen). Vorhandene werden im Formular
    zur Auswahl angeboten (gleichnamige mit Unterscheidungsmerkmal, s. person_auswahl_text). Einwilligung zur
    Veroeffentlichung standardmaessig nein."""
    neuer_name = ' '.join((neuer_name or '').split())[:160]
    if neuer_name:
        if len(neuer_name) < 2:
            raise ElFehler('Bitte Name bzw. Organisation angeben.')
        p = ElPerson(rechtstraeger_id=rt.id, name=neuer_name, art='extern', einwilligung_veroeffentlichung=bool(einwilligung),
                     erstellt_am=jetzt(), erstellt_von=von)
        db.session.add(p)
        db.session.flush()
        return p
    p = db.session.get(ElPerson, person_id) if person_id else None
    if p is None or p.rechtstraeger_id != rt.id or p.art != 'extern':
        raise ElFehler('Beitrag Dritter: bitte Person oder Organisation auswählen oder neu eintragen.')
    return p


def taetigkeitsarten(nur_aktiv=True):
    q = ElTaetigkeitsart.query
    if nur_aktiv:
        q = q.filter_by(aktiv=True)
    return q.order_by(ElTaetigkeitsart.sort, ElTaetigkeitsart.id).all()


def aktuelle_version(art):
    return ElTaetigkeitsartVersion.query.filter_by(taetigkeitsart_id=art.id, version=art.version).one()


def art_name(art_oder_version, sprache='de'):
    if art_oder_version is None:
        return '–'
    version = art_oder_version
    if isinstance(art_oder_version, ElTaetigkeitsart):
        version = aktuelle_version(art_oder_version)
    namen = json.loads(version.namen)
    return namen.get(sprache) or namen.get('de') or '?'


def eintrag_art_name(e):
    """Name der Taetigkeitsart so, wie er beim Festschreiben galt (4.5); Entwurf: aktueller Name."""
    if e.taetigkeitsart_version_id:
        return art_name(db.session.get(ElTaetigkeitsartVersion, e.taetigkeitsart_version_id))
    return art_name(db.session.get(ElTaetigkeitsart, e.taetigkeitsart_id))


def namen_lesen(form):
    namen = {s: ' '.join((form.get(f'name_{s}') or '').split())[:80] for s in SPRACHEN}
    if len(namen['de']) < 2:
        raise ElFehler('Bitte mindestens den deutschen Namen angeben.')
    return {s: n for s, n in namen.items() if n}


def taetigkeitsart_anlegen(namen, von):
    basis = re.sub(r'[^a-z0-9]+', '_', namen['de'].lower()).strip('_')[:24] or 'art'
    schluessel, i = basis, 2
    while ElTaetigkeitsart.query.filter_by(schluessel=schluessel).first() is not None:
        schluessel, i = f'{basis}_{i}', i + 1
    sort = (db.session.query(db.func.max(ElTaetigkeitsart.sort)).scalar() or 0) + 1
    art = ElTaetigkeitsart(schluessel=schluessel, version=1, sort=sort)
    db.session.add(art)
    db.session.flush()
    db.session.add(ElTaetigkeitsartVersion(taetigkeitsart_id=art.id, version=1, gueltig_ab=jetzt(),
                                           namen=json.dumps(namen, ensure_ascii=False), von=von))
    return art


def taetigkeitsart_aendern(art, namen, von):
    """Neue Version (4.5): festgeschriebene Eintraege behalten ihre Version. Gleiche Namen -> nichts. True = neu."""
    if json.loads(aktuelle_version(art).namen) == namen:
        return False
    art.version += 1
    db.session.add(ElTaetigkeitsartVersion(taetigkeitsart_id=art.id, version=art.version, gueltig_ab=jetzt(),
                                           namen=json.dumps(namen, ensure_ascii=False), von=von))
    return True


# --------------------------------------------------------------------------------------------------------------
# Eintrag pruefen
# --------------------------------------------------------------------------------------------------------------

def jahre(e):
    return list(range(e.von.year, e.bis.year + 1))


def aufteilung_lesen(e):
    return {int(j): int(m) for j, m in json.loads(e.aufteilung).items()} if e.aufteilung else None


def pruefen(e, zum_festschreiben):
    """Prueft einen Entwurf (art 'eintrag'). Wirft ElFehler mit lesbarem Text."""
    rt = db.session.get(Rechtstraeger, e.rechtstraeger_id)
    beginn = projektbeginn(rt)
    if beginn is None:
        raise ElFehler('Bitte zuerst den Projektbeginn festlegen.')
    if e.von is None or e.bis is None:
        raise ElFehler('Bitte den Zeitraum angeben.')
    if e.bis < e.von:
        raise ElFehler('„bis“ liegt vor „von“.')
    if tage(e.von, e.bis) > MAX_TAGE:
        raise ElFehler(f'Ein Zeitraum umfasst höchstens {MAX_TAGE} Tage – bitte aufteilen.')
    if e.von < beginn:
        raise ElFehler(f'Der Zeitraum beginnt vor dem Projektbeginn ({beginn:%d.%m.%Y}).')
    if e.bis > heute():
        raise ElFehler('Der Zeitraum endet in der Zukunft – erfasst wird nur geleistete Arbeit.')
    if e.zeitraum_art not in dict(ZEITRAUM_ARTEN):
        raise ElFehler('Bitte die Art des Zeitraums wählen.')
    if e.zeitraum_art == 'tag' and e.von != e.bis:
        raise ElFehler('Ein Tag beginnt und endet am selben Datum.')
    if e.zeitraum_art == 'woche' and (e.von.weekday() != 0 or (e.bis - e.von).days != 6):
        raise ElFehler('Eine Woche läuft von Montag bis Sonntag.')
    if e.zeitraum_art == 'monat' and (e.von.day != 1 or e.bis != monatsende(e.von)):
        raise ElFehler('Ein Monat läuft vom Ersten bis zum Monatsletzten.')
    if (e.uhr_von is None) != (e.uhr_bis is None):
        raise ElFehler('Uhrzeiten bitte vollständig (von und bis) oder gar nicht angeben.')
    if e.uhr_von is not None:
        if e.von != e.bis:
            raise ElFehler('Uhrzeiten gibt es nur bei Einträgen für einen einzelnen Tag.')
        if not 0 <= e.uhr_von < e.uhr_bis <= 1440:
            raise ElFehler('Die Uhrzeit „bis“ muss nach „von“ liegen (am selben Tag).')
        if e.minuten is not None and e.minuten > e.uhr_bis - e.uhr_von:
            raise ElFehler(f'{stunden(e.minuten)} passen nicht in {uhr_text(e.uhr_von)}–{uhr_text(e.uhr_bis)}.')
    if e.minuten is None:
        if e.herkunft != 'dritter':
            raise ElFehler('Bitte die Stunden angeben.')
    elif e.minuten <= 0:
        raise ElFehler('Die Stunden müssen größer als 0 sein.')
    elif e.minuten % 15 and e.erfassungsart != 'dokumentiert':
        raise ElFehler(f'{stunden(e.minuten)}: minutengenaue Angaben gibt es nur bei „zeitlich dokumentiert“ (exakter '
                       'Zeitnachweis aus der Zeit). Sonst bitte Viertelstunden (z. B. 1,25 oder 1:15).')
    elif e.minuten > tage(e.von, e.bis) * 1440:
        raise ElFehler(f'{stunden(e.minuten)} passen nicht in {tage(e.von, e.bis)} Tag(e).')
    if len((e.taetigkeit or '').strip()) < 3:
        raise ElFehler('Bitte die Tätigkeit kurz beschreiben.')
    art = db.session.get(ElTaetigkeitsart, e.taetigkeitsart_id) if e.taetigkeitsart_id else None
    if art is None:
        raise ElFehler('Bitte die Tätigkeitsart wählen.')
    if not art.aktiv:
        raise ElFehler(f'Tätigkeitsart „{art_name(art)}“ ist deaktiviert.')
    if e.bereich_id is not None and db.session.get(FinBereich, e.bereich_id) is None:
        raise ElFehler('Unbekannter Projektbereich.')
    # --- Erfassungsart (4.2, 16.1.3) ---
    if e.erfassungsart not in dict(ERFASSUNGSARTEN):
        raise ElFehler('Bitte die Erfassungsart wählen.')
    if e.erfassungsart == 'dokumentiert' and not e.umfang_belegt:
        raise ElFehler('„Zeitlich dokumentiert“ ist nur wählbar, wenn ein Nachweis aus der Zeit auch den Umfang '
                       '(die Stunden) belegt – z. B. Zeiterfassung mit Beginn und Ende. Zeigt der Nachweis nur, dass '
                       'gearbeitet wurde (Commit, Mail), bitte „nachvollziehbar rekonstruiert“ wählen.')
    if e.erfassungsart == 'rekonstruiert' and (len((e.quelle or '').strip()) < 3 or len((e.methode or '').strip()) < 3):
        raise ElFehler('„Nachvollziehbar rekonstruiert“ braucht Quelle(n) und eine kurze Methode '
                       '(z. B. „Commits je Tag × 1,5 h, geprüft gegen Mailverlauf“).')
    if e.erfassungsart == 'geschaetzt' and len((e.schaetzgrundlage or '').strip()) < 3:
        raise ElFehler('„Geschätzt“ braucht eine Schätzgrundlage (ein Satz).')
    # --- Herkunft (5) ---
    person = db.session.get(ElPerson, e.person_id) if e.person_id else None
    if e.herkunft not in dict(HERKUENFTE):
        raise ElFehler('Bitte die Herkunft wählen.')
    if person is None or person.rechtstraeger_id != rt.id:
        raise ElFehler('Unbekannte Person.')
    if e.herkunft in ('eigen', 'ki') and person.art != 'intern':
        raise ElFehler('Eigene Arbeit gehört zur internen Person – Beiträge Dritter bitte als „Beitrag Dritter“.')
    if e.herkunft == 'ki':
        if len((e.ki_werkzeug or '').strip()) < 2 or e.ki_art not in dict(KI_ARTEN):
            raise ElFehler('KI-unterstützt: bitte Werkzeug (z. B. Claude) und Art der Unterstützung angeben.')
    elif e.ki_werkzeug or e.ki_art:
        raise ElFehler('Werkzeug und Art der KI-Unterstützung gibt es nur bei „KI-unterstützt“.')
    if e.herkunft == 'dritter':
        if person.art != 'extern':
            raise ElFehler('Beitrag Dritter: bitte die Person oder Organisation angeben.')
        if e.beitragsart not in dict(BEITRAGSARTEN):
            raise ElFehler('Beitrag Dritter: bitte die Art des Beitrags wählen.')
    elif e.beitragsart or e.buchung_id:
        raise ElFehler('Art des Beitrags und Verweis auf eine Buchung gibt es nur bei „Beitrag Dritter“.')
    if e.buchung_id is not None:
        b = db.session.get(Buchung, e.buchung_id)
        if e.beitragsart != 'beauftragt' or b is None or b.rechtstraeger_id != rt.id or b.status != 'fest':
            raise ElFehler('Verweis: bitte eine festgeschriebene Buchung desselben Rechtsträgers (nur bei „beauftragt“).')
    # --- Aufteilung von Hand (4.3) ---
    hand = aufteilung_lesen(e)
    if hand is not None:
        if len(jahre(e)) < 2:
            raise ElFehler('Eine Aufteilung gibt es nur bei Zeiträumen über den Jahreswechsel.')
        if e.minuten is None:
            raise ElFehler('Ohne bekannte Stunden gibt es keine Aufteilung von Hand.')
        if sorted(hand) != jahre(e) or any(m < 0 for m in hand.values()) or not any(hand.values()):
            raise ElFehler('Aufteilung: bitte für jedes Jahr die Minuten angeben (mindestens ein Teil größer 0).')
        if sum(hand.values()) != e.minuten:
            raise ElFehler(f'Aufteilung: die Teile ergeben {stunden(sum(hand.values()))}, der Eintrag hat '
                           f'{stunden(e.minuten)} – die Summe muss gleich bleiben.')
    if e.ersetzt_id is not None and len((e.korrektur_grund or '').strip()) < 5:
        raise ElFehler('Bitte den Grund der Korrektur angeben (mindestens 5 Zeichen).')
    if zum_festschreiben and e.erfassungsart == 'dokumentiert' and not any(n.aus_der_zeit for n in nachweise(e)):
        raise ElFehler('„Zeitlich dokumentiert“ braucht einen Nachweis aus der Zeit der Arbeit (Datei oder konkreter '
                       'Verweis, als „aus der Zeit“ markiert), der den Umfang belegt.')


def erfassungsabstand_tage(e):
    """Tage zwischen dem Ende der Arbeit und der Erfassung (16.7)."""
    return max(0, (date.fromisoformat(_utc_text(e.erfasst_am)[:10]) - (e.gesamt_bis or e.bis)).days)


# --------------------------------------------------------------------------------------------------------------
# Jahresteile (4.3)
# --------------------------------------------------------------------------------------------------------------

def teile_berechnen(e):
    """[(jahr, von, bis, minuten)] -- nach Kalendertagen, Rundungsminuten an den letzten Teil; oder von Hand.
    Teile mit 0 Minuten entfallen. Ein Eintrag in nur einem Jahr ergibt genau einen Teil."""
    gesamt = tage(e.von, e.bis)
    roh = []
    for jahr in jahre(e):
        von = max(e.von, date(jahr, 1, 1))
        bis = min(e.bis, date(jahr, 12, 31))
        roh.append((jahr, von, bis, tage(von, bis)))
    hand = aufteilung_lesen(e)
    teile = []
    vergeben = 0
    for i, (jahr, von, bis, n) in enumerate(roh):
        if e.minuten is None:
            m = None
        elif hand is not None:
            m = hand[jahr]
        elif i < len(roh) - 1:
            m = e.minuten * n // gesamt
        else:
            m = e.minuten - vergeben
        if m is not None:
            vergeben += m
            if m == 0:
                continue
        teile.append((jahr, von, bis, m))
    return teile


# --------------------------------------------------------------------------------------------------------------
# Nachweise
# --------------------------------------------------------------------------------------------------------------

def nachweise(e):
    return ElNachweis.query.filter_by(eintrag_id=e.id).order_by(ElNachweis.id).all() if e.id else []


def _nachweis_wurzel():
    return os.path.join(current_app.instance_path, 'eigenleistung')


def nachweis_pfad_absolut(n):
    return os.path.join(_nachweis_wurzel(), n.pfad)


def nachweis_datei_speichern(e, datei, von, aus_der_zeit=False, stufe='intern', beschreibung='', nachgereicht=False):
    """Datei unveraendert ablegen (Name = SHA-256, schreibgeschuetzt), Zeile anlegen (ohne Commit). Gleiche
    Dateipruefung wie bei Belegen (PDF/JPG/PNG/WebP/HEIC, hoechstens 20 MB)."""
    if stufe not in dict(STUFEN):
        raise ElFehler('Bitte die Vertraulichkeitsstufe wählen.')
    name = os.path.basename((datei.filename or '').replace('\\', '/'))[:255] or 'nachweis'
    endung = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    inhalt = datei.read(B.BELEG_MAX + 1)
    if len(inhalt) > B.BELEG_MAX:
        raise ElFehler(f'„{name}“ ist größer als 20 MB.')
    if not inhalt:
        raise ElFehler(f'„{name}“ ist leer.')
    art = B._art_erkennen(inhalt[:16], endung)
    if art is None or endung not in B.BELEG_ENDUNGEN or B.BELEG_ENDUNGEN[endung] != B.BELEG_ENDUNGEN[art]:
        raise ElFehler(f'„{name}“: erlaubt sind PDF, JPG, PNG, WebP und HEIC.')
    sha = hashlib.sha256(inhalt).hexdigest()
    rt = db.session.get(Rechtstraeger, e.rechtstraeger_id)
    if nachgereicht:
        _listen_sperre(rt)
    relativ = f'{rt.kurz}/{(e.gesamt_von or e.von).year}/{sha}.{art}'
    ziel = os.path.join(_nachweis_wurzel(), relativ)
    if not os.path.exists(ziel):
        os.makedirs(os.path.dirname(ziel), exist_ok=True)
        tmp = ziel + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(inhalt)
        os.replace(tmp, ziel)
        os.chmod(ziel, 0o444)
    n = ElNachweis(eintrag_id=e.id, art='datei', original_name=name, mime=B.BELEG_ENDUNGEN[art], groesse=len(inhalt),
                   sha256=sha, pfad=relativ, beschreibung=(beschreibung or '').strip()[:300] or None,
                   aus_der_zeit=bool(aus_der_zeit), stufe=stufe, nachgereicht=nachgereicht, hochgeladen_am=jetzt(),
                   hochgeladen_von=von)
    db.session.add(n)
    return n


def nachweis_verweis_anlegen(e, verweis, von, aus_der_zeit=False, stufe='intern', beschreibung='', nachgereicht=False):
    """Konkreter Verweis (Commit-Hash, Mail vom …, Kalendereintrag, Laborbuch S. …)."""
    verweis = ' '.join((verweis or '').split())[:500]
    if len(verweis) < 5:
        raise ElFehler('Bitte den Verweis konkret angeben (z. B. Commit-Hash, „Mail an … vom …“).')
    if stufe not in dict(STUFEN):
        raise ElFehler('Bitte die Vertraulichkeitsstufe wählen.')
    if nachgereicht:
        _listen_sperre(db.session.get(Rechtstraeger, e.rechtstraeger_id))
    n = ElNachweis(eintrag_id=e.id, art='verweis', verweis=verweis,
                   beschreibung=(beschreibung or '').strip()[:300] or None, aus_der_zeit=bool(aus_der_zeit),
                   stufe=stufe, nachgereicht=nachgereicht, hochgeladen_am=jetzt(), hochgeladen_von=von)
    db.session.add(n)
    return n


def _listen_sperre(rt):
    """Stufe EL3a: nachgereichte Nachweise und Stufen-Vorgaenge gehen ueber Listen-Pruefsummen „bis ID n“ in den
    Kettenanker ein. Die Sperre des Rechtstraegers VOR dem Einfuegen sorgt dafuer, dass die IDs in Commit-Reihenfolge
    entstehen (keine spaeter sichtbare Zeile mit kleinerer ID) -- sonst koennte ein Anker scheinbar „nicht mehr
    passen“. Gehalten bis zum Commit des Aufrufers."""
    return B._sperren(rt)


def nachweis_schluessel(n):
    """Was „derselbe Nachweis“ ist (4.4): gleiche Datei-Pruefsumme oder gleicher Verweis."""
    return ('datei', n.sha256) if n.art == 'datei' else ('verweis', _norm(n.verweis))


def aktuelle_stufe(n):
    v = ElStufeVorgang.query.filter_by(nachweis_id=n.id).order_by(ElStufeVorgang.id.desc()).first()
    return v.stufe if v else n.stufe


def stufe_aendern(n, stufe, grund, von):
    """Neuer datierter Vorgang mit Grund (16.4); die bisherige Stufe bleibt im Verlauf."""
    if stufe not in dict(STUFEN):
        raise ElFehler('Unbekannte Stufe.')
    if stufe == aktuelle_stufe(n):
        raise ElFehler('Der Nachweis hat diese Stufe schon.')
    grund = (grund or '').strip()
    if len(grund) < 5:
        raise ElFehler('Bitte den Grund der Änderung angeben (mindestens 5 Zeichen).')
    _listen_sperre(db.session.get(Rechtstraeger, db.session.get(ElEintrag, n.eintrag_id).rechtstraeger_id))
    v = ElStufeVorgang(nachweis_id=n.id, stufe=stufe, grund=grund[:300], am=jetzt(), von=von)
    db.session.add(v)
    return v


def eintrag_stufe(e):
    """Fuer Exporte erbt der Eintrag die strengste Stufe seiner Nachweise; ohne Nachweis: intern (16.4)."""
    stufen = [aktuelle_stufe(n) for n in nachweise(e)]
    return max([*stufen, 'intern'], key=lambda s: STUFE_STRENGE[s])


def nachweise_pruefen():
    fehler = []
    for n in ElNachweis.query.filter_by(art='datei'):
        pfad = nachweis_pfad_absolut(n)
        if not os.path.exists(pfad):
            fehler.append(f'Nachweis {n.id} „{n.original_name}“: Datei fehlt.')
            continue
        h = hashlib.sha256()
        with open(pfad, 'rb') as f:
            for stueck in iter(lambda: f.read(1 << 20), b''):
                h.update(stueck)
        if h.hexdigest() != n.sha256:
            fehler.append(f'Nachweis {n.id} „{n.original_name}“: Prüfsumme der Datei stimmt nicht.')
    return fehler


# --------------------------------------------------------------------------------------------------------------
# Kette + Pruefsumme
# --------------------------------------------------------------------------------------------------------------

def _utc_text(zeitpunkt):
    return B._utc_text(zeitpunkt)


def _nachweise_text(e):
    """Nachweise, die beim Festschreiben dabei waren (nachgereichte aendern die Pruefsumme nicht)."""
    return sorted([n.art, n.sha256 or '', n.verweis or '', n.original_name or '', bool(n.aus_der_zeit), n.stufe]
                  for n in ElNachweis.query.filter_by(eintrag_id=e.id, nachgereicht=False))


FELDER = ('rechtstraeger_id', 'person_id', 'art', 'jahr', 'nr', 'kette_nr', 'zeitraum_art', 'uhr_von', 'uhr_bis',
          'minuten', 'taetigkeit', 'taetigkeitsart_id', 'taetigkeitsart_version_id', 'bereich_id', 'erfassungsart',
          'umfang_belegt', 'quelle', 'methode', 'schaetzgrundlage', 'herkunft', 'ki_werkzeug', 'ki_art',
          'beitragsart', 'buchung_id', 'aufteilung', 'teil_von_id', 'teil_nr', 'teil_anzahl', 'gesamt_minuten',
          'bezug_id', 'ersetzt_id', 'korrektur_grund', 'begruendungen', 'erfasst_von', 'festgeschrieben_von')


def pruefsumme_berechnen(e, vorige):
    inhalt = {f: getattr(e, f) for f in FELDER}
    for f in ('von', 'bis', 'gesamt_von', 'gesamt_bis'):
        inhalt[f] = getattr(e, f).isoformat() if getattr(e, f) else None
    inhalt['umfang_belegt'] = bool(e.umfang_belegt)
    inhalt['erfasst_am'] = _utc_text(e.erfasst_am)
    inhalt['festgeschrieben_am'] = _utc_text(e.festgeschrieben_am)
    inhalt['nachweise'] = _nachweise_text(e)
    inhalt['vorige'] = vorige or ''
    roh = json.dumps(inhalt, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(roh.encode('utf-8')).hexdigest()


def kette_pruefen(rt):
    fehler = []
    vorige = None
    for i, e in enumerate(ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest')
                          .order_by(ElEintrag.kette_nr), 1):
        if e.kette_nr != i:
            fehler.append(f'Kette: an Stelle {i} steht Glied {e.kette_nr} ({nummer(e)}).')
        if pruefsumme_berechnen(e, vorige) != e.pruefsumme:
            fehler.append(f'{nummer(e)}: Prüfsumme stimmt nicht – Inhalt wurde nach dem Festschreiben verändert.')
        vorige = e.pruefsumme
    return fehler


def nummern_pruefen(rt):
    fehler = []
    je_jahr = defaultdict(list)
    for e in ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest'):
        je_jahr[e.jahr].append(e.nr)
    for jahr, nrn in sorted(je_jahr.items()):
        if sorted(nrn) != list(range(1, len(nrn) + 1)):
            fehler.append(f'Eintragsnummern {jahr} nicht lückenlos.')
    return fehler


# --------------------------------------------------------------------------------------------------------------
# Doppelzaehlung (4.4 + 16.2)
# --------------------------------------------------------------------------------------------------------------

@dataclass
class Posten:
    """Ein Eintrag als Ganzes (bei Jahresteilen: die ganze Gruppe) fuer die Doppelzaehlungspruefung."""
    wurzel: int
    person_id: int
    von: date
    bis: date
    uhr_von: object
    uhr_bis: object
    minuten: object
    art_id: int
    text: str
    nachweise: frozenset
    titel: str
    eintrag: object
    entwurf: bool

    @property
    def tagesgenau(self):
        return self.von == self.bis


@dataclass
class Rueckfrage:
    schluessel: str
    pruefung: str          # nachweis | grobfein
    frage: str
    bezug: str
    korrigieren: object    # fester Eintrag, der per Korrektur verkleinert werden kann (grobfein), sonst None


def stornierte_ids(rt):
    return {i for (i,) in db.session.query(ElEintrag.bezug_id).filter(
        ElEintrag.rechtstraeger_id == rt.id, ElEintrag.art == 'storno', ElEintrag.status == 'fest')}


def wurzel_id(e):
    return e.teil_von_id or e.id


def gruppe(e):
    """Alle Teile eines festgeschriebenen Eintrags (Teil 1 zuerst)."""
    w = wurzel_id(e)
    return (ElEintrag.query.filter(ElEintrag.status == 'fest', ElEintrag.art == 'eintrag',
                                   db.or_(ElEintrag.id == w, ElEintrag.teil_von_id == w))
            .order_by(ElEintrag.teil_nr, ElEintrag.id).all())


def aktive(rt):
    """Festgeschriebene, nicht stornierte Eintraege (Teile) -- Grundlage aller Auswertungen."""
    storniert = stornierte_ids(rt)
    return [e for e in ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest', art='eintrag')
            .order_by(ElEintrag.kette_nr) if e.id not in storniert]


def _titel(e):
    return f'{nummer(e)} „{e.taetigkeit}“ ({zeitraum_text(e, gesamt=True)})'


def posten_fest(rt, ohne=()):
    """Aktive feste Eintraege als Gruppen-Posten, in Festschreib-Reihenfolge."""
    gruppen = defaultdict(list)
    for e in aktive(rt):
        gruppen[wurzel_id(e)].append(e)
    erg = []
    for w, teile in gruppen.items():
        if w in ohne:
            continue
        erst = min(teile, key=lambda t: t.teil_nr or 1)
        minuten = erst.gesamt_minuten if erst.teil_anzahl else erst.minuten
        schluessel = frozenset(nachweis_schluessel(n) for t in teile for n in ElNachweis.query.filter_by(eintrag_id=t.id))
        erg.append(Posten(w, erst.person_id, erst.gesamt_von or erst.von, erst.gesamt_bis or erst.bis, erst.uhr_von,
                          erst.uhr_bis, minuten, erst.taetigkeitsart_id, erst.taetigkeit, schluessel, _titel(erst), erst,
                          False))
    return sorted(erg, key=lambda p: p.eintrag.kette_nr)


def posten_entwurf(e):
    return Posten(e.id, e.person_id, e.von, e.bis, e.uhr_von, e.uhr_bis, e.minuten, e.taetigkeitsart_id, e.taetigkeit,
                  frozenset(nachweis_schluessel(n) for n in nachweise(e)),
                  f'Entwurf „{e.taetigkeit}“ ({zeitraum_text(e)})', e, True)


def _grenzen():
    return {'tag': int(E.wert('el_grenze_tag')) * 60, 'woche': int(E.wert('el_grenze_woche')) * 60,
            'monat': int(E.wert('el_grenze_monat')) * 60}


def _ueberlappt(a, b):
    return a.von <= b.bis and b.von <= a.bis


def konflikte(p, andere, grenzen=None):
    """Prueft Posten p gegen bereits vorhandene Posten. Liefert (sperren, rueckfragen, hinweise)."""
    grenzen = grenzen or _grenzen()
    sperren, rueckfragen, hinweise = [], [], []
    for o in andere:
        if o.wurzel == p.wurzel or not _ueberlappt(p, o):
            continue
        gleiche_person = o.person_id == p.person_id
        if gleiche_person and (o.von, o.bis, o.art_id, _norm(o.text), o.minuten) == (
                p.von, p.bis, p.art_id, _norm(p.text), p.minuten):
            sperren.append(f'Gleicher Eintrag ist schon vorhanden: {o.titel}, {stunden(o.minuten)}.')
            continue
        if (gleiche_person and p.tagesgenau and o.tagesgenau and p.uhr_von is not None and o.uhr_von is not None
                and p.uhr_von < o.uhr_bis and o.uhr_von < p.uhr_bis):
            sperren.append(f'Uhrzeiten überschneiden sich mit {o.titel} '
                           f'({uhr_text(o.uhr_von)}–{uhr_text(o.uhr_bis)}).')
        a, b = sorted((p.wurzel, o.wurzel))
        if p.nachweise & o.nachweise:
            rueckfragen.append(Rueckfrage(
                f'nachweis:{a}:{b}', 'nachweis',
                f'Derselbe Nachweis hängt auch an {o.titel}. Belegt er beide Tätigkeiten '
                '(z. B. „eine Rechnung belegt zwei Tätigkeiten“)?', o.titel, None))
        if gleiche_person and o.art_id == p.art_id and (o.bis - o.von) != (p.bis - p.von):
            grob, fein = (o, p) if (o.bis - o.von) > (p.bis - p.von) else (p, o)
            rueckfragen.append(Rueckfrage(
                f'grobfein:{a}:{b}', 'grobfein',
                f'Grober und feiner Eintrag derselben Tätigkeitsart überlappen: {grob.titel} und {fein.titel}. '
                f'Ist der kürzere Zeitraum im längeren schon enthalten? Wenn ja: {grob.titel.split(" „")[0]} per '
                'Korrektur verkleinern. Wenn nein: Begründung angeben.', o.titel,
                grob.eintrag if (grob is o and not o.entwurf) else None))
    eigene = [o for o in andere if o.person_id == p.person_id and o.wurzel != p.wurzel]
    if p.tagesgenau and p.minuten:
        summe = p.minuten + sum(o.minuten or 0 for o in eigene if o.tagesgenau and o.von == p.von)
        if summe > 1440:
            sperren.append(f'Am {p.von:%d.%m.%Y} wären tagesgenau zusammen {stunden(summe)} erfasst – mehr als 24 Stunden '
                           'an einem Tag sind nicht möglich.')
    if p.minuten:
        hinweise.extend(_verteilung_hinweise(p, eigene, grenzen))
    return sperren, rueckfragen, hinweise


def _verteilung(posten, von, bis):
    """Rechnerische Tagesverteilung (16.2): Minuten je Tag, gleichmaessig ueber den Zeitraum jedes Postens -- eine
    Annahme, nie gespeichert. Liefert ({tag: minuten}, {tag: tagesgenaue minuten}, {tag: rechnerisch?})."""
    verteilt, genau, rechnerisch = defaultdict(float), defaultdict(int), defaultdict(bool)
    for o in posten:
        if not o.minuten or o.bis < von or o.von > bis:
            continue
        je_tag = o.minuten / tage(o.von, o.bis)
        tag = max(o.von, von)
        while tag <= min(o.bis, bis):
            verteilt[tag] += je_tag
            if o.tagesgenau:
                genau[tag] += o.minuten
            else:
                rechnerisch[tag] = True
            tag += timedelta(days=1)
    return verteilt, genau, rechnerisch


def _verteilung_hinweise(p, eigene, grenzen):
    hinweise = []
    alle = [*eigene, p]
    # Tage im Zeitraum von p
    verteilt, genau, rechnerisch = _verteilung(alle, p.von, p.bis)
    ueber24 = [t for t in sorted(verteilt) if verteilt[t] > 1440.0001 and genau[t] <= 1440]
    if ueber24:
        tage_text = ', '.join(f'{t:%d.%m.}' for t in ueber24[:3]) + (f' und {len(ueber24) - 3} weitere' if len(ueber24) > 3 else '')
        hinweise.append(f'Rechnerisch angenommen – keine nachgewiesene Überschneidung: gleichmäßig auf die Tage verteilte '
                        f'Wochen-/Monatseinträge ergeben am {tage_text} zusammen mehr als 24 h.')
    ueber_tag = [t for t in sorted(verteilt) if grenzen['tag'] < verteilt[t] <= 1440.0001]
    if ueber_tag:
        t = ueber_tag[0]
        zusatz = ' (rechnerisch angenommen)' if rechnerisch[t] else ''
        hinweise.append(f'Plausibilität: am {t:%d.%m.%Y} {stunden(round(verteilt[t] / 15) * 15)}{zusatz} – mehr als '
                        f'{grenzen["tag"] // 60} h am Tag.' + (f' Ebenso an {len(ueber_tag) - 1} weiteren Tag(en).'
                                                               if len(ueber_tag) > 1 else ''))
    # Wochen (Mo–So) und Monate, die p beruehrt
    montag = p.von - timedelta(days=p.von.weekday())
    while montag <= p.bis:
        v, _, r = _verteilung(alle, montag, montag + timedelta(days=6))
        summe = sum(v.values())
        if summe > grenzen['woche'] + 0.0001:
            kw = montag.isocalendar()
            zusatz = ' (rechnerisch angenommen)' if any(r.values()) else ''
            hinweise.append(f'Plausibilität: KW {kw[1]}/{kw[0]} zusammen {stunden(round(summe / 15) * 15)}{zusatz} – '
                            f'mehr als {grenzen["woche"] // 60} h in der Woche.')
        montag += timedelta(days=7)
    erster = date(p.von.year, p.von.month, 1)
    while erster <= p.bis:
        v, _, r = _verteilung(alle, erster, monatsende(erster))
        summe = sum(v.values())
        if summe > grenzen['monat'] + 0.0001:
            zusatz = ' (rechnerisch angenommen)' if any(r.values()) else ''
            hinweise.append(f'Plausibilität: {MONATE[erster.month - 1]} {erster.year} zusammen '
                            f'{stunden(round(summe / 15) * 15)}{zusatz} – mehr als {grenzen["monat"] // 60} h im Monat.')
        erster = monatsende(erster) + timedelta(days=1)
    return hinweise


def reihenfolge(entwuerfe):
    return sorted(entwuerfe, key=lambda e: (e.von, e.id))


def vorschau(rt, entwuerfe):
    """Was beim Festschreiben passiert -- je Entwurf in Festschreib-Reihenfolge: Teile, Sperren, Rueckfragen,
    Hinweise, Fehler der Vollstaendigkeitspruefung. Jeder Entwurf wird gegen die festen Eintraege und die vor ihm
    stehenden Entwuerfe geprueft -- genau wie beim Festschreiben."""
    grenzen = _grenzen()
    ersetzt = {e.ersetzt_id for e in entwuerfe if e.ersetzt_id}
    posten = posten_fest(rt, ohne=ersetzt)
    erg = []
    for e in reihenfolge(entwuerfe):
        try:
            pruefen(e, zum_festschreiben=True)
            fehler = None
        except ElFehler as f:
            fehler = str(f)
        p = posten_entwurf(e)
        sperren, rueckfragen, hinweise = konflikte(p, posten, grenzen)
        erg.append({'eintrag': e, 'fehler': fehler, 'teile': teile_berechnen(e) if not fehler else [],
                    'sperren': sperren, 'rueckfragen': rueckfragen, 'hinweise': hinweise})
        posten.append(p)
    return erg


# --------------------------------------------------------------------------------------------------------------
# Festschreiben
# --------------------------------------------------------------------------------------------------------------

def _sperren(rt):
    """Rechtstraeger-Zeile sperren wie in der Finanzverwaltung (FOR NO KEY UPDATE): serialisiert alle Festschreibungen
    -- Finanzen und Eigenleistung teilen sich die Sperre, nicht aber Nummern oder Ketten."""
    return B._sperren(rt)


def _festschreiben_eine(e, rt, von, zeitpunkt):
    stand = db.session.query(ElEintrag.status).filter_by(id=e.id).scalar() if e.id else e.status
    if e.status != 'entwurf' or stand != 'entwurf':
        raise ElFehler(f'{nummer(e) if e.nr else "Dieser Eintrag"} ist bereits festgeschrieben.')
    e.taetigkeitsart_version_id = aktuelle_version(db.session.get(ElTaetigkeitsart, e.taetigkeitsart_id)).id
    e.jahr = e.von.year
    e.nr = (db.session.query(db.func.max(ElEintrag.nr)).filter_by(rechtstraeger_id=rt.id, jahr=e.jahr, status='fest')
            .scalar() or 0) + 1
    letzte = ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest').order_by(ElEintrag.kette_nr.desc()).first()
    e.kette_nr = (letzte.kette_nr if letzte else 0) + 1
    e.festgeschrieben_am = zeitpunkt
    e.festgeschrieben_von = von
    with db.session.no_autoflush:
        e.pruefsumme = pruefsumme_berechnen(e, letzte.pruefsumme if letzte else None)
    e.status = 'fest'          # zuletzt: ab dem Flush mit status 'fest' lehnt der Trigger jede Aenderung ab
    db.session.flush()


def _teilen(e):
    """Macht aus dem Entwurf Teil 1 und legt weitere Teile als Entwuerfe an (Nachweise werden mitgefuehrt).
    Liefert alle Teile in Reihenfolge."""
    teile = teile_berechnen(e)
    if len(teile) == 1 and len(jahre(e)) == 1:
        return [e]
    gesamt_von, gesamt_bis, gesamt_minuten = e.von, e.bis, e.minuten
    alle_nachweise = nachweise(e)
    erg = []
    for i, (_jahr, von, bis, minuten) in enumerate(teile, 1):
        if i == 1:
            t = e
        else:
            t = ElEintrag(**{s: getattr(e, s) for s in (
                'rechtstraeger_id', 'person_id', 'art', 'zeitraum_art', 'taetigkeit', 'taetigkeitsart_id', 'bereich_id',
                'erfassungsart', 'umfang_belegt', 'quelle', 'methode', 'schaetzgrundlage', 'herkunft', 'ki_werkzeug',
                'ki_art', 'beitragsart', 'buchung_id', 'ersetzt_id', 'korrektur_grund', 'begruendungen', 'erfasst_am',
                'erfasst_von')}, status='entwurf', teil_von_id=e.id)
            db.session.add(t)
        t.von, t.bis, t.minuten = von, bis, minuten
        t.teil_nr, t.teil_anzahl = i, len(teile)
        t.gesamt_von, t.gesamt_bis, t.gesamt_minuten = gesamt_von, gesamt_bis, gesamt_minuten
        db.session.flush()
        if i > 1:
            for n in alle_nachweise:
                db.session.add(ElNachweis(**{s: getattr(n, s) for s in (
                    'art', 'original_name', 'mime', 'groesse', 'sha256', 'pfad', 'verweis', 'beschreibung', 'aus_der_zeit',
                    'stufe', 'nachgereicht', 'hochgeladen_am', 'hochgeladen_von')}, eintrag_id=t.id))
            db.session.flush()
        erg.append(t)
    return erg


def _storno_zeilen(original_teile, grund, von):
    erg = []
    for o in original_teile:
        s = ElEintrag(**{f: getattr(o, f) for f in (
            'rechtstraeger_id', 'person_id', 'zeitraum_art', 'von', 'bis', 'uhr_von', 'uhr_bis', 'minuten', 'taetigkeit',
            'taetigkeitsart_id', 'bereich_id', 'erfassungsart', 'umfang_belegt', 'quelle', 'methode', 'schaetzgrundlage',
            'herkunft', 'ki_werkzeug', 'ki_art', 'beitragsart', 'buchung_id', 'teil_nr', 'teil_anzahl', 'gesamt_von',
            'gesamt_bis', 'gesamt_minuten')}, art='storno', status='entwurf', bezug_id=o.id,
            korrektur_grund=grund[:300], erfasst_am=jetzt(), erfasst_von=von)
        db.session.add(s)
        erg.append(s)
    db.session.flush()
    return erg


def festschreiben(entwuerfe, von, begruendungen=None):
    """Schreibt Entwuerfe fest -- alle oder keiner (bei ElFehler macht der Aufrufer rollback, sonst commit).
    begruendungen: {schluessel: text} fuer die Rueckfragen aus vorschau(). Liefert alle neu festen Zeilen
    (Storni, Teile) in Festschreib-Reihenfolge."""
    if not entwuerfe:
        return []
    begruendungen = begruendungen or {}
    rt = _sperren(db.session.get(Rechtstraeger, entwuerfe[0].rechtstraeger_id))
    zeitpunkt = jetzt()
    grenzen = _grenzen()
    reihe = reihenfolge(entwuerfe)
    ersetzt = {e.ersetzt_id for e in reihe if e.ersetzt_id}
    posten = posten_fest(rt, ohne=ersetzt)
    neu = []
    for e in reihe:
        try:
            stand = db.session.query(ElEintrag.status).filter_by(id=e.id).scalar()
            if e.status != 'entwurf' or stand != 'entwurf' or e.art != 'eintrag':
                raise ElFehler('ist bereits festgeschrieben.')
            pruefen(e, zum_festschreiben=True)
            p = posten_entwurf(e)
            sperren, rueckfragen, _ = konflikte(p, posten, grenzen)
            if sperren:
                raise ElFehler(' '.join(sperren))
            texte = []
            for r in rueckfragen:
                t = ' '.join((begruendungen.get(r.schluessel) or '').split())
                if len(t) < 5:
                    raise ElFehler(f'Rückfrage ohne Begründung – {r.frage}')
                texte.append({'schluessel': r.schluessel, 'pruefung': r.pruefung, 'bezug': r.bezug, 'text': t[:500]})
            e.begruendungen = json.dumps(texte, ensure_ascii=False, sort_keys=True) if texte else None
            if e.ersetzt_id:
                original = db.session.get(ElEintrag, e.ersetzt_id)
                if original is None or original.status != 'fest' or original.art != 'eintrag':
                    raise ElFehler('Der zu berichtigende Eintrag ist nicht festgeschrieben.')
                if original.id in stornierte_ids(rt):
                    raise ElFehler(f'{nummer(original)} ist bereits storniert – die Korrektur ist schon erfolgt.')
                for s in _storno_zeilen(gruppe(original), e.korrektur_grund.strip(), von):
                    _festschreiben_eine(s, rt, von, zeitpunkt)
                    neu.append(s)
            for t in _teilen(e):
                _festschreiben_eine(t, rt, von, zeitpunkt)
                neu.append(t)
            posten.append(p)
        except ElFehler as f:
            raise ElFehler(f'„{e.taetigkeit}“ ({zeitraum_text(e)}): {f}') from None
    return neu


# --------------------------------------------------------------------------------------------------------------
# Korrektur
# --------------------------------------------------------------------------------------------------------------

def ist_storniert(e):
    return ElEintrag.query.filter_by(bezug_id=e.id, art='storno', status='fest').first() is not None


def berichtigung_entwurf(e):
    w = wurzel_id(e)
    return ElEintrag.query.filter_by(ersetzt_id=w, status='entwurf').first()


def korrigierbar(e):
    """(ja/nein, Grund)."""
    if e.status != 'fest':
        return False, 'Entwürfe werden direkt bearbeitet.'
    if e.art == 'storno':
        return False, 'Ein Storno wird nicht korrigiert.'
    if ist_storniert(e):
        return False, 'Bereits storniert.'
    if berichtigung_entwurf(e) is not None:
        return False, 'Es gibt schon einen Berichtigungs-Entwurf – bitte diesen bearbeiten oder löschen.'
    return True, ''


def stornieren(e, grund, von):
    """Nur stornieren (ohne berichtigten Eintrag): alle Teile, in einer Transaktion. Aufrufer committet."""
    ok, warum = korrigierbar(e)
    if not ok:
        raise ElFehler(warum)
    grund = (grund or '').strip()
    if len(grund) < 5:
        raise ElFehler('Bitte den Grund angeben (mindestens 5 Zeichen).')
    rt = _sperren(db.session.get(Rechtstraeger, e.rechtstraeger_id))
    if ist_storniert(e):
        raise ElFehler('Bereits storniert – der Eintrag wurde gerade an anderer Stelle korrigiert.')
    zeitpunkt = jetzt()
    neu = _storno_zeilen(gruppe(e), grund, von)
    for s in neu:
        _festschreiben_eine(s, rt, von, zeitpunkt)
    return neu


def berichtigung_anlegen(e, grund, von):
    """Legt einen Berichtigungs-Entwurf an (ganzer urspruenglicher Eintrag, Nachweise werden uebernommen). Das Storno
    entsteht erst beim Festschreiben der Berichtigung -- in derselben Transaktion. Aufrufer committet."""
    ok, warum = korrigierbar(e)
    if not ok:
        raise ElFehler(warum)
    grund = (grund or '').strip()
    if len(grund) < 5:
        raise ElFehler('Bitte den Grund der Korrektur angeben (mindestens 5 Zeichen).')
    teile = gruppe(e)
    erst = teile[0]
    d = ElEintrag(**{f: getattr(erst, f) for f in (
        'rechtstraeger_id', 'person_id', 'zeitraum_art', 'uhr_von', 'uhr_bis', 'taetigkeit', 'taetigkeitsart_id',
        'bereich_id', 'erfassungsart', 'umfang_belegt', 'quelle', 'methode', 'schaetzgrundlage', 'herkunft', 'ki_werkzeug',
        'ki_art', 'beitragsart', 'buchung_id')}, art='eintrag', status='entwurf',
        von=erst.gesamt_von or erst.von, bis=erst.gesamt_bis or erst.bis,
        minuten=erst.gesamt_minuten if erst.teil_anzahl else erst.minuten,
        ersetzt_id=erst.id, korrektur_grund=grund[:300], erfasst_am=jetzt(), erfasst_von=von)
    db.session.add(d)
    db.session.flush()
    for n in ElNachweis.query.filter_by(eintrag_id=erst.id).order_by(ElNachweis.id):
        db.session.add(ElNachweis(**{s: getattr(n, s) for s in (
            'art', 'original_name', 'mime', 'groesse', 'sha256', 'pfad', 'verweis', 'beschreibung', 'aus_der_zeit',
            'hochgeladen_am', 'hochgeladen_von')}, stufe=aktuelle_stufe(n), nachgereicht=False, eintrag_id=d.id))
    db.session.flush()
    return d


def entwurf_loeschen(e):
    if e.status != 'entwurf':
        raise ElFehler('Nur Entwürfe können gelöscht werden.')
    for n in nachweise(e):
        db.session.delete(n)
    for v in ElVormerkung.query.filter_by(eintrag_id=e.id):     # Stufe EL2b
        db.session.delete(v)
    db.session.flush()          # Kinder zuerst (Fremdschluessel; PostgreSQL ordnet sonst falsch)
    db.session.delete(e)


def verlauf(e):
    """[(zeitpunkt, text, art, eintrag_oder_None)] fuer die Detailseite."""
    erg = [(e.erfasst_am, f'erfasst von {e.erfasst_von or "?"}', 'neutral', None)]
    if e.status == 'fest':
        erg.append((e.festgeschrieben_am, f'{nummer(e)} festgeschrieben', 'gut', None))
    if e.ersetzt_id:
        alt = db.session.get(ElEintrag, e.ersetzt_id)
        erg.append((e.festgeschrieben_am or e.erfasst_am, f'berichtigt {nummer(alt)} – Grund: „{e.korrektur_grund}“',
                    'gut', alt))
    if e.art == 'storno':
        o = db.session.get(ElEintrag, e.bezug_id)
        erg.append((e.festgeschrieben_am, f'hebt {nummer(o)} auf – Grund: „{e.korrektur_grund}“', 'rot', o))
    for s in ElEintrag.query.filter_by(bezug_id=e.id, art='storno', status='fest'):
        erg.append((s.festgeschrieben_am, f'{nummer(s)} Storno – Grund: „{s.korrektur_grund}“', 'rot', s))
    if e.status == 'fest':
        for n in ElEintrag.query.filter_by(ersetzt_id=wurzel_id(e), status='fest'):
            erg.append((n.festgeschrieben_am, f'{nummer(n)} berichtigter Eintrag', 'gut', n))
    for n in nachweise(e):
        if n.nachgereicht:
            erg.append((n.hochgeladen_am, f'Nachweis nachgereicht: {n.original_name or n.verweis}', 'neutral', None))
        for v in ElStufeVorgang.query.filter_by(nachweis_id=n.id).order_by(ElStufeVorgang.id):
            erg.append((v.am, f'Stufe „{wahl_text(STUFEN, v.stufe)}“ für {n.original_name or n.verweis} – '
                              f'Grund: „{v.grund}“', 'neutral', None))
    return sorted(erg, key=lambda z: B._utc_text(z[0]) or '')


# --------------------------------------------------------------------------------------------------------------
# Liste + Pruefung
# --------------------------------------------------------------------------------------------------------------

def suche(rt, jahr=None, status='', text=''):
    q = ElEintrag.query.filter_by(rechtstraeger_id=rt.id)
    if status in ('entwurf', 'fest'):
        q = q.filter_by(status=status)
    if jahr:
        q = q.filter(db.or_(ElEintrag.jahr == jahr, db.and_(ElEintrag.status == 'entwurf',
                                                             ElEintrag.von <= date(jahr, 12, 31),
                                                             ElEintrag.bis >= date(jahr, 1, 1))))
    if text:
        q = q.filter(ElEintrag.taetigkeit.ilike(f'%{text}%'))
    return q.order_by(ElEintrag.status.desc(), ElEintrag.von.desc(), ElEintrag.id.desc()).limit(500).all()


def entwuerfe(rt):
    return ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='entwurf').order_by(ElEintrag.von, ElEintrag.id).all()


def summen(eintraege):
    """Minuten: gesamt und je Erfassungsart nur DEINE Arbeit (eigen + KI-unterstuetzt); Beitraege Dritter immer
    getrennt (Spezifikation 5), mit Anzahl „Umfang unbekannt“."""
    s = {'gesamt': 0, 'unbekannt': 0, **{k: 0 for k, _ in ERFASSUNGSARTEN}, **{k: 0 for k, _ in HERKUENFTE}}
    for e in eintraege:
        if e.minuten is None:
            s['unbekannt'] += 1
            continue
        s[e.herkunft] += e.minuten
        if e.herkunft != 'dritter':
            s['gesamt'] += e.minuten
            s[e.erfassungsart] += e.minuten
    return s


def _bw_kette(rt):
    from omn.eigenleistung_bewertung import bw_kette_pruefen
    return bw_kette_pruefen(rt)


def pruefung(rt):
    """[(gruppe, erklaerung, [(titel, zustand ok|fehler|hinweis, [meldungen])])]"""
    from omn.eigenleistung_schutz import TRIGGER, trigger_vorhanden

    def punkt(titel, fehler, hinweis=False):
        return (titel, ('hinweis' if hinweis else 'fehler') if fehler else 'ok', fehler)

    aktiv = aktive(rt)
    # Jahresteile ergeben die Summe
    teil_fehler = []
    gruppen = defaultdict(list)
    for e in ElEintrag.query.filter(ElEintrag.rechtstraeger_id == rt.id, ElEintrag.status == 'fest',
                                    ElEintrag.art == 'eintrag', ElEintrag.teil_anzahl.isnot(None)):
        gruppen[wurzel_id(e)].append(e)
    for teile in gruppen.values():
        erst = min(teile, key=lambda t: t.teil_nr)
        if len(teile) != erst.teil_anzahl or sorted(t.teil_nr for t in teile) != list(range(1, len(teile) + 1)):
            teil_fehler.append(f'{nummer(erst)}: {len(teile)} von {erst.teil_anzahl} Teilen vorhanden.')
        elif erst.gesamt_minuten is not None and sum(t.minuten for t in teile) != erst.gesamt_minuten:
            teil_fehler.append(f'{nummer(erst)}: Teile ergeben {stunden(sum(t.minuten for t in teile))} statt '
                               f'{stunden(erst.gesamt_minuten)}.')
        for t in teile:
            if t.von.year != t.bis.year or t.jahr != t.von.year:
                teil_fehler.append(f'{nummer(t)}: Teil liegt nicht in genau einem Jahr.')
    # Doppelzaehlung nachrechnen: jeder Eintrag gegen die vor ihm festgeschriebenen (wie beim Festschreiben)
    doppel_fehler = []
    posten = []
    grenzen = _grenzen()
    for p in posten_fest(rt):
        sperren, rueckfragen, _ = konflikte(p, posten, grenzen)
        doppel_fehler += [f'{p.titel}: {s}' for s in sperren]
        gespeichert = {b['schluessel'] for b in json.loads(p.eintrag.begruendungen or '[]')}
        for r in rueckfragen:
            if r.schluessel not in gespeichert:
                doppel_fehler.append(f'{p.titel}: Rückfrage ohne gespeicherte Begründung ({r.pruefung}, {r.bezug}).')
        posten.append(p)
    # Pflichtangaben je Erfassungsart
    art_fehler = []
    for e in aktiv:
        if e.erfassungsart == 'dokumentiert':
            if not e.umfang_belegt or not any(n.aus_der_zeit and not n.nachgereicht for n in nachweise(e)):
                art_fehler.append(f'{nummer(e)}: „zeitlich dokumentiert“ ohne Nachweis aus der Zeit, der den Umfang belegt.')
        elif e.erfassungsart == 'rekonstruiert' and not ((e.quelle or '').strip() and (e.methode or '').strip()):
            art_fehler.append(f'{nummer(e)}: „rekonstruiert“ ohne Quelle/Methode.')
        elif e.erfassungsart == 'geschaetzt' and not (e.schaetzgrundlage or '').strip():
            art_fehler.append(f'{nummer(e)}: „geschätzt“ ohne Schätzgrundlage.')
    beginn = projektbeginn(rt)
    vorher = [f'{nummer(e)} beginnt am {e.von:%d.%m.%Y}, vor dem Projektbeginn {beginn:%d.%m.%Y} – bleibt gültig.'
              for e in vor_projektbeginn(rt, beginn)] if beginn else []
    vorhanden = trigger_vorhanden(db.session.connection())
    fehlend = [f'Schutz-Trigger „{t}“ fehlt.' for t in TRIGGER if t not in vorhanden]
    alt = [f'Entwurf „{e.taetigkeit}“ ({zeitraum_text(e)}) ist seit über {ENTWURF_MAHNEN_TAGE} Tagen offen.'
           for e in entwuerfe(rt)
           if (heute() - date.fromisoformat(_utc_text(e.erfasst_am)[:10])).days > ENTWURF_MAHNEN_TAGE]
    return [
        ('Unveränderbarkeit', 'Eigene Prüfsummen-Kette der Eigenleistung (getrennt von der Buchungskette), lückenlose '
         'Nummern je Jahr, Datenbank-Trigger.',
         [punkt('Kette der Einträge vollständig und unverändert', kette_pruefen(rt)),
          punkt('Eintragsnummern je Jahr lückenlos', nummern_pruefen(rt)),
          punkt('Bewertungsversionen BW-n vollständig und unverändert', _bw_kette(rt)),
          punkt('Schutz-Trigger vorhanden', fehlend)]),
        ('Rechenregeln', 'Jahresteile, Doppelzählung (Sperren und Rückfragen mit Begründung), Pflichtangaben je '
         'Erfassungsart.',
         [punkt('Jahresteile ergeben exakt die Summe', teil_fehler),
          punkt('Doppelzählungs-Regeln eingehalten', doppel_fehler),
          punkt('Pflichtangaben je Erfassungsart vorhanden', art_fehler)]),
        ('Nachweise und Rahmen', 'Nachweisdateien vorhanden und unverändert; Einträge vor dem Projektbeginn werden '
         'gemeldet, nie entfernt.',
         [punkt('Nachweisdateien vorhanden, Prüfsummen stimmen', nachweise_pruefen()),
          punkt('Alle Einträge ab dem Projektbeginn', vorher, hinweis=True),
          punkt('Keine alten Entwürfe', alt, hinweis=True)]),
        _ergebnisse_pruefung(rt),
        _jahresstand_pruefung(rt),
    ]


def _jahresstand_pruefung(rt):
    """Stufe EL3a: Jahresstaende (Kette, Schnappschuss == Rekonstruktion) und externe Kettenanker."""
    from omn import eigenleistung_anker as EA
    from omn import eigenleistung_jahresstand as JS
    from omn import finanz_wiederherstellung as W

    def punkt(titel, fehler, hinweis=False):
        return (titel, ('hinweis' if hinweis else 'fehler') if fehler else 'ok', fehler)

    w = W.letztes_ergebnis(current_app.instance_path)
    el = (w or {}).get('eigenleistung')
    if w is None:
        wieder = ['Noch kein Wiederherstellungstest gelaufen (wöchentlich auf dem Server).']
    elif el is None:
        wieder = ['Letzter Wiederherstellungstest noch ohne Abschnitt Eigenleistung (vor Stufe EL3a).']
    else:
        wieder = [f'Wiederherstellungstest {(w.get("zeitpunkt") or "")[:10]}: {f}' for f in el.get('fehler', [])]
    from omn import veroeffentlichung_el as VE
    punkte = [punkt(t, f, h) for t, f, h in JS.pruefpunkte(rt) + EA.pruefpunkte(rt) + VE.pruefpunkte(rt)]
    if el is None:
        titel = 'Wiederherstellungstest der Eigenleistung'
    else:
        g = el.get('geprueft') or {}
        n = len(g.get('nachweis') or []) + len(g.get('fundstelle') or [])
        titel = (f'Wiederherstellungstest vom {(w.get("zeitpunkt") or "")[:10]}: Ketten und Jahresstände geprüft, '
                 f'{n} Datei(en) aus der Sicherung gelesen und mit Prüfsumme bestätigt')
    punkte.append(punkt(titel, wieder, hinweis=w is None or el is None))
    return ('Jahresstände und Kettenanker', 'Eingefrorene Jahresstände mit eigener Prüfsummen-Kette (jeder Stand wird '
            'aus den Vorgängen bis zu seinen Kettenpositionen nachgerechnet), täglich ein Kettenanker (auch ohne Änderung; '
            'extern verankert erst durch die Wochenmail und die MCC-Ablage) über alle '
            'vier Ketten und die Listen der nachgereichten Nachweise und Stufen-Vorgänge, wöchentlicher '
            'Wiederherstellungstest. Seit Stufe EL3c1 trägt jeder Anker zusätzlich die Mappen-Wurzel (gesalzener '
            'Hash-Baum über alle unveränderlichen Bausteine): Sie wird hier aus den Ursprungsdaten nachgerechnet und ist '
            'die Grundlage der Nachweismappe, die Dritte ohne Serverzugang prüfen.', punkte)


def _ergebnisse_pruefung(rt):
    from omn.eigenleistung_ergebnisse import pruefung as er_pruefung
    return er_pruefung(rt)
