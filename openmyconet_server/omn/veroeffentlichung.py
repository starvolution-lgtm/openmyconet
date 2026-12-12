"""veroeffentlichung.py -- Veroeffentlichungsstaende fuer „Finanzen & Transparenz“ (Stufe B4a/EL4a, 08.12.2026).

Umsetzungsplan Kontrollzentrum Buchhaltung/B4_EL4_Umsetzungsplan.md, freigegeben 08.12.2026 mit P1-P6. Gemeinsamer
Kern fuer beide Bereiche; was eine Zahl ist, liefern omn/veroeffentlichung_fin.py und omn/veroeffentlichung_el.py.

SCHUTZ VOR RUECKRECHNUNG (P1) -- das Verfahren:
- Jede oeffentliche Zahl ist eine Summe von Beitraegen unveraenderlicher Bausteine (festgeschriebene Buchungen bzw.
  Eintraege): zeile -> {baustein: beitrag}. Der Beitrag ist ein Vielfaches des Bausteinwerts (Betrag bzw. Minuten),
  der Koeffizient also beitrag / wert.
- Alle Zeilen ALLER je veroeffentlichten Staende des Bereichs (auch zurueckgezogener, ueber alle Jahre) und die
  Zeilen des neuen Stands bilden zusammen eine Matrix. Bausteine mit gleicher Spalte (bis aufs Vorzeichen) stehen in
  jeder Zahl gemeinsam -- sie bilden einen GEMEINSAMEN BAUSTEIN („Atom“).
- Satz: Alles, was sich aus den veroeffentlichten Zahlen errechnen laesst (Differenzen, Gesamtsumme minus Teile,
  Geldbestand minus Einlagen, Prozente, Vergleich mit frueheren Staenden), haengt nur von den Summen der Atome ab.
  Ist also jedes Atom fuer sich geschuetzt, ist es auch jede Rueckrechnung.
- Geschuetzt ist ein Atom, wenn es (a) Beitraege Dritter nur von mindestens `oeffentlich_min_unterstuetzer`
  unterschiedlichen Dritten und mindestens `oeffentlich_min_buchungen` solchen Bausteinen enthaelt (P2: mehrere
  Buchungen desselben Unterstuetzers zaehlen als einer; unklare Zuordnungen konservativ zusammengefuehrt), (b) eigene
  Daten nur bei ausdruecklicher Freigabe der eigenen Angaben, (c) vertrauliche Bausteine nur zusammen mit
  mindestens `oeffentlich_min_buchungen` Bausteinen.
- Ist ein Atom nicht geschuetzt, fasst das System zusammen oder blendet Zahlen aus (gierig, bis alles geschuetzt ist;
  im schlimmsten Fall bleibt nichts uebrig = Zurueckstellen). Eine Bestaetigung kann das NICHT uebergehen; die
  Auswahl im Admin kann nur strenger machen (zusaetzlich zusammenfassen/ausblenden). Rundung und Mindestabstand sind
  Zusatzmassnahmen und werden nicht als Schutz gezaehlt.

STAENDE (P4, P5): ein Stand entsteht nur vollstaendig -- mit allen vorgesehenen Dateien (JSON + PDF in fuenf
Sprachen). Die Dateien erzeugt omn/veroeffentlichung_dateien.py (Stufe B4b/EL4b) schon in der VORSCHAU, samt
Standnummer, Freigabedatum und oeffentlichem Hinweis (fertigstellen()); die Pruefsumme der Vorschau umfasst ihre
SHA-256 -- freigegeben werden also bytegenau die angesehenen Dateien. Interne Pruefsumme ueber den ganzen Datensatz
(auch die SHA-256 der Dateien) getrennt von den oeffentlichen Pruefsummen der Dateien. Zusammensetzung und Pruefbericht sind nur intern.
"""
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import timedelta
from fractions import Fraction

from omn import einstellungen as E
from omn.extensions import db
from omn.models import (ElVeroeffentlichung, FinVeroeffentlichung, VeroeffentlichungDatei, VeroeffentlichungRueckzug,
                        VeroeffentlichungWiederfreigabe)

FORMAT = 1
SPRACHEN = ('de', 'en', 'nl', 'fr', 'es')
MODELL = {'fin': FinVeroeffentlichung, 'el': ElVeroeffentlichung}
BEREICH_TEXT = {'fin': 'Finanzen', 'el': 'Eigenleistung'}
ART_TEXT = {'vorlaeufig': 'vorläufig', 'endgueltig': 'endgültig'}
STATUS_TEXT = {'vollstaendig': 'vollständig – alle vorgesehenen Zahlen geschützt',
               'reduziert': 'reduziert – einzelne Zahlen zusammengefasst oder ausgeblendet',
               'zurueckstellen': 'zurückstellen – keine Zahl wäre geschützt'}
