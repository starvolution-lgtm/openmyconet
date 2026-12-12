"""veroeffentlichung_el.py -- oeffentliche Zahlen der Eigenleistung (Stufe EL4a, 08.12.2026).

Quelle ist immer ein eingefrorener Jahres- oder Zwischenstand (EL 11): dessen Eintraege (Minuten, Erfassungsart,
Herkunft, Person) bilden die Bausteine. Gezaehlt wird nur „zur Veroeffentlichung freigegebene Eigenleistung“
(Antwort 3): interne Eintraege fliessen nur aggregiert ein, VERTRAULICH gestufte Eintraege nie -- massgeblich ist die
Stufe zu den Kettenpositionen der Vorschau (nachgereichte Nachweise, Stufen-Vorgaenge), damit die taegliche Pruefung
exakt nachrechnen kann. Beitraege Dritter stehen nie in der eigenen Arbeit (EL 5) und nur mit mindestens
`oeffentlich_min_unterstuetzer` verschiedenen externen Personen; keine Namen (Antwort 5). Der Wert (Euro) nur, wenn der
gesperrte Schalter `el_wert_oeffentlich` mit Grundlage eingeschaltet ist UND „Wert zeigen“ gewaehlt ist (Antwort 4).
Einzeln gezeigt werden nur Ergebnisse der Stufe „öffentlich“ -- ohne interne Nummern.

Kein Zugriff auf Finanztabellen: Eigenleistung und Finanzen bleiben getrennt (EL 2).
"""
import json
from collections import defaultdict

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_jahresstand as JS
from omn import einstellungen as E
from omn import veroeffentlichung as V
from omn.extensions import db
from omn.models import (ElEintrag, ElErgebnis, ElErgebnisKette, ElJahresstand, ElNachweis, ElStufeVorgang,
                        VeroeffentlichungWiederfreigabe)

BEREICH = 'el'
ERFASSUNG = JS.ERFASSUNG_SCHLUESSEL
TITEL = {'stunden': 'Arbeitszeit gesamt (eigene Arbeit, freigegeben)', 'stunden:eigen': 'davon ohne KI-Unterstützung',
         'stunden:ki': 'davon KI-unterstützt', 'erfassung:dokumentiert': 'Erfassungsart dokumentiert',
         'erfassung:rekonstruiert': 'Erfassungsart rekonstruiert', 'erfassung:geschaetzt': 'Erfassungsart geschätzt',
         'dritte': 'Beiträge Dritter (Arbeitszeit)', 'wert': 'Wert (kalkulatorisch)'}
SUMMEN = ('stunden', 'dritte', 'wert')
KOSTEN_DETAIL, KOSTEN_SUMME = 3, 5


def wert_erlaubt():
    """Gesperrter Schalter (Antwort 4): nur mit eingetragener Grundlage."""
    return bool(E.wert('el_wert_oeffentlich')) and len((E.wert('el_wert_grundlage') or '').strip()) >= 10


def stufen_bis(rt):
    """Heutige Positionen der Stufen-Grundlage: hoechste nachgereichte Nachweis-ID und Stufen-Vorgangs-ID."""
    return {'nachweis_bis': max([n.id for n in JS._nachgereichte(rt)], default=0),
            'stufe_bis': max([v.id for v in JS._stufen_vorgaenge(rt)], default=0)}


def eintrag_stufen(rt, ids, nachweis_bis, stufe_bis):
    """{eintrag_id: stufe} zu den Positionen: strengste Stufe der Nachweise (nachgereichte nur bis nachweis_bis),
    Stufen-Vorgaenge nur bis stufe_bis; ohne Nachweis 'intern' (16.4)."""
    vorgaenge = defaultdict(list)
    for v in JS._stufen_vorgaenge(rt).filter(ElStufeVorgang.id <= stufe_bis).order_by(ElStufeVorgang.id):
        vorgaenge[v.nachweis_id].append(v)
    erg = {i: 'intern' for i in ids}
    if not ids:
        return erg
    for n in ElNachweis.query.filter(ElNachweis.eintrag_id.in_(list(ids))):
        if n.nachgereicht and n.id > nachweis_bis:
            continue
        st = JS._stufe_damals(n, vorgaenge)
        if EL.STUFE_STRENGE[st] > EL.STUFE_STRENGE[erg[n.eintrag_id]]:
            erg[n.eintrag_id] = st
    return erg


def _eintrag_ids(rt, kette_nrn):
    if not kette_nrn:
        return {}
    return {e.kette_nr: e.id for e in ElEintrag.query.filter(ElEintrag.rechtstraeger_id == rt.id,
                                                              ElEintrag.kette_nr.in_(list(kette_nrn)))}


