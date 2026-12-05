"""buchhaltung.py -- Finanzverwaltung, Stufe B1 (03.12.2026). Oberflaeche: omn/admin/buchhaltung.py.

Spezifikation: Kontrollzentrum 03_Website_Backend/Buchhaltung/Spezifikation_Sporist_Buchhaltung_2026-12-03.md
(Teil B + V2). Kurzfassung:
- Betraege in Cent (int), immer positiv; was eine Buchung bewirkt, ergibt sich aus dem Vorgang (wirkung, beitrag).
- Entwurf -> festschreiben (Nummer B-JJJJ-NNNN lueckenlos je Rechtstraeger + Jahr des Zahlungsdatums, Kette mit
  Pruefsumme) -> unveraenderbar (Trigger, omn/buchhaltung_schutz.py). Korrektur = Storno + berichtigte Buchung
  in EINER Transaktion (V2.15 Nr. 6).
- Alle Auswertungen rechnen NUR festgeschriebene Buchungen (V2.2); Storno hebt die Wirkung der Ursprungsbuchung
  auf und traegt deren Datum -- ist das Jahr abgeschlossen (Stufe B3, omn/jahresabschluss.py), wird im laufenden
  Jahr korrigiert (B7). Keine Buchung mit Zahlungsdatum in einem abgeschlossenen Jahr (pruefen, nach der Sperre).
- Keine Steuerberatung: Begriffe sind Alltagssprache, Fristen/Grenzen sind Einstellungen.
"""
import hashlib
import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import or_

from omn import einstellungen as E
from omn.extensions import db
from omn.models import (Beleg, Buchung, ErstattungZuordnung, FinBereich, FinKategorie, FinKategorieVersion, FinKonto,
                        Rechtstraeger)

SPRACHEN = ('de', 'en', 'nl', 'fr', 'es')

VORGAENGE = {
    # schluessel: (Titel, Erklaerung, Symbol)
    'einnahme': ('Geld eingenommen', 'Beitrag, Zuwendung, Fördermittel – kommt aufs Projektkonto', '💚'),
    'ausgabe': ('Ausgabe vom Projektkonto', 'Rechnung mit Projektgeld bezahlt (Bank, PayPal, bar)', '🧾'),
    'privat': ('Privat bezahlt', 'Du hast etwas fürs Projekt aus eigener Tasche bezahlt – auch nachträglich', '💜'),
    'einlage': ('Private Einlage', 'Du zahlst eigenes Geld aufs Projektkonto ein', '➕'),
    'erstattung': ('Erstattung an mich', 'Das Projekt zahlt dir Vorgestrecktes zurück', '🔁'),
    'umbuchung': ('Umbuchung', 'Geld zwischen Bank, PayPal und Bargeld verschieben', '🔄'),
    'rueckerstattung': ('Rückerstattung', 'Geld ging zurück – an einen Zahler oder von einem Lieferanten', '↩️'),
}
VORGANG_KURZ = {'einnahme': 'Einnahme', 'ausgabe': 'Ausgabe', 'privat': 'Privat bezahlt', 'einlage': 'Private Einlage',
                'erstattung': 'Erstattung an mich', 'umbuchung': 'Umbuchung', 'rueckerstattung': 'Rückerstattung',
                'storno': 'Storno', 'ungeklaert': 'Ungeklärter Eingang', 'klaerung': 'Klärung'}
# Stufe B2 (V2.4): nur automatisch bzw. ueber „Klären“, nicht ueber „Neue Buchung“.
# ungeklaert = Geld ist auf dem Konto, zaehlt aber weder als Projektmittel noch als Umsatz;
# klaerung   = ordnet (einen Teil) davon einer Einnahme-Kategorie zu (keine Kontobewegung).
SONDER_VORGAENGE = ('storno', 'ungeklaert', 'klaerung')

KONTO_ARTEN = (('bank', 'Bank'), ('paypal', 'PayPal'), ('bar', 'Bargeld'), ('privat', 'Privat'))
FINANZIERUNGSARTEN = (('sporist', 'Sporist-Beiträge'), ('zuwendung', 'Freiwillige Zuwendungen'),
                      ('foerdermittel', 'Fördermittel'), ('sonstiges', 'Sonstige Einnahmen'))
BELEGARTEN = (('eingangsrechnung', 'Eingangsrechnung'), ('ausgangsrechnung', 'Ausgangsrechnung'),
              ('quittung', 'Quittung / Kassenbon'), ('kontoauszug', 'Kontoauszug'),
              ('vertrag', 'Vertrag / Vereinbarung'), ('abschluss', 'Jahresabschluss / Export'),
              ('sonstiges', 'Sonstiges'))
BELEG_ENDUNGEN = {'pdf': 'application/pdf', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png',
                  'webp': 'image/webp', 'heic': 'image/heic'}
BELEG_MAX = 20 * 1024 * 1024
ENTWURF_MAHNEN_TAGE = 10
NACHTRAEGLICH_TAGE = 30


class BuchungsFehler(ValueError):
    """Lesbarer Fehler fuer die Oberflaeche."""


# --------------------------------------------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------------------------------------------

def jetzt():
    return datetime.now(timezone.utc).replace(microsecond=0)


def heute():
    from omn.sporist import heute_berlin
    return heute_berlin()


def euro(cent, vorzeichen=False):
    """12345 -> '123,45 €' (deutsche Schreibweise)."""
    if cent is None:
        return '–'
    zeichen = '−' if cent < 0 else ('+' if vorzeichen and cent > 0 else '')
    ganz, rest = divmod(abs(int(cent)), 100)
    return f'{zeichen}{ganz:,}'.replace(',', '.') + f',{rest:02d} €'


def betrag_lesen(roh):
    """'1.234,56' / '1234.56' / '84' -> Cent (int > 0). Wirft BuchungsFehler."""
    roh = (roh or '').strip().replace('€', '').replace(' ', '')
    if not roh:
        raise BuchungsFehler('Bitte einen Betrag angeben.')
    if ',' in roh:
        roh = roh.replace('.', '').replace(',', '.')
    if not re.fullmatch(r'\d{1,9}(\.\d{1,2})?', roh):
        raise BuchungsFehler(f'Betrag „{roh}“ nicht lesbar (Beispiel: 184,90).')
    euro_teil, _, cent_teil = roh.partition('.')
    cent = int(euro_teil) * 100 + int((cent_teil + '00')[:2])
    if cent <= 0:
        raise BuchungsFehler('Der Betrag muss größer als 0 sein.')
    return cent


def datum_lesen(roh, pflicht=True, was='Datum'):
    roh = (roh or '').strip()
    if not roh:
        if pflicht:
            raise BuchungsFehler(f'Bitte {was} angeben.')
        return None
    for fmt in ('%Y-%m-%d', '%d.%m.%Y'):
        try:
            return datetime.strptime(roh, fmt).date()
        except ValueError:
            pass
    raise BuchungsFehler(f'{was} „{roh}“ nicht lesbar.')


def nummer(b):
    return f'B-{b.jahr}-{b.nr:04d}' if b.status == 'fest' and b.nr else '–'


def kategorie_name(kat_oder_version, sprache='de'):
    if kat_oder_version is None:
        return '–'
    version = kat_oder_version
    if isinstance(kat_oder_version, FinKategorie):
        version = aktuelle_version(kat_oder_version)
    namen = json.loads(version.namen)
    return namen.get(sprache) or namen.get('de') or '?'


def aktuelle_version(kat):
    return FinKategorieVersion.query.filter_by(kategorie_id=kat.id, version=kat.version).one()


# --------------------------------------------------------------------------------------------------------------
# Grunddaten (beim ersten Aufruf der Finanzverwaltung angelegt; idempotent)
# --------------------------------------------------------------------------------------------------------------

RECHTSTRAEGER_START = ('Robert Jank – Projekt OpenMycoNet (privat)', 'rj-privat')
KONTEN_START = (('Bank', 'bank', 'Girokonto'), ('PayPal', 'paypal', 'nach Gebühren'), ('Bargeld', 'bar', 'Handkasse'),
                ('Privat', 'privat', 'deine eigene Tasche – kein Projektkonto'))
