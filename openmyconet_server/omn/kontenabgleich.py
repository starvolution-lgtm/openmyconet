"""kontenabgleich.py -- Kontenabgleich mit Auszuegen (Spezifikation V2.8, Stufe B3a, 05.12.2026).

Je Projektkonto (Bank, PayPal, Bargeld): Stichtag + Stand laut Auszug eingeben -> Vergleich mit dem gebuchten Stand
(nur festgeschriebene Buchungen, Zahlungsdatum <= Stichtag).
- Gleich -> „abgestimmt bis …“; ungleich -> Differenz + Liste der Buchungen seit dem letzten Abgleich zum Durchsehen
  (dazu Entwuerfe bis zum Stichtag: die erklaeren eine Differenz oft).
- Bank + PayPal: der Auszug ist Pflicht (Beleg, Belegart „Kontoauszug“). Bargeld (Handkasse): gezaehlter Bestand,
  ein Beleg (Zaehlprotokoll) ist freiwillig (Robby, 05.12.2026).
- Ein Abgleich wird nie geaendert oder geloescht (Trigger). Ob er noch GILT, wird immer neu gerechnet:
  * eine spaeter erfasste Buchung mit Zahlungsdatum vor dem Stichtag aendert den gebuchten Stand -> „passt nicht mehr“;
  * auch wenn der Endbetrag gleich bleibt (saldoneutral, z. B. +50/−50), gilt er nicht mehr: der Abgleich hat genau
    die Buchungen bis kette_bis bestaetigt, neue Bewegungen davor sind nicht durch den Auszug belegt (Auflage
    05.12.2026). Einzige Ausnahme: eine reine Berichtigung (Storno + berichtigte Buchung, gleiches Konto, Betrag,
    Datum, gemeinsam festgeschrieben) -- sie bewegt das Konto nachweislich nicht.
- Ein stimmender Endbetrag beweist nicht jede Einzelbuchung (Auflage 05.12.2026 abends): ein nachweislich
  fehlerhafter Abgleich kann dokumentiert FUER UNGUELTIG ERKLAERT werden (ungueltig_erklaeren, Grund Pflicht, Nachweis
  freiwillig). Der Abgleich bleibt unveraendert, die Erklaerung ist eine eigene unveraenderbare Zeile
  (fin_abgleich_widerruf). Gehoert der Stichtag zu einem abgeschlossenen Jahr, muss die Jahreszahl bestaetigt werden;
  der Abschluss bleibt eingefroren und zeigt den Widerruf sichtbar an (nichts aendert sich unbemerkt).
- Eine durch einen gueltigen Abgleich bestaetigte Zahlung kann nicht „nur storniert“ werden (bestaetigt_durch,
  buchhaltung._bestaetigung_pruefen).
- Ist der Kontostand unvollstaendig (Fremdwaehrung ohne EUR-Betrag, B2-Auflage), wird kein Abgleich angenommen:
  eine Uebereinstimmung waere nur scheinbar.
- „Steht an“, wenn ein Konto mit Buchungen oder Bestand laenger als 45 Tage nicht abgestimmt ist. Der
  Jahresabschluss verlangt JEDES Projektkonto abgestimmt zum 31.12., auch ein unbenutztes (Auflage 05.12.2026:
  sonst bliebe ein nie gebuchter Eingang unbemerkt) -- omn/jahresabschluss.py.
"""
from datetime import date

from omn import buchhaltung as B
from omn.extensions import db
from omn.models import Beleg, Buchung, FinAbgleich, FinAbgleichWiderruf, FinKonto

GRUND_MIN = 10

TAGE_HINWEIS = 45
BELEGART = {'bank': 'kontoauszug', 'paypal': 'kontoauszug', 'bar': 'sonstiges'}