def rohdaten(rt, js, pos):
    """Bausteine des Jahresstands: [{'v', 'minuten', 'wert_cent', 'erfassungsart', 'herkunft', 'person_id',
    'vertraulich'}] -- ohne Eintraege mit unbekanntem Umfang."""
    d = JS.daten(js)
    ids = _eintrag_ids(rt, {z['kette_nr'] for z in d['eintraege']})
    stufen = eintrag_stufen(rt, set(ids.values()), pos['nachweis_bis'], pos['stufe_bis'])
    erg = []
    for z in d['eintraege']:
        if z['minuten'] is None:
            continue
        erg.append({'v': f'E{z["kette_nr"]}', 'minuten': z['minuten'], 'wert_cent': z.get('wert_cent'),
                    'erfassungsart': z['erfassungsart'], 'herkunft': z['herkunft'], 'person_id': z['person_id'],
                    'vertraulich': stufen.get(ids.get(z['kette_nr'])) == 'vertraulich'})
    return erg


def alle_zeilen(roh, mit_wert):
    """Alle moeglichen oeffentlichen Zeilen: {zeile: {baustein: beitrag}}. Beitrag in Minuten, beim Wert in Cent."""
    z = defaultdict(dict)
    for e in roh:
        if e['vertraulich']:
            continue                                   # Antwort 3: vertraulich nie in oeffentlichen Auswertungen
        v = e['v']
        if e['herkunft'] == 'dritter':
            z['dritte'][v] = e['minuten']
            continue
        z['stunden'][v] = e['minuten']
        z['stunden:ki' if e['herkunft'] == 'ki' else 'stunden:eigen'][v] = e['minuten']
        z[f'erfassung:{e["erfassungsart"]}'][v] = e['minuten']
        if mit_wert and e['wert_cent']:
            z['wert'][v] = e['wert_cent']
    return {k: v for k, v in z.items() if v}


def zeilen(roh, zustand, mit_wert):
    return {k: v for k, v in alle_zeilen(roh, mit_wert).items() if k not in zustand['aus']}


def _aktionen(roh, mit_wert):
    def aktionen(zustand):
        return [(KOSTEN_SUMME if z in SUMMEN else KOSTEN_DETAIL, f'„{TITEL.get(z, z)}“ ausgeblendet',
                 V.gemeinsam_ausblenden(zustand, [z])) for z in zeilen(roh, zustand, mit_wert)]
    return aktionen


