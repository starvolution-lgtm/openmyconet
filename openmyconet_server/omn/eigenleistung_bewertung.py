"""eigenleistung_bewertung.py -- Stufe EL1b (06.12.2026): Stundensaetze, Bewertungsversionen BW-n, Auswertungen.

Spezifikation V2.2 (Kontrollzentrum 03_Website_Backend/Buchhaltung/Arbeitsleistung), Abschnitte 7, 10, 16.2, 16.3:
- Satzversionen (`el_stundensatz`): gueltig ab, Cent je Stunde, Begruendung; nie geaendert, nur neu angelegt. Kein
  Vorgabewert -- ohne Satz wird nur dokumentiert.
- Bewertungsversionen (`el_bewertung`, BW-1, BW-2 ...): frieren ein, welche Satzversionen gelten; eigene
  Pruefsummen-Kette, Trigger. Eine neue Satzversion wirkt erst mit einer neuen Bewertungsversion.
- Der Wert eines Eintrags ist immer „Eintrag x BW-n“, berechnet aus festgeschriebenen Daten, nie gespeichert.

Festlegungen (Technik, im Testbericht EL1b offen benannt):
- Bewertet wird nur DEINE Arbeitszeit: eigene Arbeitsleistung und eigene KI-unterstuetzte Arbeitsleistung. Beitraege
  Dritter werden nicht bewertet (Robby 06.12.2026: sie erhoehen die persoenliche Eigenleistung nie).
- Massgeblich ist der Satz, der am ersten Tag des Eintrags (bei Jahresteilen: des Teils) gilt. Satzwechsel innerhalb
  eines Wochen-/Monatseintrags werden nicht rechnerisch aufgeteilt -- der Wert bleibt so aus erfassten Daten ableitbar.
- Ein Satz je Taetigkeitsart (technisch vorgesehen) geht dem einheitlichen Satz vor, wenn beide gelten.
- Cent je Teil: Minuten x Satz / 60, kaufmaennisch auf ganze Cent gerundet; die Summe ist die Summe der Teile.

Kalkulatorisch: nichts hier liest oder schreibt Finanztabellen (ausser der gemeinsamen Rechtstraeger-Sperre).
"""
import hashlib
import json
from collections import defaultdict
from datetime import date, timedelta

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn.extensions import db
from omn.models import ElBewertung, ElStundensatz, ElTaetigkeitsart, FinBereich, Rechtstraeger

AUFWAND_HINWEIS = ('Der kalkulatorische Wert misst den Aufwand (Stunden × Satz). Er ist nicht der Marktwert eines '
                   'Ergebnisses und unabhängig von einer vereinbarten Vergütung.')
