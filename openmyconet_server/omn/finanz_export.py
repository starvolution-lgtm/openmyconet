"""finanz_export.py -- Exporte der Finanzverwaltung (Stufe B3b, 05.12.2026): CSV, ZIP und internes PDF je Jahr.

Verbindlich (Robby 05.12.2026):
- **Abgeschlossenes Jahr = eingefrorener Stand.** Zahlen, Kategorien, Bereiche, Monate, Kontostaende und Namen kommen
  aus dem gespeicherten Abschluss (`fin_jahresabschluss.kennzahlen` ueber `jahresabschluss._aus_abschluss`, Namen aus
  `anzeige` bzw. den Kontostaenden des Abschlusses). Die Einzelbuchungen sind genau die, die der Abschluss umfasst
  (Zahlungsdatum im Jahr UND `kette_nr` <= der beim Abschluss gespeicherten); festgeschriebene Buchungen sind
  unveraenderlich, ihre Kategorie steht in der (unveraenderlichen) Kategorie-Version. Nichts wird mit heutigen
  Namen oder Buchungen neu gerechnet; spaetere Korrekturen zu dem Jahr erscheinen nur in einer eigenen, getrennt
  beschrifteten Liste.
- **Drei Daten getrennt:** Buchungsdatum (`zahlungsdatum`, bestimmt Jahr + Nummer; bei Korrekturen nach dem Abschluss
  das Korrekturdatum), tatsaechliches Zahlungsdatum (`tatsaechlich_am`, sonst das Zahlungsdatum einer echten
  Geldbewegung) und Ursprungsjahr (`betrifft_jahr`).
- **Steuerliche Jahreszuordnung offen:** Exporte zeigen die Daten, legen keine Zuordnung fest.
- **Ungueltig erklaerte Abgleiche** stehen mit Abgleich UND Widerruf in den Exporten.
- Nur festgeschriebene Buchungen (V2.2); Entwuerfe nur als Hinweis. Laufendes/offenes Jahr = „vorläufig“.

CSV: Semikolon, UTF-8 mit BOM, deutsche Zahlen (1234,56), Datum TT.MM.JJJJ -- direkt in Excel/LibreOffice lesbar.
Textfelder, die mit = + - @ beginnen, bekommen ein fuehrendes Hochkomma (keine Formeln aus fremden Daten,
z. B. PayPal-Namen).
"""
import csv
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
from datetime import date, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from omn import buchhaltung as B
from omn import jahresabschluss as J
from omn import kontenabgleich as K
from omn.extensions import db
from omn.models import Beleg, Buchung, FinAbgleich, FinBereich, FinKategorieVersion, FinKonto

STEUER_HINWEIS = ('Die steuerliche Jahreszuordnung von Korrekturen und verspäteten Eingängen zu abgeschlossenen Jahren '
                  'ist offen (Frage für die steuerliche Beratung). Dieser Export zeigt die Daten, legt aber keine '
                  'Zuordnung fest und ist keine Steuerberatung.')
DATEN_HINWEIS = ('Drei Daten je Buchung: „Buchungsdatum“ bestimmt Jahr und Nummer (bei Korrekturen nach einem '
                 'Jahresabschluss das Korrekturdatum im laufenden Jahr); „Tatsächliches Zahlungsdatum“ ist der Tag, an '
                 'dem Geld wirklich floss (leer bei Storno und Klärung, die selbst keine Zahlung sind); „Betrifft Jahr“ '
                 'nennt das abgeschlossene Ursprungsjahr einer Korrektur.')
ARTEN = {'buchungen.csv': 'text/csv', 'belege.csv': 'text/csv', 'kontenabgleiche.csv': 'text/csv',
         'uebersicht.csv': 'text/csv', 'bericht.pdf': 'application/pdf', 'paket.zip': 'application/zip'}


# --------------------------------------------------------------------------------------------------------------
# Stand eines Jahres (eingefroren oder vorlaeufig)
# --------------------------------------------------------------------------------------------------------------

def _datum(d):
    return d.strftime('%d.%m.%Y') if d else ''


def _zeit(t):
    from omn import zahlungseingang as Z
    return Z.berlin_zeit(t) if t else ''


def _utc(t):
    if t is None:
        return None
    return t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo else t


def zahl(cent):
    """12345 -> '123,45', -5 -> '-0,05' (ohne Tausenderpunkt, fuer Tabellenprogramme)."""
    if cent is None:
        return ''
    zeichen = '-' if cent < 0 else ''
    ganz, rest = divmod(abs(int(cent)), 100)
    return f'{zeichen}{ganz},{rest:02d}'


def tatsaechlich(b):
    """Tatsaechliches Zahlungsdatum: gespeichertes `tatsaechlich_am`, sonst das Zahlungsdatum -- ausser bei Storno
    und Klaerung, die selbst keine Zahlung sind (dort leer; der Bezug zeigt die Ursprungsbuchung)."""
    if b.tatsaechlich_am is not None:
        return b.tatsaechlich_am
    return None if b.vorgang in ('storno', 'klaerung') else b.zahlungsdatum