class _Staende:
    """Kontostaende je Stichtag einmal rechnen (eine Seite fragt oft mehrfach denselben Tag)."""

    def __init__(self, rt):
        self.rt = rt
        self._je_tag = {}
        self._unbewertet = {}

    def stand(self, konto_id, stichtag):
        if stichtag not in self._je_tag:
            self._je_tag[stichtag] = B.kontostaende(self.rt, stichtag)
        return self._je_tag[stichtag].get(konto_id, 0)

    def unbewertet(self, konto_id, stichtag):
        if stichtag not in self._unbewertet:
            self._unbewertet[stichtag] = B.unbewertet_je_konto(self.rt, stichtag)
        return self._unbewertet[stichtag].get(konto_id, [])


def konten(rt):
    """Projektkonten, die abgeglichen werden (aktive + inaktive mit Buchungen oder Abgleichen)."""
    erg = []
    for k in B.konten(rt, nur_aktiv=False, projekt=True):
        if k.aktiv or _erste_buchung(rt, k.id) is not None or FinAbgleich.query.filter_by(konto_id=k.id).first():
            erg.append(k)
    return erg


def _beruehrt(b, konto_id, cache):
    return sum(d for k, d in B.wirkung(b, cache) if k == konto_id)


def _erste_buchung(rt, konto_id):
    """Zahlungsdatum der ersten festgeschriebenen Buchung, die das Konto bewegt (oder None)."""
    for b in Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                  db.or_(Buchung.konto_id == konto_id, Buchung.gegenkonto_id == konto_id))\
            .order_by(Buchung.zahlungsdatum):
        return b.zahlungsdatum
    return None


def nachtraegliche(a, cache=None):
    """Buchungen, die NACH dem Abgleich festgeschrieben wurden (kette_nr > kette_bis), ein Zahlungsdatum bis zum
    Stichtag haben und das Konto bewegen -- ohne reine Berichtigungen (Storno + berichtigte Buchung desselben
    Originals, gemeinsam festgeschrieben, gleiches Datum, zusammen ohne Wirkung auf dieses Konto)."""
    q = Buchung.query.filter(Buchung.rechtstraeger_id == a.rechtstraeger_id, Buchung.status == 'fest',
                             Buchung.kette_nr > a.kette_bis, Buchung.zahlungsdatum <= a.stichtag)
    spaeter = q.order_by(Buchung.kette_nr).all()
    if not spaeter:
        return []
    from omn.models import Rechtstraeger
    cache = cache or B._cache(db.session.get(Rechtstraeger, a.rechtstraeger_id))
    beruehrt = [(b, _beruehrt(b, a.konto_id, cache)) for b in spaeter]
    beruehrt = [(b, d) for b, d in beruehrt if d]
    gruppen = {}
    for b, d in beruehrt:
        schluessel = b.bezug_id if b.vorgang == 'storno' else b.ersetzt_id
        if schluessel is not None:
            gruppen.setdefault(schluessel, []).append((b, d))
    neutral = set()
    for teile in gruppen.values():
        arten = sorted('storno' if b.vorgang == 'storno' else 'berichtigung' for b, _ in teile)
        if (arten == ['berichtigung', 'storno'] and sum(d for _, d in teile) == 0
                and len({b.zahlungsdatum for b, _ in teile}) == 1
                and len({b.festgeschrieben_am for b, _ in teile}) == 1):
            neutral |= {b.id for b, _ in teile}
    return [b for b, _ in beruehrt if b.id not in neutral]


def gueltig(a, staende=None, cache=None):
    """Gilt der Abgleich noch? Abgestimmt UND gebuchter Stand zum Stichtag unveraendert gleich dem Auszug UND der
    Kontostand vollstaendig bewertet UND keine nachtraeglich festgeschriebene Bewegung bis zum Stichtag."""
    if a.ergebnis != 'abgestimmt' or widerruf(a) is not None:
        return False
    from omn.models import Rechtstraeger
    staende = staende or _Staende(db.session.get(Rechtstraeger, a.rechtstraeger_id))
    return (staende.stand(a.konto_id, a.stichtag) == a.stand_auszug_cent
            and not staende.unbewertet(a.konto_id, a.stichtag)
            and not nachtraegliche(a, cache))


