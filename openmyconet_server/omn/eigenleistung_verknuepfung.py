"""eigenleistung_verknuepfung.py -- Verknuepfung Eintrag <-> Ergebnis, Auswertung je Ergebnis, Jahresuebersicht
„nach Ergebnis“, historischer Stand (Stufe EL2b, 06.12.2026). Spezifikation V2.2 Abschnitte 6, 10, 16.1.1, 16.5,
16.8; Umsetzungsplan `EL2b_Umsetzungsplan.md` (freigegeben 06.12.2026) mit den Auflagen aus der Freigabe EL2a.

Grundsaetze (Robby 06.12.2026, verbindlich):
- Mehrfachverknuepfungen erhoehen NIE die Gesamtarbeitsleistung oder ihren kalkulatorischen Gesamtwert. Gesamtzahlen
  kommen weiter ausschliesslich aus den aktiven Eintraegen (EL1: aktive/summen/bewertung_summe), die hier nie
  veraendert werden; Zahlen je Ergebnis sind Sichten (ein Eintrag zaehlt bei jedem seiner Ergebnisse voll) und
  werden nirgends ueber Ergebnisse addiert. Keine Aufteilung von Stunden auf Ergebnisse.
- Storno/Berichtigung nachvollziehbar, nichts verschwindet still: Eintrag storniert -> seine Verknuepfungen bleiben
  stehen, zaehlen nicht mehr; Eintrag berichtigt -> aktive Verknuepfungen werden uebernommen (vorausgewaehlt,
  abwaehlbar); Ergebnis berichtigt -> uebertragen = neue Verknuepfung + Widerruf der alten mit Verweis, in derselben
  Transaktion. Jede Verknuepfung und jeder Widerruf hat ein Glied in der Ergebnis-Kette.
- Historische Auswertungen fuehren Eintraege, Ergebnisse, Verknuepfungen und Widerrufe auf EINEM Zeitpunkt zusammen
  (alles, was bis dahin festgeschrieben bzw. angelegt war); die Bewertungsversion wird immer ausdruecklich genannt.
- Einträge mit unbekanntem Umfang (Beitraege Dritter) werden ausdruecklich ausgewiesen, nie als 0 Stunden.
- Beitraege Dritter duerfen verknuepft werden, erscheinen getrennt und werden nie bewertet.

Eine Verknuepfung = je Jahresteil eine Zeile; angelegt und widerrufen immer fuer alle Teile gemeinsam.
"""
import re
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_bewertung as BW
from omn import eigenleistung_ergebnisse as ER
from omn.extensions import db
from omn.models import (ElEintrag, ElErgebnis, ElPerson, ElVerknuepfung, ElVerknuepfungWiderruf, ElVormerkung,
                        Rechtstraeger)

HINWEIS_MEHRFACH = ('Ein Eintrag kann zu mehreren Ergebnissen gehören; Zahlen verschiedener Ergebnisse dürfen nicht '
                    'addiert werden. Aufwand, kein Marktwert.')
HERKUNFT_TEXT = {'erfassung': 'beim Festschreiben (vorgemerkt)', 'nachtraeglich': 'nachträglich verknüpft',
                 'uebernahme': 'übernommen'}
ZUSTAND_TEXT = {'aktiv': 'aktiv', 'widerrufen': 'widerrufen', 'eintrag_storniert': 'Eintrag storniert',
                'ergebnis_storniert': 'Ergebnis storniert', 'noch_nicht': 'damals noch nicht angelegt'}


class VerknuepfungFehler(ER.ErgebnisFehler):
    pass


def _t(wert):
    return B._utc_text(wert) or ''


# --------------------------------------------------------------------------------------------------------------
# Lesen + Zustand (heute oder zu einem Zeitpunkt)
# --------------------------------------------------------------------------------------------------------------

def widerruf_von(k):
    return ElVerknuepfungWiderruf.query.filter_by(verknuepfung_id=k.id).first()


def eintrag_storno(e):
    """Storno-Zeile eines festen Eintrags(-teils) oder None."""
    return ElEintrag.query.filter_by(bezug_id=e.id, art='storno', status='fest').first()


def _vor(wert, grenze):
    """Liegt der Zeitstempel VOR der (exklusiven) Grenze? grenze None = heute, alles zaehlt."""
    return grenze is None or _t(wert) < _t(grenze)