def stand(rt, jahr, heute=None):
    """Alles, was die Exporte eines Jahres brauchen. Abgeschlossen -> eingefroren (siehe Modul-Docstring)."""
    heute = heute or B.heute()
    a = B.abschluss_von(rt, jahr)
    u = J.jahresuebersicht(rt, jahr)
    cache = B._cache(rt)
    q = Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                             Buchung.zahlungsdatum >= date(jahr, 1, 1), Buchung.zahlungsdatum <= date(jahr, 12, 31))
    konto_namen = {k.id: k.name for k in FinKonto.query.filter_by(rechtstraeger_id=rt.id)}
    bereich_namen = {x.id: x.name for x in FinBereich.query.all()}
    spaeter, meta, hinweise = [], {}, []
    if a is not None:
        kenn = json.loads(a.kennzahlen)
        meta = kenn.get('meta') or {}
        q = q.filter(Buchung.kette_nr <= meta.get('kette_nr', 0))
        # Namen wie zum Abschluss: Konten aus den gespeicherten Kontostaenden, Bereiche aus `anzeige`
        for kid, k in json.loads(a.kontostaende).items():
            konto_namen[int(kid)] = k['name']
        for bid, name in (kenn.get('anzeige') or {}).get('bereich_name', {}).items():
            if bid != 'None':
                bereich_namen[int(bid)] = name
        spaeter = (Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                        Buchung.betrifft_jahr == jahr, Buchung.zahlungsdatum > date(jahr, 12, 31))
                   .order_by(Buchung.kette_nr).all())
    buchungen = q.order_by(Buchung.nr).all()
    if a is not None:
        soll = json.loads(a.kennzahlen)['zahlen'].get('anzahl_buchungen')
        if soll is not None and soll != len(buchungen):
            hinweise.append(f'Achtung: der Abschluss zählt {soll} Buchungen, gefunden wurden {len(buchungen)} – '
                            'bitte die Prüfung öffnen.')
        if not u['reproduziert']:
            hinweise.append('Achtung: die Buchungen ergeben heute andere Zahlen als der Abschluss – bitte die Prüfung '
                            'öffnen. Dieser Export zeigt die eingefrorenen Werte.')
    entwuerfe = [] if a is not None else Buchung.query.filter(
        Buchung.rechtstraeger_id == rt.id, Buchung.status == 'entwurf',
        db.or_(db.and_(Buchung.zahlungsdatum >= date(jahr, 1, 1), Buchung.zahlungsdatum <= date(jahr, 12, 31)),
               db.and_(Buchung.zahlungsdatum.is_(None), Buchung.belegdatum >= date(jahr, 1, 1),
                       Buchung.belegdatum <= date(jahr, 12, 31)))).all()
    abgleiche = (FinAbgleich.query.filter(FinAbgleich.rechtstraeger_id == rt.id,
                                          FinAbgleich.stichtag >= date(jahr, 1, 1),
                                          FinAbgleich.stichtag <= date(jahr, 12, 31))
                 .order_by(FinAbgleich.konto_id, FinAbgleich.stichtag, FinAbgleich.id).all())
    im_abschluss = set()
    if a is not None:
        im_abschluss = {k.get('abgleich_id') for k in json.loads(a.kontostaende).values() if k.get('abgleich_id')}
    return SimpleNamespace(rt=rt, jahr=jahr, heute=heute, abschluss=a, eingefroren=a is not None, u=u, cache=cache,
                           buchungen=buchungen, spaeter=spaeter, meta=meta, hinweise=hinweise, entwuerfe=entwuerfe,
                           abgleiche=abgleiche, im_abschluss=im_abschluss, konto_namen=konto_namen,
                           bereich_namen=bereich_namen, erzeugt=B.jetzt())


def stand_text(st):
    if st.eingefroren:
        a = st.abschluss
        return (f'EINGEFROREN – Jahresabschluss {st.jahr} vom {_zeit(a.abgeschlossen_am)} '
                f'({a.abgeschlossen_von or "?"}), Prüfsumme {a.pruefsumme}')
    if st.jahr >= st.heute.year:
        return f'VORLÄUFIG – laufendes Jahr, Stand {_datum(st.heute)}'
    return f'VORLÄUFIG – {st.jahr} ist noch nicht abgeschlossen, Stand {_datum(st.heute)}'


def _kategorie(st, b):
    vid = J._version(b, st.cache)
    v = db.session.get(FinKategorieVersion, vid) if vid else None
    return B.kategorie_name(v) if v is not None else ''


def _bereich(st, b):
    bid = b.bereich_id
    if bid is None and b.bezug_id and st.cache.get(b.bezug_id) is not None:
        bid = st.cache[b.bezug_id].bereich_id
    return st.bereich_namen.get(bid, '') if bid else ''


def _nr(st, buchung_id):
    o = st.cache.get(buchung_id) if buchung_id else None
    return B.nummer(o) if o is not None else ''


# --------------------------------------------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------------------------------------------

_FORMEL = re.compile(r'^[=+\-@\t\r]')


def _text(wert):
    """Textzelle: keine Formel-Einschleusung (Daten von aussen, z. B. PayPal-Zahlername)."""
    wert = '' if wert is None else str(wert)
    return "'" + wert if _FORMEL.match(wert) else wert


def _csv(kopf, zeilen):
    """kopf: [(titel, art)] mit art 'text' | 'roh' (Zahl/Datum, unveraendert)."""
    puffer = io.StringIO()
    w = csv.writer(puffer, delimiter=';', quoting=csv.QUOTE_MINIMAL, lineterminator='\r\n')
    w.writerow([t for t, _ in kopf])
    for z in zeilen:
        w.writerow([_text(v) if art == 'text' else ('' if v is None else v) for v, (_, art) in zip(z, kopf, strict=True)])
    return '﻿' + puffer.getvalue()


