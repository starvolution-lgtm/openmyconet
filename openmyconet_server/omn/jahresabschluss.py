"""jahresabschluss.py -- Jahresuebersicht (B9) und Jahresabschluss + Uebertrag (B7), Stufe B3a (05.12.2026).

Jahresuebersicht: Gegenueberstellung (A + B + C1 + C2 − D + E = Geldbestand, darunter die Abzuege und „frei
verfuegbar“, V2.1), offene Auslagen und ungeklaerte Eingaenge als Bestandsrechnung (Anfang + neu − erledigt = Ende,
V2.3), Einnahmen nach Finanzierungsart/Kategorie, Ausgaben nach Kategorie und Bereich, Monatsverlauf, Kontostaende
mit Abgleich-Stand. Nur festgeschriebene Buchungen (V2.2).

Jahresabschluss „Jahr X abschließen“ -- nur wenn
  1. das Jahr vorbei ist und alle Vorjahre (ab dem ersten Jahr mit Buchungen) abgeschlossen sind,
  2. kein Entwurf mit Zahlungsdatum bis 31.12.X offen ist (unbezahlte Entwuerfe gehoeren ins Jahr der Zahlung),
  3. die Pruefung (B8) keinen Fehler zeigt und die Gegenueberstellung belastbar ist,
  4. alle Projektkonten zum 31.12.X gueltig abgestimmt sind (V2.8) -- jedes aktive Konto, jedes mit Bestand und
     jedes mit Buchungen, also auch ein Konto mit uebernommenem Anfangsbestand ohne laufende Buchungen,
  5. keine Zahlung haengt: keine ungeklaerten Eingaenge bis 31.12.X, keine Fremdwaehrung ohne EUR-Betrag, alle
     Zahlungseingaenge verarbeitet, Rechnungen/Stornorechnungen zu Zahlungen erstellt, keine offene Berichtigung
     (zahlungen_erledigt; Auflage 05.12.2026),
  6. offene Hinweise (fehlende Belege) ausdruecklich zur Kenntnis genommen wurden.
Dann (unter der Rechtstraeger-Sperre, gleiche Sperre wie jedes Festschreiben -> kein Buchen „dazwischen“):
Kennzahlen + Kontostaende werden eingefroren (fin_jahresabschluss, Trigger: nie aendern/loeschen, Pruefsumme).
Danach keine Buchung mehr mit Zahlungsdatum bis 31.12.X (buchhaltung.pruefen); Korrekturen ins laufende Jahr
mit heutigem Buchungsdatum, tatsaechliches Zahlungsdatum + Ursprungsjahr bleiben dokumentiert
(buchhaltung.nach_abschluss_buchen / folge_daten). Ein abgeschlossenes Jahr wird aus den eingefrorenen Kennzahlen
angezeigt (auch Kategorien, Bereiche, Monate, Namen), daneben die Kontrolle „Buchungen ergeben heute dasselbe“. Der Uebertrag ins Folgejahr ist der gespeicherte Geldbestand (kein Buchungssatz);
offene Auslagen und ungeklaerte Eingaenge laufen als Anfangsbestand weiter.
Die Pruefung vergleicht jeden Abschluss mit dem, was die Buchungen heute ergeben (muss gleich bleiben).
Keine Steuerberatung: „Abschluss“ ist hier der interne Jahresstand der Projektbuchhaltung.
"""
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from omn import buchhaltung as B
from omn import kontenabgleich as K
from omn.extensions import db
from omn.models import Buchung, FinBereich, FinJahresabschluss, FinKategorieVersion