def zustand(k, zeitpunkt=None):
    """'aktiv' | 'widerrufen' | 'eintrag_storniert' | 'ergebnis_storniert' | 'noch_nicht'. zeitpunkt (datetime):
    EXKLUSIVE Obergrenze (stichtag_grenze) -- es zaehlt nur, was davor angelegt bzw. festgeschrieben war."""
    if not _vor(k.am, zeitpunkt):
        return 'noch_nicht'
    w = widerruf_von(k)
    if w is not None and _vor(w.am, zeitpunkt):
        return 'widerrufen'
    s = eintrag_storno(db.session.get(ElEintrag, k.eintrag_id))
    if s is not None and _vor(s.festgeschrieben_am, zeitpunkt):
        return 'eintrag_storniert'
    v = ER.storno_vorgang(db.session.get(ElErgebnis, k.ergebnis_id))
    if v is not None and _vor(v.am, zeitpunkt):
        return 'ergebnis_storniert'
    return 'aktiv'


def ist_aktiv(k, zeitpunkt=None):
    return zustand(k, zeitpunkt) == 'aktiv'


def _zeilen(**filter_):
    return ElVerknuepfung.query.filter_by(**filter_).order_by(ElVerknuepfung.id).all()


def verknuepfungen_eintrag(e):
    """Alle Verknuepfungs-Zeilen der Eintragsgruppe (alle Jahresteile)."""
    ids = [t.id for t in EL.gruppe(e)] if e.status == 'fest' and e.art == 'eintrag' else []
    if not ids:
        return []
    return ElVerknuepfung.query.filter(ElVerknuepfung.eintrag_id.in_(ids)).order_by(ElVerknuepfung.id).all()


def gruppen(zeilen, zeitpunkt=None):
    """Fasst Zeilen je (Eintragsgruppe, Ergebnis, Anlage) zusammen -- eine Verknuepfung ueber alle Jahresteile.
    [{'wurzel', 'ergebnis', 'zeilen', 'zustand', 'herkunft', 'am', 'von', 'grund', 'widerruf', 'uebernommen_von'}]"""
    erg = {}
    for k in zeilen:
        e = db.session.get(ElEintrag, k.eintrag_id)
        schluessel = (EL.wurzel_id(e), k.ergebnis_id, _t(k.am), k.herkunft)
        if schluessel not in erg:
            erg[schluessel] = {'wurzel': db.session.get(ElEintrag, EL.wurzel_id(e)),
                               'ergebnis': db.session.get(ElErgebnis, k.ergebnis_id), 'zeilen': [],
                               'herkunft': k.herkunft, 'am': k.am, 'von': k.von, 'grund': k.grund,
                               'uebernommen_von': (db.session.get(ElVerknuepfung, k.uebernommen_von_id)
                                                   if k.uebernommen_von_id else None)}
        erg[schluessel]['zeilen'].append(k)
    for g in erg.values():
        g['zustand'] = zustand(g['zeilen'][0], zeitpunkt)
        g['widerruf'] = widerruf_von(g['zeilen'][0])
    return list(erg.values())


def aktive_ergebnisse(e, zeitpunkt=None):
    """Ergebnisse, mit denen die Eintragsgruppe (heute bzw. damals) aktiv verknuepft ist."""
    ids = {k.ergebnis_id for k in verknuepfungen_eintrag(e) if ist_aktiv(k, zeitpunkt)}
    return [db.session.get(ElErgebnis, i) for i in sorted(ids)]


def waehlbare_ergebnisse(rt):
    """Festgeschriebene, nicht stornierte Ergebnisse (Auswahl beim Vormerken/Verknuepfen)."""
    return [er for er in ER.feste(rt) if not ER.ist_storniert(er)]


# --------------------------------------------------------------------------------------------------------------
# Vormerkung (Entwurf)
# --------------------------------------------------------------------------------------------------------------

def vormerkungen(e):
    if not e.id:
        return []
    return [db.session.get(ElErgebnis, v.ergebnis_id) for v in
            ElVormerkung.query.filter_by(eintrag_id=e.id).order_by(ElVormerkung.ergebnis_id)]


def vormerken(e, ergebnis_ids, von):
    """Setzt die Vormerkungen eines Entwurfs (ersetzt die bisherigen). Aufrufer committet."""
    if e.status != 'entwurf':
        raise VerknuepfungFehler('Vormerken geht nur bei Entwürfen – feste Einträge werden verknüpft.')
    rt = db.session.get(Rechtstraeger, e.rechtstraeger_id)
    gewaehlt = {int(i) for i in ergebnis_ids if str(i).isdigit()}
    erlaubt = {er.id for er in waehlbare_ergebnisse(rt)}
    vorher = {v.ergebnis_id: v for v in ElVormerkung.query.filter_by(eintrag_id=e.id)}
    unbekannt = gewaehlt - erlaubt - set(vorher)
    if unbekannt:
        raise VerknuepfungFehler('Vormerken nur für festgeschriebene, nicht stornierte Ergebnisse.')
    for ergebnis_id, v in vorher.items():
        if ergebnis_id not in gewaehlt:
            db.session.delete(v)
    for ergebnis_id in sorted(gewaehlt - set(vorher)):
        db.session.add(ElVormerkung(eintrag_id=e.id, ergebnis_id=ergebnis_id, am=EL.jetzt(), von=von))
    db.session.flush()