BUCHUNG_KOPF = (('Nummer', 'roh'), ('Vorgang', 'text'), ('Buchungsdatum', 'roh'),
                ('Tatsächliches Zahlungsdatum', 'roh'), ('Betrifft Jahr (Ursprung)', 'roh'), ('Belegdatum', 'roh'),
                ('Betrag EUR', 'roh'), ('Originalbetrag', 'roh'), ('Währung', 'text'), ('Kurs', 'text'),
                ('Kurs-Quelle', 'text'), ('Konto', 'text'), ('Gegenkonto', 'text'), ('Kategorie', 'text'),
                ('Bereich', 'text'), ('Gegenpartei', 'text'), ('Beschreibung', 'text'), ('Erstattung', 'text'),
                ('Bezug (Nummer)', 'roh'), ('Berichtigt (Nummer)', 'roh'), ('Korrekturgrund', 'text'),
                ('Quelle', 'text'), ('Quelle-Bezug', 'text'), ('Belege', 'roh'), ('Erfasst am', 'roh'),
                ('Erfasst von', 'text'), ('Festgeschrieben am', 'roh'), ('Festgeschrieben von', 'text'),
                ('Ketten-Nr.', 'roh'), ('Prüfsumme', 'roh'), ('Hinweis', 'text'))


def _buchung_zeile(st, b, belege_anzahl, hinweis=''):
    if b.betrifft_jahr and not hinweis:
        hinweis = f'Korrektur/verspäteter Eingang zu {b.betrifft_jahr}: steuerliche Jahreszuordnung offen'
    return (B.nummer(b), B.VORGANG_KURZ.get(b.vorgang, b.vorgang), _datum(b.zahlungsdatum),
            _datum(tatsaechlich(b)), b.betrifft_jahr or '', _datum(b.belegdatum), zahl(b.betrag_cent),
            zahl(b.betrag_original_cent), b.waehrung, b.kurs, b.kurs_quelle,
            st.konto_namen.get(b.konto_id, '') if b.konto_id else '',
            st.konto_namen.get(b.gegenkonto_id, '') if b.gegenkonto_id else '', _kategorie(st, b), _bereich(st, b),
            b.gegenpartei, b.beschreibung, b.erstattung, _nr(st, b.bezug_id), _nr(st, b.ersetzt_id),
            b.korrektur_grund, b.quelle, b.quelle_ref, belege_anzahl.get(b.id, 0), _zeit(b.erfasst_am), b.erfasst_von,
            _zeit(b.festgeschrieben_am), b.festgeschrieben_von, b.kette_nr, b.pruefsumme, hinweis)


def _belege_anzahl(ids):
    if not ids:
        return {}
    erg = {}
    for (bid,) in db.session.query(Beleg.buchung_id).filter(Beleg.buchung_id.in_(ids), Beleg.geloescht_am.is_(None)):
        erg[bid] = erg.get(bid, 0) + 1
    return erg


def buchungen_csv(st):
    anzahl = _belege_anzahl([b.id for b in st.buchungen + st.spaeter])
    zeilen = [_buchung_zeile(st, b, anzahl) for b in st.buchungen]
    for b in st.spaeter:
        zeilen.append(_buchung_zeile(st, b, anzahl, f'NACH DEM ABSCHLUSS gebucht in {b.zahlungsdatum.year}, betrifft '
                                                    f'{st.jahr} – nicht in den eingefrorenen Zahlen enthalten; '
                                                    'steuerliche Jahreszuordnung offen'))
    return _csv(BUCHUNG_KOPF, zeilen)


def _belege(st):
    """[(beleg, bezug_text, zip_pfad)] -- Belege der Buchungen (auch nach dem Abschluss nachgereichte und nach
    Fristablauf geloeschte) + Auszuege/Nachweise der Kontenabgleiche des Jahres."""
    erg = []
    ids = [b.id for b in st.buchungen + st.spaeter]
    nummern = {b.id: B.nummer(b) for b in st.buchungen + st.spaeter}
    if ids:
        for x in Beleg.query.filter(Beleg.buchung_id.in_(ids)).order_by(Beleg.id):
            erg.append((x, nummern[x.buchung_id], f'belege/{nummern[x.buchung_id]}_{x.id}_{_dateiname(x.original_name)}'))
    for a in st.abgleiche:
        konto = _sicher(st.konto_namen.get(a.konto_id, str(a.konto_id)))
        for x in Beleg.query.filter_by(abgleich_id=a.id).order_by(Beleg.id):
            erg.append((x, f'Abgleich {st.konto_namen.get(a.konto_id, "?")} {_datum(a.stichtag)}',
                        f'kontenabgleiche/{konto}_{a.stichtag.isoformat()}_{x.id}_{_dateiname(x.original_name)}'))
    return erg


def _sicher(text):
    return re.sub(r'[^A-Za-z0-9._-]+', '_', text or '').strip('_')[:60] or 'datei'


def _dateiname(name):
    stamm, punkt, endung = (name or '').rpartition('.')
    if not punkt:
        stamm, endung = name, ''
    return _sicher(stamm)[:50] + (('.' + _sicher(endung)[:8]) if endung else '')


def _datei_zustand(x):
    """'ok' | 'gelöscht nach Fristablauf' | 'Datei fehlt' | 'Prüfsumme abweichend'."""
    if x.geloescht_am is not None:
        return 'gelöscht nach Fristablauf'
    pfad = B.beleg_pfad_absolut(x)
    if not os.path.exists(pfad):
        return 'Datei fehlt'
    return 'ok' if _sha256_datei(pfad) == x.sha256 else 'Prüfsumme abweichend'


def _sha256_datei(pfad):
    h = hashlib.sha256()
    with open(pfad, 'rb') as f:
        for stueck in iter(lambda: f.read(1 << 20), b''):
            h.update(stueck)
    return h.hexdigest()


