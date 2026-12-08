"""finanz_wiederherstellung.py -- Wiederherstellungstest der Finanzverwaltung (V2.11 + V2.15 Nr. 4, Stufe B3b).

1. Beim Backup (deploy/backup_storagebox.sh, VOR dem pg_dump): `flask finanzen-kennzahlen <datei>` schreibt eine
   kleine Kennzahl-Datei: Zeitpunkt, je Rechtstraeger Anzahl + Summe der festgeschriebenen Buchungen, Anzahl je Jahr,
   Kettenende (Nr. + Pruefsumme, letzte Nummer), Jahresabschluesse mit Pruefsumme, Kontenabgleiche + Widerrufe, der
   zuletzt per Mail versandte Kettenanker; dazu jeder Beleg mit SHA-256.
2. Beim Restore-Check (deploy/restore_check_storagebox.sh): das Archiv liegt entpackt in einem Temp-Verzeichnis, der
   Dump in einer Wegwerf-DB; `tools/buchhaltung_wiederherstellen_pruefen.py` prueft DARAUF:
   Buchungskette, Nummern, Kettenanker, Jahresabschluesse, jede Belegdatei gegen ihre Pruefsumme -- und den Bestand
   gegen die Kennzahl-Datei der Sicherung (nicht gegen den Live-Stand, der weiter sein kann).
3. Seit Stufe EL3a (07.12.2026) dazu ein eigener Abschnitt Eigenleistung (omn/eigenleistung_wiederherstellung.py):
   alle vier Ketten, Jahresstaende (Schnappschuss == Rekonstruktion), Anker, Listen-Pruefsummen und jede Nachweis- und
   Fundstellendatei mit SHA-256 der wiederhergestellten Kopie. Gleiche Transaktion beim Schreiben der Kennzahlen.

Warum „Praefix“: Festgeschriebene Buchungen, Abschluesse, Abgleiche und Belege werden nie geaendert oder geloescht
(Trigger). Die Kennzahl-Datei entsteht VOR dem Dump; der Dump enthaelt also mindestens diesen Stand, vielleicht ein
paar neuere Buchungen. Deshalb muss die wiederhergestellte Kette bis zur gespeicherten Ketten-Nr. EXAKT gleich sein
(Anzahl, Summe, Pruefsumme des letzten Glieds); was danach kam, prueft die Kette selbst.

Konsistenter Sicherungsstand (Auflage 05.12.2026) -- warum eine gleichzeitige Buchung keine scheinbare Abweichung
erzeugt:
- Reihenfolge im Backup: Kennzahl-Datei (ein Schnappschuss, REPEATABLE READ) -> pg_dump (ein Schnappschuss) ->
  Dateien (borg). Was die Kennzahl-Datei sieht, ist vor dem Dump committet; der Dump enthaelt es also.
- Ketten-Nr. werden unter der Sperre des Rechtstraegers vergeben (buchhaltung._sperren, bis zum Commit gehalten):
  Commit-Reihenfolge = Ketten-Reihenfolge, es gibt keine Luecke „Nr. 8 sichtbar, Nr. 7 noch nicht“.
- Belegdatei wird VOR dem Commit ihrer Zeile abgelegt (beleg_speichern: tmp + os.replace): jede Zeile im Dump hat
  ihre Datei schon, wenn borg danach die Dateien liest. Spaeter hochgeladene Dateien ohne Zeile im Dump stoeren nicht.
- Einziges Fenster: ein Beleg wird nach Fristablauf zwischen Dump und borg geloescht -> nur dann (Frist abgelaufen)
  ein Hinweis statt Fehler.
Tests: test_buchhaltung_b3b.py::test_gleichzeitige_buchung_waehrend_sicherung, ..._kennzahlen_ein_schnappschuss_pg.
"""
import hashlib
import json
import os

from omn import buchhaltung as B
from omn import eigenleistung_wiederherstellung as EW
from omn import jahresabschluss as J
from omn import veroeffentlichung as V
from omn.extensions import db
from omn.models import (Beleg, Buchung, FinAbgleich, FinAbgleichWiderruf, FinJahresabschluss, FinKettenanker,
                        Rechtstraeger)

FORMAT = 1


def _tabellen_da():
    return db.inspect(db.engine).has_table('buchung') and db.inspect(db.engine).has_table('rechtstraeger')