def vormerkungen_loeschen(e):
    for v in ElVormerkung.query.filter_by(eintrag_id=e.id):
        db.session.delete(v)
    db.session.flush()


# --------------------------------------------------------------------------------------------------------------
# Anlegen + Widerrufen
# --------------------------------------------------------------------------------------------------------------

def _paar_pruefen(teile, er, rt):
    if er is None or er.rechtstraeger_id != rt.id or er.status != 'fest':
        raise VerknuepfungFehler('Verknüpft wird nur mit einem festgeschriebenen Ergebnis desselben Rechtsträgers.')
    if ER.ist_storniert(er):
        b = ER.berichtigung_von(er)
        raise VerknuepfungFehler(f'{ER.nummer(er)} ist storniert'
                                 + (f' – bitte die Berichtigung {ER.nummer(b)} wählen.' if b else '.'))
    for t in teile:
        if t.rechtstraeger_id != rt.id or t.status != 'fest' or t.art != 'eintrag':
            raise VerknuepfungFehler('Verknüpft werden nur festgeschriebene Einträge.')
        if EL.ist_storniert(t):
            raise VerknuepfungFehler(f'{EL.nummer(t)} ist storniert – bitte die Berichtigung verknüpfen.')
    ids = {t.id for t in teile}
    for k in ElVerknuepfung.query.filter(ElVerknuepfung.ergebnis_id == er.id, ElVerknuepfung.eintrag_id.in_(ids)):
        if ist_aktiv(k):
            raise VerknuepfungFehler(f'{EL.nummer(teile[0])} ist mit {ER.nummer(er)} schon verknüpft.')


def _anlegen(rt, teile, er, herkunft, grund, von, zeitpunkt, uebernommen_von=None):
    erg = []
    for t in teile:
        k = ElVerknuepfung(eintrag_id=t.id, ergebnis_id=er.id, nachtraeglich=herkunft == 'nachtraeglich',
                           herkunft=herkunft, grund=(grund or None) and grund[:300], am=zeitpunkt, von=von,
                           uebernommen_von_id=uebernommen_von.id if uebernommen_von is not None else None)
        db.session.add(k)
        db.session.flush()
        ER.glied_anlegen(rt, 'verknuepfung', zeitpunkt, ergebnis_id=er.id, verknuepfung_id=k.id)
        erg.append(k)
    return erg


def _widerruf_anlegen(rt, k, grund, von, zeitpunkt):
    w = ElVerknuepfungWiderruf(verknuepfung_id=k.id, grund=grund[:300], am=zeitpunkt, von=von)
    db.session.add(w)
    db.session.flush()
    ER.glied_anlegen(rt, 'widerruf', zeitpunkt, ergebnis_id=k.ergebnis_id, widerruf_id=w.id)
    return w


def verknuepfen(e, er, grund, von):
    """Nachtraeglich: fester Eintrag (alle Teile) <-> festes Ergebnis, Grund Pflicht. Aufrufer committet."""
    grund = ER._grund(grund)
    rt = B._sperren(db.session.get(Rechtstraeger, e.rechtstraeger_id))
    teile = EL.gruppe(e) if e.status == 'fest' and e.art == 'eintrag' else [e]
    _paar_pruefen(teile, er, rt)                      # nach der Sperre: parallel angelegt/storniert wird erkannt
    return _anlegen(rt, teile, er, 'nachtraeglich', grund, von, EL.jetzt())


def widerrufen(e, er, grund, von):
    """Widerruft die aktive Verknuepfung der Eintragsgruppe mit dem Ergebnis (alle Teile). Aufrufer committet."""
    grund = ER._grund(grund)
    rt = B._sperren(db.session.get(Rechtstraeger, e.rechtstraeger_id))
    aktiv = [k for k in verknuepfungen_eintrag(e) if k.ergebnis_id == er.id and ist_aktiv(k)]
    if not aktiv:
        raise VerknuepfungFehler('Diese Verknüpfung ist nicht (mehr) aktiv.')
    zeitpunkt = EL.jetzt()
    return [_widerruf_anlegen(rt, k, grund, von, zeitpunkt) for k in aktiv]


