"""eigenleistung_jahresstand.py -- Jahresstaende der Eigenleistung, Stufe EL3a (07.12.2026).

Spezifikation V2.2 (Kontrollzentrum 03_Website_Backend/Buchhaltung/Arbeitsleistung) 8.2 + 16.5, Umsetzungsplan EL3
(freigegeben 06.12.2026) Abschnitt 3.1, Auflagen A2, A6, A7, A8:
- Je Rechtstraeger und Jahr: Stand 1, 2, ... lueckenlos. Stand 1 erst ab dem 01.01. des Folgejahres (deutsche Zeit,
  Robby 06.12.2026), Folgestaende jederzeit danach, mit Pflicht-Grund. Ein Folgestand aendert fruehere Staende nie
  (eigene Zeile, Trigger, eigene Pruefsummen-Kette ueber ALLE Staende des Rechtstraegers).
- Abgegrenzt ueber KETTENPOSITIONEN, nicht ueber Uhrzeiten: Eintragskette bis Nr. x, Ergebnis-Kette bis Glied y,
  Bewertungsversion BW-n, hoechste nachgereichte Nachweis-ID, hoechste Stufen-Vorgangs-ID. Exakt, auch bei mehreren
  Ereignissen in derselben Sekunde. Einfrieren laeuft unter B._sperren(rt) -- dieselbe Sperre, unter der alle Ketten
  wachsen; die Positionen bilden also EINEN konsistenten Zeitpunkt (Auflage A6).
- Schnappschuss = kanonisches JSON {'daten', 'anzeige'}. 'daten' ist aus den unveraenderbaren Vorgaengen bis zu den
  gespeicherten Positionen jederzeit exakt rekonstruierbar (Pruefung: Schnappschuss == Rekonstruktion, sonst rot).
  'anzeige' haelt Namen, die sich spaeter aendern koennen (Bereiche, Personen) -- so wie sie beim Einfrieren hiessen;
  sie gehen in die Pruefsumme ein, aber nicht in den Vergleich mit der Rekonstruktion.
- Inhalt: Eintraege (Nummer, Pruefsumme, Jahresteil, Nachweise mit Stufe damals), Kennzahlen je Erfassungsart,
  Herkunft, Taetigkeitsart, Bereich, „mit/ohne Ergebnis“, unbekannter Umfang je EINTRAG (nie 0 h), Ergebnisse mit
  ihren Angaben zum 31.12. wie bis Glied y bekannt (Lizenz, Version, Fundstellen -- datei vs. datei_extern getrennt,
  Auflage A5 --, Schutzrecht, Stufe), je Ergebnis als SICHT ohne Summe ueber Ergebnisse, damalige Verknuepfungen
  mit Zustand, Bewertungsversion mit allen Satzversionen und dem Wert.
- Veraenderung zum Vorgaenger: hinzugekommene/weggefallene/umgestufte Eintraege, Minuten je Erfassungsart,
  neue/weggefallene Verknuepfungen, geaenderte Ergebnis-Angaben, Bewertungsversion.

Nachtrag nach Robbys Durchsicht (07.12.2026):
- ZWISCHENSTAENDE (art='zwischenstand'): nur im laufenden Jahr, Stichtag = Tag des Einfrierens (deutsche Zeit),
  eigene Nummerierung (Zwischenstand 1, 2, ...), eigene Vorgaenger-Kette je Jahr, Grund freiwillig. Sie sind nie
  Vorgaenger eines Jahresstands, zaehlen in keiner Uebersicht als Jahresstand und werden nirgends addiert (keine
  Doppelzaehlung). Regulaere Jahresstaende haben Stichtag 31.12.
- Ergebnisse, die NACH dem Stichtag entstanden sind (z. B. 2026 entstanden, verknuepft mit Arbeit aus 2025), stehen
  im Stand mit 'nach_stichtag': True und ihren Angaben zum Entstehungstag -- nie als „zum Stichtag vorhanden“.
- Einfrieren ohne Bewertungsversion ist ausdruecklich erlaubt (bw None, Wert „noch nicht bewertet“); die spaetere
  Bewertung kommt ueber einen Folgestand (Veraenderung 'bw': [None, n]).

Kalkulatorisch: liest nur el_*-Tabellen (plus Bereichsnamen fuer die Anzeige), schreibt nur el_jahresstand.
"""
import hashlib
import json
from collections import defaultdict
from datetime import date
from itertools import pairwise

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_bewertung as BW
from omn import eigenleistung_ergebnisse as ER
from omn.extensions import db
from omn.models import (ElBewertung, ElEintrag, ElErgebnis, ElErgebnisKette, ElErgebnisVorgang, ElJahresstand,
                        ElNachweis, ElPerson, ElStufeVorgang, ElTaetigkeitsartVersion, ElVerknuepfung,
                        ElVerknuepfungWiderruf, FinBereich)