def kennzahlen():
    """Die Kennzahl-Datei als dict (nur JSON-Grundtypen)."""
    erg = {'format': FORMAT, 'zeitpunkt': B.jetzt().isoformat(), 'rechtstraeger': {}, 'belege': []}
    if not _tabellen_da():
        return erg
    for rt in Rechtstraeger.query.order_by(Rechtstraeger.id):
        feste = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest').order_by(Buchung.kette_nr).all()
        letzte = feste[-1] if feste else None
        je_jahr = {}
        for b in feste:
            je_jahr[str(b.jahr)] = je_jahr.get(str(b.jahr), 0) + 1
        anker = (FinKettenanker.query.filter(FinKettenanker.rechtstraeger_id == rt.id,
                                             FinKettenanker.versendet_am.isnot(None))
                 .order_by(FinKettenanker.versendet_am.desc()).first())
        erg['rechtstraeger'][rt.kurz] = {
            'name': rt.name, 'anzahl': len(feste), 'summe_cent': sum(b.betrag_cent for b in feste),
            'anzahl_je_jahr': je_jahr, 'kette_nr': letzte.kette_nr if letzte else 0,
            'pruefsumme': letzte.pruefsumme if letzte else None, 'nummer': B.nummer(letzte) if letzte else None,
            'abschluesse': {str(a.jahr): a.pruefsumme for a in FinJahresabschluss.query.filter_by(rechtstraeger_id=rt.id)},
            'abgleiche': sorted(a.id for a in FinAbgleich.query.filter_by(rechtstraeger_id=rt.id)),
            'widerrufe': sorted(w.abgleich_id for w in FinAbgleichWiderruf.query.filter_by(rechtstraeger_id=rt.id)),
            'anker_versendet': ({'kette_nr': anker.kette_nr, 'pruefsumme': anker.pruefsumme,
                                 'datum': anker.datum.isoformat()} if anker else None),
            'veroeffentlichung': V.kennzahlen_rt('fin', rt),       # Stufe B4a: Staende + Dateien (SHA-256)
        }
    erg['belege'] = [[x.id, x.sha256, x.geloescht_am is not None] for x in Beleg.query.order_by(Beleg.id)]
    erg['eigenleistung'] = EW.kennzahlen()        # Stufe EL3a: im selben Schnappschuss (REPEATABLE READ)
    return erg


def kennzahlen_schreiben(pfad):
    """Schreibt die Kennzahl-Datei. PostgreSQL: alle Abfragen in EINER Transaktion REPEATABLE READ, READ ONLY -- also ein
    einziger Schnappschuss (Auflage 05.12.2026, konsistenter Sicherungsstand). Bei READ COMMITTED saehe jede Abfrage
    ihren eigenen Stand; das waere wegen der Praefix-Pruefung zwar unschaedlich, ist so aber beweisbar sauber."""
    if db.engine.dialect.name == 'postgresql':
        db.session.rollback()                     # frische Transaktion, damit die Isolationsstufe greift
        db.session.connection(execution_options={'isolation_level': 'REPEATABLE READ', 'postgresql_readonly': True})
    try:
        daten = kennzahlen()
    finally:
        db.session.rollback()
    tmp = pfad + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(daten, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, pfad)
    return daten


def _sha256(pfad):
    h = hashlib.sha256()
    with open(pfad, 'rb') as f:
        for stueck in iter(lambda: f.read(1 << 20), b''):
            h.update(stueck)
    return h.hexdigest()


def _anker_lesen(text):
    """'kette_nr:pruefsumme' (z. B. aus der Kettenanker-Mail) -> (int, str)."""
    nr, _, summe = (text or '').strip().partition(':')
    if not nr.isdigit() or len(summe) != 64:
        raise ValueError(f'Anker „{text}“ nicht lesbar – erwartet Ketten-Nr.:Prüfsumme (64 Zeichen).')
    return int(nr), summe.lower()