# --------------------------------------------------------------------------------------------------------------
# Festschreiben von Eintraegen: Vormerkungen + Uebernahmen (Berichtigung)
# --------------------------------------------------------------------------------------------------------------

def _offen_ausser_eintragsstorno(k):
    """Nicht widerrufen und Ergebnis nicht storniert -- der Eintrag darf storniert sein (Berichtigung)."""
    return widerruf_von(k) is None and not ER.ist_storniert(db.session.get(ElErgebnis, k.ergebnis_id))


def uebernahme_angebot(entwurf):
    """Bei einer Berichtigung: [(ergebnis, alte_zeile, hinweis_oder_None)] -- die beim Original aktiven Verknuepfungen.
    Verknuepfungen auf inzwischen stornierte Ergebnisse werden genannt, aber nicht angeboten (hinweis)."""
    if not entwurf.ersetzt_id:
        return []
    original = db.session.get(ElEintrag, entwurf.ersetzt_id)
    erg, gesehen = [], set()
    for k in verknuepfungen_eintrag(original):
        if k.ergebnis_id in gesehen or widerruf_von(k) is not None:
            continue
        gesehen.add(k.ergebnis_id)
        er = db.session.get(ElErgebnis, k.ergebnis_id)
        if ER.ist_storniert(er):
            b = ER.berichtigung_von(er)
            erg.append((er, k, f'{ER.nummer(er)} ist storniert – wird nicht übernommen'
                        + (f' (Berichtigung {ER.nummer(b)} bei Bedarf nachträglich verknüpfen)' if b else '')))
        else:
            erg.append((er, k, None))
    return erg


def vorschau(entwuerfe):
    """{entwurf_id: {'vormerkungen': [er], 'uebernahmen': [(er, alte_zeile, hinweis)], 'fehler': [text],
    'original': berichtigter Eintrag oder None}}"""
    erg = {}
    for e in entwuerfe:
        fehler = [f'Vorgemerktes Ergebnis {ER.nummer(er)} ist inzwischen storniert – bitte die Vormerkung ändern.'
                  for er in vormerkungen(e) if ER.ist_storniert(er)]
        erg[e.id] = {'vormerkungen': vormerkungen(e), 'uebernahmen': uebernahme_angebot(e), 'fehler': fehler,
                     'original': db.session.get(ElEintrag, e.ersetzt_id) if e.ersetzt_id else None}
    return erg


def beim_festschreiben(rt, entwuerfe, von, abgewaehlt=frozenset()):
    """Nach EL.festschreiben, in derselben Transaktion (Sperre haelt schon): Vormerkungen -> Verknuepfungen
    (herkunft 'erfassung'), bei Berichtigungen die aktiven Verknuepfungen des Originals uebernehmen (herkunft
    'uebernahme'), ausser abgewaehlt ({'<entwurf_id>:<ergebnis_id>'}). Danach entfallen die Vormerkungen."""
    neu = []
    for e in entwuerfe:
        if e.status != 'fest':
            continue
        teile = EL.gruppe(e)
        zeitpunkt = e.festgeschrieben_am
        vorgemerkt = vormerkungen(e)
        for er in vorgemerkt:
            _paar_pruefen(teile, er, rt)
            neu += _anlegen(rt, teile, er, 'erfassung', None, von, zeitpunkt)
        original = db.session.get(ElEintrag, e.ersetzt_id) if e.ersetzt_id else None
        for er, alt, hinweis in (uebernahme_angebot(e) if original is not None else []):
            if hinweis or er in vorgemerkt or f'{e.id}:{er.id}' in abgewaehlt:
                continue
            _paar_pruefen(teile, er, rt)
            neu += _anlegen(rt, teile, er, 'uebernahme', f'übernommen aus Berichtigung von {EL.nummer(original)}',
                            von, zeitpunkt, uebernommen_von=alt)
        vormerkungen_loeschen(e)
    return neu


# --------------------------------------------------------------------------------------------------------------
# Berichtigung eines Ergebnisses: Verknuepfungen uebertragen
# --------------------------------------------------------------------------------------------------------------

def uebertragung_angebot(er_entwurf):
    """Bei einer Ergebnis-Berichtigung: die beim alten Ergebnis aktiven Verknuepfungen (je Eintragsgruppe)."""
    if not er_entwurf.ersetzt_id:
        return []
    alt = db.session.get(ElErgebnis, er_entwurf.ersetzt_id)
    return [g for g in gruppen(_zeilen(ergebnis_id=alt.id))
            if g['widerruf'] is None and not EL.ist_storniert(db.session.get(ElEintrag, g['zeilen'][0].eintrag_id))]


