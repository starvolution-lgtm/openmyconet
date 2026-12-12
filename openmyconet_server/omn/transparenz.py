"""transparenz.py -- oeffentliche Darstellung von „Finanzen & Transparenz“ (Stufe B4b/EL4b, 12.12.2026).

Plan Kontrollzentrum Buchhaltung/B4b_EL4b_Umsetzungsplan.md, freigegeben 12.12.2026 mit P7-P9.

EINE Quelle: Seite und PDF werden aus derselben oeffentlichen JSON-Datei eines Stands gebaut (oeffentliche_daten() beim
Freigeben, danach die gespeicherten Bytes). Was nicht im JSON steht, kann auf der Seite nicht erscheinen. Live-Daten aus
Buchhaltung oder Eigenleistung liest dieses Modul nie; geprueft wird nur, ob ein Stand ausgeliefert werden darf
(zustand()).

ansicht(daten, sprache) liefert fertige Texte fuer Vorlage und PDF, ohne HTML.
"""
import json
from datetime import date

from omn import einstellungen as E
from omn import veroeffentlichung as V
from omn.models import Rechtstraeger
from omn.seitentexte import Seitentexte

PFAD = '/finanzen-und-transparenz'
GUELTIG, ZURUECKGEZOGEN, GESPERRT = 'gueltig', 'zurueckgezogen', 'gesperrt'
MONATE = {
    'de': ['Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember'],
    'en': ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'],
    'nl': ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus', 'september', 'oktober', 'november', 'december'],
    'fr': ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'],
    'es': ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']}
FEST = ' '      # geschuetztes Leerzeichen


# --------------------------------------------------------------------------------------------------------------
# Zahlen und Daten je Sprache (ohne neue Abhaengigkeit)
# --------------------------------------------------------------------------------------------------------------

def zahl(n, sprache):
    trenner = {'de': '.', 'en': ',', 'nl': '.', 'fr': FEST, 'es': '.'}[sprache]
    if sprache == 'es' and abs(n) < 10000:             # spanisch: vierstellige Zahlen ohne Trenner
        trenner = ''
    return ('−' if n < 0 else '') + f'{abs(n):,}'.replace(',', trenner)


def euro(n, sprache, zeichen='€'):
    """zeichen='EUR' im PDF: dessen Kernschrift kennt kein Eurozeichen."""
    betrag = zahl(abs(n), sprache)
    minus = '−' if n < 0 else ''
    if sprache == 'en':
        return f'{minus}{zeichen}{"" if zeichen == "€" else FEST}{betrag}'
    if sprache == 'nl':
        return f'{zeichen}{FEST}{minus}{betrag}'
    return f'{minus}{betrag}{FEST}{zeichen}'


def stunden(n, sprache):
    return f'{zahl(n, sprache)}{FEST}h'


def datum(d, sprache):
    if isinstance(d, str):
        d = date.fromisoformat(d)
    monat = MONATE[sprache][d.month - 1]
    tag = f'{d.day}.' if sprache == 'de' else ('1er' if sprache == 'fr' and d.day == 1 else str(d.day))
    return f'{tag} de {monat} de {d.year}' if sprache == 'es' else f'{tag} {monat} {d.year}'


# --------------------------------------------------------------------------------------------------------------
# Oeffentliche Daten eines Stands -> Ansicht
# --------------------------------------------------------------------------------------------------------------

def oeffentliche_daten(entwurf):
    """Genau das, was oeffentlich wird (Inhalt von daten.json). Nichts Internes: keine Zusammensetzung, kein
    Pruefbericht, keine internen Pruefsummen (P4)."""
    return {**entwurf['oeffentlich'], 'nr': entwurf['nr'], 'freigegeben_am': entwurf['freigabedatum'].isoformat(),
            'hinweis': entwurf['hinweis']}


def _platz(text, **werte):
    for k, w in werte.items():
        text = text.replace('{' + k + '}', str(w))
    return text


def stand_name(bereich, jahr, nr, sprache):
    T = Seitentexte('finanzen', sprache)
    return _platz(T('verlauf_zeile'), bereich=T('fin_titel' if bereich == 'fin' else 'bereich_el'), jahr=jahr, nr=nr)


def ansicht(daten, sprache, waehrung='€'):
    """{titel, bericht_titel, status, stand, freigegeben, kacheln: [{name, wert, text}], tabellen: [{titel, kopf,
    zeilen}], saetze: [...], hinweis, ...} -- nur fertige Texte."""
    T = Seitentexte('finanzen', sprache)
    z = daten['zeilen']
    fin = daten['bereich'] == 'fin'
    a = {'bereich': daten['bereich'], 'jahr': daten['jahr'], 'nr': daten['nr'],
         'bericht_titel': _platz(T('bericht_titel_fin' if fin else 'bericht_titel_el'), jahr=daten['jahr']),
         'titel': T('fin_titel' if fin else 'el_titel'), 'stand': _platz(T('stand'), nr=daten['nr']),
         'status': _platz(T('status_' + daten['art'] + '_fin'), datum=datum(daten['stichtag'], sprache),
                          jahr=daten['jahr']),
         'freigegeben': _platz(T('freigegeben_am'), datum=datum(daten['freigegeben_am'], sprache)),
         'hinweis': (daten['hinweis'] or {}).get(sprache), 'saetze': [], 'kacheln': [], 'tabellen': [],
         'rundung': T('gerundet_fin' if fin else 'gerundet_el')}
    if fin:
        def geld(n):
            return euro(n, sprache, waehrung)
        for k in ('einnahmen', 'private_geldleistung', 'ausgaben', 'geldbestand', 'frei'):
            if k in z:
                a['kacheln'].append({'name': T(k), 'wert': geld(z[k]),
                                     'text': T(f'{k}_text') if k not in ('einnahmen', 'ausgaben') else ''})
        kopf = [T('spalte_posten'), T('spalte_betrag')]
        arten = [k for k in ('sporist', 'zuwendung', 'foerdermittel', 'sonstiges') if f'einnahmen:{k}' in z]
        zeilen = [[T(f'finart_{k}'), geld(z[f'einnahmen:{k}'])] for k in arten]
        if zeilen and 'einnahmen:weitere' in z:
            zeilen.append([T('einnahmen_weitere'), geld(z['einnahmen:weitere'])])
        if zeilen:
            a['tabellen'].append({'titel': T('einnahmen_nach_art'), 'kopf': kopf, 'zeilen': zeilen, 'rechts': [1]})
        kats = sorted(daten['kategorien'].items(), key=lambda kv: kv[1][sprache].casefold())
        zeilen = [[namen[sprache], geld(z[f'ausgaben:{k}'])] for k, namen in kats if f'ausgaben:{k}' in z]
        if zeilen and 'ausgaben:weitere' in z:
            zeilen.append([T('ausgaben_weitere'), geld(z['ausgaben:weitere'])])
        if zeilen:
            a['tabellen'].append({'titel': T('ausgaben_nach_kategorie'), 'kopf': kopf, 'zeilen': zeilen, 'rechts': [1]})
        if 'uebertrag' in z:
            a['kacheln'].append({'name': T('uebertrag'), 'wert': geld(z['uebertrag']), 'text': ''})
    else:
        a['kennzeichnung'] = T('el_kennzeichnung')
        a['erlaeuterung'] = T('el_erlaeuterung')
        for k, key in (('stunden', 'stunden'), ('stunden:eigen', 'stunden_eigen'), ('stunden:ki', 'stunden_ki'),
                       ('dritte', 'dritte')):
            if k in z:
                a['kacheln'].append({'name': T(key), 'wert': stunden(z[k], sprache), 'text': ''})
        if 'wert' in z:
            a['kacheln'].append({'name': T('wert'), 'wert': euro(z['wert'], sprache, waehrung), 'text': ''})
        zeilen = [[T(f'erfassung_{k}'), stunden(z[f'erfassung:{k}'], sprache)]
                  for k in ('dokumentiert', 'rekonstruiert', 'geschaetzt') if f'erfassung:{k}' in z]
        if zeilen:
            a['tabellen'].append({'titel': T('erfassung_titel'), 'kopf': [T('spalte_art'), T('spalte_stunden')],
                                  'zeilen': zeilen, 'rechts': [1]})
        if daten['dritte_vorhanden']:
            a['saetze'].append(T('dritte_vorhanden'))
        if daten['ergebnisse']:
            a['tabellen'].append({
                'titel': T('ergebnisse_titel'), 'rechts': [],
                'kopf': [T('spalte_ergebnis'), T('spalte_art'), T('spalte_version'), T('spalte_datum'),
                         T('spalte_lizenz')],
                'zeilen': [[r['bezeichnung'], T('typ_' + r['typ']), r['version'] or '–', datum(r['datum'], sprache),
                            T('lizenz_' + r['lizenz']) if r['lizenz'] in ('keine', 'offen', 'andere')
                            else (r['lizenz'] or '–')] for r in daten['ergebnisse']]})
    return a


# --------------------------------------------------------------------------------------------------------------
# Welcher Stand darf ausgeliefert werden?
# --------------------------------------------------------------------------------------------------------------

def eingeschaltet():
    return bool(E.wert('transparenz_sichtbar'))


def zustand(bereich, stand):
    """(GUELTIG, None) | (ZURUECKGEZOGEN, Datum) | (GESPERRT, None) -- bei jedem Aufruf frisch aus der Datenbank."""
    r = V.rueckzug_von(bereich, stand)
    if r is not None:
        return ZURUECKGEZOGEN, V._tag_berlin(r.am)
    if bereich == 'el':
        from omn import veroeffentlichung_el as VE
        if VE.sperre_von(stand) is not None:
            return GESPERRT, None
    return GUELTIG, None


def _rt():
    return Rechtstraeger.query.order_by(Rechtstraeger.id).first()


def gueltige_staende():
    rt = _rt()
    return [(b, s) for b in V.MODELL for s in V.staende(b, rt) if zustand(b, s)[0] == GUELTIG] if rt else []


def verlinkt():
    """Menue, Sitemap, llms.txt und der Satz auf „Ueber OpenMycoNet“: nur wenn eingeschaltet UND ein gueltiger Stand."""
    return eingeschaltet() and bool(gueltige_staende())


def stand_finden(bereich, jahr, nr):
    rt = _rt()
    return V.MODELL[bereich].query.filter_by(rechtstraeger_id=rt.id, jahr=jahr, nr=nr).first() if rt else None


def adresse(bereich, jahr, nr):
    return f'{PFAD}/{"" if bereich == "fin" else "eigenleistung/"}{jahr}/stand-{nr}'


def datei(bereich, stand, art, sprache):
    return next((d for d in V.dateien_von(bereich, stand) if (d.art, d.sprache) == (art, sprache)), None)


def weg_satz(bereich, stand, zust, sprache):
    """Oeffentlich nur Standnummer und Datum, nie Anlass oder Grund (Antwort 1)."""
    T = Seitentexte('finanzen', sprache)
    name = stand_name(bereich, stand.jahr, stand.nr, sprache)
    if zust[0] == ZURUECKGEZOGEN:
        return _platz(T('zurueckgezogen'), stand=name, datum=datum(zust[1], sprache))
    return _platz(T('gesperrt'), stand=name)


def _dateiliste(bereich, stand, sprache):
    """Dateien fuer die Seite: Bericht der Seitensprache zuerst, dann JSON, dann die uebrigen Sprachen."""
    basis = adresse(bereich, stand.jahr, stand.nr)
    dateien = {(d.art, d.sprache): d for d in V.dateien_von(bereich, stand)}
    folge = [('pdf', sprache), ('json', '--'), *(('pdf', s) for s in V.SPRACHEN if s != sprache)]
    return [{'art': a, 'sprache': s, 'sha256': dateien[a, s].sha256,
             'url': f'{basis}/daten.json' if a == 'json' else f'{basis}/bericht-{s}.pdf'} for a, s in folge]


def stand_ansicht(bereich, stand, sprache, ersetzt_durch=None):
    """Ansicht eines GUELTIGEN Stands aus seiner gespeicherten JSON-Datei."""
    a = ansicht(json.loads(datei(bereich, stand, 'json', '--').inhalt), sprache)
    a['dateien'] = _dateiliste(bereich, stand, sprache)
    a['adresse'] = adresse(bereich, stand.jahr, stand.nr)
    a['ersetzt_durch'] = ersetzt_durch
    return a


def seite(sprache):
    """Hauptseite: je Bereich und Jahr der neueste Stand (zurueckgezogen/gesperrt: nur der Satz -- es rueckt kein
    aelterer nach), dazu der Verlauf aller Staende. None = noch nie ein Stand (404)."""
    rt = _rt()
    alle = {b: V.staende(b, rt) for b in V.MODELL} if rt else {}
    if not any(alle.values()):
        return None
    T = Seitentexte('finanzen', sprache)
    erg = {'fin': [], 'el': [], 'verlauf': [], 'jahressumme': None}
    for b, staende in alle.items():
        neueste = {}
        for s in staende:
            if s.jahr not in neueste or s.nr > neueste[s.jahr].nr:
                neueste[s.jahr] = s
        gesamt = {}
        for jahr in sorted(neueste, reverse=True):
            s = neueste[jahr]
            zust = zustand(b, s)
            if zust[0] == GUELTIG:
                a = stand_ansicht(b, s, sprache)
                erg[b].append(a)
                stunden_jahr = json.loads(datei(b, s, 'json', '--').inhalt)['zeilen'].get('stunden')
                if b == 'el' and stunden_jahr is not None:
                    gesamt[jahr] = stunden_jahr
            else:
                erg[b].append({'jahr': jahr, 'weg': weg_satz(b, s, zust, sprache)})
        if len(gesamt) > 1 and len(gesamt) == max(gesamt) - min(gesamt) + 1:
            erg['jahressumme'] = _platz(T('jahressumme'), von=min(gesamt), bis=max(gesamt),
                                        wert=stunden(sum(gesamt.values()), sprache))
        for s in sorted(staende, key=lambda s: (s.jahr, s.nr), reverse=True):
            zust = zustand(b, s)
            zeile = {'name': stand_name(b, s.jahr, s.nr, sprache), 'weg': None}
            if zust[0] != GUELTIG:
                zeile['weg'] = weg_satz(b, s, zust, sprache)
            else:
                zeile['url'] = adresse(b, s.jahr, s.nr)
                zeile['freigegeben'] = _platz(T('freigegeben_am'), datum=datum(V._tag_berlin(s.freigegeben_am), sprache))
                if s.nr != neueste[s.jahr].nr:
                    zeile['ersetzt'] = _platz(T('ersetzt'), nr=_naechster(staende, s).nr)
            erg['verlauf'].append(zeile)
    return erg


def _naechster(staende, stand):
    return min((s for s in staende if s.jahr == stand.jahr and s.nr > stand.nr), key=lambda s: s.nr)


def ersetzt_durch(bereich, stand):
    """Nummer des naechsten Stands desselben Jahres oder None."""
    spaeter = [s.nr for s in V.staende(bereich, _rt()) if s.jahr == stand.jahr and s.nr > stand.nr]
    return min(spaeter) if spaeter else None


def letzte_aenderung():
    """Datum fuer die Sitemap: juengste Freigabe eines gueltigen Stands."""
    return max((V._tag_berlin(s.freigegeben_am) for _, s in gueltige_staende()), default=None)