BELEG_KOPF = (('Beleg-ID', 'roh'), ('Gehört zu', 'text'), ('Belegart', 'text'), ('Originalname', 'text'),
              ('Typ', 'text'), ('Größe (Byte)', 'roh'), ('SHA-256', 'roh'), ('Hochgeladen am', 'roh'),
              ('Hochgeladen von', 'text'), ('Nachgereicht', 'text'), ('Nach dem Abschluss hinzugefügt', 'text'),
              ('Aufbewahren bis', 'roh'), ('Gelöscht am', 'roh'), ('Zustand der Datei', 'text'),
              ('Datei im ZIP', 'text'))


def belege_csv(st, zustaende=None):
    arten = dict(B.BELEGARTEN)
    grenze = _utc(st.abschluss.abgeschlossen_am) if st.eingefroren else None
    zeilen = []
    for x, bezug, pfad in _belege(st):
        zustand = (zustaende or {}).get(x.id) or _datei_zustand(x)
        nach = 'ja' if grenze is not None and _utc(x.hochgeladen_am) > grenze else ''
        zeilen.append((x.id, bezug, arten.get(x.belegart, x.belegart), x.original_name, x.mime, x.groesse, x.sha256,
                       _zeit(x.hochgeladen_am), x.hochgeladen_von, 'ja' if x.nachgereicht else '', nach,
                       _datum(x.aufbewahren_bis), _zeit(x.geloescht_am), zustand, pfad if zustand == 'ok' else ''))
    return _csv(BELEG_KOPF, zeilen)


ABGLEICH_KOPF = (('Abgleich-ID', 'roh'), ('Konto', 'text'), ('Stichtag', 'roh'), ('Art', 'text'),
                 ('Stand laut Auszug/Zählung EUR', 'roh'), ('Stand gebucht EUR', 'roh'), ('Differenz EUR', 'roh'),
                 ('Ergebnis', 'text'), ('Erfasst am', 'roh'), ('Erfasst von', 'text'), ('Bemerkung', 'text'),
                 ('Umfasst Kette bis Nr.', 'roh'), ('Im Jahresabschluss verwendet', 'text'),
                 ('Für ungültig erklärt am', 'roh'), ('Für ungültig erklärt von', 'text'), ('Grund der Ungültigkeit', 'text'),
                 ('Widerruf nach Abschluss von', 'roh'), ('Nachweis (Beleg-ID)', 'roh'), ('Heute gültig', 'text'),
                 ('Warum nicht (mehr) gültig', 'text'))


def _abgleich_zeile(st, a, staende):
    w = K.widerruf(a)
    gueltig = K.gueltig(a, staende)
    grund = K.ungueltig_grund(a, staende) if a.ergebnis == 'abgestimmt' else 'Differenz beim Abgleich'
    return (a.id, st.konto_namen.get(a.konto_id, ''), _datum(a.stichtag),
            'Auszug' if a.art == 'auszug' else 'Zählung', zahl(a.stand_auszug_cent), zahl(a.stand_gebucht_cent),
            zahl(a.stand_auszug_cent - a.stand_gebucht_cent), a.ergebnis, _zeit(a.erfasst_am), a.erfasst_von,
            a.bemerkung, a.kette_bis, 'ja' if a.id in st.im_abschluss else '',
            _zeit(w.erfasst_am) if w else '', w.erfasst_von if w else '', w.grund if w else '',
            (w.abschluss_jahr or '') if w else '', (w.beleg_id or '') if w else '', 'ja' if gueltig else 'nein',
            '' if gueltig else (grund or ''))


def abgleiche_csv(st):
    staende = K._Staende(st.rt)
    return _csv(ABGLEICH_KOPF, [_abgleich_zeile(st, a, staende) for a in st.abgleiche])