MONATE = ('Jan', 'Feb', 'Mär', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez')


def abschluesse(rt):
    return FinJahresabschluss.query.filter_by(rechtstraeger_id=rt.id).order_by(FinJahresabschluss.jahr).all()


def erstes_jahr(rt):
    return (db.session.query(db.func.min(Buchung.jahr))
            .filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest').scalar())


def offene_jahre(rt, heute=None):
    """Vergangene Jahre ab dem ersten Buchungsjahr, die noch nicht abgeschlossen sind (aelteste zuerst)."""
    heute = heute or B.heute()
    start = erstes_jahr(rt)
    if start is None:
        return []
    zu = {a.jahr for a in abschluesse(rt)}
    return [j for j in range(start, heute.year) if j not in zu]


# --------------------------------------------------------------------------------------------------------------
# Kennzahlen (was eingefroren wird) + Jahresuebersicht
# --------------------------------------------------------------------------------------------------------------

def _ende(jahr):
    return date(jahr, 12, 31)


def bestaende(rt, jahr, g=None):
    """Offene Auslagen + ungeklaerte Eingaenge als Bestandsrechnung (V2.3). Anfang = Abschlusswert des Vorjahres,
    sonst aus den Buchungen. Ende = Stand zum Stichtag des Jahres (31.12. bzw. heute)."""
    g = g or B.gegenueberstellung(rt, jahr)
    vorjahr = B.abschluss_von(rt, jahr - 1)
    if vorjahr is not None:
        a_anf, u_anf = vorjahr.offen_cent, vorjahr.ungeklaert_cent
    else:
        a_anf, u_anf = B.offen_summe(rt, _ende(jahr - 1)), B.ungeklaert_summe(rt, _ende(jahr - 1))
    return {
        'auslagen': {'anfang': a_anf, 'neu': g['auslagen_neu'], 'erstattet': g['erstattet'], 'ende': g['offen'],
                     'stimmt': a_anf + g['auslagen_neu'] - g['erstattet'] == g['offen']},
        'ungeklaert': {'anfang': u_anf, 'veraenderung': g['u_veraenderung'], 'ende': g['ungeklaert'],
                       'stimmt': u_anf + g['u_veraenderung'] == g['ungeklaert']},
    }


def _version(b, cache):
    """Kategorie-Version, die fuer die Wirkung einer Buchung gilt (bei Storno/Rueckerstattung die des Ursprungs)."""
    if b.vorgang in ('storno', 'rueckerstattung') and b.bezug_id:
        o = cache.get(b.bezug_id)
        if o is not None:
            return _version(o, cache)
    return b.kategorie_version_id


def verteilung(rt, jahr):
    """Einnahmen je Finanzierungsart + Kategorie, Ausgaben je Kategorie + Bereich, Monatsverlauf -- je Buchung aus
    `beitrag` (gleiche Rechnung wie die Gegenueberstellung, Stornos/Rueckerstattungen mindern ihr Jahr)."""
    cache = B._cache(rt)
    finart = defaultdict(int)
    bereich = defaultdict(int)
    monate = [{'einnahmen': 0, 'ausgaben': 0, 'privat': 0} for _ in range(12)]
    namen_version = {}
    for b in Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                  Buchung.zahlungsdatum >= date(jahr, 1, 1), Buchung.zahlungsdatum <= _ende(jahr))\
            .order_by(Buchung.kette_nr):
        bt = B.beitrag(b, cache)
        ein, aus = sum(bt.einnahmen.values()), sum(bt.ausgaben.values())
        m = monate[b.zahlungsdatum.month - 1]
        m['einnahmen'] += ein
        m['ausgaben'] += aus
        m['privat'] += bt.einlagen + bt.eigenleistung
        vid = _version(b, cache)
        v = db.session.get(FinKategorieVersion, vid) if vid else None
        if ein:
            finart[(v.finanzierungsart if v else None) or 'sonstiges'] += ein
        for kat_id in list(bt.einnahmen) + list(bt.ausgaben):
            if v is not None and v.kategorie_id == kat_id:
                namen_version[kat_id] = v           # Name laut Version der Buchung (V2.10)
        if aus:
            bid = b.bereich_id
            if bid is None and b.bezug_id and cache.get(b.bezug_id) is not None:
                bid = cache[b.bezug_id].bereich_id
            bereich[bid] += aus
    return {'finanzierungsart': dict(finart), 'bereich': dict(bereich), 'monate': monate,
            'kategorie_name': {k: B.kategorie_name(v) for k, v in namen_version.items()}}


def kennzahlen(rt, jahr):
    """Alles, was der Abschluss einfriert (nur JSON-Grundtypen). 'zahlen' + 'kontostaende' muessen spaeter bei einer
    Neuberechnung exakt gleich herauskommen (Pruefung)."""
    g = B.gegenueberstellung(rt, jahr)
    best = bestaende(rt, jahr, g)
    v = verteilung(rt, jahr)
    staende = B.kontostaende(rt, _ende(jahr))
    konten = {str(k.id): {'name': k.name, 'art': k.art, 'cent': staende.get(k.id, 0)}
              for k in B.konten(rt, nur_aktiv=False)}
    zahlen = {
        'uebertrag': g['uebertrag'], 'einnahmen': g['einnahmen'], 'einlagen': g['einlagen'],
        'eigenleistung': g['eigenleistung'], 'ausgaben': g['ausgaben'], 'e_veraenderung': g['e_veraenderung'],
        'u_veraenderung': g['u_veraenderung'], 'geldbestand': g['geldbestand'], 'offen': g['offen'],
        'ungeklaert': g['ungeklaert'], 'frei': g['frei'], 'rechnerisch': g['rechnerisch'],
        'auslagen': best['auslagen'], 'ungeklaert_bestand': best['ungeklaert'],
        'einnahmen_je_kategorie': {str(k): w for k, w in sorted(g['einnahmen_je_kategorie'].items()) if w},
        'ausgaben_je_kategorie': {str(k): w for k, w in sorted(g['ausgaben_je_kategorie'].items()) if w},
        'einnahmen_je_finanzierungsart': dict(sorted(v['finanzierungsart'].items())),
        'ausgaben_je_bereich': {str(k): w for k, w in sorted(v['bereich'].items(), key=lambda x: str(x[0])) if w},
        'monate': v['monate'], 'umsatz': B.umsatz_cent(jahr, rt),
        'anzahl_buchungen': Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest', jahr=jahr).count(),
    }
    return zahlen, konten


def _pruefsumme(rt_id, jahr, werte):
    roh = json.dumps({'rt': rt_id, 'jahr': jahr, **werte}, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(roh.encode('utf-8')).hexdigest()


def _gespeichert(a):
    return {'geldbestand': a.geldbestand_cent, 'offen': a.offen_cent, 'ungeklaert': a.ungeklaert_cent,
            'frei': a.frei_cent, 'kontostaende': json.loads(a.kontostaende), 'kennzahlen': json.loads(a.kennzahlen)}


def korrekturen(rt, jahr):
    """Buchungen dieses Jahres, die ein abgeschlossenes Jahr betreffen (Korrektur, verspaeteter Eingang, Klaerung):
    tatsaechliches Zahlungsdatum + Ursprungsjahr getrennt vom Buchungsdatum; steuerliche Zuordnung offen."""
    return (Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                 Buchung.betrifft_jahr.isnot(None), Buchung.zahlungsdatum >= date(jahr, 1, 1),
                                 Buchung.zahlungsdatum <= _ende(jahr))
            .order_by(Buchung.zahlungsdatum, Buchung.kette_nr).all())


def _namen_jetzt(rt, jahr, v):
    """Namen, wie sie beim Abschluss gelten (Kategorie laut Version der Buchungen, sonst aktuell; Bereiche)."""
    kat = {str(k): n for k, n in v['kategorie_name'].items()}
    for k in B.kategorien(nur_aktiv=False):
        kat.setdefault(str(k.id), B.kategorie_name(k))
    bereich = {str(b.id): b.name for b in FinBereich.query.all()}
    bereich['None'] = 'ohne Bereich'
    return {'kategorie_name': kat, 'bereich_name': bereich}


def reproduziert(rt, a):
    """True, wenn die Buchungen heute exakt die eingefrorenen Zahlen + Kontostaende ergeben."""
    werte = _gespeichert(a)
    zahlen, konten = kennzahlen(rt, a.jahr)
    return (json.loads(json.dumps(zahlen)) == werte['kennzahlen']['zahlen']
            and {k: v['cent'] for k, v in konten.items()} == {k: v['cent'] for k, v in werte['kontostaende'].items()})


def _aus_abschluss(rt, jahr, a):
    """Jahresuebersicht eines abgeschlossenen Jahres AUS DEM ABSCHLUSS (Auflage 05.12.2026, Punkt 5): Zahlen,
    Kategorien, Bereiche, Monatsverlauf, Kontostaende und Namen so, wie sie eingefroren wurden -- spaetere
    Umbenennungen oder Aenderungen aendern die Anzeige nicht. Ob die Buchungen heute dasselbe ergeben, steht
    daneben (reproduziert)."""
    from types import SimpleNamespace
    from omn.models import FinAbgleich
    w = _gespeichert(a)
    z = w['kennzahlen']['zahlen']
    anzeige = w['kennzahlen'].get('anzeige') or {}
    namen = anzeige or _namen_jetzt(rt, jahr, {'kategorie_name': {}})
    g = {k: z[k] for k in ('uebertrag', 'einnahmen', 'einlagen', 'eigenleistung', 'ausgaben', 'e_veraenderung',
                           'u_veraenderung', 'geldbestand', 'offen', 'ungeklaert', 'frei', 'rechnerisch')}
    g.update(stichtag=_ende(jahr), stimmt=z['rechnerisch'] == z['geldbestand'], rechnerisch_gleich=False,
             unbewertet=[], uebertrag_fest=anzeige.get('uebertrag_fest', True),
             einnahmen_je_kategorie=z['einnahmen_je_kategorie'], ausgaben_je_kategorie=z['ausgaben_je_kategorie'])
    v = {'finanzierungsart': z['einnahmen_je_finanzierungsart'], 'bereich': z['ausgaben_je_bereich'],
         'monate': z['monate']}
    konten, widerrufen = [], []
    for kid, k in sorted(w['kontostaende'].items(), key=lambda x: int(x[0])):
        if k['art'] == 'privat':
            continue
        abgl = db.session.get(FinAbgleich, k['abgleich_id']) if k.get('abgleich_id') else None
        wid = K.widerruf(abgl) if abgl is not None else None      # nach dem Abschluss fuer ungueltig erklaert
        konten.append({'konto': SimpleNamespace(id=int(kid), name=k['name']), 'cent': k['cent'], 'unbewertet': [],
                       'abgleich': abgl, 'widerruf': wid})
        if wid is not None:
            widerrufen.append({'konto': k['name'], 'abgleich': abgl, 'widerruf': wid})
    return {'g': g, 'bestaende': {'auslagen': z['auslagen'], 'ungeklaert': z['ungeklaert_bestand']},
            'verteilung': v, 'konten': konten, 'bereich_name': namen['bereich_name'],
            'kategorie_name': namen['kategorie_name'], 'monate_namen': MONATE,
            'monat_max': max([1] + [max(m['einnahmen'], m['ausgaben']) for m in v['monate']]),
            'abschluss': a, 'eingefroren': True, 'reproduziert': reproduziert(rt, a), 'widerrufen': widerrufen,
            'korrekturen': korrekturen(rt, jahr)}


def jahresuebersicht(rt, jahr):
    """Alles fuer die Seite „Jahresübersicht“. Abgeschlossene Jahre: aus dem gespeicherten Abschluss."""
    a = B.abschluss_von(rt, jahr)
    if a is not None:
        return _aus_abschluss(rt, jahr, a)
    g = B.gegenueberstellung(rt, jahr)
    v = verteilung(rt, jahr)
    stichtag = g['stichtag']
    staende = K._Staende(rt)
    konten = []
    for k in B.konten(rt, nur_aktiv=False, projekt=True):
        cent = staende.stand(k.id, stichtag)
        abgl = K.abgestimmt_zum(rt, k.id, stichtag, staende) if stichtag == _ende(jahr) else None
        if k.aktiv or cent or abgl:
            konten.append({'konto': k, 'cent': cent, 'abgleich': abgl,
                           'unbewertet': [B.unbewertet_text(e) for e in staende.unbewertet(k.id, stichtag)]})
    bereiche = {b.id: b.name for b in FinBereich.query.all()}
    kat = dict(v['kategorie_name'])
    for k in B.kategorien(nur_aktiv=False):
        kat.setdefault(k.id, B.kategorie_name(k))
    return {'g': g, 'bestaende': bestaende(rt, jahr, g), 'verteilung': v, 'konten': konten,
            'bereich_name': bereiche, 'kategorie_name': kat, 'monate_namen': MONATE,
            'monat_max': max([1] + [max(m['einnahmen'], m['ausgaben']) for m in v['monate']]),
            'abschluss': None, 'eingefroren': False, 'widerrufen': [], 'korrekturen': korrekturen(rt, jahr)}


# --------------------------------------------------------------------------------------------------------------
# Voraussetzungen + Abschliessen
# --------------------------------------------------------------------------------------------------------------

def voraussetzungen(rt, jahr, heute=None):
    """[(titel, zustand, [meldungen])] -- zustand 'ok' | 'fehler' (sperrt) | 'hinweis' (zur Kenntnis nehmen)."""
    heute = heute or B.heute()
    erg = []
    vorbei = jahr < heute.year
    erg.append((f'Das Jahr {jahr} ist vorbei', 'ok' if vorbei else 'fehler',
                [] if vorbei else [f'Abschließen geht ab dem 01.01.{jahr + 1}.']))
    start = erstes_jahr(rt)
    if start is None or jahr < start:
        erg.append((f'{jahr} hat Buchungen', 'fehler', ['Vor dem ersten Jahr mit Buchungen gibt es nichts abzuschließen.']))
    if B.abschluss_von(rt, jahr) is not None:
        erg.append((f'{jahr} ist noch nicht abgeschlossen', 'fehler', [f'{jahr} ist bereits abgeschlossen.']))
    vor = [j for j in offene_jahre(rt, heute) if j < jahr]
    erg.append(('Alle Vorjahre sind abgeschlossen', 'fehler' if vor else 'ok',
                [f'Zuerst {j} abschließen (die Jahre werden der Reihe nach abgeschlossen).' for j in vor]))
    ende = _ende(jahr)
    offen = Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'entwurf',
                                 Buchung.zahlungsdatum.isnot(None), Buchung.zahlungsdatum <= ende).all()
    erg.append((f'Kein Entwurf mit Zahlungsdatum bis 31.12.{jahr}', 'fehler' if offen else 'ok',
                [f'Entwurf vom {b.zahlungsdatum.strftime("%d.%m.%Y")}: {b.gegenpartei or b.beschreibung} '
                 f'{B.euro(b.betrag_cent)} – festschreiben oder löschen' for b in offen]))
    unbezahlt = Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'entwurf',
                                     Buchung.zahlungsdatum.is_(None), Buchung.belegdatum <= ende).all()
    if unbezahlt:
        erg.append((f'Unbezahlte Rechnungen aus {jahr}', 'hinweis',
                    [f'{b.belegdatum.strftime("%d.%m.%Y")}: {b.gegenpartei or b.beschreibung} {B.euro(b.betrag_cent)} '
                     f'– wird im Jahr der Zahlung gebucht' for b in unbezahlt]))
    fehler, belastbar, hinweise = [], [], []
    for gruppe, _, punkte in B.pruefung(rt):
        for titel, zustand, meldungen in punkte:
            if zustand == 'fehler':
                fehler += [f'{titel}: {m}' for m in meldungen] or [titel]
            elif zustand == 'hinweis' and gruppe == 'Integrität':
                belastbar += meldungen or [titel]
            elif zustand == 'hinweis':
                hinweise += [f'{titel}: {m}' for m in meldungen[:5]] + (
                    [f'{titel}: … und {len(meldungen) - 5} weitere'] if len(meldungen) > 5 else [])
    erg.append(('Prüfung ohne Fehler (Integrität)', 'fehler' if fehler or belastbar else 'ok', fehler + belastbar))
    erg += zahlungen_erledigt(rt, jahr)
    staende = K._Staende(rt)
    nicht = []
    for k in abzugleichende_konten(rt, jahr):
        if K.abgestimmt_zum(rt, k.id, ende, staende) is None:
            nicht.append(f'{k.name}: kein gültiger Abgleich zum 31.12.{jahr} '
                         f'(gebucht {B.euro(staende.stand(k.id, ende))})'
                         + ('' if K._erste_buchung(rt, k.id) else ' – auch ohne Buchungen: Auszug bzw. Zählung zeigt, '
                            'dass nichts fehlt'))
    erg.append((f'Alle Konten abgestimmt zum 31.12.{jahr}', 'fehler' if nicht else 'ok', nicht))
    if hinweise:
        erg.append(('Offene Punkte der Vollständigkeit (bitte zur Kenntnis nehmen)', 'hinweis', hinweise))
    return erg