def bei_ergebnis_berichtigung(rt, neu, alt, von, zeitpunkt, abgewaehlt=frozenset()):
    """In ER.festschreiben (Sperre haelt): je aktiver Eintragsgruppe neue Verknuepfung zum neuen Ergebnis +
    Widerruf der alten mit Verweis -- ausser abgewaehlt ({'<wurzel_id>'}). Nicht uebertragene bleiben stehen
    (Pruefung: Hinweis „Verknuepfung auf storniertes Ergebnis“)."""
    erg = []
    for g in uebertragung_angebot(neu):
        if str(g['wurzel'].id) in abgewaehlt:
            continue
        teile = EL.gruppe(g['wurzel'])
        erg += _anlegen(rt, teile, neu, 'uebernahme', f'übertragen von {ER.nummer(alt)} (Berichtigung)', von,
                        zeitpunkt, uebernommen_von=g['zeilen'][0])
        for k in g['zeilen']:
            erg.append(_widerruf_anlegen(rt, k, f'übertragen auf {ER.nummer(neu)} (Berichtigung)', von, zeitpunkt))
    return erg


# --------------------------------------------------------------------------------------------------------------
# Historischer Stand (ein Zeitpunkt fuer alles) + Bewertungsversion
# --------------------------------------------------------------------------------------------------------------

BERLIN = ZoneInfo('Europe/Berlin')


def stichtag_grenze(tag):
    """„Stand am tag“ (Robby 06.12.2026, gilt auch fuer EL3): Tagesende Europe/Berlin. Liefert die EXKLUSIVE
    Obergrenze = Beginn des naechsten lokalen Kalendertags, als UTC-Zeitpunkt (Sommer-/Winterzeit und Jahreswechsel
    ueber zoneinfo). Gespeichert wird weiter in UTC; es zaehlt alles mit Zeitstempel < Grenze."""
    return datetime.combine(tag + timedelta(days=1), time(0), tzinfo=BERLIN).astimezone(timezone.utc)


def eintraege_damals(rt, zeitpunkt=None):
    """Aktive Eintraege (Teile) heute bzw. wie zum Zeitpunkt: festgeschrieben bis dahin, nicht bis dahin storniert."""
    if zeitpunkt is None:
        return EL.aktive(rt)
    storno = {s.bezug_id: s for s in ElEintrag.query.filter_by(rechtstraeger_id=rt.id, art='storno', status='fest')}
    return [e for e in ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest', art='eintrag')
            .order_by(ElEintrag.kette_nr)
            if _vor(e.festgeschrieben_am, zeitpunkt)
            and not (e.id in storno and _vor(storno[e.id].festgeschrieben_am, zeitpunkt))]


def bewertungen_bis(rt, zeitpunkt=None):
    bw = BW.bewertungen(rt)
    return bw if zeitpunkt is None else [b for b in bw if _vor(b.angelegt_am, zeitpunkt)]


def bewertung_waehlen(rt, nr=None, zeitpunkt=None):
    """(bw, hinweis). Ohne Angabe: die zum Zeitpunkt aktuelle BW (heute: die neueste). Eine ausdruecklich gewaehlte
    BW, die erst nach dem Zeitpunkt angelegt wurde, ist erlaubt (nachtraegliche Bewertung), wird aber so genannt."""
    if nr is not None:
        bw = BW.bewertung_nach_nr(rt, nr)
        if bw is None:
            return None, None
        if zeitpunkt is not None and not _vor(bw.angelegt_am, zeitpunkt):
            return bw, (f'{BW.bw_nummer(bw)} wurde erst nach dem Stichtag angelegt – nachträgliche Bewertung des '
                        'damaligen Stands.')
        return bw, None
    liste = bewertungen_bis(rt, zeitpunkt)
    return (liste[-1] if liste else None), None


# --------------------------------------------------------------------------------------------------------------
# Auswertung je Ergebnis
# --------------------------------------------------------------------------------------------------------------

def _unbekannt(eintraege):
    """Anzahl EINTRAEGE (nicht Jahresteile) mit unbekanntem Umfang."""
    return len({EL.wurzel_id(e) for e in eintraege if e.minuten is None})