BEWERTET = ('eigen', 'ki')                       # nur deine Arbeitszeit; Beitraege Dritter werden nicht bewertet
SATZ_MAX_CENT = 100000                           # 1.000 €/h -- reine Plausibilitaetsgrenze gegen Tippfehler
MONATE = ('Jan', 'Feb', 'Mär', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez')


class BewertungFehler(EL.ElFehler):
    pass


def bw_nummer(bw):
    return f'BW-{bw.nr}' if bw is not None else '–'


# --------------------------------------------------------------------------------------------------------------
# Stundensaetze (Satzversionen)
# --------------------------------------------------------------------------------------------------------------

def saetze(rt):
    return (ElStundensatz.query.filter_by(rechtstraeger_id=rt.id)
            .order_by(ElStundensatz.gueltig_ab, ElStundensatz.id).all())


def satz_anlegen(rt, gueltig_ab, cent_pro_stunde, begruendung, von, taetigkeitsart_id=None):
    """Neue Satzversion (Aufrufer committet + protokolliert). Nie aendern: eine Korrektur ist eine weitere Version."""
    begruendung = ' '.join((begruendung or '').split())
    if not isinstance(gueltig_ab, date):
        raise BewertungFehler('Bitte „gültig ab“ angeben.')
    if not 0 < int(cent_pro_stunde) <= SATZ_MAX_CENT:
        raise BewertungFehler('Der Satz muss größer als 0 und höchstens 1.000 € je Stunde sein.')
    if len(begruendung) < 5:
        raise BewertungFehler('Bitte eine Begründung angeben (mindestens 5 Zeichen), z. B. die Grundlage des Satzes.')
    if taetigkeitsart_id is not None and db.session.get(ElTaetigkeitsart, taetigkeitsart_id) is None:
        raise BewertungFehler('Unbekannte Tätigkeitsart.')
    s = ElStundensatz(rechtstraeger_id=rt.id, taetigkeitsart_id=taetigkeitsart_id, gueltig_ab=gueltig_ab,
                      cent_pro_stunde=int(cent_pro_stunde), begruendung=begruendung[:500], angelegt_am=EL.jetzt(),
                      angelegt_von=von)
    db.session.add(s)
    db.session.flush()
    return s


def _satz_daten(s):
    return {'id': s.id, 'taetigkeitsart_id': s.taetigkeitsart_id, 'gueltig_ab': s.gueltig_ab.isoformat(),
            'cent_pro_stunde': s.cent_pro_stunde}


# --------------------------------------------------------------------------------------------------------------
# Bewertungsversionen BW-n (eigene Kette)
# --------------------------------------------------------------------------------------------------------------

def bewertungen(rt):
    return ElBewertung.query.filter_by(rechtstraeger_id=rt.id).order_by(ElBewertung.nr).all()


def aktuelle_bewertung(rt):
    return ElBewertung.query.filter_by(rechtstraeger_id=rt.id).order_by(ElBewertung.nr.desc()).first()


def bewertung_nach_nr(rt, nr):
    return ElBewertung.query.filter_by(rechtstraeger_id=rt.id, nr=nr).first()


def bw_saetze(bw):
    return json.loads(bw.saetze) if bw is not None else []


def neue_saetze_seit(rt, bw):
    """Satzversionen, die noch in keiner Bewertungsversion stehen (wirken erst mit einer neuen BW)."""
    drin = {s['id'] for s in bw_saetze(bw)}
    return [s for s in saetze(rt) if s.id not in drin]


def bw_pruefsumme(bw, vorige):
    inhalt = {'rechtstraeger_id': bw.rechtstraeger_id, 'nr': bw.nr, 'saetze': json.loads(bw.saetze),
              'grund': bw.grund, 'angelegt_am': EL._utc_text(bw.angelegt_am), 'angelegt_von': bw.angelegt_von,
              'vorige': vorige or ''}
    roh = json.dumps(inhalt, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(roh.encode('utf-8')).hexdigest()


def bewertung_anlegen(rt, grund, von):
    """Neue Bewertungsversion mit allen bis jetzt angelegten Satzversionen (Aufrufer committet + protokolliert).
    Sperrt den Rechtstraeger wie das Festschreiben, damit zwei gleichzeitige BW nicht dieselbe Nummer bekommen."""
    grund = ' '.join((grund or '').split())
    if len(grund) < 5:
        raise BewertungFehler('Bitte den Grund der neuen Bewertungsversion angeben (mindestens 5 Zeichen).')
    rt = B._sperren(db.session.get(Rechtstraeger, rt.id))
    alle = saetze(rt)
    if not alle:
        raise BewertungFehler('Es gibt noch keinen Stundensatz – zuerst eine Satzversion anlegen.')
    letzte = aktuelle_bewertung(rt)
    daten = [_satz_daten(s) for s in alle]
    if letzte is not None and bw_saetze(letzte) == daten:
        raise BewertungFehler(f'Seit {bw_nummer(letzte)} gibt es keine neue Satzversion – eine neue Bewertungsversion '
                              'würde nichts ändern.')
    bw = ElBewertung(rechtstraeger_id=rt.id, nr=(letzte.nr if letzte else 0) + 1,
                     saetze=json.dumps(daten, ensure_ascii=False, sort_keys=True), grund=grund[:500],
                     angelegt_am=EL.jetzt(), angelegt_von=von)
    bw.pruefsumme = bw_pruefsumme(bw, letzte.pruefsumme if letzte else None)
    db.session.add(bw)
    db.session.flush()
    return bw


def bw_kette_pruefen(rt):
    fehler, vorige = [], None
    for i, bw in enumerate(bewertungen(rt), 1):
        if bw.nr != i:
            fehler.append(f'Bewertungsversionen: an Stelle {i} steht BW-{bw.nr}.')
        if bw_pruefsumme(bw, vorige) != bw.pruefsumme:
            fehler.append(f'{bw_nummer(bw)}: Prüfsumme stimmt nicht – Inhalt wurde nachträglich verändert.')
        vorige = bw.pruefsumme
    return fehler


# --------------------------------------------------------------------------------------------------------------
# Wert eines Eintrags: Eintrag x BW-n
# --------------------------------------------------------------------------------------------------------------

def satz_fuer(bw, taetigkeitsart_id, stichtag):
    """Der in BW geltende Satz (dict) fuer Taetigkeitsart + Stichtag, oder None. Spezifisch vor einheitlich; innerhalb
    gilt die spaeteste Version (gueltig ab, dann Anlage-Reihenfolge)."""
    passend = [s for s in bw_saetze(bw) if date.fromisoformat(s['gueltig_ab']) <= stichtag]
    for auswahl in ([s for s in passend if s['taetigkeitsart_id'] == taetigkeitsart_id],
                    [s for s in passend if s['taetigkeitsart_id'] is None]):
        if auswahl:
            return max(auswahl, key=lambda s: (s['gueltig_ab'], s['id']))
    return None


def wert(e, bw):
    """(cent oder None, satz oder None). None: nicht bewertet (Dritter, Umfang unbekannt, kein Satz am Stichtag)."""
    if bw is None or e.herkunft not in BEWERTET or e.minuten is None:
        return None, None
    s = satz_fuer(bw, e.taetigkeitsart_id, e.von)
    if s is None:
        return None, None
    return (e.minuten * s['cent_pro_stunde'] + 30) // 60, s


def bewertung_summe(eintraege, bw):
    """{'cent', 'bewertete_minuten', 'ohne_satz_minuten'} -- nur deine Arbeitszeit (eigen + KI-unterstuetzt)."""
    erg = {'cent': 0, 'bewertete_minuten': 0, 'ohne_satz_minuten': 0}
    for e in eintraege:
        if e.herkunft not in BEWERTET or e.minuten is None:
            continue
        cent, _ = wert(e, bw)
        if cent is None:
            erg['ohne_satz_minuten'] += e.minuten
        else:
            erg['cent'] += cent
            erg['bewertete_minuten'] += e.minuten
    return erg


# --------------------------------------------------------------------------------------------------------------
# Auswertungen (Abschnitt 10)
# --------------------------------------------------------------------------------------------------------------

def eintraege_jahr(rt, jahr):
    return [e for e in EL.aktive(rt) if e.jahr == jahr]


def jahre_mit_daten(rt):
    beginn = EL.projektbeginn(rt)
    erstes = min([e.jahr for e in EL.aktive(rt)] + ([beginn.year] if beginn else []), default=EL.heute().year)
    return list(range(EL.heute().year, erstes - 1, -1))


def _gruppiert(eintraege, schluessel):
    """{schluessel: {'eigen': min, 'dritter': min}} -- eigene Zeit (eigen + KI) und Dritte getrennt."""
    erg = defaultdict(lambda: {'eigen': 0, 'dritter': 0})
    for e in eintraege:
        if e.minuten is None:
            continue
        erg[schluessel(e)]['dritter' if e.herkunft == 'dritter' else 'eigen'] += e.minuten
    return erg


def monatsverlauf(eintraege, jahr):
    """Je Monat deine Zeit getrennt nach „im Monat erfasst“ (Eintrag liegt ganz im Monat) und „rechnerisch angenommen“
    (Anteil monatsuebergreifender Eintraege, gleichmaessig nach Kalendertagen verteilt -- eine Annahme, 16.2). Die
    beiden Werte werden nie zu einer Zahl zusammengezaehlt. Massgeblich ist der ganze Eintrag: ein Jahresteil ist
    selbst schon nach Kalendertagen verteilt (Eintrag ueber den Jahreswechsel) und zaehlt daher als rechnerisch."""
    monate = [{'erfasst': 0, 'rechnerisch': 0.0} for _ in range(12)]
    for e in eintraege:
        if e.herkunft not in BEWERTET or not e.minuten:
            continue
        von, bis = e.gesamt_von or e.von, e.gesamt_bis or e.bis
        if (von.year, von.month) == (bis.year, bis.month):
            monate[e.von.month - 1]['erfasst'] += e.minuten
            continue
        je_tag = e.minuten / EL.tage(e.von, e.bis)
        tag = e.von
        while tag <= e.bis:
            if tag.year == jahr:
                monate[tag.month - 1]['rechnerisch'] += je_tag
            tag += timedelta(days=1)
    for m in monate:
        m['rechnerisch'] = round(m['rechnerisch'])
    return monate


def jahresauswertung(rt, jahr, bw):
    eintraege = eintraege_jahr(rt, jahr)
    arten = {a.id: a for a in ElTaetigkeitsart.query.all()}
    bereiche = {b.id: b.name for b in FinBereich.query.all()}
    je_art = _gruppiert(eintraege, lambda e: e.taetigkeitsart_id)
    je_bereich = _gruppiert(eintraege, lambda e: e.bereich_id)
    monate = monatsverlauf(eintraege, jahr)
    return {
        'jahr': jahr, 'anzahl': len(eintraege), 'summen': EL.summen(eintraege), 'wert': bewertung_summe(eintraege, bw),
        'je_art': sorted(((EL.art_name(arten.get(k)), v) for k, v in je_art.items()),
                         key=lambda x: (-x[1]['eigen'], x[0])),
        'je_bereich': sorted((((bereiche.get(k) or 'ohne Bereich') if k else 'ohne Bereich', v)
                              for k, v in je_bereich.items()), key=lambda x: (-x[1]['eigen'], x[0])),
        'monate': monate, 'monat_max': max([max(m['erfasst'], m['rechnerisch']) for m in monate] + [1]),
    }


def seit_projektbeginn(rt, bw):
    """Je Jahr (neueste zuerst) deine Stunden nach Erfassungsart, Dritte getrennt, Wert nach BW; dazu die Summe.
    Jahresstaende mit Standnummer: omn/eigenleistung_jahresstand.py."""
    zeilen = []
    for jahr in jahre_mit_daten(rt):
        eintraege = eintraege_jahr(rt, jahr)
        zeilen.append({'jahr': jahr, 'summen': EL.summen(eintraege), 'wert': bewertung_summe(eintraege, bw)})
    gesamt = {'summen': EL.summen(EL.aktive(rt)), 'wert': bewertung_summe(EL.aktive(rt), bw)}
    groesstes = max([z['summen']['gesamt'] for z in zeilen] + [1])
    return zeilen, gesamt, groesstes


def nachrichtlich(rt, jahr):
    """Daten fuer den nachrichtlichen Kasten in der Finanz-Jahresuebersicht (10): liest nur el_*-Tabellen."""
    from omn.models import ElRahmen
    if rt is None or ElRahmen.query.filter_by(rechtstraeger_id=rt.id).first() is None:
        return None
    eintraege = eintraege_jahr(rt, jahr)
    bw = aktuelle_bewertung(rt)
    return {'summen': EL.summen(eintraege), 'bw': bw, 'wert': bewertung_summe(eintraege, bw) if bw else None}