def ungueltig_grund(a, staende=None):
    """Warum ein abgestimmter Abgleich nicht mehr gilt (Text) oder None."""
    if a.ergebnis != 'abgestimmt':
        return None
    w = widerruf(a)
    if w is not None:
        return f'für ungültig erklärt am {_datum(w.erfasst_am)} von {w.erfasst_von or "?"}: „{w.grund}“'
    from omn.models import Rechtstraeger
    staende = staende or _Staende(db.session.get(Rechtstraeger, a.rechtstraeger_id))
    jetzt_stand = staende.stand(a.konto_id, a.stichtag)
    if jetzt_stand != a.stand_auszug_cent:
        return f'gebuchter Stand jetzt {B.euro(jetzt_stand)} statt {B.euro(a.stand_auszug_cent)}'
    if staende.unbewertet(a.konto_id, a.stichtag):
        return 'Kontostand unvollständig (Fremdwährung ohne EUR-Betrag)'
    spaet = nachtraegliche(a)
    if spaet:
        return ('nachträglich gebucht (Endbetrag gleich, aber neue Bewegungen bis zum Stichtag): '
                + ', '.join(B.nummer(b) for b in spaet[:5]))
    return None


def widerruf(a):
    """Die Ungueltigerklaerung des Abgleichs a oder None."""
    return FinAbgleichWiderruf.query.filter_by(abgleich_id=a.id).first()


def _datum(zeitpunkt):
    from omn import zahlungseingang as Z
    return Z.berlin_zeit(zeitpunkt)[:10]


def ungueltig_erklaeren(rt, a, grund, von, datei=None, jahr_bestaetigt=None):
    """Dokumentierte Ungueltigerklaerung (Auflage 05.12.2026 abends). Kein Commit, wirft BuchungsFehler.
    Unter der Rechtstraeger-Sperre (wie Festschreiben, Abgleich, Abschluss): alle Pruefungen nach der Sperre."""
    grund = ' '.join((grund or '').split())[:500]
    if len(grund) < GRUND_MIN:
        raise B.BuchungsFehler('Bitte konkret begründen, was an diesem Abgleich falsch war (mindestens '
                               f'{GRUND_MIN} Zeichen) – die Begründung steht dauerhaft im Verlauf.')
    rt = B._sperren(rt)
    if a.rechtstraeger_id != rt.id:
        raise B.BuchungsFehler('Abgleich gehört zu einem anderen Rechtsträger.')
    if a.ergebnis != 'abgestimmt':
        raise B.BuchungsFehler('Nur ein abgestimmter Abgleich kann für ungültig erklärt werden – ein Abgleich mit '
                               'Differenz bestätigt ohnehin nichts.')
    if widerruf(a) is not None:
        raise B.BuchungsFehler('Dieser Abgleich ist bereits für ungültig erklärt.')
    abgeschlossen = not B.jahr_offen(rt, a.stichtag.year)
    if abgeschlossen and str(jahr_bestaetigt or '').strip() != str(a.stichtag.year):
        raise B.BuchungsFehler(f'Der Abgleich gehört zum abgeschlossenen Jahr {a.stichtag.year}. Zur Bestätigung bitte '
                               f'„{a.stichtag.year}“ eintippen. Der Abschluss {a.stichtag.year} bleibt unverändert; '
                               'Abweichungen werden im laufenden Jahr korrigiert.')
    beleg = None
    if datei is not None and datei.filename:
        beleg = B.beleg_speichern(None, datei, 'sonstiges', von, abgleich=a)
        db.session.flush()
    w =FinAbgleichWiderruf(rechtstraeger_id=rt.id, abgleich_id=a.id, grund=grund, beleg_id=beleg.id if beleg else None,
                            abschluss_jahr=a.stichtag.year if abgeschlossen else None, erfasst_am=B.jetzt(),
                            erfasst_von=von)
    db.session.add(w)
    db.session.flush()
    return w