ANLASS = (('vertraulichkeit', 'Vertraulichkeit'), ('datenschutz', 'Datenschutz'), ('fehler', 'Fehler im Stand'))
# Vorgesehene Dateien eines Stands (P5): sprachneutrales JSON + PDF je Sprache.
DATEIEN_SOLL = (('json', '--'), *(('pdf', s) for s in SPRACHEN))


def _erzeugen(entwurf, rt):
    from omn.veroeffentlichung_dateien import erzeugen
    return erzeugen(entwurf)


# bereich -> Funktion(entwurf, rt) -> [(art, sprache, name, bytes)], reproduzierbar (P8): gleiche Eingabe, gleiche Bytes.
DATEI_ERZEUGER = {'fin': _erzeugen, 'el': _erzeugen}
DATEI_FEHLT = ('Freigabe nicht möglich: Ein Stand entsteht nur vollständig mit JSON und PDF in allen fünf '
               'Sprachen (Präzisierung P5).')


class VeroeffentlichungFehler(ValueError):
    pass


def kanonisch(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha(text):
    return hashlib.sha256(text.encode('utf-8') if isinstance(text, str) else text).hexdigest()


def min_buchungen():
    return int(E.wert('oeffentlich_min_buchungen'))


def min_unterstuetzer():
    return int(E.wert('oeffentlich_min_unterstuetzer'))


def abstand_tage():
    return int(E.wert('oeffentlich_abstand_tage'))


# --------------------------------------------------------------------------------------------------------------
# Parteien (P2): wer hinter einem Baustein steht
# --------------------------------------------------------------------------------------------------------------

EIGEN = 'eigen'
UNBEKANNT = 'unbekannt'
_RECHTSFORMEN = ('gmbhcokg', 'haftungsbeschraenkt', 'gmbh', 'mbh', 'ggmbh', 'ug', 'ag', 'ev', 'kg', 'ohg', 'gbr',
                 'eg', 'kgaa', 'se', 'ltd', 'llc', 'inc', 'corp', 'co', 'sarl', 'sas', 'sa', 'bv', 'nv', 'sl', 'srl')
_UMLAUTE = str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'ß': 'ss'})


def name_normal(text):
    """Vereinheitlicht einen Namen fuer den Unterstuetzer-Vergleich: Kleinschreibung, Umlaute, Akzente, nur Buchstaben
    und Ziffern, gaengige Rechtsformen am Ende entfernt. '' = kein verwertbarer Name."""
    t = (text or '').casefold().translate(_UMLAUTE)
    t = ''.join(c for c in unicodedata.normalize('NFKD', t) if not unicodedata.combining(c))
    woerter = re.findall(r'[a-z0-9]+', t)
    while woerter and (woerter[-1] in _RECHTSFORMEN or ''.join(woerter[-2:]) in _RECHTSFORMEN):
        woerter = woerter[:-2] if len(woerter) > 1 and ''.join(woerter[-2:]) in _RECHTSFORMEN else woerter[:-1]
    return ''.join(woerter)


def parteien_vereinigen(schluessel):
    """{schluessel: vertreter} -- konservativ (P2): Namen, von denen einer am Anfang des anderen steht (ab 3
    Zeichen), gelten als DIESELBE Partei; 'unbekannt' ist immer genau eine Partei. Weniger unterschiedliche Parteien
    = strengere Pruefung."""
    namen = sorted({s for s in schluessel if s.startswith('N:')}, key=lambda s: (len(s), s))
    vater = {s: s for s in schluessel}

    def wurzel(s):
        while vater[s] != s:
            vater[s] = vater[vater[s]]
            s = vater[s]
        return s
    for i, a in enumerate(namen):
        for b in namen[i + 1:]:
            if len(a) - 2 >= 3 and b[2:].startswith(a[2:]):
                ra, rb = wurzel(a), wurzel(b)
                if ra != rb:
                    vater[max(ra, rb)] = min(ra, rb)
    return {s: wurzel(s) for s in schluessel}


# --------------------------------------------------------------------------------------------------------------
# Bausteine (Atome) und ihr Schutz
# --------------------------------------------------------------------------------------------------------------