def abzugleichende_konten(rt, jahr):
    """Auflage 05.12.2026: JEDES Projektkonto, das im Jahr bestand -- aktiv, oder mit Buchungen/Bestand bis 31.12.
    Keine Ausnahme fuer „unbenutzte“ Konten: ein nie gebuchter Eingang (oder ein uebernommener Anfangsbestand ohne
    laufende Buchungen) faellt nur auf, wenn der Auszug bzw. die Zaehlung den Stand bestaetigt."""
    ende = _ende(jahr)
    staende = B.kontostaende(rt, ende)
    erg = []
    for k in B.konten(rt, nur_aktiv=False, projekt=True):
        erste = K._erste_buchung(rt, k.id)
        if k.aktiv or staende.get(k.id) or (erste is not None and erste <= ende):
            erg.append(k)
    return erg


def _jahresende_utc(jahr):
    """01.01.(jahr+1) 00:00 Berliner Zeit als naive UTC-Zeit (Grenze fuer Zeitstempel „bis 31.12.“)."""
    return datetime(jahr + 1, 1, 1, tzinfo=ZoneInfo('Europe/Berlin')).astimezone(timezone.utc).replace(tzinfo=None)


def _utc_naiv(t):
    return t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo is not None else t


NACHARBEIT_ZAHLUNG = ('rechnung', 'stornorechnung')      # zahlungsrelevant: Rechnung zu eingegangenem Geld