KATEGORIEN_START = (
    # schluessel, art, namen (de, en, nl, fr, es), finanzierungsart, umsatz, balken
    ('sporist', 'einnahme', ('Sporist-Beiträge', 'Sporist contributions', 'Sporist-bijdragen', 'Contributions Sporist',
                             'Contribuciones Sporist'), 'sporist', True, False),
    ('zuwendung', 'einnahme', ('Freiwillige Zuwendungen', 'Voluntary contributions', 'Vrijwillige bijdragen',
                               'Contributions volontaires', 'Aportaciones voluntarias'), 'zuwendung', False, True),
    ('foerdermittel', 'einnahme', ('Fördermittel', 'Grants', 'Subsidies', 'Subventions', 'Subvenciones'),
     'foerdermittel', False, False),
    ('sonstige_einnahmen', 'einnahme', ('Sonstige Einnahmen', 'Other income', 'Overige inkomsten', 'Autres recettes',
                                        'Otros ingresos'), 'sonstiges', False, False),
    ('bauteile', 'ausgabe', ('Bauteile & Hardware', 'Components & hardware', 'Onderdelen & hardware',
                             'Composants et matériel', 'Componentes y hardware'), None, False, False),
    ('platinen', 'ausgabe', ('Platinenfertigung', 'PCB manufacturing', 'Printplaatproductie',
                             'Fabrication de circuits imprimés', 'Fabricación de placas de circuito'), None, False, False),
    ('labor', 'ausgabe', ('Labor & Material', 'Lab & materials', 'Lab & materiaal', 'Laboratoire et matériel',
                          'Laboratorio y material'), None, False, False),
    ('server', 'ausgabe', ('Server, Domain & Hosting', 'Server, domain & hosting', 'Server, domein & hosting',
                           'Serveur, domaine et hébergement', 'Servidor, dominio y alojamiento'), None, False, False),
    ('software', 'ausgabe', ('Software & Dienste', 'Software & services', 'Software & diensten', 'Logiciels et services',
                             'Software y servicios'), None, False, False),
    ('versand', 'ausgabe', ('Versand & Porto', 'Shipping & postage', 'Verzending & porto',
                            'Expédition et affranchissement', 'Envío y franqueo'), None, False, False),
    ('gebuehren', 'ausgabe', ('Zahlungs- und Bankgebühren', 'Payment & bank fees', 'Betalings- en bankkosten',
                              'Frais bancaires et de paiement', 'Comisiones bancarias y de pago'), None, False, False),
    ('reisen', 'ausgabe', ('Reisen', 'Travel', 'Reizen', 'Déplacements', 'Viajes'), None, False, False),
    ('literatur', 'ausgabe', ('Fachliteratur & Gebühren', 'Literature & fees', 'Vakliteratuur & kosten',
                              'Littérature spécialisée et frais', 'Literatura especializada y tasas'), None, False, False),
    ('sonstiges', 'ausgabe', ('Sonstiges', 'Other', 'Overig', 'Divers', 'Otros'), None, False, False),
)
BEREICHE_START = ('Hardware BioComm', 'Firmware', 'Plattform/Website', 'Auswertung/Forschung', 'Feldversuche',
                  'Öffentlichkeitsarbeit', 'Verwaltung')


def grunddaten_sicherstellen(von='system'):
    """Legt Rechtstraeger, Konten, Kategorien und Bereiche an, falls noch keiner existiert. Liefert True, wenn
    angelegt wurde (Aufrufer committet + protokolliert)."""
    if Rechtstraeger.query.first() is not None:
        return False
    rt = Rechtstraeger(name=RECHTSTRAEGER_START[0], kurz=RECHTSTRAEGER_START[1], aktiv_ab=date(2025, 1, 1))
    db.session.add(rt)
    db.session.flush()
    for i, (name, art, hinweis) in enumerate(KONTEN_START):
        db.session.add(FinKonto(rechtstraeger_id=rt.id, name=name, art=art, hinweis=hinweis, sort=i))
    for i, (schluessel, art, namen, finart, umsatz, balken) in enumerate(KATEGORIEN_START):
        kat = FinKategorie(schluessel=schluessel, art=art, version=1, sort=i)
        db.session.add(kat)
        db.session.flush()
        db.session.add(FinKategorieVersion(kategorie_id=kat.id, version=1, namen=json.dumps(dict(zip(SPRACHEN, namen, strict=True)),
                                           ensure_ascii=False), finanzierungsart=finart, umsatz=umsatz, balken=balken,
                                           von=von))
    for i, name in enumerate(BEREICHE_START):
        db.session.add(FinBereich(name=name, sort=i))
    db.session.flush()
    return True


def rechtstraeger():
    """Der aktive Rechtstraeger (B1: genau einer)."""
    return Rechtstraeger.query.order_by(Rechtstraeger.id).first()


def konten(rt, nur_aktiv=True, projekt=None):
    q = FinKonto.query.filter_by(rechtstraeger_id=rt.id)
    if nur_aktiv:
        q = q.filter_by(aktiv=True)
    if projekt is True:
        q = q.filter(FinKonto.art != 'privat')
    elif projekt is False:
        q = q.filter_by(art='privat')
    return q.order_by(FinKonto.sort, FinKonto.id).all()


def privatkonto(rt):
    k = FinKonto.query.filter_by(rechtstraeger_id=rt.id, art='privat').order_by(FinKonto.id).first()
    if k is None:
        raise BuchungsFehler('Es gibt kein Konto „Privat“.')
    return k


def kategorien(art=None, nur_aktiv=True):
    q = FinKategorie.query
    if art:
        q = q.filter_by(art=art)
    if nur_aktiv:
        q = q.filter_by(aktiv=True)
    return q.order_by(FinKategorie.art.desc(), FinKategorie.sort, FinKategorie.id).all()


def bereiche(nur_aktiv=True):
    q = FinBereich.query
    if nur_aktiv:
        q = q.filter_by(aktiv=True)
    return q.order_by(FinBereich.sort, FinBereich.id).all()


# --------------------------------------------------------------------------------------------------------------
# Wirkung einer Buchung
# --------------------------------------------------------------------------------------------------------------

def _original(b, cache=None):
    if b.bezug_id is None:
        return None
    if cache is not None and b.bezug_id in cache:
        return cache[b.bezug_id]
    return db.session.get(Buchung, b.bezug_id)


def wirkung(b, cache=None):
    """[(konto_id, delta_cent)] -- Veraenderung der Kontostaende (inkl. Konto „Privat“)."""
    n = b.betrag_cent
    v = b.vorgang
    if v in ('einnahme', 'ungeklaert'):
        return [(b.konto_id, n)]
    if v == 'klaerung':
        return []
    if v in ('ausgabe', 'privat'):
        return [(b.konto_id, -n)]
    if v == 'einlage':
        return [(b.gegenkonto_id, -n), (b.konto_id, n)]
    if v in ('erstattung', 'umbuchung'):
        return [(b.konto_id, -n), (b.gegenkonto_id, n)]
    if v == 'rueckerstattung':
        o = _original(b, cache)
        return [(b.konto_id, -n if o is not None and o.vorgang in GELD_HEREIN else n)]
    if v == 'storno':
        o = _original(b, cache)
        return [(k, -d) for k, d in wirkung(o, cache)] if o is not None else []
    return []


GELD_HEREIN = ('einnahme', 'ungeklaert', 'klaerung')   # Rueckerstattung darauf = Geld geht hinaus


def vorzeichen(b):
    """'+', '−' oder '' fuer die Anzeige: Wirkung auf die Projektkonten (Rueckerstattung je nach Ursprung)."""
    v = b.vorgang
    if v in ('einnahme', 'einlage', 'ungeklaert'):
        return '+'
    if v in ('ausgabe', 'erstattung'):
        return '−'
    if v == 'rueckerstattung':
        o = _original(b)
        return '−' if o is not None and o.vorgang in GELD_HEREIN else '+'
    return ''


@dataclass
class Beitrag:
    """Was eine Buchung zur Gegenueberstellung (B9) beitraegt, in Cent."""
    einnahmen: dict = field(default_factory=lambda: defaultdict(int))   # kategorie_id -> cent (B)
    ausgaben: dict = field(default_factory=lambda: defaultdict(int))    # kategorie_id -> cent (D)
    einlagen: int = 0                                                    # C1
    eigenleistung: int = 0                                               # C2
    auslagen_neu: int = 0                                                # neue offene Erstattungen
    erstattet: int = 0                                                   # gezahlte Erstattungen
    ungeklaert: int = 0                                                  # Veraenderung ungeklaerter Eingaenge (V2.4)

    def addieren(self, anderer, faktor=1):
        for k, w in anderer.einnahmen.items():
            self.einnahmen[k] += faktor * w
        for k, w in anderer.ausgaben.items():
            self.ausgaben[k] += faktor * w
        self.einlagen += faktor * anderer.einlagen
        self.eigenleistung += faktor * anderer.eigenleistung
        self.auslagen_neu += faktor * anderer.auslagen_neu
        self.erstattet += faktor * anderer.erstattet
        self.ungeklaert += faktor * anderer.ungeklaert


def beitrag(b, cache=None):
    erg = Beitrag()
    n, v = b.betrag_cent, b.vorgang
    if v == 'einnahme':
        erg.einnahmen[b.kategorie_id] += n
    elif v == 'ausgabe':
        erg.ausgaben[b.kategorie_id] += n
    elif v == 'privat':
        erg.ausgaben[b.kategorie_id] += n
        if b.erstattung == 'offen':
            erg.auslagen_neu += n
        else:
            erg.eigenleistung += n
    elif v == 'einlage':
        erg.einlagen += n
    elif v == 'erstattung':
        erg.erstattet += n
    elif v == 'ungeklaert':
        erg.ungeklaert += n
    elif v == 'klaerung':
        erg.ungeklaert -= n
        erg.einnahmen[b.kategorie_id] += n
    elif v == 'rueckerstattung':
        o = _original(b, cache)
        if o is not None and o.vorgang in ('einnahme', 'klaerung'):
            erg.einnahmen[o.kategorie_id] -= n
        elif o is not None and o.vorgang == 'ungeklaert':
            erg.ungeklaert -= n
        elif o is not None:
            erg.ausgaben[o.kategorie_id] -= n
    elif v == 'storno':
        o = _original(b, cache)
        if o is not None:
            erg.addieren(beitrag(o, cache), -1)
    return erg


# --------------------------------------------------------------------------------------------------------------
# Bestand (nur festgeschriebene Buchungen, V2.2)
# --------------------------------------------------------------------------------------------------------------

def feste(rt, bis=None):
    q = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest')
    if bis is not None:
        q = q.filter(Buchung.zahlungsdatum <= bis)
    return q.order_by(Buchung.zahlungsdatum, Buchung.kette_nr).all()


def _cache(rt):
    return {b.id: b for b in Buchung.query.filter_by(rechtstraeger_id=rt.id).all()}