def _uebersicht_zeilen(st):
    """[(abschnitt, posten, cent_oder_None, zusatz)] -- dieselben Werte wie die Seite „Jahresübersicht“
    (abgeschlossen: eingefroren)."""
    u, g = st.u, st.u['g']
    finarten = dict(B.FINANZIERUNGSARTEN)
    z = []
    ab = 'Gegenüberstellung'
    z.append((ab, f'A · Mittelübertrag aus {st.jahr - 1}', g['uebertrag'],
              'aus dem Vorjahresabschluss' if g.get('uebertrag_fest') else 'vorläufig'))
    z.append((ab, 'B · Erhaltene Projektmittel', g['einnahmen'], ''))
    for art, cent in sorted(u['verteilung']['finanzierungsart'].items()):
        z.append((ab, f'  davon {finarten.get(art, art)}', cent, ''))
    z += [(ab, 'C1 · Private Einlagen', g['einlagen'], ''),
          (ab, 'C2 · Privat bezahlt ohne Erstattung (private Geldleistung)', g['eigenleistung'], ''),
          (ab, 'D · Projektausgaben', -g['ausgaben'], ''),
          (ab, 'E · Veränderung offener Erstattungen', g['e_veraenderung'], '')]
    if g['u_veraenderung']:
        z.append((ab, 'Veränderung ungeklärter Eingänge', g['u_veraenderung'], ''))
    z += [(ab, f'Geldbestand {_datum(g["stichtag"])}', g['geldbestand'], ''),
          (ab, '− offene Erstattungen', g['offen'], ''), (ab, '− ungeklärte Eingänge', g['ungeklaert'], ''),
          (ab, 'Frei verfügbare Projektmittel', g['frei'], ''),
          (ab, 'Kontrolle A + B + C1 + C2 − D + E', g['rechnerisch'], '✓ = Geldbestand' if g['stimmt'] else '✗ abweichend')]
    ausl, ung = u['bestaende']['auslagen'], u['bestaende']['ungeklaert']
    z += [('Offene Erstattungen', 'Anfangsbestand 01.01.', ausl['anfang'], ''),
          ('Offene Erstattungen', 'neu vorgestreckt (+)', ausl['neu'], ''),
          ('Offene Erstattungen', '− erstattet', ausl['erstattet'], ''),
          ('Offene Erstattungen', 'Endbestand', ausl['ende'], '' if ausl['stimmt'] else '✗'),
          ('Ungeklärte Eingänge', 'Anfangsbestand 01.01.', ung['anfang'], ''),
          ('Ungeklärte Eingänge', 'Veränderung', ung['veraenderung'], ''),
          ('Ungeklärte Eingänge', 'Endbestand', ung['ende'], '' if ung['stimmt'] else '✗')]
    for k in u['konten']:
        if k.get('widerruf') is not None:
            zusatz = 'Abgleich nach dem Abschluss für ungültig erklärt'
        elif k.get('unbewertet'):
            zusatz = 'unvollständig (Fremdwährung ohne EUR-Betrag)'
        elif k.get('abgleich') is not None:
            zusatz = f'abgestimmt (Abgleich {k["abgleich"].id})'
        else:
            zusatz = ''
        z.append(('Kontostände', k['konto'].name, k['cent'], zusatz))
    for kid, cent in sorted(g['einnahmen_je_kategorie'].items(), key=lambda x: -x[1]):
        if cent:
            z.append(('Einnahmen nach Kategorie', u['kategorie_name'].get(kid, '?'), cent, ''))
    for kid, cent in sorted(g['ausgaben_je_kategorie'].items(), key=lambda x: -x[1]):
        if cent:
            z.append(('Ausgaben nach Kategorie', u['kategorie_name'].get(kid, '?'), cent, ''))
    for bid, cent in sorted(u['verteilung']['bereich'].items(), key=lambda x: -x[1]):
        if cent:
            name = u['bereich_name'].get(bid, 'ohne Bereich') if bid not in (None, 'None') else 'ohne Bereich'
            z.append(('Ausgaben nach Bereich', name, cent, ''))
    for i, m in enumerate(u['verteilung']['monate']):
        z.append(('Monatsverlauf', f'{J.MONATE[i]} Einnahmen', m['einnahmen'], ''))
        z.append(('Monatsverlauf', f'{J.MONATE[i]} Ausgaben', m['ausgaben'], ''))
    return z


def uebersicht_csv(st):
    kopf = (('Abschnitt', 'text'), ('Posten', 'text'), ('Betrag EUR', 'roh'), ('Zusatz', 'text'))
    zeilen = [('Stand', stand_text(st), '', '')]
    zeilen += [(a, p, zahl(c), zu) for a, p, c, zu in _uebersicht_zeilen(st)]
    return _csv(kopf, zeilen)


# --------------------------------------------------------------------------------------------------------------
# Lies-mich + ZIP
# --------------------------------------------------------------------------------------------------------------

def lies_mich(st):
    rt = st.rt
    zeilen = [f'Finanzverwaltung OpenMycoNet – Export {st.jahr}', '',
              f'Rechtsträger: {rt.name}', f'Stand: {stand_text(st)}',
              f'Erzeugt: {_zeit(st.erzeugt)} (Berliner Zeit)', '']
    if st.eingefroren:
        zeilen += ['Das Jahr ist abgeschlossen. Alle Zahlen, Kategorien, Bereiche, Monate, Kontostände und Namen stammen '
                   'aus dem gespeicherten Jahresabschluss (eingefroren). Die Einzelbuchungen sind genau die, die der '
                   f'Abschluss umfasst (bis Ketten-Nr. {st.meta.get("kette_nr")}, letzte Nummer '
                   f'{st.meta.get("letzte_nummer") or "–"}).',
                   ('Kontrolle: Die Buchungen ergeben heute exakt dieselben Zahlen.' if st.u['reproduziert']
                    else 'Kontrolle: ACHTUNG – die Buchungen ergeben heute andere Zahlen als der Abschluss.')]
        if st.spaeter:
            zeilen.append(f'{len(st.spaeter)} Buchung(en) wurden NACH dem Abschluss in späteren Jahren gebucht und '
                          f'betreffen {st.jahr}; sie stehen am Ende von buchungen.csv mit Hinweis und sind NICHT in den '
                          'eingefrorenen Zahlen enthalten.')
    else:
        zeilen.append('Das Jahr ist NICHT abgeschlossen: alle Zahlen sind vorläufig.')
        if st.entwuerfe:
            zeilen.append(f'{len(st.entwuerfe)} Entwurf/Entwürfe über '
                          f'{B.euro(sum(b.betrag_cent for b in st.entwuerfe))} sind nicht eingerechnet '
                          '(nur festgeschriebene Buchungen zählen).')
    zeilen += st.hinweise
    for x in st.u.get('widerrufen') or []:
        zeilen.append(f'Abgleich {x["konto"]} zum {_datum(x["abgleich"].stichtag)} wurde nach dem Abschluss für '
                      f'ungültig erklärt ({_zeit(x["widerruf"].erfasst_am)}): „{x["widerruf"].grund}“. Abgleich und '
                      'Widerruf stehen in kontenabgleiche.csv.')
    zeilen += ['', DATEN_HINWEIS, '', STEUER_HINWEIS, '',
               'Dateien:',
               '  buchungen.csv        alle festgeschriebenen Buchungen des Jahres (Semikolon, UTF-8)',
               '  belege.csv           Belege mit SHA-256; Zustand der Datei beim Export',
               '  kontenabgleiche.csv  Kontenabgleiche mit Stichtag im Jahr, inklusive Ungültigerklärungen',
               '  uebersicht.csv       Jahresübersicht (Gegenüberstellung, Bestände, Kategorien, Bereiche, Monate)',
               '  bericht.pdf          interner Bericht „Mittelverwendung“ mit Einzelposten',
               '  verfahrensdokumentation.pdf  wie die Bücher geführt werden',
               '  belege/, kontenabgleiche/  die Originaldateien (unverändert)',
               '  pruefsummen.sha256   SHA-256 jeder Datei dieses Pakets (sha256sum -c pruefsummen.sha256)',
               '', 'Intern – nicht zur Veröffentlichung (enthält Gegenparteien und Belege).']
    return '\n'.join(zeilen) + '\n'