def zahlungen_erledigt(rt, jahr):
    """Auflage 05.12.2026 -- sperrt den Abschluss (nicht nur Hinweis): ungeklaerte Eingaenge, unbewertete
    Fremdwaehrung, nicht (fehlerfrei) verarbeitete Zahlungseingaenge, offene Rechnungs-Nacharbeit, offene
    Berichtigung („Berichtigung folgt“) -- jeweils mit Datum bis 31.12. Fehlende Belege bleiben ein Hinweis."""
    from omn import zahlungseingang as Z
    from omn.models import FinNacharbeit, Zahlungseingang
    ende = _ende(jahr)
    erg = []
    ung = [f'{B.nummer(u)} vom {u.zahlungsdatum.strftime("%d.%m.%Y")}: {B.euro(rest)} noch ungeklärt'
           for u, rest in B.offene_ungeklaerte(rt, ende)]
    erg.append((f'Keine ungeklärten Zahlungseingänge bis 31.12.{jahr}', 'fehler' if ung else 'ok',
                [m + ' – zuordnen oder zurückzahlen' for m in ung]))
    unb = [B.unbewertet_text(e) for e in B.unbewertete_eingaenge(rt, ende)]
    erg.append(('Keine Fremdwährung ohne EUR-Betrag', 'fehler' if unb else 'ok',
                [m + ' – EUR-Betrag laut Kontoauszug eintragen' for m in unb]))
    nicht_verarbeitet = Zahlungseingang.query.filter(
        Zahlungseingang.zustand.in_(('fehler', 'empfangen')),
        db.or_(Zahlungseingang.zahlungsdatum.is_(None), Zahlungseingang.zahlungsdatum <= ende)).all()
    erg.append(('Alle Zahlungseingänge verarbeitet', 'fehler' if nicht_verarbeitet else 'ok',
                [f'{e.referenz} ({"Fehler: " + (e.letzter_fehler or "?")[:80] if e.zustand == "fehler" else "noch nicht verarbeitet"})'
                 ' – „Erneut verarbeiten“' for e in nicht_verarbeitet]))
    grenze = _jahresende_utc(jahr)
    offen_na = [n for n in FinNacharbeit.query.filter(FinNacharbeit.art.in_(NACHARBEIT_ZAHLUNG),
                                                       FinNacharbeit.zustand != 'erledigt')
                if _utc_naiv(n.erstellt_am) < grenze]
    erg.append(('Rechnungen zu Zahlungen erstellt', 'fehler' if offen_na else 'ok',
                [f'{Z.NACHARBEIT_TEXT.get(n.art, n.art)} {n.bezug}: {"gescheitert" if n.zustand == "fehler" else "noch offen"}'
                 ' – „Jetzt versuchen“' for n in offen_na]))
    ber = [s for s in B.berichtigung_offen(rt) if s.zahlungsdatum <= ende]
    erg.append(('Keine offene Berichtigung', 'fehler' if ber else 'ok',
                [f'{B.nummer(s)}: Storno mit „Berichtigung folgt“ – berichtigte Buchung fehlt' for s in ber]))
    wartet = Zahlungseingang.query.filter(Zahlungseingang.zustand == 'wartet',
                                          db.or_(Zahlungseingang.zahlungsdatum.is_(None),
                                                 Zahlungseingang.zahlungsdatum <= ende)).all()
    if wartet:
        erg.append(('PayPal-Zahlungen noch ausstehend', 'hinweis',
                    [f'{e.referenz}: PayPal „ausstehend“ – gebucht wird erst bei Eingang' for e in wartet]))
    return erg