def stornierte_ids(rt, bis=None):
    """Ids der stornierten Buchungen; mit bis nur Stornos bis zum Stichtag (Stufe B3: ein Storno nach dem
    Jahresabschluss liegt im laufenden Jahr und darf die Bestaende zum 31.12. des alten Jahres nicht aendern)."""
    q = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest', vorgang='storno')
    if bis is not None:
        q = q.filter(Buchung.zahlungsdatum <= bis)
    return {b.bezug_id for b in q}


def kontostaende(rt, bis=None):
    """{konto_id: cent} aller Konten (auch Privat) zum Stichtag (Zahlungsdatum <= bis)."""
    cache = _cache(rt)
    staende = {k.id: 0 for k in konten(rt, nur_aktiv=False)}
    for b in feste(rt, bis):
        for konto_id, delta in wirkung(b, cache):
            if konto_id is not None:
                staende[konto_id] = staende.get(konto_id, 0) + delta
    return staende


def unbewertete_eingaenge(rt, bis=None):
    """Fremdwaehrungs-Eingaenge, bei denen Geld eingegangen ist, aber noch kein EUR-Betrag feststeht (Stufe B2,
    Robbys Auflage 03.12.2026). Sie sind (noch) nicht gebucht -> der Kontostand ihres Kontos ist UNVOLLSTAENDIG und
    eine Uebereinstimmung waere nur scheinbar. „wartet“ (PayPal ausstehend) hat noch kein Geld und zaehlt nicht."""
    from omn.models import Zahlungseingang
    q = Zahlungseingang.query.filter(Zahlungseingang.betrag_eur_cent.is_(None), Zahlungseingang.zustand != 'wartet')
    if bis is not None:
        q = q.filter(or_(Zahlungseingang.zahlungsdatum.is_(None), Zahlungseingang.zahlungsdatum <= bis))
    return [e for e in q.order_by(Zahlungseingang.id)
            if (e.waehrung or 'EUR') != 'EUR' and (e.betrag_original_cent or 0) > 0]


def unbewertet_text(e):
    betrag = f'{e.betrag_original_cent / 100:.2f}'.replace('.', ',')
    return f'{betrag} {e.waehrung} ohne EUR-Bewertung ({e.referenz})'


def unbewertet_je_konto(rt, bis=None):
    """{konto_id: [zahlungseingang]} -- welche Kontostaende unvollstaendig sind."""
    art = {'paypal': 'paypal', 'ueberweisung': 'bank'}
    alle = konten(rt, nur_aktiv=False)
    erg = defaultdict(list)
    for e in unbewertete_eingaenge(rt, bis):
        k = next((k for k in alle if k.art == art.get(e.quelle)), None)
        if k is not None:
            erg[k.id].append(e)
    return dict(erg)


def geldbestand(rt, bis=None):
    staende = kontostaende(rt, bis)
    return sum(staende.get(k.id, 0) for k in konten(rt, nur_aktiv=False, projekt=True))


def erstattet_je_auslage(rt, bis=None):
    """{auslage_id: cent} aus festgeschriebenen, nicht stornierten Erstattungen (optional: gezahlt bis Stichtag)."""
    storniert = stornierte_ids(rt, bis)
    erg = defaultdict(int)
    zeilen = (db.session.query(ErstattungZuordnung, Buchung)
              .join(Buchung, Buchung.id == ErstattungZuordnung.erstattung_id)
              .filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest'))
    if bis is not None:
        zeilen = zeilen.filter(Buchung.zahlungsdatum <= bis)
    for z, erstattung in zeilen:
        if erstattung.id not in storniert:
            erg[z.auslage_id] += z.betrag_cent
    return erg


def offene_auslagen(rt, bis=None):
    """[(auslage, rest_cent)] aelteste zuerst -- privat bezahlt, Erstattung offen, festgeschrieben, nicht storniert.
    bis: Stand zum Stichtag (Auslagen und Erstattungen mit Zahlungsdatum <= bis), fuer abgeschlossene Jahre."""
    storniert = stornierte_ids(rt, bis)
    erstattet = erstattet_je_auslage(rt, bis)
    erg = []
    q = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest', vorgang='privat', erstattung='offen')
    if bis is not None:
        q = q.filter(Buchung.zahlungsdatum <= bis)
    for a in q.order_by(Buchung.zahlungsdatum, Buchung.kette_nr):
        if a.id in storniert:
            continue
        rest = a.betrag_cent - erstattet.get(a.id, 0)
        if rest > 0:
            erg.append((a, rest))
    return erg


def offen_summe(rt, bis=None):
    return sum(rest for _, rest in offene_auslagen(rt, bis))


def offene_ungeklaerte(rt, bis=None, ohne_id=None):
    """[(ungeklaerter_eingang, rest_cent)] -- festgeschrieben, nicht storniert, Rest nach Klaerungen und
    Rueckerstattungen (Stand bis Stichtag). ohne_id: diese Buchung nicht mitzaehlen (eigene Pruefung)."""
    storniert = stornierte_ids(rt, bis)
    q = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest', vorgang='ungeklaert')
    if bis is not None:
        q = q.filter(Buchung.zahlungsdatum <= bis)
    erg = []
    for u in q.order_by(Buchung.zahlungsdatum, Buchung.kette_nr):
        if u.id in storniert:
            continue
        abgang = Buchung.query.filter(Buchung.bezug_id == u.id, Buchung.status == 'fest',
                                      Buchung.vorgang.in_(('klaerung', 'rueckerstattung')))
        if bis is not None:
            abgang = abgang.filter(Buchung.zahlungsdatum <= bis)
        rest = u.betrag_cent - sum(a.betrag_cent for a in abgang if a.id not in storniert and a.id != ohne_id)
        if rest > 0:
            erg.append((u, rest))
    return erg


def ungeklaert_rest(u, ohne_id=None):
    rt = db.session.get(Rechtstraeger, u.rechtstraeger_id)
    return next((rest for x, rest in offene_ungeklaerte(rt, ohne_id=ohne_id) if x.id == u.id), 0)


def ungeklaert_summe(rt, bis=None):
    """Ungeklaerte Zahlungseingaenge (V2.4): auf dem Konto, aber (noch) keine Projektmittel."""
    return sum(rest for _, rest in offene_ungeklaerte(rt, bis))


def _zaehlt_zum_umsatz(b, cache):
    """+1 / -1 / 0: Wirkung einer festgeschriebenen Buchung auf den Umsatz (A5, V2.10: Merkmal der Kategorie-Version
    zum Zeitpunkt der Ursprungsbuchung)."""
    if b.vorgang in ('einnahme', 'klaerung'):
        v = db.session.get(FinKategorieVersion, b.kategorie_version_id) if b.kategorie_version_id else None
        return 1 if v is not None and v.umsatz else 0
    o = _original(b, cache)
    if o is None:
        return 0
    if b.vorgang == 'rueckerstattung':
        return -1 if _zaehlt_zum_umsatz(o, cache) > 0 else 0
    if b.vorgang == 'storno':
        return -_zaehlt_zum_umsatz(o, cache)
    return 0


def umsatz_cent(jahr, rt=None):
    """Umsatz des Kalenderjahres (Zahlungsdatum) aus festgeschriebenen Buchungen -- Grundlage der Umsatzgrenze."""
    rt = rt or rechtstraeger()
    if rt is None:
        return 0
    cache = _cache(rt)
    summe = 0
    for b in Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                  Buchung.zahlungsdatum >= date(jahr, 1, 1), Buchung.zahlungsdatum <= date(jahr, 12, 31)):
        summe += _zaehlt_zum_umsatz(b, cache) * b.betrag_cent
    return summe


def ungeklaert_im_jahr(jahr, rt=None):
    """Heute noch ungeklaerter Rest der Eingaenge mit Zahlungsdatum im Jahr (zaehlt vorsorglich zur Grenze)."""
    rt = rt or rechtstraeger()
    if rt is None:
        return 0
    return sum(rest for u, rest in offene_ungeklaerte(rt) if u.zahlungsdatum.year == jahr)


def abschluss_von(rt, jahr):
    """Gespeicherter Jahresabschluss (Stufe B3) oder None."""
    from omn.models import FinJahresabschluss
    return FinJahresabschluss.query.filter_by(rechtstraeger_id=rt.id, jahr=jahr).first()


def abgeschlossen_bis(rt):
    """Letztes abgeschlossenes Jahr (oder None). Bis einschliesslich dieses Jahres wird nichts mehr gebucht."""
    from omn.models import FinJahresabschluss
    return (db.session.query(db.func.max(FinJahresabschluss.jahr))
            .filter(FinJahresabschluss.rechtstraeger_id == rt.id).scalar())


def jahr_offen(rt, jahr):
    bis = abgeschlossen_bis(rt)
    return bis is None or jahr > bis


def folge_daten(rt, datum, tatsaechlich=None, betrifft=None):
    """Datumsfelder einer Folgebuchung (Klaerung, verspaeteter Eingang) zu einem Vorgang vom `datum`: im offenen
    Jahr unveraendert; in einem abgeschlossenen Jahr Buchungsdatum heute, tatsaechliches Zahlungsdatum und
    Ursprungsjahr bleiben getrennt dokumentiert (Auflage 05.12.2026). tatsaechlich/betrifft: vom Ursprung geerbt."""
    if datum is None or jahr_offen(rt, datum.year):
        return {'zahlungsdatum': datum, 'tatsaechlich_am': tatsaechlich, 'betrifft_jahr': betrifft}
    return {'zahlungsdatum': heute(), 'tatsaechlich_am': tatsaechlich or datum, 'betrifft_jahr': betrifft or datum.year}