def dateiname(st, art):
    kurz = _sicher(st.rt.kurz)
    zusatz = '' if st.eingefroren else '_vorlaeufig'
    stamm, _, endung = art.rpartition('.')
    if art == 'paket.zip':
        return f'finanzen_{kurz}_{st.jahr}{zusatz}.zip'
    return f'finanzen_{kurz}_{st.jahr}_{stamm}{zusatz}.{endung}'


def zip_erzeugen(st, ziel=None):
    """Schreibt das Paket in `ziel` (Dateiobjekt, sonst eine temporaere Datei) und gibt es zurueckgespult zurueck.
    Beleg-Dateien werden beim Kopieren gegen ihre SHA-256 geprueft; abweichende oder fehlende landen nicht im Paket
    (Zustand steht in belege.csv)."""
    from omn import verfahrensdoku
    ziel = ziel or tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)  # noqa: SIM115 -- send_file schliesst
    pruef = []
    zeitpunkt = B.jetzt().astimezone(ZoneInfo('Europe/Berlin')).timetuple()[:6]

    def schreiben(z, pfad, daten):
        info = zipfile.ZipInfo(pfad, date_time=zeitpunkt)
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, daten)
        pruef.append((hashlib.sha256(daten).hexdigest(), pfad))

    zustaende = {}
    with zipfile.ZipFile(ziel, 'w') as z:
        for x, _, pfad in _belege(st):
            zustand = 'gelöscht nach Fristablauf' if x.geloescht_am is not None else None
            if zustand is None:
                datei = B.beleg_pfad_absolut(x)
                if not os.path.exists(datei):
                    zustand = 'Datei fehlt'
                else:
                    with open(datei, 'rb') as f:
                        daten = f.read()
                    if hashlib.sha256(daten).hexdigest() != x.sha256:
                        zustand = 'Prüfsumme abweichend'
                    else:
                        zustand = 'ok'
                        schreiben(z, pfad, daten)
            zustaende[x.id] = zustand
        for name, inhalt in (('lies_mich.txt', lies_mich(st)), ('buchungen.csv', buchungen_csv(st)),
                             ('belege.csv', belege_csv(st, zustaende)), ('kontenabgleiche.csv', abgleiche_csv(st)),
                             ('uebersicht.csv', uebersicht_csv(st))):
            schreiben(z, name, inhalt.encode('utf-8'))
        schreiben(z, 'bericht.pdf', bericht_pdf(st))
        schreiben(z, 'verfahrensdokumentation.pdf', verfahrensdoku.pdf())
        info = zipfile.ZipInfo('pruefsummen.sha256', date_time=zeitpunkt)
        z.writestr(info, ''.join(f'{h}  {p}\n' for h, p in sorted(pruef, key=lambda x: x[1])).encode('utf-8'))
    ziel.seek(0)
    return ziel


def erzeugen(st, art):
    """(daten_oder_dateiobjekt, mimetype, dateiname) fuer die Download-Route."""
    if art not in ARTEN:
        raise KeyError(art)
    if art == 'paket.zip':
        daten = zip_erzeugen(st)
    elif art == 'bericht.pdf':
        daten = io.BytesIO(bericht_pdf(st))
    else:
        daten = io.BytesIO({'buchungen.csv': buchungen_csv, 'belege.csv': belege_csv,
                            'kontenabgleiche.csv': abgleiche_csv, 'uebersicht.csv': uebersicht_csv}[art](st)
                           .encode('utf-8'))
    mime = ARTEN[art] + ('; charset=utf-8' if art.endswith('.csv') else '')
    return daten, mime, dateiname(st, art)


# --------------------------------------------------------------------------------------------------------------
# Internes PDF „Mittelverwendung“
# --------------------------------------------------------------------------------------------------------------

GRUEN = (59, 107, 59)
TEXT = (34, 34, 34)
GRAU = (102, 102, 102)
KOPF_GRUND = (242, 242, 240)
RAHMEN = (204, 204, 204)
_PDF_ERSATZ = str.maketrans({'–': '-', '—': '-', '−': '-', '„': '"', '“': '"', '”': '"', '‚': "'", '‘': "'",
                             '’': "'", '…': '...', '€': 'EUR', '✓': 'OK', '✗': 'X', '⚠': '!', '→': '->', '↔': '<->', '🔒': '', 'œ': 'oe', 'Œ': 'OE', '\u202f': '\xa0'})


def pdf_text(text):
    """Die PDF-Kernschrift kann nur Latin-1 (wie die Rechnungen): typografische Zeichen ersetzen, Rest '?'."""
    return ('' if text is None else str(text)).translate(_PDF_ERSATZ).encode('latin-1', 'replace').decode('latin-1')