def widerrufen_nach_abschluss(rt):
    """Ungueltigerklaerungen von Abgleichen eines abgeschlossenen Jahres, fuer die das Konto noch keinen spaeteren
    (oder gleichzeitigen) gueltigen Abgleich hat -> „Steht an“."""
    erg = []
    staende = None
    for w in FinAbgleichWiderruf.query.filter(FinAbgleichWiderruf.rechtstraeger_id == rt.id,
                                              FinAbgleichWiderruf.abschluss_jahr.isnot(None)):
        a = db.session.get(FinAbgleich, w.abgleich_id)
        staende = staende or _Staende(rt)
        if not any(gueltig(x, staende) for x in FinAbgleich.query.filter(
                FinAbgleich.konto_id == a.konto_id, FinAbgleich.stichtag >= a.stichtag,
                FinAbgleich.ergebnis == 'abgestimmt', FinAbgleich.id != a.id)):
            erg.append((a, w))
    return erg


def bestaetigt_durch(b):
    """Gueltige, abgestimmte Abgleiche, die die Kontobewegung der festgeschriebenen Buchung b umfassen (Stichtag
    >= Zahlungsdatum, b in kette_bis enthalten). Leer = nicht durch einen Auszug bestaetigt."""
    if b.status != 'fest' or b.zahlungsdatum is None:
        return []
    erg = []
    from omn.models import Rechtstraeger
    rt = db.session.get(Rechtstraeger, b.rechtstraeger_id)
    staende = _Staende(rt)
    for konto_id in B.projekt_wirkung(b):
        for a in FinAbgleich.query.filter(FinAbgleich.konto_id == konto_id, FinAbgleich.ergebnis == 'abgestimmt',
                                          FinAbgleich.stichtag >= b.zahlungsdatum,
                                          FinAbgleich.kette_bis >= b.kette_nr)\
                .order_by(FinAbgleich.stichtag, FinAbgleich.id):
            if gueltig(a, staende):
                erg.append(a)
                break
    return erg


def abgleiche(konto_id):
    return FinAbgleich.query.filter_by(konto_id=konto_id).order_by(FinAbgleich.stichtag.desc(),
                                                                   FinAbgleich.id.desc()).all()


def abgestimmt_zum(rt, konto_id, stichtag, staende=None):
    """Gueltiger, abgestimmter Abgleich genau zu diesem Stichtag (neuester zuerst) oder None."""
    staende = staende or _Staende(rt)
    for a in FinAbgleich.query.filter_by(rechtstraeger_id=rt.id, konto_id=konto_id, stichtag=stichtag,
                                         ergebnis='abgestimmt').order_by(FinAbgleich.id.desc()):
        if gueltig(a, staende):
            return a
    return None


def stand(rt, heute=None):
    """Je Konto: {konto, saldo, letzter, abgestimmt_bis, abgestimmt, passt_nicht_mehr, tage, faellig, erste}.
    abgestimmt_bis = juengster Stichtag mit gueltigem Abgleich; passt_nicht_mehr = juengster abgestimmter Abgleich,
    der inzwischen nicht mehr gilt (nachtraegliche Buchung)."""
    heute = heute or B.heute()
    staende = _Staende(rt)
    saldo = B.kontostaende(rt)
    erg = []
    for k in konten(rt):
        alle = abgleiche(k.id)
        abgestimmt = next((a for a in alle if gueltig(a, staende)), None)
        juengster_ok = next((a for a in alle if a.ergebnis == 'abgestimmt'), None)
        passt_nicht = juengster_ok if juengster_ok is not None and juengster_ok is not abgestimmt and (
            abgestimmt is None or juengster_ok.stichtag >= abgestimmt.stichtag) else None
        erste = _erste_buchung(rt, k.id)
        bezug = abgestimmt.stichtag if abgestimmt else erste
        if bezug is None and saldo.get(k.id, 0):
            bezug = date(rt.aktiv_ab.year, 1, 1)
        tage = (heute - bezug).days if bezug else None
        erg.append({'konto': k, 'saldo': saldo.get(k.id, 0), 'letzter': alle[0] if alle else None,
                    'abgestimmt': abgestimmt, 'abgestimmt_bis': abgestimmt.stichtag if abgestimmt else None,
                    'passt_nicht_mehr': passt_nicht, 'tage': tage, 'erste': erste,
                    'grund': ungueltig_grund(passt_nicht, staende) if passt_nicht is not None else None,
                    'faellig': tage is not None and tage > TAGE_HINWEIS,
                    'unbewertet': [B.unbewertet_text(e) for e in staende.unbewertet(k.id, heute)]})
    return erg