def gegenueberstellung(rt, jahr):
    """B9 + V2.1/V2.3 fuer ein Kalenderjahr (laufendes Jahr: Stand heute)."""
    cache = _cache(rt)
    ende = date(jahr, 12, 31)
    stichtag = min(ende, heute())
    summe = Beitrag()
    for b in Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                  Buchung.zahlungsdatum >= date(jahr, 1, 1), Buchung.zahlungsdatum <= ende):
        summe.addieren(beitrag(b, cache))
    vorjahr = abschluss_von(rt, jahr - 1)
    # Uebertrag = gespeicherter Abschlusswert des Vorjahres (B7), sonst vorlaeufig aus den Buchungen
    uebertrag = vorjahr.geldbestand_cent if vorjahr else geldbestand(rt, date(jahr - 1, 12, 31))
    b_sum = sum(summe.einnahmen.values())
    d_sum = sum(summe.ausgaben.values())
    e_veraenderung = summe.auslagen_neu - summe.erstattet
    bestand = geldbestand(rt, stichtag)
    rechnerisch = (uebertrag + b_sum + summe.einlagen + summe.eigenleistung - d_sum + e_veraenderung
                   + summe.ungeklaert)
    offen = offen_summe(rt, None if stichtag == heute() else stichtag)
    ungeklaert = ungeklaert_summe(rt, None if stichtag == heute() else stichtag)
    unbewertet = unbewertete_eingaenge(rt, stichtag)
    return {
        'jahr': jahr, 'stichtag': stichtag, 'uebertrag': uebertrag, 'uebertrag_fest': vorjahr is not None,
        'einnahmen': b_sum, 'einlagen': summe.einlagen,
        'eigenleistung': summe.eigenleistung, 'ausgaben': d_sum, 'e_veraenderung': e_veraenderung,
        'auslagen_neu': summe.auslagen_neu, 'erstattet': summe.erstattet, 'geldbestand': bestand,
        # stimmt = rechnerisch gleich UND vollstaendig bewertet; sonst keine (scheinbare) Uebereinstimmung
        'stimmt': rechnerisch == bestand and not unbewertet, 'rechnerisch_gleich': rechnerisch == bestand,
        'unbewertet': [unbewertet_text(e) for e in unbewertet], 'rechnerisch': rechnerisch,
        'offen': offen, 'ungeklaert': ungeklaert, 'u_veraenderung': summe.ungeklaert,
        'frei': bestand - offen - ungeklaert,
        'einnahmen_je_kategorie': dict(summe.einnahmen), 'ausgaben_je_kategorie': dict(summe.ausgaben),
    }


# --------------------------------------------------------------------------------------------------------------
# Pruefsumme + Kette
# --------------------------------------------------------------------------------------------------------------

def _utc_text(zeitpunkt):
    if zeitpunkt is None:
        return None
    if zeitpunkt.tzinfo is not None:
        zeitpunkt = zeitpunkt.astimezone(timezone.utc).replace(tzinfo=None)
    return zeitpunkt.replace(microsecond=0).isoformat()


def _zuordnung_text(b):
    return sorted((z.auslage_id, z.betrag_cent) for z in ErstattungZuordnung.query.filter_by(erstattung_id=b.id))