def _spalten(zeilen, werte):
    """{baustein: normierte Spalte} -- Koeffizienten beitrag/wert ueber alle Zeilen, erstes Vorzeichen positiv."""
    spalten = defaultdict(list)
    for z in sorted(zeilen):
        for b, beitrag in zeilen[z].items():
            if beitrag and werte.get(b):
                spalten[b].append((z, Fraction(beitrag, werte[b])))
    return {b: tuple(sp if sp[0][1] > 0 else [(z, -k) for z, k in sp]) for b, sp in spalten.items()}


def atome(zeilen, werte):
    """zeilen: {zeile: {baustein: beitrag}}, werte: {baustein: wert}. Liefert die Atome als Listen von Bausteinen
    (sortiert). Bausteine mit Wert 0 tragen nichts bei und fehlen."""
    gruppen = defaultdict(list)
    for b, sp in _spalten(zeilen, werte).items():
        gruppen[sp].append(b)
    return sorted(sorted(g) for g in gruppen.values())


def rang(vektoren):
    """Rang einer Menge von Vektoren {schluessel: Fraction} -- exakte Gauss-Elimination (keine Rundung)."""
    basis = []
    for v in vektoren:
        v = {k: Fraction(x) for k, x in v.items() if x}
        for p, bv in basis:
            if v.get(p):
                f = v[p] / bv[p]
                for k, x in bv.items():
                    v[k] = v.get(k, 0) - f * x
                v = {k: x for k, x in v.items() if x}
        if v:
            basis.append((min(v, key=repr), v))
    return len(basis)


def _atom_ebene(zeilen, werte):
    """Ebene der Atom-Summen: jede Zeile ist eine Linearkombination der Atom-Summen (Koeffizient = gemeinsame
    normierte Spalte). Liefert (spalten, vertreter je Spalte, {zeile: {vertreter: koeffizient}})."""
    spalten = _spalten(zeilen, werte)
    vertreter = {}
    for b, sp in spalten.items():
        vertreter.setdefault(sp, b)
    zeilen_atome = defaultdict(dict)
    for sp, b in vertreter.items():
        for z, k in sp:
            zeilen_atome[z][b] = k
    return spalten, vertreter, zeilen_atome


def summe_ableitbar(zeilen, werte, atom):
    """Laesst sich die Summe des Atoms aus den Zeilen exakt errechnen?"""
    spalten, vertreter, zeilen_atome = _atom_ebene(zeilen, werte)
    ziel = {vertreter[spalten[atom[0]]]: Fraction(1)}
    liste = list(zeilen_atome.values())
    return rang([*liste, ziel]) == rang(liste)


def ableitbare_dimension(liste, ziele):
    """Dimension des Raums der Linearkombinationen INNERHALB der Ziel-Atome (Einheitsvektoren), die sich aus den
    Zeilen exakt errechnen lassen: dim(Zeilenraum ∩ span(Ziele)) = rang(Z) + |Ziele| - rang(Z ∪ Ziele).
    Nicht der Gesamtrang: eine neue Zeile, die nur andere Atome betrifft, aendert diesen Wert nicht."""
    einheit = [{t: Fraction(1)} for t in ziele]
    return rang(liste) + len(einheit) - rang([*liste, *einheit])


def alt_kombination_neu(zeilen, werte, atome_alt):
    """Macht der neue Stand irgendeine Linearkombination der kleinen alten Atome NEU errechenbar (z. B. die Summe
    zweier, die einzeln nicht errechenbar sind)? Verglichen wird der Raum der errechenbaren Kombinationen innerhalb
    dieser Atome mit allen Zeilen gegen nur die bisher veroeffentlichten Zeilen ('alt')."""
    if not atome_alt:
        return False
    spalten, vertreter, zeilen_atome = _atom_ebene(zeilen, werte)
    ziele = sorted({vertreter[spalten[a[0]]] for a in atome_alt})
    alle = list(zeilen_atome.values())
    bisher = [v for z, v in zeilen_atome.items() if z[0] == 'alt']
    return ableitbare_dimension(alle, ziele) > ableitbare_dimension(bisher, ziele)