def buchungen_seit(rt, konto_id, nach, bis):
    """[(buchung, delta_cent)] die das Konto bewegen, Zahlungsdatum in (nach, bis] -- zum Durchsehen bei Differenz."""
    cache = B._cache(rt)
    q = Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest', Buchung.zahlungsdatum <= bis)
    if nach is not None:
        q = q.filter(Buchung.zahlungsdatum > nach)
    erg = []
    for b in q.order_by(Buchung.zahlungsdatum, Buchung.kette_nr):
        delta = _beruehrt(b, konto_id, cache)
        if delta:
            erg.append((b, delta))
    return erg


def entwuerfe_bis(rt, konto_id, bis):
    """Entwuerfe dieses Kontos mit Zahlungsdatum bis zum Stichtag -- zaehlen nicht, erklaeren aber oft eine Differenz."""
    return (Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'entwurf',
                                 Buchung.zahlungsdatum.isnot(None), Buchung.zahlungsdatum <= bis,
                                 db.or_(Buchung.konto_id == konto_id, Buchung.gegenkonto_id == konto_id))
            .order_by(Buchung.zahlungsdatum).all())


def vorheriger_abgestimmter(rt, a):
    """Letzter gueltig abgestimmter Abgleich desselben Kontos VOR dem Stichtag von a (Startpunkt der Liste)."""
    staende = _Staende(rt)
    for x in FinAbgleich.query.filter(FinAbgleich.konto_id == a.konto_id, FinAbgleich.stichtag < a.stichtag,
                                      FinAbgleich.ergebnis == 'abgestimmt')\
            .order_by(FinAbgleich.stichtag.desc(), FinAbgleich.id.desc()):
        if gueltig(x, staende):
            return x
    return None