def _personen(eintraege):
    """Je Person + Herkunft: Minuten, Eintraege (Gruppen) und Jahresteile getrennt (Robby 06.12.2026), unbekannter
    Umfang je Eintrag."""
    je = defaultdict(lambda: {'minuten': 0, 'teile': 0, 'gruppen': set(), 'unbekannt_gruppen': set()})
    for e in eintraege:
        z = je[(e.person_id, e.herkunft)]
        z['teile'] += 1
        z['gruppen'].add(EL.wurzel_id(e))
        if e.minuten is None:
            z['unbekannt_gruppen'].add(EL.wurzel_id(e))
        else:
            z['minuten'] += e.minuten
    alle = {p.id: p for p in ElPerson.query.all()}
    externe = [p for p in alle.values() if p.art == 'extern']
    erg = []
    for (pid, herkunft), z in je.items():
        p = alle.get(pid)
        name = EL.person_auswahl_text(p, externe) if p is not None and p.art == 'extern' else (p.name if p else '?')
        erg.append({'person': name, 'herkunft': herkunft, 'minuten': z['minuten'], 'teile': z['teile'],
                    'eintraege': len(z['gruppen']), 'unbekannt': len(z['unbekannt_gruppen'])})
    return sorted(erg, key=lambda x: (x['herkunft'] == 'dritter', x['person'].lower(), x['herkunft']))


def verknuepfte_eintraege(er, zeitpunkt=None):
    """Eintraege (Teile), die zum Zeitpunkt aktiv mit dem Ergebnis verknuepft sind -- jeder Teil hoechstens einmal."""
    erg, gesehen = [], set()
    for k in _zeilen(ergebnis_id=er.id):
        if k.eintrag_id not in gesehen and ist_aktiv(k, zeitpunkt):
            gesehen.add(k.eintrag_id)
            erg.append(db.session.get(ElEintrag, k.eintrag_id))
    return sorted(erg, key=lambda e: (e.von, e.id))


def auswertung(er, bw, zeitpunkt=None):
    """Zahlen EINES Ergebnisses (nie mit anderen Ergebnissen addieren): deine Zeit nach Erfassungsart und eigen/KI,
    Beitraege Dritter getrennt (Umfang unbekannt ausdruecklich), Zeitraum, Beteiligte, Wert nach der genannten BW."""
    eintraege = verknuepfte_eintraege(er, zeitpunkt)
    return {'eintraege': eintraege, 'summen': EL.summen(eintraege), 'wert': BW.bewertung_summe(eintraege, bw),
            'bw': bw, 'von': min((e.von for e in eintraege), default=None),
            'bis': max((e.bis for e in eintraege), default=None), 'beteiligte': _personen(eintraege),
            'gruppen': len({EL.wurzel_id(e) for e in eintraege}), 'unbekannt_eintraege': _unbekannt(eintraege)}


def vorgaenger_auswertungen(er, bw, zeitpunkt=None):
    """[(vorgaenger, auswertung)] -- jede Version mit eigener Zahl, keine Summe ueber die Kette."""
    return [(v, auswertung(v, bw, zeitpunkt)) for v in ER.vorgaengerkette(er)]


def ergebnis_damals(er, zeitpunkt):
    """Ob das Ergebnis zum Zeitpunkt schon festgeschrieben / schon storniert war."""
    fest = er.status == 'fest' and _vor(er.festgeschrieben_am, zeitpunkt)
    v = ER.storno_vorgang(er)
    return {'fest': fest, 'storniert': v is not None and _vor(v.am, zeitpunkt),
            'glied': max([g.kette_nr for g in ER.kette(db.session.get(Rechtstraeger, er.rechtstraeger_id))
                          if _vor(g.am, zeitpunkt)], default=0)}


# --------------------------------------------------------------------------------------------------------------
# Jahresuebersicht „nach Ergebnis“ (ohne Summe ueber Ergebnisse)
# --------------------------------------------------------------------------------------------------------------