def atom_mangel(atom, meta, eigene_frei, vereint):
    """None, wenn das Atom geschuetzt ist, sonst der Grund. meta[b] = {'klasse', 'partei', 'vertraulich'};
    klasse: 'unterstuetzer' (Geld bzw. Arbeit Dritter -- Mindestzahl Bausteine UND unterschiedlicher Parteien),
    'ausgabe' (Zahlung vom Projektkonto -- Mindestzahl Bausteine), 'eigen' (eigenes Geld bzw. eigene Arbeit -- nur
    mit ausdruecklicher Freigabe). Gemischte Atome werden nach der strengsten enthaltenen Klasse beurteilt."""
    min_b, min_u = min_buchungen(), min_unterstuetzer()
    if any(meta[b].get('vertraulich') for b in atom) and len(atom) < min_b:
        return 'vertraulich'
    dritte = [b for b in atom if meta[b]['klasse'] == 'unterstuetzer']
    ausgaben = [b for b in atom if meta[b]['klasse'] == 'ausgabe']
    if dritte:
        if len(dritte) < min_b or len({vereint[meta[b]['partei']] for b in dritte}) < min_u:
            return 'dritte'
    elif ausgaben:
        if len(ausgaben) < min_b:
            return 'buchungen'
    elif not eigene_frei:
        return 'eigene'
    return None


GRUND_TEXT = {'dritte': 'zu wenige unterschiedliche Unterstützer bzw. Buchungen dahinter',
              'buchungen': 'zu wenige Buchungen dahinter',
              'eigene': 'eigene Angaben nicht ausdrücklich freigegeben',
              'vertraulich': 'ein vertraulicher Baustein wäre erkennbar'}


_ALT_ATOME = {}


def _alt_atome(historie, werte):
    """Atome der bisher veroeffentlichten Zeilen allein (Zwischenspeicher je Aufruf-Historie)."""
    schluessel = id(historie)
    if schluessel not in _ALT_ATOME or _ALT_ATOME[schluessel][0] is not historie:
        _ALT_ATOME.clear()
        _ALT_ATOME[schluessel] = (historie, {tuple(a) for a in atome(
            {('alt', *k): v for k, v in historie.items()}, werte)})
    return _ALT_ATOME[schluessel][1]


def bewerten(neu, historie, werte, meta, eigene_frei, mit_alt=False):
    """Unsichere Atome ueber Historie + neue Zeilen: [(atom, grund, betroffene neue Zeilen)].

    Ein unsicheres Atom, das GENAU SO schon in den bisherigen Staenden bestand, keine neue Zeile beruehrt UND dessen
    Summe sich auch mit den neuen Zahlen nicht exakt errechnen laesst (Rang-Pruefung), blockiert den neuen Stand
    nicht (sonst waere nach einer spaeteren Vertraulich-Stufung oder strengeren Mindestwerten nie wieder ein Stand
    moeglich, auch fuer andere Jahre); es steht als „alt“ im Pruefbericht -- dann ist ein Rueckzug zu pruefen (P3).
    Zusaetzlich werden diese alten Atome GEMEINSAM geprueft (Robby 08.12.2026): Macht der neue Stand eine
    Kombination von ihnen neu errechenbar, gilt die Ausnahme fuer keines davon -- alle blockieren.
    mit_alt=True liefert (neu_verursacht, alt)."""
    alle = {('alt', *k): v for k, v in historie.items()}
    alle.update({('neu', k): v for k, v in neu.items()})
    vereint = parteien_vereinigen({m['partei'] for m in meta.values()})
    erg, alt = [], []
    vorher = None
    for a in atome(alle, werte):
        g = atom_mangel(a, meta, eigene_frei, vereint)
        if not g:
            continue
        zl = sorted(z for z, v in neu.items() if any(v.get(b) for b in a))
        if not zl:
            vorher = _alt_atome(historie, werte) if vorher is None else vorher
            if tuple(a) in vorher and not summe_ableitbar(alle, werte, a):
                alt.append((a, g, zl))
                continue
        erg.append((a, g, zl))
    if alt and alt_kombination_neu(alle, werte, [a for a, _, _ in alt]):
        erg, alt = erg + alt, []
    return (erg, alt) if mit_alt else erg