def pruefsumme_berechnen(b, vorige):
    inhalt = {
        'rechtstraeger_id': b.rechtstraeger_id, 'jahr': b.jahr, 'nr': b.nr, 'kette_nr': b.kette_nr,
        'vorgang': b.vorgang, 'belegdatum': b.belegdatum.isoformat(),
        'zahlungsdatum': b.zahlungsdatum.isoformat() if b.zahlungsdatum else None,
        'erfasst_am': _utc_text(b.erfasst_am), 'erfasst_von': b.erfasst_von, 'betrag_cent': b.betrag_cent,
        'konto_id': b.konto_id, 'gegenkonto_id': b.gegenkonto_id, 'kategorie_id': b.kategorie_id,
        'kategorie_version_id': b.kategorie_version_id, 'bereich_id': b.bereich_id, 'gegenpartei': b.gegenpartei,
        'beschreibung': b.beschreibung, 'erstattung': b.erstattung, 'bezug_id': b.bezug_id, 'ersetzt_id': b.ersetzt_id,
        'korrektur_grund': b.korrektur_grund, 'berichtigung_folgt': bool(b.berichtigung_folgt), 'quelle': b.quelle,
        'quelle_ref': b.quelle_ref, 'festgeschrieben_am': _utc_text(b.festgeschrieben_am),
        'festgeschrieben_von': b.festgeschrieben_von, 'zuordnung': _zuordnung_text(b), 'vorige': vorige or '',
    }
    for feld in ('zahlungseingang_id', 'betrag_original_cent', 'waehrung', 'kurs', 'kurs_quelle',   # Stufe B2
                 'betrifft_jahr'):                                                                      # Stufe B3a
        if getattr(b, feld) is not None:
            inhalt[feld] = getattr(b, feld)
    if b.tatsaechlich_am is not None:
        inhalt['tatsaechlich_am'] = b.tatsaechlich_am.isoformat()
    roh = json.dumps(inhalt, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(roh.encode('utf-8')).hexdigest()


def kette_pruefen(rt):
    """Liefert eine Liste lesbarer Fehler (leer = Kette in Ordnung)."""
    fehler = []
    vorige = None
    for i, b in enumerate(Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest').order_by(Buchung.kette_nr), 1):
        if b.kette_nr != i:
            fehler.append(f'Kette: an Stelle {i} steht Glied {b.kette_nr} ({nummer(b)}).')
        if pruefsumme_berechnen(b, vorige) != b.pruefsumme:
            fehler.append(f'{nummer(b)}: Prüfsumme stimmt nicht – Inhalt wurde nach dem Festschreiben verändert.')
        vorige = b.pruefsumme
    return fehler


def nummern_pruefen(rt):
    fehler = []
    jahre = defaultdict(list)
    for b in Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest'):
        jahre[b.jahr].append(b.nr)
    for jahr, nrn in sorted(jahre.items()):
        if sorted(nrn) != list(range(1, len(nrn) + 1)):
            fehler.append(f'Buchungsnummern {jahr} nicht lückenlos.')
    return fehler


# --------------------------------------------------------------------------------------------------------------
# Entwurf pruefen + festschreiben
# --------------------------------------------------------------------------------------------------------------

def _konto(konto_id, rt, projekt=True, was='Konto'):
    k = db.session.get(FinKonto, konto_id) if konto_id else None
    if k is None or k.rechtstraeger_id != rt.id:
        raise BuchungsFehler(f'Bitte {was} wählen.')
    if projekt and k.art == 'privat':
        raise BuchungsFehler(f'{was}: „Privat“ ist kein Projektkonto.')
    return k


def pruefen(b, zum_festschreiben):
    """Prueft eine Buchung (Entwurf) auf Vollstaendigkeit. Wirft BuchungsFehler."""
    rt = db.session.get(Rechtstraeger, b.rechtstraeger_id)
    if b.vorgang not in VORGAENGE and b.vorgang not in SONDER_VORGAENGE:
        raise BuchungsFehler('Unbekannter Vorgang.')
    if not b.betrag_cent or b.betrag_cent <= 0:
        raise BuchungsFehler('Der Betrag muss größer als 0 sein.')
    if b.belegdatum is None:
        raise BuchungsFehler('Bitte das Datum laut Beleg angeben.')
    if b.belegdatum > heute() or (b.zahlungsdatum and b.zahlungsdatum > heute()):
        raise BuchungsFehler('Ein Datum liegt in der Zukunft.')
    if b.zahlungsdatum and not jahr_offen(rt, b.zahlungsdatum.year):
        raise BuchungsFehler(f'Das Jahr {abgeschlossen_bis(rt)} ist abgeschlossen – mit Zahlungsdatum bis zum '
                             f'31.12.{abgeschlossen_bis(rt)} kann nicht mehr gebucht werden. Korrekturen gehören ins '
                             'laufende Jahr.')
    v = b.vorgang
    if v in ('einnahme', 'ausgabe', 'ungeklaert'):
        _konto(b.konto_id, rt)
    if v == 'privat':
        if db.session.get(FinKonto, b.konto_id) is None or db.session.get(FinKonto, b.konto_id).art != 'privat':
            raise BuchungsFehler('„Privat bezahlt“ läuft immer über das Konto „Privat“.')
        if b.erstattung not in ('offen', 'keine'):
            raise BuchungsFehler('Bitte angeben, ob das Projekt dir das erstatten soll.')
    if v in ('einlage', 'erstattung'):
        _konto(b.konto_id, rt)
        g = db.session.get(FinKonto, b.gegenkonto_id) if b.gegenkonto_id else None
        if g is None or g.art != 'privat':
            raise BuchungsFehler('Interner Fehler: Gegenkonto muss „Privat“ sein.')
    if v == 'umbuchung':
        _konto(b.konto_id, rt, was='„Von“-Konto')
        _konto(b.gegenkonto_id, rt, was='„Nach“-Konto')
        if b.konto_id == b.gegenkonto_id:
            raise BuchungsFehler('Umbuchung: „Von“ und „Nach“ müssen verschieden sein.')
    if v in ('einnahme', 'ausgabe', 'privat', 'klaerung'):
        kat = db.session.get(FinKategorie, b.kategorie_id) if b.kategorie_id else None
        soll = 'einnahme' if v in ('einnahme', 'klaerung') else 'ausgabe'
        if kat is None or kat.art != soll:
            raise BuchungsFehler('Bitte eine passende Kategorie wählen.')
        if not kat.aktiv and b.status == 'entwurf':
            raise BuchungsFehler(f'Kategorie „{kategorie_name(kat)}“ ist deaktiviert.')
    elif b.kategorie_id is not None and v not in ('rueckerstattung', 'storno'):
        raise BuchungsFehler('Dieser Vorgang hat keine Kategorie.')
    if v == 'rueckerstattung':
        _konto(b.konto_id, rt)
        o = db.session.get(Buchung, b.bezug_id) if b.bezug_id else None
        if o is None or o.status != 'fest' or o.vorgang not in ('einnahme', 'ausgabe', 'ungeklaert', 'klaerung'):
            raise BuchungsFehler('Rückerstattung: bitte die festgeschriebene Ursprungsbuchung wählen.')
        if o.id in stornierte_ids(rt):
            raise BuchungsFehler('Die Ursprungsbuchung ist storniert.')
        if o.vorgang == 'ungeklaert':
            frei = ungeklaert_rest(o, ohne_id=b.id)
        else:
            frei = o.betrag_cent - sum(r.betrag_cent for r in Buchung.query.filter_by(
                bezug_id=o.id, vorgang='rueckerstattung', status='fest')
                if r.id != b.id and r.id not in stornierte_ids(rt))
        if b.betrag_cent > frei:
            raise BuchungsFehler(f'Rückerstattung höchstens {euro(frei)} (Rest der Ursprungsbuchung).')
    if v == 'erstattung':
        _erstattung_pruefen(b, rt)
    if v == 'klaerung':
        if b.konto_id is not None or b.gegenkonto_id is not None:
            raise BuchungsFehler('Interner Fehler: eine Klärung bewegt kein Konto.')
        o = db.session.get(Buchung, b.bezug_id) if b.bezug_id else None
        if o is None or o.status != 'fest' or o.vorgang != 'ungeklaert' or o.id in stornierte_ids(rt):
            raise BuchungsFehler('Klärung: bitte den festgeschriebenen ungeklärten Eingang wählen.')
        rest = ungeklaert_rest(o, ohne_id=b.id)
        if b.betrag_cent > rest:
            raise BuchungsFehler(f'Höchstens {euro(rest)} sind an diesem Eingang noch ungeklärt.')
    if zum_festschreiben:
        if b.zahlungsdatum is None:
            raise BuchungsFehler('Noch nicht bezahlt (kein Zahlungsdatum) – festgeschrieben wird erst, wenn das Geld '
                                 'tatsächlich geflossen ist. Bis dahin bleibt es ein Entwurf.')
        if b.zahlungsdatum.year < rt.aktiv_ab.year:
            raise BuchungsFehler(f'Vor {rt.aktiv_ab.year} kann nicht gebucht werden.')


def _erstattung_pruefen(b, rt):
    zuordnung = ErstattungZuordnung.query.filter_by(erstattung_id=b.id).all()
    if not zuordnung:
        raise BuchungsFehler('Erstattung: keine offene Auslage zugeordnet.')
    offen = dict((a.id, rest) for a, rest in offene_auslagen(rt))
    for z in zuordnung:
        if z.betrag_cent <= 0:
            raise BuchungsFehler('Erstattung: Beträge müssen größer als 0 sein.')
        if z.betrag_cent > offen.get(z.auslage_id, 0):
            a = db.session.get(Buchung, z.auslage_id)
            raise BuchungsFehler(f'Erstattung: {nummer(a)} hat nur noch {euro(offen.get(z.auslage_id, 0))} offen.')
    if sum(z.betrag_cent for z in zuordnung) != b.betrag_cent:
        raise BuchungsFehler('Erstattung: die zugeordneten Beträge ergeben nicht den Erstattungsbetrag.')


def zuordnung_vorschlagen(rt, betrag_cent):
    """Aelteste zuerst (V2.3). Liefert [(auslage_id, cent)]. Wirft BuchungsFehler, wenn mehr als offen."""
    erg, rest = [], betrag_cent
    for a, offen in offene_auslagen(rt):
        if rest <= 0:
            break
        teil = min(rest, offen)
        erg.append((a.id, teil))
        rest -= teil
    if rest > 0:
        raise BuchungsFehler(f'Es sind nur {euro(betrag_cent - rest)} an Auslagen offen – mehr kann nicht erstattet werden.')
    return erg


def _sperren(rt):
    """Rechtstraeger-Zeile sperren (PostgreSQL FOR NO KEY UPDATE; SQLite serialisiert Schreiber ohnehin).
    NO KEY: neue Buchungen setzen ueber ihren Fremdschluessel FOR KEY SHARE auf dieselbe Zeile; ein volles FOR UPDATE
    kollidiert damit (zwei Vorgaenge, die beide schon eingefuegt haben -> Deadlock). FOR NO KEY UPDATE verdraengt
    keine FK-Pruefung, serialisiert aber alle Festschreibungen untereinander (Selbstkonflikt)."""
    return db.session.query(Rechtstraeger).filter_by(id=rt.id).with_for_update(key_share=True).one()


def _festschreiben_eine(b, rt, von, zeitpunkt):
    # Stand aus der Datenbank NACH der Sperre: ein paralleler Vorgang (Doppelklick, zweiter Tab) kann denselben
    # Entwurf inzwischen festgeschrieben haben -- dann sauber abbrechen statt am Trigger zu scheitern.
    stand = db.session.query(Buchung.status).filter_by(id=b.id).scalar() if b.id else b.status
    if b.status != 'entwurf' or stand != 'entwurf':
        raise BuchungsFehler(f'{nummer(b) if b.nr else "Diese Buchung"} ist bereits festgeschrieben.')
    pruefen(b, zum_festschreiben=True)
    if b.kategorie_id:
        b.kategorie_version_id = aktuelle_version(db.session.get(FinKategorie, b.kategorie_id)).id
    jahr = b.zahlungsdatum.year
    b.jahr = jahr
    b.nr = (db.session.query(db.func.max(Buchung.nr)).filter_by(rechtstraeger_id=rt.id, jahr=jahr, status='fest')
            .scalar() or 0) + 1
    letzte = (Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest').order_by(Buchung.kette_nr.desc()).first())
    b.kette_nr = (letzte.kette_nr if letzte else 0) + 1
    b.festgeschrieben_am = zeitpunkt
    b.festgeschrieben_von = von
    with db.session.no_autoflush:
        b.pruefsumme = pruefsumme_berechnen(b, letzte.pruefsumme if letzte else None)
    b.status = 'fest'          # zuletzt: ab dem Flush mit status 'fest' lehnt der Trigger jede Aenderung ab
    db.session.flush()


def festschreiben(buchungen, von):
    """Schreibt Entwuerfe fest -- alle oder keiner: bei BuchungsFehler macht der Aufrufer rollback, sonst commit.
    Reihenfolge der Nummern: Zahlungsdatum, dann Erfassung."""
    if not buchungen:
        return []
    rt = _sperren(db.session.get(Rechtstraeger, buchungen[0].rechtstraeger_id))
    zeitpunkt = jetzt()
    reihe = sorted(buchungen, key=lambda b: (b.zahlungsdatum or b.belegdatum, b.id))
    for b in reihe:
        try:
            _festschreiben_eine(b, rt, von, zeitpunkt)
        except BuchungsFehler as f:
            raise BuchungsFehler(f'{b.beschreibung or VORGANG_KURZ[b.vorgang]} ({euro(b.betrag_cent)}): {f}') from None
    return reihe


def ist_storniert(b):
    return Buchung.query.filter_by(bezug_id=b.id, vorgang='storno', status='fest').first() is not None


def korrigierbar(b, klaerung_erlaubt=False):
    """(ja/nein, Grund)."""
    if b.status != 'fest':
        return False, 'Entwürfe werden direkt bearbeitet.'
    if b.vorgang == 'storno':
        return False, 'Ein Storno wird nicht korrigiert.'
    if b.vorgang == 'klaerung' and not klaerung_erlaubt:
        return False, 'Eine Klärung wird beim Zahlungseingang zurückgenommen.'
    if ist_storniert(b):
        return False, 'Bereits storniert.'
    if b.quelle:
        return False, 'Automatische Buchung – Korrektur über die Quelle.'
    rt = db.session.get(Rechtstraeger, b.rechtstraeger_id)
    if b.vorgang == 'privat' and erstattet_je_auslage(rt).get(b.id):
        return False, 'Auf diese Auslage wurde schon erstattet – zuerst die Erstattung korrigieren.'
    abhaengig = [r for r in Buchung.query.filter_by(bezug_id=b.id, vorgang='rueckerstattung', status='fest')
                 if not ist_storniert(r)]
    if abhaengig:
        return False, f'Es gibt Rückerstattungen dazu ({", ".join(nummer(r) for r in abhaengig)}) – zuerst diese korrigieren.'
    return True, ''


def projekt_wirkung(b, cache=None):
    """{konto_id: delta} nur fuer Projektkonten (Bank/PayPal/Bargeld) -- was ein Kontoauszug zeigen wuerde."""
    projekt = {k.id for k in FinKonto.query.filter(FinKonto.art != 'privat')}
    erg = defaultdict(int)
    for k, d in wirkung(b, cache):
        if k in projekt and d:
            erg[k] += d
    return {k: d for k, d in erg.items() if d}


def saldoneutral(original, berichtigung):
    """Die berichtigte Buchung bewegt die Projektkonten genau wie das Original (gleiche Betraege, gleiche Konten,
    gleiches Zahlungsdatum) -- nur Kategorie, Bereich, Text, Gegenpartei, Belegdatum duerfen sich aendern."""
    return (berichtigung.vorgang == original.vorgang and berichtigung.betrag_cent == original.betrag_cent
            and berichtigung.konto_id == original.konto_id and berichtigung.gegenkonto_id == original.gegenkonto_id
            and berichtigung.zahlungsdatum == original.zahlungsdatum)


KORREKTUR_HILFE = ('Möglich sind: „Berichtigen“ mit gleichem Betrag, Konto und Zahlungsdatum (Kategorie, Bereich, Text '
                   'ändern sich) oder – wenn tatsächlich Geld zurückkam – eine Rückerstattung mit ihrem echten Datum.')


def _bestaetigung_pruefen(original, berichtigung):
    """Auflage 05.12.2026: Ist die Kontobewegung des Originals durch einen gueltigen Kontenabgleich bestaetigt (der
    Auszug zeigt sie), darf eine Korrektur keinen Geldfluss vortaeuschen: kein „nur stornieren“, keine Berichtigung
    mit anderem Betrag/Konto/Datum. Rein private Vorgaenge und Klaerungen bewegen kein Projektkonto -> frei."""
    from omn import kontenabgleich as K
    if not projekt_wirkung(original):
        return
    belege = K.bestaetigt_durch(original)
    if not belege:
        return
    a = belege[0]
    konto = db.session.get(FinKonto, a.konto_id)
    zum = f'{konto.name} zum {a.stichtag.strftime("%d.%m.%Y")}'
    if berichtigung is None:
        raise BuchungsFehler(f'{nummer(original)} ist durch den Kontenabgleich {zum} bestätigt – die Zahlung hat '
                             'stattgefunden. „Nur stornieren“ würde einen Geldfluss vortäuschen, den es nicht gab. '
                             + KORREKTUR_HILFE)
    if not saldoneutral(original, berichtigung):
        raise BuchungsFehler(f'{nummer(original)} ist durch den Kontenabgleich {zum} bestätigt: Betrag, Konto und '
                             'Zahlungsdatum müssen gleich bleiben. ' + KORREKTUR_HILFE)


def stornieren(original, grund, von, berichtigung=None, berichtigung_folgt=False, klaerung_erlaubt=False):
    """Storno (+ optional berichtigte Buchung) in EINER Transaktion festschreiben (V2.15 Nr. 6). berichtigung:
    ein ungespeicherter Entwurf (Buchung), der ersetzt_id = original.id bekommt. Aufrufer committet.
    Auflage 05.12.2026: bestaetigte Zahlungen nur saldoneutral berichtigen (_bestaetigung_pruefen). Liegt das
    Original in einem abgeschlossenen Jahr, buchen Storno + Berichtigung zum heutigen Datum (laufendes Jahr), das
    tatsaechliche Zahlungsdatum bleibt in tatsaechlich_am, das Ursprungsjahr in betrifft_jahr."""
    ok, warum = korrigierbar(original, klaerung_erlaubt)
    if not ok:
        raise BuchungsFehler(warum)
    grund = (grund or '').strip()
    if len(grund) < 5:
        raise BuchungsFehler('Bitte den Grund der Korrektur angeben (mindestens 5 Zeichen).')
    storno = Buchung(rechtstraeger_id=original.rechtstraeger_id, status='entwurf', vorgang='storno',
                     belegdatum=original.belegdatum, zahlungsdatum=original.zahlungsdatum,
                     betrag_cent=original.betrag_cent, konto_id=original.konto_id,
                     gegenkonto_id=original.gegenkonto_id, kategorie_id=None, bereich_id=original.bereich_id,
                     beschreibung=f'hebt {nummer(original)} auf', bezug_id=original.id,
                     korrektur_grund=grund[:300], berichtigung_folgt=bool(berichtigung_folgt and berichtigung is None),
                     erfasst_am=jetzt(), erfasst_von=von)
    db.session.add(storno)
    neu = [storno]
    if berichtigung is not None:
        berichtigung.ersetzt_id = original.id
        berichtigung.korrektur_grund = grund[:300]
        db.session.add(berichtigung)
        db.session.flush()
        neu.append(berichtigung)
    db.session.flush()
    rt = _sperren(db.session.get(Rechtstraeger, original.rechtstraeger_id))
    # nach der Sperre (erneut) entscheiden: parallele Korrektur, paralleler Abgleich, paralleler Jahresabschluss
    if ist_storniert(original):
        raise BuchungsFehler('Bereits storniert – die Buchung wurde gerade an anderer Stelle korrigiert.')
    _bestaetigung_pruefen(original, berichtigung)
    if not jahr_offen(rt, original.zahlungsdatum.year):
        nach_abschluss_buchen(rt, neu, original)
    zeitpunkt = jetzt()
    for b in neu:
        _festschreiben_eine(b, rt, von, zeitpunkt)
    return neu


def nach_abschluss_buchen(rt, buchungen, original):
    """Korrektur zu einem abgeschlossenen Jahr (B7 + Auflage 05.12.2026): Buchungsdatum = heute (laufendes Jahr),
    tatsaechliches Zahlungsdatum + Ursprungsjahr bleiben dokumentiert; steuerliche Jahreszuordnung offen."""
    tag = heute()
    tatsaechlich = original.tatsaechlich_am or original.zahlungsdatum
    jahr = original.betrifft_jahr or original.zahlungsdatum.year
    for b in buchungen:
        b.tatsaechlich_am = tatsaechlich
        b.betrifft_jahr = jahr
        b.zahlungsdatum = tag
        if b.vorgang == 'storno':
            b.belegdatum = tag
            b.beschreibung = f'hebt {nummer(original)} auf (Korrektur nach Jahresabschluss {jahr})'


def berichtigung_offen(rt):
    """Stornos mit „Berichtigung folgt“, zu denen es noch keine berichtigte Buchung gibt."""
    erg = []
    for s in Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest', vorgang='storno', berichtigung_folgt=True):
        if Buchung.query.filter_by(ersetzt_id=s.bezug_id).filter(Buchung.status == 'fest').first() is None:
            erg.append(s)
    return erg


def nachtraeglich(b):
    """True, wenn die Erfassung mehr als 30 Tage nach dem Zahlungsdatum lag (V2.9)."""
    bezug = b.zahlungsdatum or b.belegdatum
    erfasst = b.erfasst_am
    if erfasst.tzinfo is None:
        erfasst = erfasst.replace(tzinfo=timezone.utc)
    return (erfasst.date() - bezug).days > NACHTRAEGLICH_TAGE


def verlauf(b):
    """[(zeitpunkt, text, art, buchung_oder_None)] fuer die Detailseite."""
    erg = [(b.erfasst_am, f'erfasst von {b.erfasst_von or "?"}', 'neutral', None)]
    if b.status == 'fest':
        erg.append((b.festgeschrieben_am, f'{nummer(b)} festgeschrieben – {euro(b.betrag_cent)}', 'gut', None))
    if b.ersetzt_id:
        alt = db.session.get(Buchung, b.ersetzt_id)
        erg.append((b.festgeschrieben_am or b.erfasst_am, f'berichtigt {nummer(alt)}', 'gut', alt))
    if b.vorgang == 'storno':
        o = db.session.get(Buchung, b.bezug_id)
        erg.append((b.festgeschrieben_am, f'hebt {nummer(o)} auf – Grund: „{b.korrektur_grund}“', 'rot', o))
    for s in Buchung.query.filter_by(bezug_id=b.id, status='fest'):
        if s.vorgang == 'storno':
            erg.append((s.festgeschrieben_am, f'Korrektur durch {s.festgeschrieben_von} – Grund: „{s.korrektur_grund}“',
                        'rot', None))
            erg.append((s.festgeschrieben_am, f'{nummer(s)} Storno – hebt {euro(b.betrag_cent)} auf', 'rot', s))
        elif s.vorgang == 'rueckerstattung':
            erg.append((s.festgeschrieben_am, f'{nummer(s)} Rückerstattung – {euro(s.betrag_cent)}', 'neutral', s))
    for n in Buchung.query.filter_by(ersetzt_id=b.id, status='fest'):
        erg.append((n.festgeschrieben_am, f'{nummer(n)} berichtigte Buchung – {euro(n.betrag_cent)}', 'gut', n))
    if b.vorgang == 'privat':
        for z in ErstattungZuordnung.query.filter_by(auslage_id=b.id):
            e = db.session.get(Buchung, z.erstattung_id)
            if e is not None and e.status == 'fest':
                erg.append((e.festgeschrieben_am, f'{nummer(e)} Erstattung – {euro(z.betrag_cent)} davon an dich',
                            'gut', e))
    if b.vorgang == 'erstattung':
        for z in ErstattungZuordnung.query.filter_by(erstattung_id=b.id):
            a = db.session.get(Buchung, z.auslage_id)
            erg.append((b.festgeschrieben_am or b.erfasst_am, f'erstattet {nummer(a)} – {euro(z.betrag_cent)}',
                        'neutral', a))
    for beleg in Beleg.query.filter_by(buchung_id=b.id, nachgereicht=True):
        erg.append((beleg.hochgeladen_am, f'Beleg nachgereicht: {beleg.original_name}', 'neutral', None))
    for beleg in Beleg.query.filter(Beleg.buchung_id == b.id, Beleg.geloescht_am.isnot(None)):
        erg.append((beleg.geloescht_am, f'Beleg nach Fristablauf gelöscht: {beleg.original_name}', 'neutral', None))

    def schluessel(eintrag):
        z = eintrag[0]
        if z is None:
            return datetime.min
        return z.astimezone(timezone.utc).replace(tzinfo=None) if z.tzinfo else z
    return sorted(erg, key=schluessel)


# --------------------------------------------------------------------------------------------------------------
# Belege
# --------------------------------------------------------------------------------------------------------------

def beleg_frist_jahre(belegart):
    return int(E.wert(f'beleg_frist_{belegart}'))


def _beleg_wurzel():
    return os.path.join(current_app.instance_path, 'belege')


def beleg_pfad_absolut(beleg):
    return os.path.join(_beleg_wurzel(), beleg.pfad)


def _art_erkennen(kopf, endung):
    if kopf.startswith(b'%PDF'):
        return 'pdf'
    if kopf.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if kopf.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if kopf[:4] == b'RIFF' and kopf[8:12] == b'WEBP':
        return 'webp'
    if kopf[4:8] == b'ftyp' and kopf[8:12] in (b'heic', b'heix', b'mif1', b'msf1', b'heim', b'heis'):
        return 'heic'
    return None


def beleg_speichern(buchung, datei, belegart, von, nachgereicht=False, abgleich=None):
    """Speichert eine hochgeladene Datei unveraendert (Name = SHA-256), legt die Beleg-Zeile an (ohne Commit).
    Stufe B3: statt einer Buchung kann der Beleg zu einem Kontenabgleich gehoeren (buchung=None, abgleich=...)."""
    if belegart not in dict(BELEGARTEN):
        raise BuchungsFehler('Bitte die Belegart wählen.')
    name = os.path.basename((datei.filename or '').replace('\\', '/'))[:255] or 'beleg'
    endung = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    inhalt = datei.read(BELEG_MAX + 1)
    if len(inhalt) > BELEG_MAX:
        raise BuchungsFehler(f'„{name}“ ist größer als 20 MB.')
    if not inhalt:
        raise BuchungsFehler(f'„{name}“ ist leer.')
    art = _art_erkennen(inhalt[:16], endung)
    if art is None or endung not in BELEG_ENDUNGEN or BELEG_ENDUNGEN[endung] != BELEG_ENDUNGEN[art]:
        raise BuchungsFehler(f'„{name}“: erlaubt sind PDF, JPG, PNG, WebP und HEIC.')
    sha = hashlib.sha256(inhalt).hexdigest()
    traeger = buchung if buchung is not None else abgleich
    rt = db.session.get(Rechtstraeger, traeger.rechtstraeger_id)
    jahr = buchung.belegdatum.year if buchung is not None else abgleich.stichtag.year
    relativ = f'{rt.kurz}/{jahr}/{sha}.{art}'
    ziel = os.path.join(_beleg_wurzel(), relativ)
    if not os.path.exists(ziel):
        os.makedirs(os.path.dirname(ziel), exist_ok=True)
        tmp = ziel + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(inhalt)
        os.replace(tmp, ziel)
        os.chmod(ziel, 0o444)
    _vorschau_erzeugen(ziel, art)
    beleg = Beleg(buchung_id=buchung.id if buchung is not None else None,
                  abgleich_id=abgleich.id if abgleich is not None else None, original_name=name, mime=BELEG_ENDUNGEN[art], groesse=len(inhalt), sha256=sha,
                  pfad=relativ, belegart=belegart,
                  aufbewahren_bis=date(jahr + beleg_frist_jahre(belegart), 12, 31),
                  nachgereicht=nachgereicht, hochgeladen_am=jetzt(), hochgeladen_von=von)
    db.session.add(beleg)
    return beleg


def beleg_doppelt(beleg):
    """Andere Buchungen, an denen schon eine Datei mit derselben Pruefsumme haengt (nur Hinweis, keine Sperre)."""
    ids = {z[0] for z in db.session.query(Beleg.buchung_id).filter(
        Beleg.sha256 == beleg.sha256, Beleg.buchung_id != beleg.buchung_id, Beleg.geloescht_am.is_(None))}
    return Buchung.query.filter(Buchung.id.in_(ids)).order_by(Buchung.id).all() if ids else []


# Zwischenablage der Sammelerfassung: bei einem Fehler bleiben ausgewaehlte Dateien erhalten (der Browser kann ein
# Dateifeld nicht wieder vorbelegen). Nur Superadmin, Name = Zufallsschluessel, nach einem Tag weg.
_ZWISCHEN_SCHLUESSEL = re.compile('[0-9a-f]{32}')


def _zwischen_wurzel():
    return os.path.join(current_app.instance_path, 'belege_zwischen')


def zwischen_ablegen(datei):
    """Legt eine hochgeladene Datei ab, gibt (schluessel, name) zurueck oder None bei leerer/zu grosser Datei."""
    import secrets
    inhalt = datei.read(BELEG_MAX + 1)
    if not inhalt or len(inhalt) > BELEG_MAX:
        return None
    name = os.path.basename((datei.filename or '').replace('\\', '/'))[:255] or 'beleg'
    wurzel = _zwischen_wurzel()
    os.makedirs(wurzel, exist_ok=True)
    grenze = datetime.now().timestamp() - 86400
    for alt in os.listdir(wurzel):
        pfad = os.path.join(wurzel, alt)
        if os.path.getmtime(pfad) < grenze:
            os.remove(pfad)
    schluessel = secrets.token_hex(16)
    with open(os.path.join(wurzel, schluessel), 'wb') as f:
        f.write(inhalt)
    with open(os.path.join(wurzel, schluessel + '.json'), 'w', encoding='utf-8') as f:
        json.dump({'name': name}, f)
    return schluessel, name


def zwischen_laden(schluessel):
    """(FileStorage, name) zur abgelegten Datei oder None."""
    import io

    from werkzeug.datastructures import FileStorage
    if not schluessel or not _ZWISCHEN_SCHLUESSEL.fullmatch(schluessel):
        return None
    pfad = os.path.join(_zwischen_wurzel(), schluessel)
    if not os.path.exists(pfad) or not os.path.exists(pfad + '.json'):
        return None
    with open(pfad + '.json', encoding='utf-8') as f:
        name = json.load(f)['name']
    with open(pfad, 'rb') as f:
        return FileStorage(io.BytesIO(f.read()), filename=name), name


def zwischen_entfernen(schluessel):
    if schluessel and _ZWISCHEN_SCHLUESSEL.fullmatch(schluessel):
        for pfad in (os.path.join(_zwischen_wurzel(), schluessel), os.path.join(_zwischen_wurzel(), schluessel + '.json')):
            if os.path.exists(pfad):
                os.remove(pfad)


def vorschau_pfad(beleg):
    return beleg_pfad_absolut(beleg) + '.vorschau.jpg'


def _vorschau_erzeugen(pfad, art):
    """Verkleinerte Ansicht neben dem Original (nur Bilder, die Pillow lesen kann; Original bleibt unberuehrt)."""
    if art not in ('jpg', 'png', 'webp') or os.path.exists(pfad + '.vorschau.jpg'):
        return
    try:
        from PIL import Image, ImageOps
        with Image.open(pfad) as bild:
            bild = ImageOps.exif_transpose(bild).convert('RGB')
            bild.thumbnail((1400, 1400))
            bild.save(pfad + '.vorschau.jpg', 'JPEG', quality=82)
    except Exception:  # Vorschau ist Komfort -- Fehler blockieren nie das Speichern des Originals
        current_app.logger.warning('Beleg-Vorschau nicht erzeugt: %s', pfad)


def belege_pruefen():
    """Lesbare Fehler: fehlende Dateien oder abweichende Pruefsummen (geloeschte Belege ausgenommen)."""
    fehler = []
    for beleg in Beleg.query.filter(Beleg.geloescht_am.is_(None)):
        pfad = beleg_pfad_absolut(beleg)
        if not os.path.exists(pfad):
            fehler.append(f'Beleg {beleg.id} „{beleg.original_name}“: Datei fehlt.')
            continue
        h = hashlib.sha256()
        with open(pfad, 'rb') as f:
            for stueck in iter(lambda: f.read(1 << 20), b''):
                h.update(stueck)
        if h.hexdigest() != beleg.sha256:
            fehler.append(f'Beleg {beleg.id} „{beleg.original_name}“: Prüfsumme stimmt nicht.')
    return fehler


def beleg_loeschen_nach_frist(beleg, von):
    """Nur nach Fristablauf: Datei entfernen (wenn kein anderer Beleg sie nutzt), Zeile bleibt mit Vermerk."""
    if beleg.geloescht_am is not None:
        raise BuchungsFehler('Beleg ist bereits gelöscht.')
    if beleg.aufbewahren_bis >= heute():
        raise BuchungsFehler(f'Aufbewahrung läuft noch bis {beleg.aufbewahren_bis.strftime("%d.%m.%Y")}.')
    beleg.geloescht_am = jetzt()
    beleg.geloescht_von = von
    andere = Beleg.query.filter(Beleg.sha256 == beleg.sha256, Beleg.id != beleg.id, Beleg.geloescht_am.is_(None)).count()
    if not andere:
        for pfad in (beleg_pfad_absolut(beleg), vorschau_pfad(beleg)):
            if os.path.exists(pfad):
                os.chmod(pfad, 0o644)
                os.remove(pfad)


def belege_fehlen(rt):
    """Festgeschriebene, nicht stornierte Einnahmen/Ausgaben ohne Beleg (manuelle Buchungen)."""
    storniert = stornierte_ids(rt)
    mit_beleg = {z[0] for z in db.session.query(Beleg.buchung_id).filter(Beleg.geloescht_am.is_(None))}
    erg = []
    for b in Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                  Buchung.vorgang.in_(('einnahme', 'ausgabe', 'privat', 'rueckerstattung')),
                                  Buchung.quelle.is_(None)).order_by(Buchung.zahlungsdatum):
        if b.id not in storniert and b.id not in mit_beleg:
            erg.append(b)
    return erg


def belege_abgelaufen():
    return (Beleg.query.filter(Beleg.geloescht_am.is_(None), Beleg.aufbewahren_bis < heute())
            .order_by(Beleg.aufbewahren_bis).all())


# --------------------------------------------------------------------------------------------------------------
# Steht an + Pruefung
# --------------------------------------------------------------------------------------------------------------

def entwuerfe(rt):
    return Buchung.query.filter_by(rechtstraeger_id=rt.id, status='entwurf').order_by(Buchung.erfasst_am).all()


def steht_an(rt):
    """[(symbol, titel, zusatz, url_schluessel)] fuer die Uebersicht. Ungeklaerte Eingaenge ganz oben (V2.4)."""
    from omn.zahlungseingang import steht_an_b2
    erg = steht_an_b2(rt)
    ent = entwuerfe(rt)
    if ent:
        summe = sum(b.betrag_cent for b in ent)
        alt = [b for b in ent if (jetzt() - (b.erfasst_am if b.erfasst_am.tzinfo else
                                              b.erfasst_am.replace(tzinfo=timezone.utc))).days > ENTWURF_MAHNEN_TAGE]
        teile = []
        unbezahlt = [b for b in ent if b.zahlungsdatum is None]
        if unbezahlt:
            teile.append(f'davon {len(unbezahlt)} noch unbezahlt')
        if alt:
            teile.append(f'{len(alt)} älter als {ENTWURF_MAHNEN_TAGE} Tage – bitte zeitnah festschreiben')
        zusatz = ' · '.join(teile)
        erg.append(('📝', f'{len(ent)} {"Entwurf" if len(ent) == 1 else "Entwürfe"} über {euro(summe)} – nicht eingerechnet',
                    zusatz, 'entwuerfe'))
    for s in berichtigung_offen(rt):
        erg.append(('↩️', f'Berichtigung zu {nummer(db.session.get(Buchung, s.bezug_id))} fehlt noch',
                    f'storniert mit {nummer(s)}', f'buchung:{s.bezug_id}'))
    offen = offene_auslagen(rt)
    if offen:
        alt = [a for a, _ in offen if (heute() - a.zahlungsdatum).days > 365]
        zusatz = f'{len(offen)} Auslage{"" if len(offen) == 1 else "n"}'
        if alt:
            zusatz += f', davon {len(alt)} älter als 12 Monate'
        erg.append(('💜', f'Offene Erstattungen an dich: {euro(sum(r for _, r in offen))}', zusatz, 'erstattung'))
    fehlen = belege_fehlen(rt)
    if fehlen:
        b = fehlen[0]
        zusatz = f'{nummer(b)} {b.gegenpartei or b.beschreibung} {euro(b.betrag_cent)}'
        if len(fehlen) > 1:
            zusatz += f' und {len(fehlen) - 1} weitere'
        erg.append(('🧾', f'{len(fehlen)} Beleg{"" if len(fehlen) == 1 else "e"} fehl{"t" if len(fehlen) == 1 else "en"}',
                    zusatz, f'buchung:{b.id}'))
    abgelaufen = belege_abgelaufen()
    if abgelaufen:
        erg.append(('🗄', f'{len(abgelaufen)} Beleg(e): Aufbewahrung abgelaufen', 'Löschen nur per Knopf', 'belege'))
    from omn import jahresabschluss, kontenabgleich      # Stufe B3: Abgleich faellig, Jahr abschliessen
    erg += jahresabschluss.steht_an(rt) + kontenabgleich.steht_an(rt)
    return erg


def pruefung(rt):
    """[(gruppe, erklaerung, [(titel, zustand, [meldungen])])] -- Seite „Prüfung“. zustand: 'ok' | 'fehler' | 'hinweis'.
    Integritaet (ist Gespeichertes unversehrt?) und Vollstaendigkeit (fehlt etwas?) bewusst getrennt."""
    from omn.buchhaltung_schutz import TRIGGER, trigger_vorhanden
    integritaet = [
        ('Prüfsummen-Kette der festgeschriebenen Buchungen', *_ergebnis(kette_pruefen(rt))),
        ('Buchungsnummern lückenlos', *_ergebnis(nummern_pruefen(rt))),
        ('Vorhandene Belegdateien unverändert (Datei da, SHA-256 stimmt)', *_ergebnis(belege_pruefen())),
    ]
    fehlend = set(TRIGGER) - trigger_vorhanden(db.session.connection())
    integritaet.append(('Schutz in der Datenbank (Trigger) aktiv',
                        *_ergebnis([f'Trigger {t} fehlt.' for t in sorted(fehlend)])))
    jahre = sorted({b.jahr for b in Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest')} or {heute().year})
    rechnung = []
    for j in jahre:
        g = gegenueberstellung(rt, j)
        if not g['rechnerisch_gleich']:
            rechnung.append(f'{j}: rechnerisch {euro(g["rechnerisch"])}, Kontostände {euro(g["geldbestand"])}.')
    unbewertet = unbewertet_je_konto(rt)
    if rechnung or not unbewertet:
        integritaet.append(('Gegenüberstellung stimmt mit den Kontoständen überein', *_ergebnis(rechnung)))
    else:
        namen = {k.id: k.name for k in konten(rt, nur_aktiv=False)}
        integritaet.append(('Gegenüberstellung stimmt mit den Kontoständen überein', 'hinweis', [
            f'Nicht belastbar: Kontostand {namen[k]} unvollständig – {unbewertet_text(e)}. '
            'Bitte den gutgeschriebenen EUR-Betrag eintragen.' for k, liste in unbewertet.items() for e in liste]))
    from omn import jahresabschluss                  # Stufe B3: eingefrorene Abschlusswerte == Buchungen
    integritaet.append(('Jahresabschlüsse unverändert (gespeicherte Werte = Buchungen)',
                        *_ergebnis(jahresabschluss.pruefen(rt))))
    staende = kontostaende(rt)
    minus = [f'{k.name}: {euro(staende.get(k.id, 0))}' for k in konten(rt, nur_aktiv=False, projekt=True)
             if k.art == 'bar' and staende.get(k.id, 0) < 0]
    integritaet.append(('Kein Bargeld-Konto unter 0', *_ergebnis(minus)))
    ohne = [f'{nummer(b)} {b.gegenpartei or b.beschreibung} {euro(b.betrag_cent)}' for b in belege_fehlen(rt)]
    offen = [f'Entwurf vom {b.belegdatum.strftime("%d.%m.%Y")}: {b.gegenpartei or b.beschreibung} '
             f'{euro(b.betrag_cent)}' for b in entwuerfe(rt) if b.zahlungsdatum is None]
    vollstaendigkeit = [
        ('Jede festgeschriebene Einnahme/Ausgabe hat einen Beleg', 'ok' if not ohne else 'hinweis', ohne),
        ('Keine unbezahlte Rechnung offen (jeder Entwurf hat ein Zahlungsdatum)', 'ok' if not offen else 'hinweis', offen),
    ]
    from omn.zahlungseingang import pruefung_b2      # Stufe B2: Anker, Rechnungsnummern, Zahlungseingaenge
    i2, v2 = pruefung_b2(rt)
    integritaet += i2
    vollstaendigkeit += v2
    return [
        ('Integrität', 'Ist alles Gespeicherte unverändert und rechnerisch stimmig? Ein Fehler hier betrifft die Daten selbst.',
         integritaet),
        ('Vollständigkeit', 'Fehlt noch etwas? Das ist kein Fehler der Daten, sondern ein offener Punkt für dich.',
         vollstaendigkeit),
    ]


def _ergebnis(fehler):
    return ('ok' if not fehler else 'fehler', fehler)


def letzte(rt, anzahl=8):
    return (Buchung.query.filter_by(rechtstraeger_id=rt.id)
            .order_by(Buchung.status.desc(), Buchung.zahlungsdatum.desc().nullsfirst(),
                      Buchung.kette_nr.desc().nullsfirst(), Buchung.id.desc())
            .limit(anzahl).all())


def suche(rt, jahr=None, status=None, text=None):
    q = Buchung.query.filter_by(rechtstraeger_id=rt.id)
    if jahr:
        q = q.filter(or_(Buchung.jahr == jahr, (Buchung.status == 'entwurf') & (
            db.func.coalesce(Buchung.zahlungsdatum, Buchung.belegdatum) >= date(jahr, 1, 1)) & (
            db.func.coalesce(Buchung.zahlungsdatum, Buchung.belegdatum) <= date(jahr, 12, 31))))
    if status in ('entwurf', 'fest'):
        q = q.filter_by(status=status)
    if text:
        muster = f'%{text}%'
        q = q.filter(or_(Buchung.beschreibung.ilike(muster), Buchung.gegenpartei.ilike(muster)))
    return q.order_by(Buchung.status.desc(), db.func.coalesce(Buchung.zahlungsdatum, Buchung.belegdatum).desc(),
                      Buchung.kette_nr.desc().nullsfirst(), Buchung.id.desc()).all()



def alter_tage(b):
    """Wie alt ein Entwurf ist (Tage seit der Erfassung)."""
    erfasst = b.erfasst_am if b.erfasst_am.tzinfo else b.erfasst_am.replace(tzinfo=timezone.utc)
    return (jetzt() - erfasst) // timedelta(days=1)