def pruefen(kenn, beleg_wurzel, anker=None, el_wurzel=None):
    """Prueft die (wiederhergestellte) Datenbank der laufenden App gegen die Kennzahl-Datei `kenn` (dict oder None)
    und die Belegdateien unter `beleg_wurzel`. anker: optional 'kette_nr:pruefsumme' (Rechtstraeger = der erste),
    z. B. aus der letzten Kettenanker-Mail. el_wurzel: Ordner der Eigenleistungs-Dateien (instance/eigenleistung im
    entpackten Archiv; Stufe EL3a). Liefert {'ok', 'fehler', 'hinweise', 'zahlen', 'eigenleistung'}; aendert nichts."""
    fehler, hinweise, zahlen = [], [], {}
    if kenn is None:
        fehler.append('Kennzahl-Datei der Sicherung fehlt – der Vergleich mit dem Sicherungszeitpunkt ist nicht möglich.')
        kenn = {'rechtstraeger': {}, 'belege': []}
    elif kenn.get('format') != FORMAT:
        fehler.append(f'Kennzahl-Datei hat ein unbekanntes Format ({kenn.get("format")}).')
    if not _tabellen_da():
        if kenn['rechtstraeger']:
            fehler.append('In der wiederhergestellten Datenbank fehlen die Tabellen der Finanzverwaltung.')
        return _ergebnis(fehler, [*hinweise, 'Finanzverwaltung nicht eingerichtet – nichts zu prüfen.'], zahlen)
    rts = {rt.kurz: rt for rt in Rechtstraeger.query.order_by(Rechtstraeger.id)}
    for kurz, soll in kenn['rechtstraeger'].items():
        rt = rts.get(kurz)
        if rt is None:
            fehler.append(f'Rechtsträger {kurz} fehlt in der Wiederherstellung.')
            continue
        fehler += [f'{kurz}: {f}' for f in _rt_gegen_kennzahlen(rt, soll)]
    for kurz, rt in rts.items():
        from omn import zahlungseingang as Z
        fehler += [f'{kurz}: {f}' for f in B.kette_pruefen(rt) + B.nummern_pruefen(rt) + Z.anker_pruefen(rt)
                   + J.pruefen(rt)]
        feste = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest').count()
        zahlen[kurz] = {'buchungen': feste, 'abschluesse': FinJahresabschluss.query.filter_by(
            rechtstraeger_id=rt.id).count(), 'abgleiche': FinAbgleich.query.filter_by(rechtstraeger_id=rt.id).count()}
        soll = kenn['rechtstraeger'].get(kurz)
        if soll is not None and feste > soll['anzahl']:
            hinweise.append(f'{kurz}: {feste - soll["anzahl"]} Buchung(en) kamen zwischen Kennzahl-Datei und Dump '
                            'dazu (in der Kette mitgeprüft).')
    if anker:
        nr, summe = _anker_lesen(anker)
        rt = next(iter(rts.values()), None)
        b = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest', kette_nr=nr).first() if rt else None
        if b is None:
            hinweise.append(f'Angegebener Anker (Kette Nr. {nr}) ist neuer als diese Sicherung – nicht prüfbar.')
        elif b.pruefsumme != summe:
            fehler.append(f'Angegebener Anker (Kette Nr. {nr}) passt nicht zur wiederhergestellten Kette.')
    fehler += _belege_pruefen(kenn['belege'], beleg_wurzel, zahlen, hinweise)
    el = EW.pruefen(kenn.get('eigenleistung'), el_wurzel)       # Stufe EL3a (Auflagen A1, A4, A5)
    fehler += [f'Eigenleistung: {f}' for f in el['fehler']]
    hinweise += [f'Eigenleistung: {h}' for h in el['hinweise']]
    return {**_ergebnis(fehler, hinweise, zahlen), 'eigenleistung': el}