def aufloesen(zeilen_fuer, zustand, aktionen_fuer, historie, werte, meta, eigene_frei):
    """Gierige Aufloesung (P1): solange ein Atom ungeschuetzt ist, die Aktion (zusammenfassen vor ausblenden) waehlen,
    die die wenigsten ungeschuetzten Atome uebrig laesst. zeilen_fuer(zustand) -> {zeile: {baustein: beitrag}};
    aktionen_fuer(zustand) -> [(kosten, beschreibung, neuer_zustand)]. Endet immer: jede Aktion verkleinert die
    sichtbare Menge, und ohne Zeilen ist nichts erkennbar."""
    memo = {}

    def mass(z):
        """(Zahl ungeschuetzter Atome, Zahl ihrer sichtbaren Zeilen) -- je Zustand nur einmal gerechnet."""
        k = kanonisch(z)
        if k not in memo:
            u = bewerten(zeilen_fuer(z), historie, werte, meta, eigene_frei)
            memo[k] = (len(u), sum(len(zl) for _, _, zl in u), u)
        return memo[k]

    schritte, start = [], None
    while True:
        rest, _, unsicher = mass(zustand)
        if start is None:
            start = unsicher
        if not rest:
            return zustand, schritte, start
        einzeln = [(mass(neu)[:2], kosten, text, neu) for kosten, text, neu in aktionen_fuer(zustand)]
        if not einzeln:
            return zustand, schritte, start           # nichts mehr zu tun (alles ausgeblendet)
        beste = min(einzeln, key=lambda x: (x[0][0], x[1], x[0][1], x[2]))
        if beste[0][0] < rest:
            schritte.append(beste[2])
            zustand = beste[3]
            continue
        # Kein einzelner Schritt hilft: zwei Schritte vorausschauen (z. B. kleine Kategorie + naechstkleinere
        # zusammenfassen, oder zwei Zahlen, die nur gemeinsam etwas verraten) -- guenstigstes Paar, das hilft.
        paar = None
        for (_, k1, t1, z1) in einzeln:
            for k2, t2, z2 in aktionen_fuer(z1):
                r2, i2, _ = mass(z2)
                if r2 < rest:
                    s = (r2, k1 + k2, i2, t1, t2)
                    if paar is None or s < paar[0]:
                        paar = (s, t1, t2, z2)
        if paar is not None:
            schritte += [paar[1], paar[2]]
            zustand = paar[3]
            continue
        # Sonst der Schritt, der die betroffenen Zahlen am meisten verringert (Fortschritt ist garantiert).
        beste = min(einzeln, key=lambda x: (x[0][1], x[1], x[2]))
        schritte.append(beste[2])
        zustand = beste[3]


def gemeinsam_ausblenden(zustand, zeilen):
    """Hilfsfunktion der Bereiche: Zustand mit zusaetzlich ausgeblendeten Zeilen."""
    return {**zustand, 'aus': sorted(set(zustand['aus']) | set(zeilen))}


# --------------------------------------------------------------------------------------------------------------
# Staende
# --------------------------------------------------------------------------------------------------------------

def staende(bereich, rt, jahr=None):
    m = MODELL[bereich]
    q = m.query.filter_by(rechtstraeger_id=rt.id)
    if jahr is not None:
        q = q.filter_by(jahr=jahr)
    return q.order_by(m.kette_nr).all()


def rueckzug_von(bereich, stand):
    return VeroeffentlichungRueckzug.query.filter_by(bereich=bereich, stand_id=stand.id).first()


def dateien_von(bereich, stand):
    return (VeroeffentlichungDatei.query.filter_by(bereich=bereich, stand_id=stand.id)
            .order_by(VeroeffentlichungDatei.art, VeroeffentlichungDatei.sprache).all())


def historie(bereich, rt):
    """Alle Zeilen ALLER bisherigen Staende des Bereichs (auch zurueckgezogener, alle Jahre) -- P1. Schluessel
    (stand_id, zeile); dazu die Bausteinwerte zum Zeitpunkt der Veroeffentlichung."""
    zeilen, werte = {}, {}
    for s in staende(bereich, rt):
        z = json.loads(s.zusammensetzung)
        for k, v in z['zeilen'].items():
            zeilen[(s.id, k)] = {b: int(x) for b, x in v.items()}
        werte.update({b: int(x) for b, x in z['werte'].items()})
    return zeilen, werte


def letzter_vorlaeufiger(bereich, rt, jahr):
    m = MODELL[bereich]
    return (m.query.filter_by(rechtstraeger_id=rt.id, jahr=jahr, art='vorlaeufig')
            .order_by(m.freigegeben_am.desc()).first())


def abstand_mangel(bereich, rt, jahr, art, jetzt):
    """Mindestabstand vorlaeufiger Staende (Zusatzmassnahme, kein Schutznachweis -- P1). Text oder None."""
    if art != 'vorlaeufig':
        return None
    letzter = letzter_vorlaeufiger(bereich, rt, jahr)
    if letzter is None:
        return None
    frei_ab = letzter.freigegeben_am + timedelta(days=abstand_tage())
    if frei_ab.tzinfo is None:
        from datetime import timezone
        frei_ab = frei_ab.replace(tzinfo=timezone.utc)
    if jetzt < frei_ab:
        return (f'Vorläufige Stände höchstens alle {abstand_tage()} Tage: der letzte vorläufige Stand {jahr} ist vom '
                f'{letzter.freigegeben_am.strftime("%d.%m.%Y")}, der nächste ist ab dem '
                f'{frei_ab.strftime("%d.%m.%Y")} möglich.')
    return None