def jahr_nach_ergebnis(rt, jahr, bw):
    """{'zeilen': [(ergebnis, summen, wert, anzahl)], 'mit': summen, 'ohne': summen, 'mit_wert', 'ohne_wert'}.
    Jeder Eintrag zaehlt bei jedem seiner Ergebnisse voll -- darum keine Summenzeile; „mit Ergebnis“ (jeder Eintrag
    einmal) + „ohne Ergebnis“ ergeben genau die Gesamtzahl des Jahres."""
    eintraege = BW.eintraege_jahr(rt, jahr)
    ids = [e.id for e in eintraege]
    je_ergebnis = defaultdict(list)
    mit = set()
    if ids:
        for k in ElVerknuepfung.query.filter(ElVerknuepfung.eintrag_id.in_(ids)).order_by(ElVerknuepfung.id):
            if ist_aktiv(k):
                if k.eintrag_id not in {e.id for e in je_ergebnis[k.ergebnis_id]}:
                    je_ergebnis[k.ergebnis_id].append(db.session.get(ElEintrag, k.eintrag_id))
                mit.add(k.eintrag_id)
    zeilen = []
    for ergebnis_id, liste in je_ergebnis.items():
        er = db.session.get(ElErgebnis, ergebnis_id)
        zeilen.append((er, EL.summen(liste), BW.bewertung_summe(liste, bw), len(liste)))
    zeilen.sort(key=lambda z: (z[0].jahr, z[0].nr))
    mit_liste = [e for e in eintraege if e.id in mit]
    ohne_liste = [e for e in eintraege if e.id not in mit]
    return {'zeilen': zeilen, 'mit': EL.summen(mit_liste), 'ohne': EL.summen(ohne_liste),
            'mit_wert': BW.bewertung_summe(mit_liste, bw), 'ohne_wert': BW.bewertung_summe(ohne_liste, bw),
            'mit_anzahl': len(mit_liste), 'ohne_anzahl': len(ohne_liste), 'hinweis': HINWEIS_MEHRFACH}


# --------------------------------------------------------------------------------------------------------------
# Eintragsnummer lesen (Verknuepfen von der Ergebnis-Seite)
# --------------------------------------------------------------------------------------------------------------

def eintrag_nach_nummer(rt, text):
    """'EL-2026-0012' (auch 'el-2026-12') -> fester Eintrag (Teil mit dieser Nummer) oder Fehler."""
    m = re.fullmatch(r'\s*EL-(\d{4})-(\d{1,6})\s*', text or '', flags=re.IGNORECASE)
    if not m:
        raise VerknuepfungFehler('Bitte die Eintragsnummer angeben, z. B. EL-2026-0012.')
    e = ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest', jahr=int(m.group(1)),
                                  nr=int(m.group(2))).first()
    if e is None:
        raise VerknuepfungFehler(f'Eintrag {text.strip()} gibt es nicht.')
    if e.art != 'eintrag':
        raise VerknuepfungFehler(f'{text.strip()} ist ein Storno – bitte den Eintrag selbst wählen.')
    return e


# --------------------------------------------------------------------------------------------------------------
# Pruefung Teil 2
# --------------------------------------------------------------------------------------------------------------

def _alle(rt):
    return (ElVerknuepfung.query.join(ElErgebnis, ElErgebnis.id == ElVerknuepfung.ergebnis_id)
            .filter(ElErgebnis.rechtstraeger_id == rt.id).order_by(ElVerknuepfung.id).all())


