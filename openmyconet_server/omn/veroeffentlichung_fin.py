"""veroeffentlichung_fin.py -- oeffentliche Finanzzahlen eines Stands (Stufe B4a, 08.12.2026).

Was eine Zahl ist: je festgeschriebener Buchung (Kettenposition <= kette_bis, Zahlungsdatum im Jahr bis zum Stichtag)
ihr exakter Beitrag zu den Rohzeilen -- dieselbe Rechnung wie Gegenueberstellung und Jahresabschluss (B.beitrag,
B.wirkung), gegengeprueft gegen B.geldbestand / B.offen_summe / B.ungeklaert_summe bzw. den gespeicherten
Jahresabschluss. Aus den Rohzeilen werden die oeffentlichen Zeilen (Einnahmen nach Finanzierungsart, Ausgaben nach
oeffentlicher Kategorie, „Weitere“, private Geldleistung, Uebertrag, Geldbestand, frei verfuegbar). Welche davon
gezeigt werden, entscheidet der Schutz vor Rueckrechnung (omn/veroeffentlichung.py, P1) -- nie eine Bestaetigung.

Nie oeffentlich (Plan Abschnitt 1): Einzelbuchungen, Nummern, Gegenparteien, Konten einzeln, Bereiche, Monate, Anzahl
der Sporist-Beitraege, Umsatz, ungeklaerte Eingaenge einzeln. Nichts davon steht in `oeffentlich`.
"""
import json
from collections import defaultdict
from datetime import date

from omn import buchhaltung as B
from omn import veroeffentlichung as V
from omn.extensions import db
from omn.models import Buchung, ErstattungZuordnung, Foerderer, FinKategorie, FinKategorieVersion, SporistZahlung, Zahlungseingang

BEREICH = 'fin'
FINART = dict(B.FINANZIERUNGSARTEN)
SUMMEN = ('einnahmen', 'ausgaben', 'private_geldleistung', 'uebertrag', 'geldbestand', 'frei')
TITEL = {'einnahmen': 'Einnahmen gesamt', 'ausgaben': 'Projektausgaben gesamt',
         'private_geldleistung': 'Private Geldleistung (Einlagen + privat bezahlt ohne Erstattung)',
         'uebertrag': 'Mittelübertrag aus dem Vorjahr', 'geldbestand': 'Geldbestand',
         'frei': 'Frei verfügbare Projektmittel', 'einnahmen:weitere': 'Einnahmen – weitere',
         'ausgaben:weitere': 'Weitere Ausgaben'}
# Kosten der Aufloesungsschritte: zusammenfassen vor ausblenden, Einzelzeilen vor Summen.
KOSTEN_ZUSAMMENFASSEN, KOSTEN_DETAIL, KOSTEN_SUMME = 1, 3, 5


# --------------------------------------------------------------------------------------------------------------
# Bausteine: Buchung -> Beitraege zu den Rohzeilen
# --------------------------------------------------------------------------------------------------------------

def _quelle(b, cache):
    """Ursprung einer Folgebuchung (Storno, Rueckerstattung, Klaerung) -- dessen Partei und Klasse gelten."""
    seen = set()
    while b.vorgang in ('storno', 'rueckerstattung', 'klaerung') and b.bezug_id and b.id not in seen:
        seen.add(b.id)
        o = cache.get(b.bezug_id) or db.session.get(Buchung, b.bezug_id)
        if o is None:
            break
        b = o
    return b


def _partei(b, q):
    """Unterstuetzer-Schluessel (P2): Foerderer-Eintrag des Zahlungseingangs bzw. der Sporist-Zahlung, sonst Zahler,
    sonst Gegenpartei (vereinheitlicht); ohne verwertbaren Namen 'unbekannt' (alle Unbekannten = EIN Unterstuetzer)."""
    name = ''
    eid = b.zahlungseingang_id or q.zahlungseingang_id
    if eid:
        e = db.session.get(Zahlungseingang, eid)
        if e is not None:
            f = db.session.get(Foerderer, e.foerderer_id) if e.foerderer_id else None
            name = (f.firma if f is not None else '') or e.zahler or ''
    if not name and q.quelle == 'sporist_zahlung' and (q.quelle_ref or '').isdigit():
        z = db.session.get(SporistZahlung, int(q.quelle_ref))
        f = db.session.get(Foerderer, z.foerderer_id) if z is not None else None
        name = f.firma if f is not None else ''
    if not name and not eid:
        name = q.gegenpartei or ''
    n = V.name_normal(name)
    return f'N:{n}' if n else V.UNBEKANNT