def pdf_basis(titel, unterzeile, fuss, seite='Seite'):
    from fpdf import FPDF

    class _Pdf(FPDF):
        def footer(self):
            self.set_y(-12)
            self.set_font('Helvetica', '', 7.5)
            self.set_text_color(*GRAU)
            self.cell(0, 5, pdf_text(f'{fuss} · {seite} {self.page_no()}/{{nb}}'), align='C')

    pdf = _Pdf('P', 'mm', 'A4')
    pdf.set_margins(16, 15, 16)
    pdf.set_auto_page_break(True, 16)
    pdf.alias_nb_pages()
    pdf.set_title(pdf_text(titel))
    pdf.set_creator('OpenMycoNet')
    pdf.add_page()
    pdf.set_font('Helvetica', 'B', 14.5)
    pdf.set_text_color(*GRUEN)
    pdf.multi_cell(0, 7, pdf_text(titel), new_x='LMARGIN', new_y='NEXT')
    pdf.set_font('Helvetica', '', 9)
    pdf.set_text_color(*GRAU)
    pdf.multi_cell(0, 4.5, pdf_text(unterzeile), new_x='LMARGIN', new_y='NEXT')
    pdf.ln(2)
    pdf.set_text_color(*TEXT)
    return pdf


def pdf_h2(pdf, text):
    if pdf.get_y() > 260:
        pdf.add_page()
    pdf.ln(2.5)
    pdf.set_font('Helvetica', 'B', 10.8)
    pdf.set_text_color(*GRUEN)
    pdf.multi_cell(0, 5.5, pdf_text(text), new_x='LMARGIN', new_y='NEXT')
    pdf.set_text_color(*TEXT)
    pdf.set_font('Helvetica', '', 9.6)


def pdf_absatz(pdf, text, groesse=9.6, kasten=None, markdown=True):
    """kasten: None | 'gruen' | 'grau' | 'rot' (Hintergrund + linker Strich wie die Hausvorlage)."""
    pdf.set_font('Helvetica', '', groesse)
    if kasten is None:
        pdf.multi_cell(0, groesse * 0.5, pdf_text(text), markdown=markdown, align='L', new_x='LMARGIN', new_y='NEXT')
        pdf.ln(1)
        return
    grund, strich = {'gruen': ((238, 243, 238), GRUEN), 'grau': (KOPF_GRUND, (136, 136, 136)),
                     'rot': ((251, 236, 234), (176, 58, 46))}[kasten]
    x, y = pdf.l_margin, pdf.get_y()
    pdf.set_fill_color(*grund)
    pdf.set_x(x + 2)
    pdf.multi_cell(pdf.epw - 2, groesse * 0.5, pdf_text(text), markdown=markdown, align='L', fill=True, padding=(1.5, 2.5),
                   new_x='LMARGIN', new_y='NEXT')
    pdf.set_fill_color(*strich)
    if pdf.get_y() > y:                      # Strich nur, wenn der Kasten auf derselben Seite blieb
        pdf.rect(x, y, 1, pdf.get_y() - y, style='F')
    pdf.set_fill_color(255, 255, 255)        # sonst erben die folgenden Tabellen die Farbe
    pdf.ln(1.5)


def pdf_tabelle(pdf, kopf, zeilen, breiten, rechts=(), groesse=8.4):
    from fpdf.fonts import FontFace
    pdf.set_font('Helvetica', '', groesse)
    pdf.set_draw_color(*RAHMEN)
    pdf.set_fill_color(255, 255, 255)
    ausrichtung = tuple('RIGHT' if i in rechts else 'LEFT' for i in range(len(kopf)))
    with pdf.table(col_widths=breiten, text_align=ausrichtung, line_height=groesse * 0.48, width=pdf.epw,
                   headings_style=FontFace(emphasis='BOLD', fill_color=KOPF_GRUND), padding=(0.6, 1.2),
                   first_row_as_headings=True, cell_fill_mode='NONE') as t:
        r = t.row()
        for k in kopf:
            r.cell(pdf_text(k))
        for z in zeilen:
            r = t.row()
            for wert in z:
                r.cell(pdf_text(wert))
    pdf.ln(1.5)