def stunden_gerundet(minuten):
    """Auf 10 Stunden (Zusatzmassnahme, kein Schutznachweis)."""
    return ((minuten + 300) // 600) * 10


def euro_gerundet(cent):
    """Auf 100 Euro (Zusatzmassnahme)."""
    return ((cent + 5000) // 10000) * 100


def _oeffentlich_wert(zeile, sp):
    s = sum(sp.values())
    return euro_gerundet(s) if zeile == 'wert' else stunden_gerundet(s)


def _meta(rt, variablen, roh_jetzt):
    """meta je Baustein E<kette_nr>: Klasse/Partei aus dem Eintrag, vertraulich = heutige Stufe (auch fuer Bausteine
    frueherer Staende, P1/P3)."""
    ids = _eintrag_ids(rt, {int(v[1:]) for v in variablen})
    eintraege = {e.id: e for e in ElEintrag.query.filter(ElEintrag.id.in_(list(ids.values())))} if ids else {}
    pos = stufen_bis(rt)
    stufen = eintrag_stufen(rt, set(ids.values()), pos['nachweis_bis'], pos['stufe_bis'])
    erg = {}
    for v in variablen:
        e = eintraege.get(ids.get(int(v[1:])))
        if e is None:
            erg[v] = {'klasse': 'unterstuetzer', 'partei': V.UNBEKANNT, 'vertraulich': True}
            continue
        dritter = e.herkunft == 'dritter'
        erg[v] = {'klasse': 'unterstuetzer' if dritter else 'eigen',
                  'partei': f'P{e.person_id}' if dritter else V.EIGEN,
                  'vertraulich': stufen.get(e.id) == 'vertraulich'}
    return erg


def ergebnisse_oeffentlich(rt, js, ergebnis_kette):
    """Nur Ergebnisse, die im Stand UND zu den Positionen „öffentlich“ und nicht storniert sind. Ohne Nummern."""
    erg, ids = [], []
    for r in JS.daten(js)['ergebnisse']:
        if r['stufe'] != 'oeffentlich' or r['storniert']:
            continue
        er = db.session.get(ElErgebnis, r['id'])
        s = ER.stand(er, bis_glied=ergebnis_kette)
        if s['stufe'] != 'oeffentlich' or s.get('storniert'):
            continue
        ids.append(er.id)
        erg.append({'typ': r['typ'], 'bezeichnung': r['bezeichnung'], 'version': r['version'], 'datum': r['datum'],
                    'lizenz': r['lizenz']})
    return erg, ids


def ergebnis_kette_jetzt(rt):
    return db.session.query(db.func.max(ElErgebnisKette.kette_nr)).filter(
        ElErgebnisKette.rechtstraeger_id == rt.id).scalar() or 0


def standwahl(rt, jahr):
    """Eingefrorene Staende des Jahres, neuester zuerst (Jahresstaende und Zwischenstaende)."""
    return (ElJahresstand.query.filter_by(rechtstraeger_id=rt.id, jahr=jahr)
            .order_by(ElJahresstand.kette_nr.desc()).all())


def optionen_lesen(roh_optionen):
    o = roh_optionen or {}
    return {'zeige_stunden': bool(o.get('zeige_stunden')), 'zeige_wert': bool(o.get('zeige_wert')),
            'aus': sorted({str(x) for x in o.get('aus', []) if str(x).strip()})}


def vorschau(rt, js, optionen=None, jetzt=None, hinweis=None):
    """Entwurf eines EL-Stands zum eingefrorenen Stand js. Aendert nichts."""
    jetzt = jetzt or B.jetzt()
    optionen = optionen_lesen(optionen)
    fehler = []
    mit_wert = optionen['zeige_wert'] and wert_erlaubt()
    if optionen['zeige_wert'] and not mit_wert:
        fehler.append('„Wert zeigen“ ist gesperrt, bis der Schalter „Wert der Eigenleistung veröffentlichen“ mit '
                      'Grundlage eingeschaltet ist.')
    art = 'vorlaeufig' if js.art == 'zwischenstand' else 'endgueltig'
    pos = {'jahresstand_id': js.id, **stufen_bis(rt), 'ergebnis_kette': ergebnis_kette_jetzt(rt)}
    roh = rohdaten(rt, js, pos)
    werte = {e['v']: e['minuten'] for e in roh}
    hist, hist_werte = V.historie(BEREICH, rt)
    alle_werte = {**hist_werte, **werte}
    meta = _meta(rt, set(alle_werte), roh)
    start = {'aus': sorted(set(optionen['aus']) | (set() if optionen['zeige_stunden']
                                                   else {'stunden', 'stunden:eigen', 'stunden:ki',
                                                         *(f'erfassung:{a}' for a in ERFASSUNG), 'wert'}))}
    zustand, schritte, start_unsicher = V.aufloesen(
        lambda zu: zeilen(roh, zu, mit_wert), start, _aktionen(roh, mit_wert), hist, alle_werte, meta,
        optionen['zeige_stunden'])
    sichtbar = zeilen(roh, zustand, mit_wert)
    rest, alt = V.bewerten(sichtbar, hist, alle_werte, meta, optionen['zeige_stunden'], mit_alt=True)
    ergebnisse, ergebnis_ids = ergebnisse_oeffentlich(rt, js, pos['ergebnis_kette'])
    if rest or not (sichtbar or ergebnisse):
        status = 'zurueckstellen'
    else:
        status = 'reduziert' if schritte else 'vollstaendig'
    abstand = V.abstand_mangel(BEREICH, rt, js.jahr, art, jetzt)
    if abstand:
        fehler.append(abstand)
    dritte_vorhanden = any(e['herkunft'] == 'dritter' and not e['vertraulich'] for e in roh)
    positionen = {**pos, **zustand, 'mit_wert': mit_wert}
    oeffentlich = {'format': V.FORMAT, 'bereich': BEREICH, 'jahr': js.jahr, 'art': art,
                   'stichtag': js.stichtag.isoformat(), 'kennzeichnung': 'freigegebene_eigenleistung',
                   'zeilen': {z: _oeffentlich_wert(z, sp) for z, sp in sorted(sichtbar.items())},
                   'einheiten': {z: ('euro' if z == 'wert' else 'stunden') for z in sorted(sichtbar)},
                   'dritte_vorhanden': dritte_vorhanden and 'dritte' not in sichtbar,
                   'bewertung': (JS.daten(js).get('bewertung') or {}).get('nr') if 'wert' in sichtbar else None,
                   'ergebnisse': ergebnisse}
    zusammensetzung = {'zeilen': {z: dict(sorted(sp.items())) for z, sp in sorted(sichtbar.items())},
                       'werte': {v: werte[v] for v in sorted({v for sp in sichtbar.values() for v in sp})},
                       'ergebnisse': ergebnis_ids}
    pruefbericht = {
        'status': status, 'schritte': schritte, 'zeige_stunden': optionen['zeige_stunden'], 'mit_wert': mit_wert,
        'gruende': [{'grund': g, 'zeilen': zl, 'bausteine': len(a)} for a, g, zl in start_unsicher],
        'rest': [{'grund': g, 'zeilen': zl, 'bausteine': len(a)} for a, g, zl in rest],
        'alt': [{'grund': g, 'bausteine': len(a)} for a, g, zl in alt if g != 'eigene'],
        'vertraulich_ausgeschlossen': sum(1 for e in roh if e['vertraulich']),
        'verglichen_mit': len({k[0] for k in hist}), 'min_buchungen': V.min_buchungen(),
        'min_unterstuetzer': V.min_unterstuetzer(),
        'zusatz': 'Rundung auf 10 Stunden bzw. 100 € und Mindestabstand sind Zusatzmaßnahmen, kein Schutznachweis.'}
    entwurf = {'bereich': BEREICH, 'jahr': js.jahr, 'art': art, 'stichtag': js.stichtag, 'positionen': positionen,
               'oeffentlich': oeffentlich, 'zusammensetzung': zusammensetzung, 'pruefbericht': pruefbericht,
               'optionen': optionen, 'quelle': {'jahresstand_id': js.id}, 'fehler': fehler,
               'anzeige': [{'zeile': z, 'titel': TITEL.get(z, z), 'exakt': sum(sp.values()),
                            'gerundet': _oeffentlich_wert(z, sp), 'einheit': 'euro' if z == 'wert' else 'stunden'}
                           for z, sp in sorted(sichtbar.items(), key=lambda kv: list(TITEL).index(kv[0]))],
               'ausgeblendet': [TITEL.get(z, z) for z in zustand['aus'] if z in alle_zeilen(roh, mit_wert)],
               'js_text': JS.kurz_text(js)}
    entwurf['vorschau_sha'] = V.sha(V.kanonisch({k: entwurf[k] for k in (
        'jahr', 'art', 'positionen', 'oeffentlich', 'zusammensetzung', 'pruefbericht', 'optionen', 'quelle')}))
    return V.fertigstellen(BEREICH, rt, entwurf, hinweis, jetzt)


def neu_berechnen(rt, stand):
    """Taegliche Pruefung: aus Jahresstand + gespeicherten Positionen exakt nachrechnen. [fehler]"""
    pos = json.loads(stand.positionen)
    js = db.session.get(ElJahresstand, stand.jahresstand_id)
    name = f'Eigenleistung {stand.jahr}/Stand {stand.nr}'
    if js is None:
        return [f'{name}: zugrunde liegender Jahresstand fehlt.']
    roh = rohdaten(rt, js, pos)
    sichtbar = zeilen(roh, {'aus': pos['aus']}, pos['mit_wert'])
    z = json.loads(stand.zusammensetzung)
    o = json.loads(stand.oeffentlich)
    if {k: dict(sp) for k, sp in sichtbar.items()} != z['zeilen']:
        return [f'{name}: Zusammensetzung lässt sich aus dem Jahresstand nicht mehr exakt nachrechnen.']
    if {k: _oeffentlich_wert(k, sp) for k, sp in sichtbar.items()} != o['zeilen']:
        return [f'{name}: veröffentlichte Zahlen passen nicht zur Zusammensetzung.']
    return []


def wiederfreigaben(stand):
    return (VeroeffentlichungWiederfreigabe.query.filter_by(bereich=BEREICH, stand_id=stand.id)
            .order_by(VeroeffentlichungWiederfreigabe.id).all())


def _ergebnis_folge(ids):
    """Veroeffentlichte Ergebnisse samt ihrer Berichtigungen: eine Berichtigung kann die Stufe ebenfalls aendern."""
    offen, gesehen = list(ids), []
    while offen:
        er = db.session.get(ElErgebnis, offen.pop(0))
        if er is None or er in gesehen:
            continue
        gesehen.append(er)
        offen += [int(v.wert) for v in ER.vorgaenge(er) if v.feld == 'storniert' and (v.wert or '').isdigit()]
    return gesehen


def sperre_von(stand):
    """Automatische Sperre (P3/P9): Zeitpunkt der ersten Stufenaenderung weg von „oeffentlich“, die nach dem Stand bzw.
    nach der letzten Wiederfreigabe in die Ergebnis-Kette kam, sonst None. Abgeleitet aus der unveraenderlichen Kette:
    wirkt sofort und bleibt, auch wenn die Stufe spaeter wieder „oeffentlich“ wird."""
    ids = json.loads(stand.zusammensetzung).get('ergebnisse', [])
    if not ids:
        return None
    ab = max([json.loads(stand.positionen)['ergebnis_kette'], *(w.ergebnis_kette for w in wiederfreigaben(stand))])
    folge = _ergebnis_folge(ids)
    treffer = []
    for er in folge:
        if er.id not in ids and er.stufe != 'oeffentlich':
            g = ElErgebnisKette.query.filter_by(ergebnis_id=er.id, ereignis='ergebnis').first()
            if g is not None and g.kette_nr > ab:
                treffer.append((g.kette_nr, g.am))
        vorgaenge = {v.id: v for v in ER.vorgaenge(er) if v.feld == 'stufe' and v.wert != 'oeffentlich'}
        for g in ElErgebnisKette.query.filter_by(ergebnis_id=er.id, ereignis='vorgang'):
            if g.vorgang_id in vorgaenge and g.kette_nr > ab:
                treffer.append((g.kette_nr, g.am))
    return min(treffer)[1] if treffer else None


def wiederfreigeben(rt, stand, grund, von, jetzt):
    """Ausdrueckliche Entscheidung (P9), nur wenn alle veroeffentlichten Ergebnisse (und ihre Berichtigungen) heute
    wieder „oeffentlich“ sind. Kein Commit. Aufruf unter der Sperre des Rechtstraegers."""
    grund = (grund or '').strip()
    if V.rueckzug_von(BEREICH, stand) is not None:
        raise V.VeroeffentlichungFehler('Dieser Stand ist zurückgezogen – ein Rückzug ist endgültig.')
    if sperre_von(stand) is None:
        raise V.VeroeffentlichungFehler('Dieser Stand ist nicht gesperrt.')
    if len(grund) < 10:
        raise V.VeroeffentlichungFehler('Bitte den Grund der Wiederfreigabe angeben (mindestens 10 Zeichen).')
    if any(ER.stand(er)['stufe'] != 'oeffentlich'
           for er in _ergebnis_folge(json.loads(stand.zusammensetzung)['ergebnisse'])):
        raise V.VeroeffentlichungFehler('Nicht möglich: ein veröffentlichtes Ergebnis ist weiterhin nicht „öffentlich“.')
    w = VeroeffentlichungWiederfreigabe(bereich=BEREICH, stand_id=stand.id, ergebnis_kette=ergebnis_kette_jetzt(rt),
                                        grund=grund[:500], am=jetzt, von=von)
    db.session.add(w)
    return w


def rueckzug_hinweise(rt):
    """P3: veroeffentlichte Ergebnisse, die heute nicht mehr „öffentlich“ (oder storniert) sind -> Rueckzug noetig.
    Nur nicht zurueckgezogene Staende. [hinweis]"""
    hinweise = []
    for s in V.staende(BEREICH, rt):
        if V.rueckzug_von(BEREICH, s) is not None:
            continue
        if sperre_von(s) is not None:
            hinweise.append(f'Eigenleistung {s.jahr}/Stand {s.nr}: automatisch gesperrt, weil ein veröffentlichtes '
                            'Ergebnis nicht mehr „öffentlich“ war – Stand zurückziehen oder ausdrücklich wieder '
                            'freigeben.')
            continue
        for er_id in json.loads(s.zusammensetzung).get('ergebnisse', []):
            er = db.session.get(ElErgebnis, er_id)
            st = ER.stand(er) if er is not None else None
            if st is None or st['stufe'] != 'oeffentlich' or st.get('storniert'):
                hinweise.append(f'Eigenleistung {s.jahr}/Stand {s.nr}: ein veröffentlichtes Ergebnis ist nicht mehr '
                                '„öffentlich“ – Stand zurückziehen (Rückzug mit Grund).')
                break
    return hinweise


def pruefpunkte(rt):
    """Stufe EL4a, fuer die Pruefseite der Eigenleistung: [(titel, fehler, ist_hinweis)]."""
    fehler = V.kette_pruefen(BEREICH, rt)
    for s in V.staende(BEREICH, rt):
        fehler += neu_berechnen(rt, s)
    return [('Veröffentlichungsstände unverändert, Dateien unverändert und aus dem Jahresstand exakt nachrechenbar',
             fehler, False),
            ('Veröffentlichte Ergebnisse weiterhin „öffentlich“ (sonst Rückzug)', rueckzug_hinweise(rt), True)]