def meta_von(b, cache):
    """{'klasse', 'partei'} einer Buchung. Alles, was zu einem Zahlungseingang gehoert (auch PayPal-Gebuehren, deren
    Hoehe den Betrag verraet), zaehlt als Unterstuetzer-Baustein des Zahlers."""
    q = _quelle(b, cache)
    if b.zahlungseingang_id or q.zahlungseingang_id or q.vorgang in ('einnahme', 'ungeklaert'):
        return {'klasse': 'unterstuetzer', 'partei': _partei(b, q)}
    if q.vorgang == 'ausgabe':
        return {'klasse': 'ausgabe', 'partei': V.EIGEN}
    return {'klasse': 'eigen', 'partei': V.EIGEN}     # einlage, erstattung, umbuchung, privat


def _version(b, cache):
    q = _quelle(b, cache) if b.vorgang in ('storno', 'rueckerstattung') else b
    return db.session.get(FinKategorieVersion, q.kategorie_version_id) if q.kategorie_version_id else None


def max_kette(rt):
    return db.session.query(db.func.max(Buchung.kette_nr)).filter(
        Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest').scalar() or 0


def rohzeilen(rt, jahr, stichtag, kette_bis):
    """{rohzeile: {'B<id>': cent}} + {'B<id>': betrag}. Rohzeilen: 'E|<finart>', 'A|<kategorie_id>', 'C1', 'C2',
    'GB' (Geldbestand zum Stichtag), 'UE' (Geldbestand 31.12. Vorjahr), 'OFFEN', 'UNGEKL'."""
    cache = B._cache(rt)
    projekt = {k.id for k in B.konten(rt, nur_aktiv=False, projekt=True)}
    alle = [b for b in cache.values() if b.status == 'fest' and b.kette_nr <= kette_bis and b.zahlungsdatum <= stichtag]
    alle.sort(key=lambda b: b.kette_nr)
    zeilen = defaultdict(lambda: defaultdict(int))
    werte = {}
    vorjahr_ende = date(jahr - 1, 12, 31)
    jahr_anfang = date(jahr, 1, 1)
    for b in alle:
        v = f'B{b.id}'
        werte[v] = b.betrag_cent
        gb = sum(d for k, d in B.wirkung(b, cache) if k in projekt)
        if gb:
            zeilen['GB'][v] += gb
            if b.zahlungsdatum <= vorjahr_ende:
                zeilen['UE'][v] += gb
        if b.zahlungsdatum >= jahr_anfang:
            bt = B.beitrag(b, cache)
            ein = sum(bt.einnahmen.values())
            if ein:
                ver = _version(b, cache)
                zeilen[f'E|{(ver.finanzierungsart if ver else None) or "sonstiges"}'][v] += ein
            for kat_id, cent in bt.ausgaben.items():
                if cent:
                    zeilen[f'A|{kat_id}'][v] += cent
            if bt.einlagen:
                zeilen['C1'][v] += bt.einlagen
            if bt.eigenleistung:
                zeilen['C2'][v] += bt.eigenleistung
    # Bestaende zum Stichtag (alle Jahre): offene Erstattungen und ungeklaerte Eingaenge, linear je Buchung
    for b in alle:
        v = f'B{b.id}'
        for zeile, delta in _bestand_beitrag(b, cache):
            zeilen[zeile][v] += delta
    sauber = {z: {v: c for v, c in sp.items() if c} for z, sp in zeilen.items()}
    return {z: sp for z, sp in sauber.items() if sp}, werte


def _bestand_beitrag(b, cache):
    """Beitrag einer Buchung zu OFFEN und UNGEKL (Storno = Gegenteil des Ursprungs)."""
    v = b.vorgang
    if v == 'privat' and b.erstattung == 'offen':
        return [('OFFEN', b.betrag_cent)]
    if v == 'erstattung':
        return [('OFFEN', -sum(z.betrag_cent for z in ErstattungZuordnung.query.filter_by(erstattung_id=b.id)))]
    if v == 'ungeklaert':
        return [('UNGEKL', b.betrag_cent)]
    if v in ('klaerung', 'rueckerstattung'):
        o = cache.get(b.bezug_id)
        return [('UNGEKL', -b.betrag_cent)] if o is not None and o.vorgang == 'ungeklaert' else []
    if v == 'storno':
        o = cache.get(b.bezug_id)
        return [(z, -d) for z, d in _bestand_beitrag(o, cache)] if o is not None else []
    return []


def _summe(sp):
    return sum(sp.values())


def gegenpruefung(rt, jahr, stichtag, kette_bis, roh):
    """Rohzeilen gegen die Buchhaltung (nur wenn kette_bis das heutige Ende ist) bzw. den Jahresabschluss. [fehler]"""
    fehler = []
    if kette_bis == max_kette(rt):
        soll = {'GB': B.geldbestand(rt, stichtag), 'UE': B.geldbestand(rt, date(jahr - 1, 12, 31)),
                'OFFEN': B.offen_summe(rt, stichtag), 'UNGEKL': B.ungeklaert_summe(rt, stichtag)}
        for z, w in soll.items():
            if _summe(roh.get(z, {})) != w:
                fehler.append(f'Gegenprüfung: {z} weicht von der Buchhaltung ab – keine Freigabe möglich.')
    a = B.abschluss_von(rt, jahr)
    if a is not None and stichtag == date(jahr, 12, 31):
        k = json.loads(a.kennzahlen)['zahlen']
        gb = _summe(roh.get('GB', {}))
        frei = gb - _summe(roh.get('OFFEN', {})) - _summe(roh.get('UNGEKL', {}))
        ein = sum(_summe(sp) for z, sp in roh.items() if z.startswith('E|'))
        aus = sum(_summe(sp) for z, sp in roh.items() if z.startswith('A|'))
        ue = _summe(roh.get('UE', {}))
        if (gb, frei, ein, aus, ue) != (a.geldbestand_cent, a.frei_cent, k['einnahmen'], k['ausgaben'], k['uebertrag']):
            fehler.append(f'Gegenprüfung: Zahlen weichen vom Jahresabschluss {jahr} ab – keine Freigabe möglich.')
    return fehler


# --------------------------------------------------------------------------------------------------------------
# Oeffentliche Zeilen aus Rohzeilen + Zustand
# --------------------------------------------------------------------------------------------------------------

def _plus(*spalten, faktor=None):
    erg = defaultdict(int)
    for i, sp in enumerate(spalten):
        f = faktor[i] if faktor else 1
        for v, c in sp.items():
            erg[v] += f * c
    return {v: c for v, c in erg.items() if c}


def kandidaten(roh):
    """Verfuegbare Einzelzeilen: Finanzierungsarten und Ausgaben-Kategorien mit Buchungen."""
    finarten = sorted(z[2:] for z in roh if z.startswith('E|'))
    kat_ids = sorted(int(z[2:]) for z in roh if z.startswith('A|'))
    return finarten, kat_ids


def zeilen(roh, zustand, kat_schluessel):
    """{oeffentliche zeile: {baustein: cent}} -- nur sichtbare Zeilen. zustand: {'weitere_e': [finart],
    'weitere_a': [kategorie_id], 'aus': [zeile]}."""
    finarten, kat_ids = kandidaten(roh)
    leer = {}
    z = {}
    ein = [roh[f'E|{f}'] for f in finarten]
    aus = [roh[f'A|{k}'] for k in kat_ids]
    z['einnahmen'] = _plus(*ein)
    for f in finarten:
        if f not in zustand['weitere_e']:
            z[f'einnahmen:{f}'] = dict(roh[f'E|{f}'])
    w = [roh[f'E|{f}'] for f in finarten if f in zustand['weitere_e']]
    if w:
        z['einnahmen:weitere'] = _plus(*w)
    z['ausgaben'] = _plus(*aus)
    for k in kat_ids:
        if k not in zustand['weitere_a']:
            z[f'ausgaben:{kat_schluessel[k]}'] = dict(roh[f'A|{k}'])
    w = [roh[f'A|{k}'] for k in kat_ids if k in zustand['weitere_a']]
    if w:
        z['ausgaben:weitere'] = _plus(*w)
    z['private_geldleistung'] = _plus(roh.get('C1', leer), roh.get('C2', leer))
    z['uebertrag'] = dict(roh.get('UE', leer))
    z['geldbestand'] = dict(roh.get('GB', leer))
    z['frei'] = _plus(roh.get('GB', leer), roh.get('OFFEN', leer), roh.get('UNGEKL', leer), faktor=(1, -1, -1))
    return {k: v for k, v in z.items() if k not in zustand['aus']}


def _aktionen(roh, kat_schluessel):
    finarten, kat_ids = kandidaten(roh)

    def aktionen(zustand):
        erg = []
        for f in finarten:
            if f not in zustand['weitere_e']:
                erg.append((KOSTEN_ZUSAMMENFASSEN, f'Einnahmen „{FINART.get(f, f)}“ unter „weitere“ zusammengefasst',
                            {**zustand, 'weitere_e': sorted({*zustand['weitere_e'], f})}))
        for k in kat_ids:
            if k not in zustand['weitere_a']:
                erg.append((KOSTEN_ZUSAMMENFASSEN, f'Ausgaben „{kat_schluessel[k]}“ unter „Weitere Ausgaben“ zusammengefasst',
                            {**zustand, 'weitere_a': sorted({*zustand['weitere_a'], k})}))
        for zeile in zeilen(roh, zustand, kat_schluessel):
            kosten = KOSTEN_SUMME if zeile in SUMMEN else KOSTEN_DETAIL
            erg.append((kosten, f'„{titel(zeile, kat_schluessel)}“ ausgeblendet', V.gemeinsam_ausblenden(zustand, [zeile])))
        return erg
    return aktionen


def titel(zeile, kat_schluessel=None):
    if zeile in TITEL:
        return TITEL[zeile]
    teil, _, rest = zeile.partition(':')
    if teil == 'einnahmen':
        return f'Einnahmen – {FINART.get(rest, rest)}'
    kat = FinKategorie.query.filter_by(schluessel=rest).first()
    return f'Ausgaben – {B.kategorie_name(kat) if kat else rest}'


def euro(cent):
    """Kaufmaennisch auf volle Euro (Zusatzmassnahme, kein Schutznachweis)."""
    return (cent + 50) // 100 if cent >= 0 else -((-cent + 50) // 100)


# --------------------------------------------------------------------------------------------------------------
# Vorschau (= Entwurf eines Stands) und Neuberechnung
# --------------------------------------------------------------------------------------------------------------

def art_und_stichtag(rt, jahr):
    a = B.abschluss_von(rt, jahr)
    if a is not None:
        return 'endgueltig', date(jahr, 12, 31), a
    return 'vorlaeufig', min(date(jahr, 12, 31), B.heute()), None


def optionen_lesen(roh_optionen):
    o = roh_optionen or {}
    return {'eigene_frei': bool(o.get('eigene_frei')),
            'weitere_e': sorted({str(x) for x in o.get('weitere_e', []) if str(x).strip()}),
            'weitere_a': sorted({int(x) for x in o.get('weitere_a', []) if str(x).isdigit()}),
            'aus': sorted({str(x) for x in o.get('aus', []) if str(x).strip()})}


def _meta_fuer(rt, variablen):
    cache = B._cache(rt)
    erg = {}
    for v in variablen:
        b = cache.get(int(v[1:]))
        erg[v] = meta_von(b, cache) if b is not None else {'klasse': 'unterstuetzer', 'partei': V.UNBEKANNT}
    return erg


def vorschau(rt, jahr, optionen=None, jetzt=None, hinweis=None):
    """Entwurf eines Finanz-Stands mit Pruefbericht. Aendert nichts."""
    jetzt = jetzt or B.jetzt()
    optionen = optionen_lesen(optionen)
    art, stichtag, abschluss = art_und_stichtag(rt, jahr)
    kette_bis = max_kette(rt)
    roh, werte = rohzeilen(rt, jahr, stichtag, kette_bis)
    fehler = gegenpruefung(rt, jahr, stichtag, kette_bis, roh)
    kats = {k.id: k for k in FinKategorie.query.all()}
    kat_schluessel = {k: kats[k].schluessel for k in kats}
    finarten, kat_ids = kandidaten(roh)
    # Grundzustand: nicht oeffentliche Kategorien immer unter „Weitere“ (B10); eigene Geldleistung nur mit Freigabe;
    # dazu die strengere Auswahl im Admin.
    start = {'weitere_e': sorted(set(optionen['weitere_e']) & set(finarten)),
             'weitere_a': sorted((set(optionen['weitere_a']) & set(kat_ids))
                                 | {k for k in kat_ids if not kats[k].oeffentlich}),
             'aus': sorted(set(optionen['aus']) | (set() if optionen['eigene_frei'] else {'private_geldleistung'}))}
    hist, hist_werte = V.historie(BEREICH, rt)
    alle_werte = {**hist_werte, **werte}
    meta = _meta_fuer(rt, set(alle_werte))
    zustand, schritte, start_unsicher = V.aufloesen(
        lambda zu: zeilen(roh, zu, kat_schluessel), start, _aktionen(roh, kat_schluessel), hist, alle_werte, meta,
        optionen['eigene_frei'])
    sichtbar = zeilen(roh, zustand, kat_schluessel)
    rest, alt = V.bewerten(sichtbar, hist, alle_werte, meta, optionen['eigene_frei'], mit_alt=True)
    if rest or not sichtbar:
        status = 'zurueckstellen'
    else:
        status = 'reduziert' if schritte else 'vollstaendig'
    namen = {}
    for zeile in sichtbar:
        if zeile.startswith('ausgaben:') and zeile != 'ausgaben:weitere':
            kat = next(k for k in kats.values() if k.schluessel == zeile[9:])
            n = json.loads(B.aktuelle_version(kat).namen)
            fehlt = [s for s in V.SPRACHEN if not (n.get(s) or '').strip()]
            if fehlt:
                fehler.append(f'Kategorie „{n.get("de") or kat.schluessel}“: Name in {", ".join(fehlt)} fehlt.')
            namen[kat.schluessel] = {s: n.get(s) or '' for s in V.SPRACHEN}
    abstand = V.abstand_mangel(BEREICH, rt, jahr, art, jetzt)
    if abstand:
        fehler.append(abstand)
    positionen = {'kette_bis': kette_bis, 'stichtag': stichtag.isoformat(), **zustand}
    oeffentlich = {'format': V.FORMAT, 'bereich': BEREICH, 'jahr': jahr, 'art': art, 'stichtag': stichtag.isoformat(),
                   'waehrung': 'EUR', 'zeilen': {z: euro(_summe(sp)) for z, sp in sorted(sichtbar.items())},
                   'kategorien': namen}
    zusammensetzung = {'zeilen': {z: {v: c for v, c in sorted(sp.items())} for z, sp in sorted(sichtbar.items())},
                       'werte': {v: werte[v] for v in sorted({v for sp in sichtbar.values() for v in sp})}}
    pruefbericht = {
        'status': status, 'schritte': schritte, 'eigene_frei': optionen['eigene_frei'],
        'gruende': [{'grund': g, 'zeilen': zl, 'bausteine': len(a)} for a, g, zl in start_unsicher],
        'rest': [{'grund': g, 'zeilen': zl, 'bausteine': len(a)} for a, g, zl in rest],
        'alt': [{'grund': g, 'bausteine': len(a)} for a, g, zl in alt if g != 'eigene'],
        'verglichen_mit': len({k[0] for k in hist}), 'min_buchungen': V.min_buchungen(),
        'min_unterstuetzer': V.min_unterstuetzer(),
        'zusatz': 'Rundung auf volle Euro und Mindestabstand sind Zusatzmaßnahmen, kein Schutznachweis.'}
    entwurf = {'bereich': BEREICH, 'jahr': jahr, 'art': art, 'stichtag': stichtag, 'positionen': positionen,
               'oeffentlich': oeffentlich, 'zusammensetzung': zusammensetzung, 'pruefbericht': pruefbericht,
               'optionen': optionen, 'quelle': {'jahresabschluss_id': abschluss.id if abschluss else None},
               'fehler': fehler,
               'anzeige': [{'zeile': z, 'titel': titel(z, kat_schluessel), 'cent': _summe(sp), 'euro': euro(_summe(sp))}
                           for z, sp in sorted(sichtbar.items(), key=lambda kv: _reihenfolge(kv[0]))],
               'ausgeblendet': [titel(z, kat_schluessel) for z in zustand['aus']],
               'weitere_e': [FINART.get(f, f) for f in zustand['weitere_e']],
               'weitere_a': [B.kategorie_name(kats[k]) for k in zustand['weitere_a']],
               'wahl_e': [(f, FINART.get(f, f)) for f in finarten],
               'wahl_a': [(k, B.kategorie_name(kats[k]), kats[k].oeffentlich) for k in kat_ids]}
    entwurf['vorschau_sha'] = V.sha(V.kanonisch({k: entwurf[k] for k in (
        'jahr', 'art', 'positionen', 'oeffentlich', 'zusammensetzung', 'pruefbericht', 'optionen', 'quelle')}))
    return V.fertigstellen(BEREICH, rt, entwurf, hinweis, jetzt)


_ORDNUNG = ('einnahmen', 'einnahmen:', 'ausgaben', 'ausgaben:', 'private_geldleistung', 'uebertrag', 'geldbestand',
            'frei')


def _reihenfolge(zeile):
    for i, p in enumerate(_ORDNUNG):
        if zeile == p or (p.endswith(':') and zeile.startswith(p)):
            return (i, zeile.endswith(':weitere'), zeile)
    return (99, False, zeile)


def neu_berechnen(rt, stand):
    """Taegliche Pruefung: Stand aus seinen gespeicherten Positionen exakt neu berechnen. [fehler]"""
    pos = json.loads(stand.positionen)
    stichtag = date.fromisoformat(pos['stichtag'])
    roh, werte = rohzeilen(rt, stand.jahr, stichtag, pos['kette_bis'])
    kat_schluessel = {k.id: k.schluessel for k in FinKategorie.query.all()}
    sichtbar = zeilen(roh, {'weitere_e': pos['weitere_e'], 'weitere_a': pos['weitere_a'], 'aus': pos['aus']},
                      kat_schluessel)
    z = json.loads(stand.zusammensetzung)
    o = json.loads(stand.oeffentlich)
    name = f'Finanzen {stand.jahr}/Stand {stand.nr}'
    if {k: {v: c for v, c in sp.items()} for k, sp in sichtbar.items()} != z['zeilen']:
        return [f'{name}: Zusammensetzung lässt sich aus den Buchungen nicht mehr exakt nachrechnen.']
    if {k: euro(_summe(sp)) for k, sp in sichtbar.items()} != o['zeilen']:
        return [f'{name}: veröffentlichte Zahlen passen nicht zur Zusammensetzung.']
    if any(werte.get(v) != w for v, w in z['werte'].items()):
        return [f'{name}: Buchungsbeträge weichen ab.']
    return []