def stand_pruefsumme(bereich, stand, datei_sha, vorige):
    """Interne Integritaet (P4): alle Felder des Stands, die SHA-256 aller Dateien und die Pruefsumme des
    Vorgaengers."""
    felder = {'bereich': bereich, 'rechtstraeger_id': stand.rechtstraeger_id, 'jahr': stand.jahr, 'nr': stand.nr,
              'kette_nr': stand.kette_nr, 'art': stand.art, 'stichtag': stand.stichtag.isoformat(),
              'positionen': stand.positionen, 'oeffentlich': stand.oeffentlich,
              'zusammensetzung': stand.zusammensetzung, 'pruefbericht': stand.pruefbericht, 'optionen': stand.optionen,
              'hinweis': stand.hinweis, 'quelle': (stand.jahresabschluss_id if bereich == 'fin' else stand.jahresstand_id),
              'freigegeben_von': stand.freigegeben_von, 'dateien': sorted(datei_sha), 'vorige': vorige}
    return sha(kanonisch(felder))


def _tag_berlin(zeitpunkt):
    from datetime import timezone
    from zoneinfo import ZoneInfo
    if zeitpunkt.tzinfo is None:
        zeitpunkt = zeitpunkt.replace(tzinfo=timezone.utc)
    return zeitpunkt.astimezone(ZoneInfo('Europe/Berlin')).date()


def naechste_nr(bereich, rt, jahr):
    m = MODELL[bereich]
    return (db.session.query(db.func.max(m.nr)).filter(m.rechtstraeger_id == rt.id, m.jahr == jahr).scalar() or 0) + 1


def fertigstellen(bereich, rt, entwurf, hinweis, jetzt):
    """Letzter Schritt jeder Vorschau (B4b): Standnummer, Freigabedatum, gepruefter Hinweis und alle Dateien. Danach
    umfasst vorschau_sha auch deren SHA-256 (P8). Aendert nichts in der Datenbank."""
    from omn import veroeffentlichung_hinweis as H
    entwurf['nr'] = naechste_nr(bereich, rt, entwurf['jahr'])
    entwurf['freigabedatum'] = _tag_berlin(jetzt)
    entwurf['hinweis'] = H.bereinigt(hinweis)
    maengel = H.pruefen(rt, entwurf['hinweis'])
    entwurf['fehler'] += maengel
    entwurf['dateien'] = None
    erzeuger = DATEI_ERZEUGER.get(bereich)
    if erzeuger is not None and not maengel and entwurf['pruefbericht']['status'] != 'zurueckstellen':
        try:
            entwurf['dateien'] = erzeuger(entwurf, rt)
        except VeroeffentlichungFehler as f:
            entwurf['fehler'].append(str(f))
    entwurf['vorschau_sha'] = sha(kanonisch({
        'zahlen': entwurf['vorschau_sha'], 'nr': entwurf['nr'], 'datum': entwurf['freigabedatum'].isoformat(),
        'hinweis': entwurf['hinweis'], 'dateien': [[a, s, n, sha(i)] for a, s, n, i in entwurf['dateien'] or []]}))
    return entwurf