def moeglich(rt, jahr, heute=None):
    """(ja/nein, voraussetzungen, braucht_kenntnisnahme)."""
    v = voraussetzungen(rt, jahr, heute)
    return (all(z != 'fehler' for _, z, _ in v), v, any(z == 'hinweis' for _, z, _ in v))


def abschliessen(rt, jahr, von, kenntnis=False):
    """Schliesst das Jahr ab (ohne Commit; Aufrufer committet). Wirft BuchungsFehler. Erst die Rechtstraeger-Sperre
    (dieselbe wie beim Festschreiben), dann ALLE Voraussetzungen neu pruefen -> nichts kann sich dazwischen schieben."""
    rt = B._sperren(rt)
    ok, v, kenntnis_noetig = moeglich(rt, jahr)
    if not ok:
        gruende = [m for _, z, meldungen in v if z == 'fehler' for m in (meldungen or ['?'])]
        raise B.BuchungsFehler(f'{jahr} kann noch nicht abgeschlossen werden: ' + ' · '.join(gruende[:6]))
    if kenntnis_noetig and not kenntnis:
        raise B.BuchungsFehler('Bitte bestätigen, dass du die offenen Hinweise gesehen hast.')
    zahlen, konten = kennzahlen(rt, jahr)
    staende = K._Staende(rt)
    for kid, k in konten.items():
        a = K.abgestimmt_zum(rt, int(kid), _ende(jahr), staende) if k['art'] in K.BELEGART else None
        k['abgleich_id'] = a.id if a else None
    letzte = (Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest').order_by(Buchung.kette_nr.desc()).first())
    zahlen_meta = {'kette_nr': letzte.kette_nr if letzte else 0, 'kette_pruefsumme': letzte.pruefsumme if letzte else None,
                   'letzte_nummer': _letzte_nummer(rt, jahr)}
    anzeige = _namen_jetzt(rt, jahr, verteilung(rt, jahr))
    anzeige['uebertrag_fest'] = B.abschluss_von(rt, jahr - 1) is not None
    kenn = {'zahlen': zahlen, 'meta': zahlen_meta, 'anzeige': anzeige,
            'hinweise_zur_kenntnis': [m for t, z, meldungen in v if z == 'hinweis' for m in meldungen]}
    werte = {'geldbestand': zahlen['geldbestand'], 'offen': zahlen['offen'], 'ungeklaert': zahlen['ungeklaert'],
             'frei': zahlen['frei'], 'kontostaende': konten, 'kennzahlen': kenn}
    a = FinJahresabschluss(rechtstraeger_id=rt.id, jahr=jahr, geldbestand_cent=zahlen['geldbestand'],
                           offen_cent=zahlen['offen'], ungeklaert_cent=zahlen['ungeklaert'], frei_cent=zahlen['frei'],
                           kontostaende=json.dumps(konten, sort_keys=True, ensure_ascii=False),
                           kennzahlen=json.dumps(kenn, sort_keys=True, ensure_ascii=False),
                           pruefsumme=_pruefsumme(rt.id, jahr, json.loads(json.dumps(werte))),
                           abgeschlossen_am=B.jetzt(), abgeschlossen_von=von)
    db.session.add(a)
    db.session.flush()
    return a


def _letzte_nummer(rt, jahr):
    nr = (db.session.query(db.func.max(Buchung.nr))
          .filter_by(rechtstraeger_id=rt.id, jahr=jahr, status='fest').scalar())
    return f'B-{jahr}-{nr:04d}' if nr else None


def pruefen(rt):
    """Fehler-Liste fuer die Pruefseite: Pruefsumme jedes Abschlusses, eingefrorene Zahlen == Neuberechnung,
    keine Buchung in einem abgeschlossenen Jahr, die erst nach dem Abschluss festgeschrieben wurde."""
    fehler = []
    for a in abschluesse(rt):
        werte = _gespeichert(a)
        if _pruefsumme(rt.id, a.jahr, werte) != a.pruefsumme:
            fehler.append(f'Abschluss {a.jahr}: Prüfsumme stimmt nicht – gespeicherte Werte wurden verändert.')
            continue
        zahlen, konten = kennzahlen(rt, a.jahr)
        alt = werte['kennzahlen']['zahlen']
        neu = json.loads(json.dumps(zahlen))
        abweichend = sorted(k for k in set(alt) | set(neu) if alt.get(k) != neu.get(k))
        alt_konten = {k: v['cent'] for k, v in werte['kontostaende'].items()}
        neu_konten = {k: v['cent'] for k, v in konten.items()}
        if abweichend or alt_konten != neu_konten:
            fehler.append(f'Abschluss {a.jahr}: die Buchungen ergeben heute andere Werte '
                          f'({", ".join(abweichend + (["Kontostände"] if alt_konten != neu_konten else []))}).')
        spaet = Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                     Buchung.zahlungsdatum <= _ende(a.jahr),
                                     Buchung.festgeschrieben_am > a.abgeschlossen_am).all()
        if spaet:
            fehler.append(f'Abschluss {a.jahr}: {len(spaet)} Buchung(en) im abgeschlossenen Zeitraum nach dem Abschluss '
                          f'festgeschrieben ({", ".join(B.nummer(b) for b in spaet[:5])}).')
    return fehler


def steht_an(rt, heute=None):
    """„Steht an“: ein vergangenes Jahr wartet auf den Abschluss; Entwuerfe mit Datum in einem abgeschlossenen Jahr."""
    erg = []
    offen = offene_jahre(rt, heute)
    if offen:
        erg.append(('📕', f'Jahr {offen[0]} abschließen', 'Konten zum 31.12. abgleichen, dann in der Jahresübersicht '
                    'abschließen', f'jahr:{offen[0]}'))
    bis = B.abgeschlossen_bis(rt)
    if bis is not None:
        alt = Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'entwurf',
                                   Buchung.zahlungsdatum.isnot(None), Buchung.zahlungsdatum <= _ende(bis)).all()
        if alt:
            erg.append(('📝', f'{len(alt)} Entwurf/Entwürfe mit Zahlungsdatum im abgeschlossenen Jahr',
                        'Zahlungsdatum ins laufende Jahr ändern oder löschen', f'buchung:{alt[0].id}'))
    return erg