def speichern(rt, konto_id, stichtag, stand_cent, datei, von, bemerkung=''):
    """Neuen Abgleich anlegen (+ Beleg). Kein Commit. Wirft BuchungsFehler. Unter der Rechtstraeger-Sperre (wie
    jedes Festschreiben): gebuchter Stand und kette_bis passen dann sicher zusammen."""
    konto = db.session.get(FinKonto, konto_id) if konto_id else None
    if konto is None or konto.rechtstraeger_id != rt.id or konto.art not in BELEGART:
        raise B.BuchungsFehler('Bitte ein Projektkonto wählen (Bank, PayPal oder Bargeld).')
    if stichtag is None:
        raise B.BuchungsFehler('Bitte den Stichtag angeben.')
    if stichtag > B.heute():
        raise B.BuchungsFehler('Der Stichtag liegt in der Zukunft.')
    if stichtag < date(rt.aktiv_ab.year, 1, 1):
        raise B.BuchungsFehler(f'Vor {rt.aktiv_ab.year} gibt es nichts abzugleichen.')
    if stand_cent is None:
        raise B.BuchungsFehler('Bitte den Stand laut Auszug angeben.' if konto.art != 'bar'
                               else 'Bitte den gezählten Bestand angeben.')
    hat_datei = datei is not None and bool(datei.filename)
    if konto.art != 'bar' and not hat_datei:
        raise B.BuchungsFehler(f'Bitte den Auszug von {konto.name} zum Stichtag als Beleg hochladen.')
    unbewertet = B.unbewertet_je_konto(rt, stichtag).get(konto.id)
    if unbewertet:
        raise B.BuchungsFehler(f'Kontostand {konto.name} ist unvollständig – {B.unbewertet_text(unbewertet[0])}. '
                               'Bitte zuerst unter „Zahlungseingänge“ den gutgeschriebenen EUR-Betrag eintragen; sonst '
                               'wäre eine Übereinstimmung nur scheinbar.')
    rt = B._sperren(rt)
    gebucht = B.kontostaende(rt, stichtag).get(konto.id, 0)
    kette_bis = (db.session.query(db.func.max(Buchung.kette_nr))
                 .filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest').scalar() or 0)
    a = FinAbgleich(kette_bis=kette_bis, rechtstraeger_id=rt.id, konto_id=konto.id, stichtag=stichtag,
                    stand_auszug_cent=stand_cent,
                    stand_gebucht_cent=gebucht, ergebnis='abgestimmt' if gebucht == stand_cent else 'differenz',
                    art='zaehlung' if konto.art == 'bar' else 'auszug', bemerkung=(bemerkung or '').strip()[:300] or None,
                    erfasst_am=B.jetzt(), erfasst_von=von)
    db.session.add(a)
    db.session.flush()
    if hat_datei:
        B.beleg_speichern(None, datei, BELEGART[konto.art], von, abgleich=a)
    return a


def belege(a):
    """Auszug/Zaehlzettel des Abgleichs (ohne den Nachweis einer Ungueltigerklaerung)."""
    w = widerruf(a)
    return [x for x in Beleg.query.filter_by(abgleich_id=a.id).order_by(Beleg.id)
            if w is None or x.id != w.beleg_id]


def stand_lesen(roh):
    """Wie betrag_lesen, aber 0 und negative Staende sind erlaubt (Konto im Minus, leere Kasse)."""
    roh = (roh or '').strip().replace(' ', '').replace('€', '')
    if not roh:
        return None
    minus = roh.startswith(('-', '−'))
    roh = roh.lstrip('-−')
    if roh.strip('0').strip(',.').strip('0') == '':
        return 0
    cent = B.betrag_lesen(roh)
    return -cent if minus else cent


def steht_an(rt):
    """Hinweise fuer „Steht an“: Konten laenger als 45 Tage nicht abgestimmt, Abgleiche, die nicht mehr passen."""
    erg = []
    zeilen = stand(rt)
    for z in zeilen:
        k = z['konto']
        if z['passt_nicht_mehr'] is not None:
            was = ('ist für ungültig erklärt' if widerruf(z['passt_nicht_mehr']) is not None else 'passt nicht mehr')
            erg.append(('⚖️', f'Abgleich {k.name} zum {z["passt_nicht_mehr"].stichtag.strftime("%d.%m.%Y")} {was}',
                        f'{z["grund"]} – bitte neu abgleichen', 'abgleich'))
        elif z['faellig']:
            seit = (f'zuletzt abgestimmt zum {z["abgestimmt_bis"].strftime("%d.%m.%Y")}' if z['abgestimmt_bis']
                    else 'noch nie abgestimmt')
            erg.append(('⚖️', f'{k.name}: Abgleich mit dem Auszug fällig' if k.art != 'bar'
                        else f'{k.name}: Kasse zählen und abgleichen', f'{seit} ({z["tage"]} Tage)', 'abgleich'))
    gezeigt = {z['passt_nicht_mehr'].id for z in zeilen if z['passt_nicht_mehr'] is not None}
    for a, w in widerrufen_nach_abschluss(rt):
        if a.id in gezeigt:
            continue
        konto = db.session.get(FinKonto, a.konto_id)
        erg.append(('⚖️', f'Abgleich {konto.name} zum {a.stichtag.strftime("%d.%m.%Y")} nach dem Abschluss '
                    f'{w.abschluss_jahr} für ungültig erklärt',
                    f'Abschluss {w.abschluss_jahr} bleibt unverändert – {konto.name} neu abgleichen, Abweichungen im '
                    'laufenden Jahr korrigieren', 'abgleich'))
    return erg