def _rt_gegen_kennzahlen(rt, soll):
    fehler = []
    bis = soll['kette_nr']
    teil = Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                Buchung.kette_nr <= bis).order_by(Buchung.kette_nr).all()
    if len(teil) != soll['anzahl']:
        fehler.append(f'{len(teil)} Buchungen bis Kette Nr. {bis} wiederhergestellt, gesichert waren {soll["anzahl"]}.')
    if sum(b.betrag_cent for b in teil) != soll['summe_cent']:
        fehler.append(f'Summe der Buchungen bis Kette Nr. {bis}: {B.euro(sum(b.betrag_cent for b in teil))} statt '
                      f'{B.euro(soll["summe_cent"])}.')
    if bis and (not teil or teil[-1].kette_nr != bis or teil[-1].pruefsumme != soll['pruefsumme']):
        fehler.append(f'Kettenende {soll["nummer"]} (Nr. {bis}) stimmt nicht mit der Sicherung überein.')
    je_jahr = {}
    for b in teil:
        je_jahr[str(b.jahr)] = je_jahr.get(str(b.jahr), 0) + 1
    if je_jahr != soll['anzahl_je_jahr']:
        fehler.append(f'Buchungen je Jahr {je_jahr} statt {soll["anzahl_je_jahr"]}.')
    da = {str(a.jahr): a.pruefsumme for a in FinJahresabschluss.query.filter_by(rechtstraeger_id=rt.id)}
    for jahr, summe in soll['abschluesse'].items():
        if da.get(jahr) != summe:
            fehler.append(f'Jahresabschluss {jahr} fehlt oder hat eine andere Prüfsumme.')
    abgl = {a.id for a in FinAbgleich.query.filter_by(rechtstraeger_id=rt.id)}
    if set(soll['abgleiche']) - abgl:
        fehler.append(f'Kontenabgleiche fehlen: {sorted(set(soll["abgleiche"]) - abgl)}.')
    wid = {w.abgleich_id for w in FinAbgleichWiderruf.query.filter_by(rechtstraeger_id=rt.id)}
    if set(soll['widerrufe']) - wid:
        fehler.append(f'Ungültigerklärungen fehlen (Abgleich {sorted(set(soll["widerrufe"]) - wid)}).')
    fehler += V.wiederherstellung_pruefen('fin', rt, soll.get('veroeffentlichung'))
    anker = soll.get('anker_versendet')
    if anker:
        b = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest', kette_nr=anker['kette_nr']).first()
        if b is None or b.pruefsumme != anker['pruefsumme']:
            fehler.append(f'Zuletzt per Mail versandter Kettenanker ({anker["datum"]}, Nr. {anker["kette_nr"]}) passt '
                          'nicht zur wiederhergestellten Kette.')
    return fehler


def _belege_pruefen(soll, wurzel, zahlen, hinweise):
    fehler = []
    da = {x.id: x for x in Beleg.query.all()}
    for bid, sha, _ in soll:
        x = da.get(bid)
        if x is None or x.sha256 != sha:
            fehler.append(f'Beleg {bid} fehlt in der Datenbank oder hat eine andere Prüfsumme.')
    geprueft = 0
    for x in sorted(da.values(), key=lambda x: x.id):
        if x.geloescht_am is not None:
            continue
        pfad = os.path.join(wurzel, x.pfad)
        if not os.path.exists(pfad) and x.aufbewahren_bis < B.heute():
            # Einziges Zeitfenster der Sicherung: Beleg nach Fristablauf geloescht ZWISCHEN Dump (Zeile noch ohne
            # Loeschvermerk) und Dateisicherung (Datei schon weg). Nur bei abgelaufener Frist zulaessig -> Hinweis.
            hinweise.append(f'Beleg {x.id} „{x.original_name}“: Datei fehlt, Aufbewahrungsfrist '
                            f'({x.aufbewahren_bis:%d.%m.%Y}) ist abgelaufen – vermutlich während der Sicherung '
                            'fristgerecht gelöscht.')
        elif not os.path.exists(pfad):
            fehler.append(f'Beleg {x.id} „{x.original_name}“: Datei fehlt in der Sicherung.')
        elif _sha256(pfad) != x.sha256:
            fehler.append(f'Beleg {x.id} „{x.original_name}“: Datei in der Sicherung hat eine andere Prüfsumme.')
        else:
            geprueft += 1
    zahlen['belegdateien_ok'] = geprueft
    return fehler


def _ergebnis(fehler, hinweise, zahlen):
    return {'ok': not fehler, 'fehler': fehler, 'hinweise': hinweise, 'zahlen': zahlen}


ERGEBNIS_DATEI = 'finanzen_wiederherstellung.json'
ERGEBNIS_ALTER_TAGE = 9          # woechentlicher Restore-Check (dienstags) + Puffer


def letztes_ergebnis(instance_path):
    """Gespeichertes Ergebnis des letzten Tests (fuer Server-Ampel + Pruefseite) oder None."""
    pfad = os.path.join(instance_path, ERGEBNIS_DATEI)
    if not os.path.exists(pfad):
        return None
    try:
        with open(pfad, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {'ok': False, 'fehler': ['Ergebnisdatei nicht lesbar'], 'hinweise': [], 'zeitpunkt': None}