def pruefpunkte(rt):
    """[(titel, fehler, ist_hinweis)] fuer den Abschnitt „Ergebnisse und Schutzrechte“."""
    alle = _alle(rt)
    paare, regeln, doppelt, teile_f, uebernahme_f = [], [], [], [], []
    aktiv_je = defaultdict(int)
    for k in alle:
        e = db.session.get(ElEintrag, k.eintrag_id)
        er = db.session.get(ElErgebnis, k.ergebnis_id)
        if (e is None or er is None or e.status != 'fest' or e.art != 'eintrag' or er.status != 'fest'
                or e.rechtstraeger_id != er.rechtstraeger_id):
            paare.append(f'Verknüpfung {k.id}: nicht festgeschrieben ↔ festgeschrieben bzw. anderer Rechtsträger.')
            continue
        if _t(k.am) < _t(e.festgeschrieben_am) or _t(k.am) < _t(er.festgeschrieben_am):
            paare.append(f'Verknüpfung {k.id}: angelegt vor dem Festschreiben.')
        if k.herkunft not in HERKUNFT_TEXT:
            regeln.append(f'Verknüpfung {k.id}: unbekannte Herkunft „{k.herkunft}“.')
        if k.herkunft == 'nachtraeglich' and len((k.grund or '').strip()) < 5:
            regeln.append(f'Verknüpfung {k.id}: nachträglich ohne Grund.')
        if ist_aktiv(k):
            aktiv_je[(k.eintrag_id, k.ergebnis_id)] += 1
        if k.herkunft == 'uebernahme':
            alt = db.session.get(ElVerknuepfung, k.uebernommen_von_id) if k.uebernommen_von_id else None
            if alt is None:
                uebernahme_f.append(f'Verknüpfung {k.id}: Übernahme ohne Verweis auf die frühere Verknüpfung.')
            elif alt.ergebnis_id == k.ergebnis_id:
                if eintrag_storno(db.session.get(ElEintrag, alt.eintrag_id)) is None:
                    uebernahme_f.append(f'Verknüpfung {k.id}: übernommen, der alte Eintrag ist aber nicht storniert.')
            elif widerruf_von(alt) is None:
                uebernahme_f.append(f'Verknüpfung {k.id}: übertragen, die alte Verknüpfung {alt.id} ist aber nicht '
                                    'widerrufen (doppelt aktiv).')
    for (eintrag_id, ergebnis_id), n in aktiv_je.items():
        if n > 1:
            doppelt.append(f'Eintrag {eintrag_id} ↔ Ergebnis {ergebnis_id}: {n} aktive Verknüpfungen.')
    # Jahresteile gemeinsam: je (Gruppe, Ergebnis) muss jeder Teil denselben Zustand haben
    je_gruppe = defaultdict(lambda: defaultdict(set))
    for k in alle:
        e = db.session.get(ElEintrag, k.eintrag_id)
        if e is not None and e.status == 'fest' and e.art == 'eintrag':
            je_gruppe[(EL.wurzel_id(e), k.ergebnis_id)][ist_aktiv(k)].add(e.id)
    for (wurzel, ergebnis_id), z in je_gruppe.items():
        anzahl = len(EL.gruppe(db.session.get(ElEintrag, wurzel)))
        if z[True] and len(z[True]) != anzahl:
            teile_f.append(f'Eintrag {wurzel} ↔ Ergebnis {ergebnis_id}: nur {len(z[True])} von {anzahl} '
                           'Jahresteilen aktiv verknüpft.')
    vorm = [f'Vormerkung {v.id} hängt an einem festgeschriebenen Eintrag.' for v in
            ElVormerkung.query.join(ElEintrag, ElEintrag.id == ElVormerkung.eintrag_id)
            .filter(ElEintrag.rechtstraeger_id == rt.id, ElEintrag.status == 'fest')]
    summe_f = []
    for jahr in BW.jahre_mit_daten(rt):
        gesamt = EL.summen(BW.eintraege_jahr(rt, jahr))
        j = jahr_nach_ergebnis(rt, jahr, None)
        for schluessel in gesamt:
            if j['mit'][schluessel] + j['ohne'][schluessel] != gesamt[schluessel]:
                summe_f.append(f'{jahr}: „mit Ergebnis“ + „ohne Ergebnis“ ≠ Gesamt ({schluessel}).')
                break
    hinweise = []
    for g in gruppen(alle):
        er, e = g['ergebnis'], g['wurzel']
        if g['widerruf'] is None and ER.ist_storniert(er) and not EL.ist_storniert(e):
            b = ER.berichtigung_von(er)
            hinweise.append(f'{EL.nummer(e)} ist noch mit dem stornierten {ER.nummer(er)} verknüpft'
                            + (f' – Berichtigung {ER.nummer(b)}.' if b else '.'))
        if g['zustand'] == 'aktiv' and e.von > er.datum:
            hinweise.append(f'{EL.nummer(e)} liegt nach dem Datum von {ER.nummer(er)} (z. B. Pflege) – erlaubt.')
    return [('Verknüpfungen nur festgeschrieben ↔ festgeschrieben, gleicher Rechtsträger', paare + regeln, False),
            ('Je Eintrag und Ergebnis höchstens eine aktive Verknüpfung', doppelt, False),
            ('Jahresteile gemeinsam verknüpft und widerrufen', teile_f, False),
            ('Übernahmen und Übertragungen nachvollziehbar', uebernahme_f, False),
            ('Keine Vormerkung an festgeschriebenen Einträgen', vorm, False),
            ('Je Jahr: „mit Ergebnis“ + „ohne Ergebnis“ = Gesamt', summe_f, False),
            ('Hinweise zu Verknüpfungen', hinweise, True)]


def verknuepfungs_glieder_pruefen(rt, glieder):
    """Jede Verknuepfung und jeder Widerruf hat genau ein Kettenglied (fuer ER.kette_pruefen)."""
    je_k, je_w = defaultdict(int), defaultdict(int)
    for g in glieder:
        if g.ereignis == 'verknuepfung':
            je_k[g.verknuepfung_id] += 1
        elif g.ereignis == 'widerruf':
            je_w[g.widerruf_id] += 1
    fehler = []
    for k in _alle(rt):
        if je_k.get(k.id, 0) != 1:
            fehler.append(f'Verknüpfung {k.id}: {je_k.get(k.id, 0)} Kettenglieder statt genau einem.')
        w = widerruf_von(k)
        if w is not None and je_w.get(w.id, 0) != 1:
            fehler.append(f'Widerruf {w.id}: {je_w.get(w.id, 0)} Kettenglieder statt genau einem.')
    return fehler