def bericht_pdf(st):
    """Interner Bericht „Mittelverwendung {jahr}“ mit Einzelposten (B9). Abgeschlossen: eingefrorene Werte."""
    u = st.u
    titel = f'Mittelverwendung {st.jahr} – interner Bericht'
    unter = f'{st.rt.name} · {stand_text(st)} · erzeugt {_zeit(st.erzeugt)}'
    pdf = pdf_basis(titel, unter, f'OpenMycoNet · Mittelverwendung {st.jahr} · intern, nicht zur Veröffentlichung')
    if st.eingefroren:
        pdf_absatz(pdf, 'Das Jahr ist **abgeschlossen**. Alle Zahlen und Namen stammen aus dem eingefrorenen '
                   'Jahresabschluss. ' + ('Kontrolle: die Buchungen ergeben heute exakt dieselben Zahlen.'
                                          if u['reproduziert'] else
                                          '**Achtung:** die Buchungen ergeben heute andere Zahlen – Prüfung öffnen.'),
                   kasten='gruen' if u['reproduziert'] else 'rot')
    else:
        pdf_absatz(pdf, '**Vorläufig** – das Jahr ist noch nicht abgeschlossen. Nur festgeschriebene Buchungen'
                   + (f'; {len(st.entwuerfe)} Entwurf/Entwürfe über {B.euro(sum(b.betrag_cent for b in st.entwuerfe))} '
                      'sind nicht eingerechnet.' if st.entwuerfe else '.'), kasten='grau')
    for h in st.hinweise:
        pdf_absatz(pdf, h, kasten='rot')
    for x in u.get('widerrufen') or []:
        pdf_absatz(pdf, f'**Abgleich {x["konto"]} zum {_datum(x["abgleich"].stichtag)} nach dem Abschluss für ungültig '
                   f'erklärt** ({_zeit(x["widerruf"].erfasst_am)}, {x["widerruf"].erfasst_von or "?"}): '
                   f'„{x["widerruf"].grund}“. Der Abschluss bleibt eingefroren; der Kontostand ist nicht mehr durch '
                   'einen Auszug bestätigt.', kasten='rot')

    zeilen = _uebersicht_zeilen(st)
    pdf_h2(pdf, '1. Gegenüberstellung')
    pdf_tabelle(pdf, ('Posten', 'EUR', ''), [(p, zahl(c), zu) for a, p, c, zu in zeilen if a == 'Gegenüberstellung'],
                (110, 28, 40), rechts=(1,))
    pdf_h2(pdf, '2. Bestände und Kontostände')
    pdf_tabelle(pdf, ('Bereich', 'Posten', 'EUR', ''),
                [(a, p, zahl(c), zu) for a, p, c, zu in zeilen
                 if a in ('Offene Erstattungen', 'Ungeklärte Eingänge', 'Kontostände')],
                (40, 62, 26, 50), rechts=(2,))
    pdf_h2(pdf, '3. Einnahmen und Ausgaben nach Kategorie und Bereich')
    pdf_tabelle(pdf, ('Gruppe', 'Name', 'EUR'),
                [(a, p, zahl(c)) for a, p, c, zu in zeilen
                 if a in ('Einnahmen nach Kategorie', 'Ausgaben nach Kategorie', 'Ausgaben nach Bereich')]
                or [('–', 'keine', '')], (55, 95, 28), rechts=(2,))
    pdf_h2(pdf, '4. Monatsverlauf')
    monate = u['verteilung']['monate']
    pdf_tabelle(pdf, ('Monat', 'Einnahmen EUR', 'Ausgaben EUR'),
                [(J.MONATE[i], zahl(m['einnahmen']), zahl(m['ausgaben'])) for i, m in enumerate(monate)],
                (40, 40, 40), rechts=(1, 2))
    pdf_h2(pdf, '5. Kontenabgleiche')
    staende = K._Staende(st.rt)
    abgl = []
    for a in st.abgleiche:
        z = _abgleich_zeile(st, a, staende)
        status = a.ergebnis + (' · im Abschluss' if z[12] else '')
        if z[13]:
            status += f' · UNGÜLTIG erklärt {z[13][:10]}: {z[15]}'
        elif z[18] == 'nein':
            status += f' · heute nicht gültig: {z[19]}'
        abgl.append((z[1], z[2], z[4], z[6], status))
    pdf_tabelle(pdf, ('Konto', 'Stichtag', 'Auszug EUR', 'Diff. EUR', 'Ergebnis'), abgl or [('–', '', '', '', 'keine')],
                (26, 22, 24, 20, 86), rechts=(2, 3), groesse=8)
    if u['korrekturen'] or st.spaeter:
        pdf_h2(pdf, '6. Korrekturen zu abgeschlossenen Jahren')
        pdf_absatz(pdf, DATEN_HINWEIS + ' ' + STEUER_HINWEIS, groesse=8.6, kasten='grau')
        korr = [(B.nummer(b), _datum(b.zahlungsdatum), _datum(tatsaechlich(b)), b.betrifft_jahr or '',
                 f'{B.VORGANG_KURZ.get(b.vorgang, b.vorgang)}: {b.beschreibung}', zahl(b.betrag_cent))
                for b in u['korrekturen']]
        korr += [(B.nummer(b), _datum(b.zahlungsdatum), _datum(tatsaechlich(b)), f'{b.betrifft_jahr} (später gebucht)',
                  f'{B.VORGANG_KURZ.get(b.vorgang, b.vorgang)}: {b.beschreibung}', zahl(b.betrag_cent))
                 for b in st.spaeter]
        pdf_tabelle(pdf, ('Nummer', 'Gebucht am', 'Tats. gezahlt', 'Betrifft', 'Was', 'EUR'), korr,
                    (24, 22, 22, 26, 66, 18), rechts=(5,), groesse=8)
    pdf_h2(pdf, f'{7 if (u["korrekturen"] or st.spaeter) else 6}. Einzelposten ({len(st.buchungen)} Buchungen)')
    anzahl = _belege_anzahl([b.id for b in st.buchungen])
    posten = []
    for b in st.buchungen:
        text = b.gegenpartei + ': ' + b.beschreibung if b.gegenpartei else b.beschreibung
        if b.bezug_id:
            text += f' (Bezug {_nr(st, b.bezug_id)})'
        posten.append((B.nummer(b), _datum(b.zahlungsdatum), _datum(tatsaechlich(b)), b.betrifft_jahr or '',
                       B.VORGANG_KURZ.get(b.vorgang, b.vorgang), _kategorie(st, b) or '–', text[:160],
                       zahl(b.betrag_cent), anzahl.get(b.id, 0)))
    pdf_tabelle(pdf, ('Nummer', 'Buchung', 'Tats. gezahlt', 'Betr.', 'Vorgang', 'Kategorie', 'Text', 'EUR', 'Bel.'),
                posten or [('–', '', '', '', '', '', 'keine Buchungen', '', '')],
                (20, 16, 16, 9, 19, 26, 50, 16, 7), rechts=(7, 8), groesse=7.2)
    if not st.eingefroren:
        pdf_absatz(pdf, 'Vorläufiger Stand – Zahlen können sich bis zum Jahresabschluss noch ändern.', groesse=8.6,
                   kasten='grau')
    pdf_absatz(pdf, STEUER_HINWEIS, groesse=8.2)
    return bytes(pdf.output())