FORMAT = 1
GRUND_MIN = 5
ARTEN = (('jahresstand', 'Jahresstand'), ('zwischenstand', 'Zwischenstand'))
ERFASSUNG_SCHLUESSEL = ('dokumentiert', 'rekonstruiert', 'geschaetzt')
SUMMEN_SCHLUESSEL = ('gesamt', 'eigen', 'ki', 'dritter', *ERFASSUNG_SCHLUESSEL)


class JahresstandFehler(EL.ElFehler):
    pass


def kanonisch(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def stand_text(js):
    if js is None:
        return '–'
    if js.art == 'zwischenstand':
        return f'{js.jahr} · Zwischenstand {js.nr} (Stand {js.stichtag:%d.%m.%Y})'
    return f'{js.jahr} · Stand {js.nr}'


def kurz_text(js):
    return f'Zwischenstand {js.nr}' if js.art == 'zwischenstand' else f'Stand {js.nr}'


def schluessel(js):
    """Eindeutiger Kurzschluessel je Stand (Kennzahl-Datei der Wiederherstellung): '2025/1', '2026/Z1'."""
    return f'{js.jahr}/{"Z" if js.art == "zwischenstand" else ""}{js.nr}'


def stichtag_fuer(jahr, art, heute=None):
    return (heute or EL.heute()) if art == 'zwischenstand' else date(jahr, 12, 31)


# --------------------------------------------------------------------------------------------------------------
# Kettenpositionen
# --------------------------------------------------------------------------------------------------------------

def _nachgereichte(rt):
    return (ElNachweis.query.join(ElEintrag, ElEintrag.id == ElNachweis.eintrag_id)
            .filter(ElEintrag.rechtstraeger_id == rt.id, ElNachweis.nachgereicht.is_(True)))


def _stufen_vorgaenge(rt):
    return (ElStufeVorgang.query.join(ElNachweis, ElNachweis.id == ElStufeVorgang.nachweis_id)
            .join(ElEintrag, ElEintrag.id == ElNachweis.eintrag_id).filter(ElEintrag.rechtstraeger_id == rt.id))


def positionen_jetzt(rt):
    """Heutige Enden aller Ketten/Listen (unter B._sperren(rt) aufrufen, dann ist es EIN Zeitpunkt)."""
    bw = BW.aktuelle_bewertung(rt)
    return {
        'eintrag_kette': db.session.query(db.func.max(ElEintrag.kette_nr)).filter(
            ElEintrag.rechtstraeger_id == rt.id, ElEintrag.status == 'fest').scalar() or 0,
        'ergebnis_kette': db.session.query(db.func.max(ElErgebnisKette.kette_nr)).filter(
            ElErgebnisKette.rechtstraeger_id == rt.id).scalar() or 0,
        'bw': bw.nr if bw is not None else None,
        'nachweis_bis': max([n.id for n in _nachgereichte(rt)], default=0),
        'stufe_bis': max([v.id for v in _stufen_vorgaenge(rt)], default=0),
    }


def positionen(js):
    return {'eintrag_kette': js.eintrag_kette_bis, 'ergebnis_kette': js.ergebnis_kette_bis, 'bw': js.bw_nr,
            'nachweis_bis': js.nachweis_bis, 'stufe_bis': js.stufe_bis}


# --------------------------------------------------------------------------------------------------------------
# Schnappschuss aufbauen (= Rekonstruktion)
# --------------------------------------------------------------------------------------------------------------

def _eintraege(rt, jahr, x):
    """Aktive Eintraege (Teile) des Jahres bis Eintragskette Nr. x: festgeschrieben bis x, nicht bis x storniert."""
    alle = (ElEintrag.query.filter(ElEintrag.rechtstraeger_id == rt.id, ElEintrag.status == 'fest',
                                   ElEintrag.kette_nr <= x).order_by(ElEintrag.kette_nr).all())
    storniert = {e.bezug_id for e in alle if e.art == 'storno'}
    return [e for e in alle if e.art == 'eintrag' and e.jahr == jahr and e.id not in storniert]


def _stufe_damals(nachweis, vorgaenge):
    liste = vorgaenge.get(nachweis.id)
    return liste[-1].stufe if liste else nachweis.stufe


def _nachweise_damals(e, pos, vorgaenge):
    erg = []
    for n in ElNachweis.query.filter_by(eintrag_id=e.id).order_by(ElNachweis.id):
        if n.nachgereicht and n.id > pos['nachweis_bis']:
            continue
        erg.append({'id': n.id, 'art': n.art, 'name': n.original_name, 'verweis': n.verweis, 'sha256': n.sha256,
                    'stufe': _stufe_damals(n, vorgaenge), 'nachgereicht': bool(n.nachgereicht),
                    'aus_der_zeit': bool(n.aus_der_zeit)})
    return erg


def _glieder(rt, y):
    """Glied-Nummern der Ergebnis-Kette bis y: je Verknuepfung, Widerruf, Ergebnis (Festschreiben) und Storno-Vorgang."""
    k, w, fest, vorgang = {}, {}, {}, {}
    for g in ElErgebnisKette.query.filter(ElErgebnisKette.rechtstraeger_id == rt.id, ElErgebnisKette.kette_nr <= y):
        if g.ereignis == 'verknuepfung':
            k[g.verknuepfung_id] = g.kette_nr
        elif g.ereignis == 'widerruf':
            w[g.widerruf_id] = g.kette_nr
        elif g.ereignis == 'ergebnis':
            fest[g.ergebnis_id] = g.kette_nr
        elif g.ereignis == 'vorgang':
            vorgang[g.vorgang_id] = g.kette_nr
    storno = {}
    if vorgang:
        for v in ElErgebnisVorgang.query.filter(ElErgebnisVorgang.id.in_(list(vorgang)),
                                                ElErgebnisVorgang.feld == 'storniert'):
            storno[v.ergebnis_id] = vorgang[v.id]
    return k, w, fest, storno


def _summen(eintraege):
    s = EL.summen(eintraege)
    return {**{k: s[k] for k in SUMMEN_SCHLUESSEL}, 'unbekannt_teile': s['unbekannt'],
            'unbekannt_eintraege': len({EL.wurzel_id(e) for e in eintraege if e.minuten is None})}


def _gruppiert(eintraege, schluessel):
    erg = defaultdict(lambda: {'eigen': 0, 'dritter': 0, 'unbekannt_eintraege': set()})
    for e in eintraege:
        z = erg[schluessel(e)]
        if e.minuten is None:
            z['unbekannt_eintraege'].add(EL.wurzel_id(e))
        else:
            z['dritter' if e.herkunft == 'dritter' else 'eigen'] += e.minuten
    return {k: {**v, 'unbekannt_eintraege': len(v['unbekannt_eintraege'])} for k, v in erg.items()}


def _wert(eintraege, bw):
    return BW.bewertung_summe(eintraege, bw) if bw is not None else None


def _fundstelle(f):
    return {'id': f.id, 'art': f.art, 'wert': f.wert, 'name': f.original_name, 'sha256': f.sha256,
            'datei': 'gespeichert' if f.art == 'datei' else ('extern' if f.art == 'datei_extern' else None)}


def aufbauen(rt, jahr, pos, art='jahresstand', stichtag=None):
    """Die 'daten' eines Jahresstands (oder Zwischenstands zum stichtag) zu den Kettenpositionen pos -- rein aus
    unveraenderbaren Vorgaengen."""
    stichtag = stichtag or date(jahr, 12, 31)
    eintraege = _eintraege(rt, jahr, pos['eintrag_kette'])
    bw = BW.bewertung_nach_nr(rt, pos['bw']) if pos['bw'] else None
    vorgaenge = defaultdict(list)
    for v in _stufen_vorgaenge(rt).filter(ElStufeVorgang.id <= pos['stufe_bis']).order_by(ElStufeVorgang.id):
        vorgaenge[v.nachweis_id].append(v)
    k_glied, w_glied, fest_glied, storno_glied = _glieder(rt, pos['ergebnis_kette'])
    ids = {e.id for e in eintraege}
    nummer_von = {e.id: EL.nummer(e) for e in eintraege}

    # Verknuepfungen der einbezogenen Eintraege, Zustand zu den Positionen
    verkn, aktiv_je_ergebnis, mit = [], defaultdict(list), set()
    widerrufe = {w.verknuepfung_id: w.id for w in ElVerknuepfungWiderruf.query.filter(
        ElVerknuepfungWiderruf.verknuepfung_id.in_(list(k_glied)))} if k_glied else {}
    for k in (ElVerknuepfung.query.filter(ElVerknuepfung.eintrag_id.in_(ids)).order_by(ElVerknuepfung.id)
              if ids else []):
        if k.id not in k_glied:
            continue                                        # erst nach Glied y angelegt
        if widerrufe.get(k.id) in w_glied:
            zustand = 'widerrufen'
        elif k.ergebnis_id in storno_glied:
            zustand = 'ergebnis_storniert'
        else:
            zustand = 'aktiv'
            if k.eintrag_id not in {e.id for e in aktiv_je_ergebnis[k.ergebnis_id]}:
                aktiv_je_ergebnis[k.ergebnis_id].append(next(e for e in eintraege if e.id == k.eintrag_id))
            mit.add(k.eintrag_id)
        verkn.append({'id': k.id, 'eintrag': nummer_von[k.eintrag_id], 'ergebnis_id': k.ergebnis_id,
                      'herkunft': k.herkunft, 'zustand': zustand})

    # Ergebnisse: verknuepfte + die des Jahres, die bis Glied y festgeschrieben waren
    er_ids = {v['ergebnis_id'] for v in verkn} | {
        er.id for er in ElErgebnis.query.filter_by(rechtstraeger_id=rt.id, status='fest', jahr=jahr)
        if er.id in fest_glied}
    ergebnisse = []
    for er in sorted((db.session.get(ElErgebnis, i) for i in er_ids), key=lambda r: (r.jahr, r.nr)):
        # Nach dem Stichtag entstanden (jahresuebergreifend verknuepft): Angaben zum Entstehungstag, gekennzeichnet --
        # das Ergebnis gab es zum Stichtag noch nicht.
        nach = er.datum > stichtag
        s = ER.stand(er, stichtag=er.datum if nach else stichtag, bis_glied=pos['ergebnis_kette'])
        liste = aktiv_je_ergebnis.get(er.id, [])
        ergebnisse.append({
            'id': er.id, 'nummer': ER.nummer(er), 'typ': er.typ, 'bezeichnung': er.bezeichnung, 'version': er.version,
            'datum': er.datum.isoformat(), 'nach_stichtag': nach,
            # nur bei spaeter entstandenen Ergebnissen gesetzt -- sonst gelten die Angaben zum Stichtag des Stands
            # (der steht in 'stichtag'; hier NICHT wiederholt, sonst waeren Zwischenstaende verschiedener Tage
            # nie inhaltsgleich)
            'angaben_zum': er.datum.isoformat() if nach else None,
            'vorgaenger_id': er.vorgaenger_id, 'storniert': er.id in storno_glied,
            'lizenz': s['lizenz'], 'lizenz_text': s['lizenz_text'], 'stufe': s['stufe'],
            'schutzrecht': ({'art': er.sr_art, 'amt': er.sr_amt, 'amt_text': er.sr_amt_text,
                             **{f: (s[f].isoformat() if isinstance(s[f], date) else s[f]) for f in ER.SR_FELDER}}
                            if er.typ == 'schutzrecht' else None),
            'fundstellen': [_fundstelle(f) for f in s['fundstellen']],
            'sicht': {'summen': _summen(liste), 'wert': _wert(liste, bw), 'teile': len(liste),
                      'eintraege': len({EL.wurzel_id(e) for e in liste})}})
    for v in verkn:
        v['ergebnis'] = next((r['nummer'] for r in ergebnisse if r['id'] == v['ergebnis_id']), None)

    namen = {v.id: json.loads(v.namen).get('de') for v in ElTaetigkeitsartVersion.query.filter(
        ElTaetigkeitsartVersion.id.in_({e.taetigkeitsart_version_id for e in eintraege}))} if eintraege else {}
    zeilen = []
    for e in eintraege:
        nachweise = _nachweise_damals(e, pos, vorgaenge)
        cent, satz = BW.wert(e, bw)
        zeilen.append({
            'nummer': EL.nummer(e), 'kette_nr': e.kette_nr, 'pruefsumme': e.pruefsumme,
            'wurzel': EL.nummer(db.session.get(ElEintrag, EL.wurzel_id(e))),
            'teil': f'{e.teil_nr}/{e.teil_anzahl}' if e.teil_anzahl else None,
            'von': e.von.isoformat(), 'bis': e.bis.isoformat(), 'minuten': e.minuten,
            'erfassungsart': e.erfassungsart, 'herkunft': e.herkunft, 'person_id': e.person_id,
            'taetigkeitsart_id': e.taetigkeitsart_id, 'taetigkeitsart': namen.get(e.taetigkeitsart_version_id),
            'bereich_id': e.bereich_id, 'taetigkeit': e.taetigkeit,
            'stufe': max([*(n['stufe'] for n in nachweise), 'intern'], key=lambda st: EL.STUFE_STRENGE[st]),
            'wert_cent': cent, 'satz_cent': satz['cent_pro_stunde'] if satz else None, 'nachweise': nachweise,
            'mit_ergebnis': e.id in mit})
    je_art = _gruppiert(eintraege, lambda e: e.taetigkeitsart_id)
    art_name = {}
    for e in eintraege:
        art_name[e.taetigkeitsart_id] = namen.get(e.taetigkeitsart_version_id)    # spaeteste Version gewinnt
    mit_liste = [e for e in eintraege if e.id in mit]
    ohne_liste = [e for e in eintraege if e.id not in mit]
    return {
        'format': FORMAT, 'jahr': jahr, 'art': art, 'stichtag': stichtag.isoformat(), 'positionen': dict(pos),
        'eintraege': zeilen,
        'kennzahlen': {
            'summen': _summen(eintraege), 'teile': len(eintraege),
            'eintraege': len({EL.wurzel_id(e) for e in eintraege}), 'wert': _wert(eintraege, bw),
            'je_taetigkeitsart': [{'id': k, 'name': art_name.get(k), **v} for k, v in sorted(je_art.items())],
            'je_bereich': [{'id': k, **v} for k, v in sorted(_gruppiert(eintraege, lambda e: e.bereich_id).items(),
                                                             key=lambda kv: (kv[0] is None, kv[0] or 0))],
            'mit_ergebnis': _summen(mit_liste), 'ohne_ergebnis': _summen(ohne_liste),
            'mit_wert': _wert(mit_liste, bw), 'ohne_wert': _wert(ohne_liste, bw)},
        'ergebnisse': ergebnisse, 'verknuepfungen': verkn,
        'bewertung': ({'nr': bw.nr, 'pruefsumme': bw.pruefsumme, 'saetze': BW.bw_saetze(bw)}
                      if bw is not None else None),
    }


def anzeige(rt, daten):
    """Namen, wie sie beim Einfrieren hiessen (koennen sich spaeter aendern; nicht Teil der Rekonstruktion)."""
    bereiche = {b.id: b.name for b in FinBereich.query.all()}
    personen = {p.id: p.name for p in ElPerson.query.filter_by(rechtstraeger_id=rt.id)}
    return {'rechtstraeger': rt.name,
            'bereiche': {str(b['id']): bereiche.get(b['id']) for b in daten['kennzahlen']['je_bereich'] if b['id']},
            'personen': {str(i): personen.get(i) for i in sorted({e['person_id'] for e in daten['eintraege']})}}


def _ohne_positionen(daten):
    """Inhalt ohne Positionen und Stichtag (zwei Zwischenstaende an verschiedenen Tagen mit gleichem Inhalt = gleich)."""
    return {k: v for k, v in daten.items() if k not in ('positionen', 'stichtag')}


# --------------------------------------------------------------------------------------------------------------
# Veraenderung zum Vorgaenger
# --------------------------------------------------------------------------------------------------------------

def _aktive_paare(daten):
    return {(v['eintrag'], v['ergebnis']) for v in daten['verknuepfungen'] if v['zustand'] == 'aktiv'}


def _er_angaben(r):
    return {k: v for k, v in r.items() if k != 'sicht'}


def veraenderung(alt, neu):
    """Veraenderung von Stand alt (daten) zu neu (daten) -- dict mit 'anzahl' (0 = inhaltlich gleich)."""
    a = {e['nummer']: e for e in alt['eintraege']}
    n = {e['nummer']: e for e in neu['eintraege']}
    hinzu = sorted(set(n) - set(a))
    weg = sorted(set(a) - set(n))
    umgestuft = [{'nummer': x, 'alt': a[x]['stufe'], 'neu': n[x]['stufe'], 'erfassungsart': n[x]['erfassungsart']}
                 for x in sorted(set(a) & set(n)) if a[x]['stufe'] != n[x]['stufe']]
    nachgereicht = [{'nummer': x, 'anzahl': len({d['id'] for d in n[x]['nachweise']} - {d['id'] for d in a[x]['nachweise']})}
                    for x in sorted(set(a) & set(n))
                    if {d['id'] for d in n[x]['nachweise']} - {d['id'] for d in a[x]['nachweise']}]
    je_art = {}
    for art in ERFASSUNG_SCHLUESSEL:
        je_art[art] = {'hinzu': [x for x in hinzu if n[x]['erfassungsart'] == art],
                       'weg': [x for x in weg if a[x]['erfassungsart'] == art],
                       'minuten': neu['kennzahlen']['summen'][art] - alt['kennzahlen']['summen'][art]}
    minuten = {k: neu['kennzahlen']['summen'][k] - alt['kennzahlen']['summen'][k] for k in SUMMEN_SCHLUESSEL}
    vk_neu = sorted(_aktive_paare(neu) - _aktive_paare(alt), key=lambda p: (p[0] or '', p[1] or ''))
    vk_weg = sorted(_aktive_paare(alt) - _aktive_paare(neu), key=lambda p: (p[0] or '', p[1] or ''))
    ra = {r['nummer']: _er_angaben(r) for r in alt['ergebnisse']}
    rn = {r['nummer']: _er_angaben(r) for r in neu['ergebnisse']}
    er_geaendert = sorted(x for x in set(ra) & set(rn) if ra[x] != rn[x])
    bw_alt = (alt['bewertung'] or {}).get('nr')
    bw_neu = (neu['bewertung'] or {}).get('nr')
    wert_alt = (alt['kennzahlen']['wert'] or {}).get('cent')
    wert_neu = (neu['kennzahlen']['wert'] or {}).get('cent')
    erg = {'hinzu': hinzu, 'weg': weg, 'umgestuft': umgestuft, 'nachgereicht': nachgereicht, 'je_erfassungsart': je_art,
           'minuten': minuten, 'unbekannt_eintraege': (neu['kennzahlen']['summen']['unbekannt_eintraege']
                                                      - alt['kennzahlen']['summen']['unbekannt_eintraege']),
           'verknuepfungen_neu': [list(p) for p in vk_neu], 'verknuepfungen_weg': [list(p) for p in vk_weg],
           'ergebnisse_neu': sorted(set(rn) - set(ra)), 'ergebnisse_weg': sorted(set(ra) - set(rn)),
           'ergebnisse_geaendert': er_geaendert, 'bw': [bw_alt, bw_neu] if bw_alt != bw_neu else None,
           'wert_cent': [wert_alt, wert_neu] if wert_alt != wert_neu else None}
    erg['anzahl'] = (len(hinzu) + len(weg) + len(umgestuft) + sum(x['anzahl'] for x in nachgereicht) + len(vk_neu)
                     + len(vk_weg) + len(erg['ergebnisse_neu']) + len(erg['ergebnisse_weg']) + len(er_geaendert)
                     + (1 if erg['bw'] else 0))
    if not erg['anzahl'] and _ohne_positionen(alt) != _ohne_positionen(neu):
        erg['anzahl'] = 1                                   # sonstige Abweichung (sollte nicht vorkommen)
        erg['sonstiges'] = True
    return erg


# --------------------------------------------------------------------------------------------------------------
# Lesen
# --------------------------------------------------------------------------------------------------------------

def staende(rt, jahr=None, art=None):
    """Alle Staende in Kettenreihenfolge; art=None = beide Arten (fuer Kette/Pruefung), sonst nur diese Art."""
    q = ElJahresstand.query.filter_by(rechtstraeger_id=rt.id)
    if jahr is not None:
        q = q.filter_by(jahr=jahr)
    if art is not None:
        q = q.filter_by(art=art)
    return q.order_by(ElJahresstand.kette_nr).all()


def letzter_stand(rt, jahr, art='jahresstand'):
    return (ElJahresstand.query.filter_by(rechtstraeger_id=rt.id, jahr=jahr, art=art)
            .order_by(ElJahresstand.nr.desc()).first())


def daten(js):
    return json.loads(js.schnappschuss)['daten']


def anzeige_von(js):
    return json.loads(js.schnappschuss)['anzeige']


def veraenderung_von(js):
    return json.loads(js.veraenderung) if js.veraenderung else None


def fruehestes_jahr(rt):
    """Erstes Jahr, das eingefroren werden kann: Projektbeginn bzw. erster Eintrag/erstes Ergebnis."""
    jahre = [e.jahr for e in ElEintrag.query.filter_by(rechtstraeger_id=rt.id, status='fest', art='eintrag')]
    jahre += [er.jahr for er in ElErgebnis.query.filter_by(rechtstraeger_id=rt.id, status='fest')]
    beginn = EL.projektbeginn(rt)
    if beginn:
        jahre.append(beginn.year)
    return min(jahre, default=None)


def einfrierbar_ab(jahr):
    """Stand 1 erst ab dem 01.01. des Folgejahres (deutsche Zeit, Robby 06.12.2026)."""
    return date(jahr + 1, 1, 1)


def zwischenstand_moeglich(jahr, heute=None):
    """Zwischenstaende nur im laufenden Jahr (deutsche Zeit)."""
    return (heute or EL.heute()).year == jahr


def jahre_uebersicht(rt):
    """Je Jahr (neueste zuerst): {'jahr', 'staende', 'neuester', 'jetzt' (daten heute), 'leer', 'einfrierbar',
    'aenderungen' (seit dem neuesten Stand, oder None), 'ab'}."""
    erstes = fruehestes_jahr(rt)
    if erstes is None:
        return []
    heute = EL.heute()
    pos = positionen_jetzt(rt)
    erg = []
    for jahr in range(max(heute.year, erstes), erstes - 1, -1):
        liste = staende(rt, jahr, 'jahresstand')
        zwischen = staende(rt, jahr, 'zwischenstand')
        neuester = liste[-1] if liste else None
        jetzt = aufbauen(rt, jahr, pos)
        erg.append({'jahr': jahr, 'staende': liste, 'zwischenstaende': zwischen, 'neuester': neuester, 'jetzt': jetzt,
                    'zwischenstand_moeglich': zwischenstand_moeglich(jahr, heute),
                    'leer': not jetzt['eintraege'] and not jetzt['ergebnisse'],
                    'aenderungen': veraenderung(daten(neuester), jetzt) if neuester is not None else None,
                    'einfrierbar': heute >= einfrierbar_ab(jahr), 'ab': einfrierbar_ab(jahr)})
    return erg


# --------------------------------------------------------------------------------------------------------------
# Einfrieren
# --------------------------------------------------------------------------------------------------------------

def stand_pruefsumme(js, vorige):
    inhalt = {'rechtstraeger_id': js.rechtstraeger_id, 'jahr': js.jahr, 'art': js.art,
              'stichtag': js.stichtag.isoformat(), 'nr': js.nr, 'kette_nr': js.kette_nr,
              'vorgaenger_id': js.vorgaenger_id, 'grund': js.grund, 'positionen': positionen(js),
              'schnappschuss_sha': js.schnappschuss_sha, 'veraenderung': js.veraenderung,
              'angelegt_am': B._utc_text(js.angelegt_am), 'angelegt_von': js.angelegt_von, 'vorige': vorige or ''}
    return sha(kanonisch(inhalt))


def vorschau(rt, jahr, art='jahresstand'):
    """Was „Einfrieren“ jetzt speichern wuerde (ohne zu speichern): daten, Veraenderung zum letzten Stand derselben
    Art, Fehler."""
    if art not in dict(ARTEN):
        raise JahresstandFehler('Unbekannte Art.')
    vor = letzter_stand(rt, jahr, art)
    d = aufbauen(rt, jahr, positionen_jetzt(rt), art, stichtag_fuer(jahr, art))
    fehler = None
    try:
        _darf(rt, jahr, art, vor, d, grund='x' * GRUND_MIN)
    except JahresstandFehler as f:
        fehler = str(f)
    entwuerfe = [e for e in EL.entwuerfe(rt) if e.von.year <= jahr <= e.bis.year]
    return {'daten': d, 'vor': vor, 'veraenderung': veraenderung(daten(vor), d) if vor else None, 'fehler': fehler,
            'entwuerfe': entwuerfe}


def _darf(rt, jahr, art, vor, d, grund):
    heute = EL.heute()
    if art == 'zwischenstand':
        if not zwischenstand_moeglich(jahr, heute):
            raise JahresstandFehler(f'Ein Zwischenstand ist nur im laufenden Jahr möglich ({jahr} ist nicht das '
                                    'laufende Jahr). Nach Jahresende wird der reguläre Jahresstand eingefroren.')
        if not d['eintraege'] and not d['ergebnisse']:
            raise JahresstandFehler(f'Für {jahr} gibt es noch keinen festgeschriebenen Eintrag und kein Ergebnis – '
                                    'nichts einzufrieren.')
        if vor is not None and _ohne_positionen(daten(vor)) == _ohne_positionen(d):
            raise JahresstandFehler(f'Seit {stand_text(vor)} hat sich für {jahr} nichts geändert – ein weiterer '
                                    'Zwischenstand würde nichts ändern.')
        return
    if heute < einfrierbar_ab(jahr):
        raise JahresstandFehler(f'Stand 1 für {jahr} ist erst ab dem {einfrierbar_ab(jahr):%d.%m.%Y} möglich '
                                '(nach Ende des Jahres, deutsche Zeit).')
    erstes = fruehestes_jahr(rt)
    if erstes is None or jahr < erstes:
        raise JahresstandFehler(f'Für {jahr} gibt es keine Eigenleistungsdaten.')
    if vor is None:
        if not d['eintraege'] and not d['ergebnisse']:
            raise JahresstandFehler(f'Für {jahr} gibt es noch keinen festgeschriebenen Eintrag und kein Ergebnis – '
                                    'nichts einzufrieren.')
        return
    if len(' '.join((grund or '').split())) < GRUND_MIN:
        raise JahresstandFehler(f'Ein Folgestand braucht einen Grund (mindestens {GRUND_MIN} Zeichen), z. B. '
                                '„nachgereichter Nachweis“ oder „Korrektur EL-2026-0012“.')
    if _ohne_positionen(daten(vor)) == _ohne_positionen(d):
        raise JahresstandFehler(f'Seit {stand_text(vor)} hat sich für {jahr} nichts geändert – ein Folgestand würde '
                                'nichts ändern.')


def einfrieren(rt, jahr, grund, von, art='jahresstand'):
    """Neuer Jahresstand bzw. Zwischenstand (Aufrufer committet + protokolliert). Sperrt den Rechtstraeger wie jedes
    Festschreiben und liest ALLES erst danach -- Positionen, Nummer, Kettenende sind damit ein konsistenter
    Zeitpunkt, zwei gleichzeitige Einfrierungen bekommen lueckenlose Standnummern (je Art getrennt)."""
    if art not in dict(ARTEN):
        raise JahresstandFehler('Unbekannte Art.')
    rt = B._sperren(rt)
    grund = ' '.join((grund or '').split())[:500] or None
    stichtag = stichtag_fuer(jahr, art)
    pos = positionen_jetzt(rt)
    vor = letzter_stand(rt, jahr, art)
    d = aufbauen(rt, jahr, pos, art, stichtag)
    _darf(rt, jahr, art, vor, d, grund)
    schnapp = kanonisch({'daten': d, 'anzeige': anzeige(rt, d)})
    letzte = (ElJahresstand.query.filter_by(rechtstraeger_id=rt.id).order_by(ElJahresstand.kette_nr.desc()).first())
    js = ElJahresstand(rechtstraeger_id=rt.id, jahr=jahr, art=art, stichtag=stichtag, nr=(vor.nr if vor else 0) + 1,
                       kette_nr=(letzte.kette_nr if letzte else 0) + 1, vorgaenger_id=vor.id if vor else None,
                       grund=grund, eintrag_kette_bis=pos['eintrag_kette'], ergebnis_kette_bis=pos['ergebnis_kette'],
                       bw_nr=pos['bw'], nachweis_bis=pos['nachweis_bis'], stufe_bis=pos['stufe_bis'],
                       schnappschuss=schnapp, schnappschuss_sha=sha(schnapp),
                       veraenderung=kanonisch(veraenderung(daten(vor), d)) if vor else None,
                       angelegt_am=EL.jetzt(), angelegt_von=von)
    js.pruefsumme = stand_pruefsumme(js, letzte.pruefsumme if letzte else None)
    db.session.add(js)
    db.session.flush()
    return js


# --------------------------------------------------------------------------------------------------------------
# Pruefung
# --------------------------------------------------------------------------------------------------------------

def kette_pruefen(rt):
    """Kette der Jahresstaende lueckenlos + unveraendert, Standnummern je Jahr UND Art lueckenlos, Vorgaenger
    richtig (nur innerhalb derselben Art), Stichtag passend, Schnappschuss unveraendert (SHA-256)."""
    fehler, vorige = [], None
    je_jahr = defaultdict(list)
    for i, js in enumerate(staende(rt), 1):
        if js.art not in dict(ARTEN):
            fehler.append(f'Kette der Jahresstände: Glied {js.kette_nr} hat eine unbekannte Art.')
        elif js.art == 'jahresstand' and js.stichtag != date(js.jahr, 12, 31):
            fehler.append(f'{stand_text(js)}: Stichtag ist nicht der 31.12.')
        elif js.art == 'zwischenstand' and js.stichtag.year != js.jahr:
            fehler.append(f'{stand_text(js)}: Stichtag liegt nicht im Jahr {js.jahr}.')
        if js.kette_nr != i:
            fehler.append(f'Kette der Jahresstände: an Stelle {i} steht Glied {js.kette_nr}.')
        if stand_pruefsumme(js, vorige) != js.pruefsumme:
            fehler.append(f'{stand_text(js)}: Prüfsumme stimmt nicht – der Stand wurde nachträglich verändert.')
        if sha(js.schnappschuss) != js.schnappschuss_sha:
            fehler.append(f'{stand_text(js)}: Schnappschuss wurde verändert (SHA-256 stimmt nicht).')
        vorige = js.pruefsumme
        je_jahr[(js.jahr, js.art)].append(js)
    for (jahr, art), liste in sorted(je_jahr.items()):
        liste.sort(key=lambda s: s.nr)
        wort = 'Zwischenstände' if art == 'zwischenstand' else 'Jahresstände'
        if [s.nr for s in liste] != list(range(1, len(liste) + 1)):
            fehler.append(f'{wort} {jahr}: Standnummern nicht lückenlos.')
        for alt, neu in pairwise(liste):
            if neu.vorgaenger_id != alt.id:
                fehler.append(f'{stand_text(neu)}: verweist nicht auf {stand_text(alt)} als Vorgänger.')
        if liste and liste[0].vorgaenger_id is not None:
            fehler.append(f'{stand_text(liste[0])}: der erste Stand hat einen Vorgänger.')
    return fehler


def rekonstruktion_pruefen(rt):
    """Schnappschuss == Rekonstruktion aus den Vorgaengen bis zu den gespeicherten Positionen; Veraenderung ==
    neu berechnet. Abweichung = Fehler (rot)."""
    fehler = []
    vorher = {}
    for js in staende(rt):
        try:
            gespeichert = daten(js)
        except (ValueError, KeyError):
            fehler.append(f'{stand_text(js)}: Schnappschuss nicht lesbar.')
            continue
        neu = aufbauen(rt, js.jahr, positionen(js), js.art, js.stichtag)
        if gespeichert != neu:
            fehler.append(f'{stand_text(js)}: Schnappschuss passt nicht zur Rekonstruktion aus den Einträgen, '
                          'Ergebnissen, Nachweisen und Bewertungen bis zu den gespeicherten Kettenpositionen.')
        alt = vorher.get((js.jahr, js.art))
        if alt is not None and veraenderung_von(js) != veraenderung(alt, gespeichert):
            fehler.append(f'{stand_text(js)}: gespeicherte Veränderung zum Vorgänger stimmt nicht.')
        if alt is None and js.veraenderung is not None:
            fehler.append(f'{stand_text(js)}: erster Stand mit Veränderung zum Vorgänger.')
        vorher[(js.jahr, js.art)] = gespeichert
    return fehler


def hinweise(rt):
    """Hinweise (kein Fehler): Aenderungen seit dem neuesten Stand; abgelaufene Jahre noch ohne Stand."""
    erg = []
    for z in jahre_uebersicht(rt):
        if z['neuester'] is not None and z['aenderungen']['anzahl']:
            erg.append(f'{z["jahr"]}: {z["aenderungen"]["anzahl"]} Änderung(en) seit {stand_text(z["neuester"])}, '
                       'noch nicht eingefroren.')
        elif z['neuester'] is None and z['einfrierbar'] and not z['leer']:
            erg.append(f'{z["jahr"]}: noch kein Jahresstand eingefroren.')
    return erg


def pruefpunkte(rt):
    """[(titel, fehler, ist_hinweis)] fuer die Pruefseite der Eigenleistung."""
    return [('Kette der Jahresstände vollständig und unverändert', kette_pruefen(rt), False),
            ('Jahresstände = Rekonstruktion aus den Vorgängen bis zu ihren Kettenpositionen',
             rekonstruktion_pruefen(rt), False),
            ('Jedes Jahr mit Daten hat einen Jahresstand, seitdem unverändert', hinweise(rt), True)]


# Fuer Tests/Exporte: Ergebnis-Angaben eines Stands nach Nummer
def ergebnis_im_stand(d, nummer):
    return next((r for r in d['ergebnisse'] if r['nummer'] == nummer), None)


def bewertung_im_stand(rt, js):
    return ElBewertung.query.filter_by(rechtstraeger_id=rt.id, nr=js.bw_nr).first() if js.bw_nr else None