def freigeben(bereich, rt, entwurf, erwartet_sha, bestaetigt, von, jetzt):
    """Legt den Stand an -- nur vollstaendig (P5): Pruefsumme der Vorschau gleich, Status nicht „zurueckstellen“,
    Mindestabstand, Haken gesetzt, alle vorgesehenen Dateien erzeugbar. Kein Commit (die Admin-Route committet und
    protokolliert). entwurf = Ergebnis von <bereich>.vorschau(...) UNTER der Sperre neu gerechnet."""
    if not bestaetigt:
        raise VeroeffentlichungFehler('Bitte bestätigen, dass du die Vorschau geprüft hast und genau diesen Stand '
                                      'freigibst.')
    if entwurf['vorschau_sha'] != erwartet_sha:
        raise VeroeffentlichungFehler('Seit der Vorschau hat sich etwas geändert – bitte die Vorschau neu laden und '
                                      'erneut prüfen.')
    if entwurf['pruefbericht']['status'] == 'zurueckstellen':
        raise VeroeffentlichungFehler('Kein Stand möglich: keine Zahl wäre geschützt (zurückstellen).')
    if entwurf['fehler']:
        raise VeroeffentlichungFehler(entwurf['fehler'][0])
    if entwurf['stichtag'] > entwurf['freigabedatum']:
        raise VeroeffentlichungFehler('Der Stichtag liegt nach dem Freigabedatum – bitte die Vorschau neu laden.')
    dateien = entwurf['dateien']
    if entwurf['freigabedatum'] != _tag_berlin(jetzt):
        raise VeroeffentlichungFehler('Die Vorschau ist von einem anderen Tag – bitte neu laden.')
    if dateien is None:
        raise VeroeffentlichungFehler(DATEI_FEHLT)
    if sorted((a, s) for a, s, _, _ in dateien) != sorted(DATEIEN_SOLL):
        raise VeroeffentlichungFehler(DATEI_FEHLT)
    m = MODELL[bereich]
    vorige = m.query.filter_by(rechtstraeger_id=rt.id).order_by(m.kette_nr.desc()).first()
    nr = naechste_nr(bereich, rt, entwurf['jahr'])
    if nr != entwurf['nr']:
        raise VeroeffentlichungFehler('Seit der Vorschau hat sich etwas geändert – bitte die Vorschau neu laden.')
    stand = m(rechtstraeger_id=rt.id, jahr=entwurf['jahr'], nr=nr, kette_nr=(vorige.kette_nr + 1) if vorige else 1,
              art=entwurf['art'], stichtag=entwurf['stichtag'], positionen=kanonisch(entwurf['positionen']),
              oeffentlich=kanonisch({**entwurf['oeffentlich'], 'nr': nr}),
              zusammensetzung=kanonisch(entwurf['zusammensetzung']), pruefbericht=kanonisch(entwurf['pruefbericht']),
              optionen=kanonisch(entwurf['optionen']),
              hinweis=kanonisch(entwurf['hinweis']) if entwurf['hinweis'] else None, vorgaenger_id=vorige.id if vorige else None,
              freigegeben_am=jetzt, freigegeben_von=von, pruefsumme='0' * 64, **entwurf['quelle'])
    datei_sha = [(a, s, sha(inhalt)) for a, s, _, inhalt in dateien]
    stand.pruefsumme = stand_pruefsumme(bereich, stand, [list(x) for x in datei_sha],
                                        vorige.pruefsumme if vorige else None)
    db.session.add(stand)
    db.session.flush()
    for a, s, name, inhalt in dateien:
        db.session.add(VeroeffentlichungDatei(bereich=bereich, stand_id=stand.id, art=a, sprache=s, name=name,
                                              inhalt=inhalt, sha256=sha(inhalt), angelegt_am=jetzt))
    return stand


def rueckziehen(bereich, stand, anlass, grund, von, jetzt):
    """Rueckzug (P3) als eigener Vorgang; der Stand bleibt unveraendert und verankert. Kein Commit."""
    grund = (grund or '').strip()
    if anlass not in dict(ANLASS):
        raise VeroeffentlichungFehler('Bitte den Anlass des Rückzugs wählen.')
    if len(grund) < 10:
        raise VeroeffentlichungFehler('Bitte den Grund des Rückzugs angeben (mindestens 10 Zeichen).')
    if rueckzug_von(bereich, stand) is not None:
        raise VeroeffentlichungFehler('Dieser Stand ist schon zurückgezogen.')
    r = VeroeffentlichungRueckzug(bereich=bereich, stand_id=stand.id, anlass=anlass, grund=grund[:500], am=jetzt,
                                  von=von)
    db.session.add(r)
    return r


# --------------------------------------------------------------------------------------------------------------
# Pruefungen (taeglich, Pruefseiten, Wiederherstellungstest)
# --------------------------------------------------------------------------------------------------------------

def kette_pruefen(bereich, rt):
    """Kette, Pruefsummen und Dateien (SHA-256 der gespeicherten Bytes) aller Staende. [fehler]"""
    fehler, vorige = [], None
    for s in staende(bereich, rt):
        name = f'{BEREICH_TEXT[bereich]} {s.jahr}/Stand {s.nr}'
        if s.kette_nr != (vorige.kette_nr + 1 if vorige else 1) or s.vorgaenger_id != (vorige.id if vorige else None):
            fehler.append(f'{name}: Lücke oder falscher Vorgänger in der Kette der Veröffentlichungen.')
        dateien = dateien_von(bereich, s)
        for d in dateien:
            if sha(d.inhalt) != d.sha256:
                fehler.append(f'{name}: Datei {d.name} passt nicht zu ihrer Prüfsumme.')
        if sorted((d.art, d.sprache) for d in dateien) != sorted(DATEIEN_SOLL):
            fehler.append(f'{name}: nicht alle vorgesehenen Dateien vorhanden.')
        soll = stand_pruefsumme(bereich, s, [[d.art, d.sprache, sha(d.inhalt)] for d in dateien],
                                vorige.pruefsumme if vorige else None)
        if soll != s.pruefsumme:
            fehler.append(f'{name}: Prüfsumme passt nicht mehr (Stand nachträglich verändert?).')
        vorige = s
    return fehler


def ende(bereich, rt):
    """(kette_nr, pruefsumme) des letzten Stands oder (None, None) -- fuer die Kettenanker."""
    m = MODELL[bereich]
    s = m.query.filter_by(rechtstraeger_id=rt.id).order_by(m.kette_nr.desc()).first()
    return (s.kette_nr, s.pruefsumme) if s else (None, None)


def anker_pruefen(bereich, rt, anker_liste):
    """Gespeicherte Anker gegen die Kette der Veroeffentlichungen. anker_liste: Objekte mit datum,
    veroeffentlichung_nr, veroeffentlichung_pruefsumme. [fehler]"""
    m = MODELL[bereich]
    fehler = []
    for a in anker_liste:
        if a.veroeffentlichung_nr is None:
            continue
        s = m.query.filter_by(rechtstraeger_id=rt.id, kette_nr=a.veroeffentlichung_nr).first()
        if s is None or s.pruefsumme != a.veroeffentlichung_pruefsumme:
            fehler.append(f'Anker vom {a.datum.strftime("%d.%m.%Y")}: Veröffentlichung Nr. {a.veroeffentlichung_nr} '
                          'passt nicht mehr.')
    return fehler


def kennzahlen_rt(bereich, rt):
    """Fuer die Kennzahl-Datei der Sicherung (Wiederherstellungstest)."""
    liste = staende(bereich, rt)
    return {'anzahl': len(liste), 'kette_nr': liste[-1].kette_nr if liste else None,
            'pruefsumme': liste[-1].pruefsumme if liste else None,
            'dateien': [[d.id, d.sha256] for s in liste for d in dateien_von(bereich, s)],
            'rueckzuege': VeroeffentlichungRueckzug.query.filter_by(bereich=bereich).filter(
                VeroeffentlichungRueckzug.stand_id.in_([s.id for s in liste])).count() if liste else 0,
            'wiederfreigaben': _wiederfreigaben_zahl(bereich, liste)}


def _wiederfreigaben_zahl(bereich, liste):
    return VeroeffentlichungWiederfreigabe.query.filter_by(bereich=bereich).filter(
        VeroeffentlichungWiederfreigabe.stand_id.in_([s.id for s in liste])).count() if liste else 0


def wiederherstellung_pruefen(bereich, rt, soll):
    """Wiederhergestellter Bestand gegen die Kennzahl-Datei (Praefix: es darf Neueres dazugekommen sein). [fehler]"""
    if not soll:
        return []
    fehler = list(kette_pruefen(bereich, rt))
    if soll.get('kette_nr'):
        m = MODELL[bereich]
        s = m.query.filter_by(rechtstraeger_id=rt.id, kette_nr=soll['kette_nr']).first()
        if s is None or s.pruefsumme != soll['pruefsumme']:
            fehler.append(f'Veröffentlichungen {BEREICH_TEXT[bereich]}: Stand Nr. {soll["kette_nr"]} fehlt oder '
                          'weicht ab.')
    rueckzuege = (VeroeffentlichungRueckzug.query.filter_by(bereich=bereich).filter(
        VeroeffentlichungRueckzug.stand_id.in_([s.id for s in staende(bereich, rt)])).count())
    if rueckzuege < soll.get('rueckzuege', 0):
        fehler.append(f'Veröffentlichungen {BEREICH_TEXT[bereich]}: {soll["rueckzuege"] - rueckzuege} Rückzug/Rückzüge '
                      'der Sicherung fehlen.')
    if _wiederfreigaben_zahl(bereich, staende(bereich, rt)) < soll.get('wiederfreigaben', 0):
        fehler.append(f'Veröffentlichungen {BEREICH_TEXT[bereich]}: Wiederfreigaben der Sicherung fehlen.')
    for datei_id, sha256 in soll.get('dateien', []):
        d = db.session.get(VeroeffentlichungDatei, datei_id)
        if d is None or sha(d.inhalt) != sha256:
            fehler.append(f'Veröffentlichungen {BEREICH_TEXT[bereich]}: Datei {datei_id} fehlt oder weicht ab.')
    return fehler
