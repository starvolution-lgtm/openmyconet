"""zahlungseingang.py -- Finanzverwaltung Stufe B2 (03.12.2026): Zahlungen von aussen automatisch verbuchen.

Spezifikation (Kontrollzentrum 03_Website_Backend/Buchhaltung): B5, B8, V2.4–V2.7, V2.15 Nr. 1–3. Kurzfassung:
- Jede bestaetigte PayPal-Meldung wird ZUERST roh gespeichert (`zahlungseingang` je Transaktion +
  `zahlungseingang_meldung` je Meldung) und committet; erst dann wird verarbeitet. Ueberweisungen („Überweisung
  eingegangen“ im Admin) laufen ueber denselben Weg.
- Verarbeiten = EINE Transaktion, beliebig oft wiederholbar: die Meldungen werden nach PayPal-Zeitstempel
  nachgespielt, jede Folgebuchung hat einen eindeutigen Bezug (quelle + quelle_ref, UNIQUE in der DB), schon
  vorhandene werden uebersprungen. Passt alles zu einer angenommenen Sporist-Anfrage (und Zahlungen sind
  freigegeben) -> Platz + Sporist-Zahlung + Einnahme + Gebuehr; sonst -> „ungeklaerter Eingang“ + Gebuehr.
- Rechnung, PDF und Mails sind eigene wiederholbare Schritte (`fin_nacharbeit`): Buchung und Zahlung stehen fest,
  auch wenn PDF oder Mail scheitern. Eine vergebene Rechnungsnummer wird nie neu vergeben.
- Klaeren eines ungeklaerten Eingangs: zuordnen (Klaerung in eine Einnahme-Kategorie bzw. als Sporist-Beitrag mit
  Freischaltung) oder zurueckzahlen (Ueberweisung; PayPal-Erstattungen kommen automatisch als Meldung zurueck).
- Taeglich (`flask finanzen-taeglich`): liegengebliebene Eingaenge + Nacharbeit wiederholen, Pruefung speichern
  (Server-Ampel), Kettenanker speichern und woechentlich per Mail an Robby.

Sperr-Reihenfolge (keine gegenseitige Blockade): Zahlungseingang -> sporist_kontingent (aufsteigend) -> Rechtstraeger.
Zeiten: alle neuen Tabellen tz-aware (timestamptz), Foerderer-Spalten bleiben naiv-UTC (zeit.utcnow()).
"""
import hashlib
import io
import json
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import FileStorage

from omn import buchhaltung as B
from omn import einstellungen as E
from omn import sporist
from omn.extensions import db
from omn.models import (Beleg, Buchung, FinKategorie, FinKettenanker, FinKonto, FinNacharbeit, FinPrueflauf, Foerderer,
                        RechnungsZaehler, Rechtstraeger, SporistZahlung, Zahlungseingang, ZahlungseingangMeldung)
from omn.zeit import utcnow

logger = logging.getLogger(__name__)

SYSTEM = 'system'
KONTO_ART = {'paypal': 'paypal', 'ueberweisung': 'bank'}
HAUPT_QUELLEN = ('sporist_zahlung', 'paypal', 'ueberweisung')
OHNE_GELD = ('Pending', 'In-Progress', 'Processed', 'Created', 'Denied', 'Failed', 'Voided', 'Expired')
NACHARBEIT_MAX = 3            # danach Hinweis unter „Steht an“ + Mail an Robby (V2.15 Nr. 3)
ANKER_MAIL_TAGE = 7
ZUSTAND_TEXT = {'empfangen': 'Empfangen', 'wartet': 'Wartet (PayPal „ausstehend“)', 'verarbeitet': 'Verbucht',
                'ungeklaert': 'Ungeklärt', 'fehler': 'Fehler'}


class EingangFehler(ValueError):
    """Lesbarer Fehler fuer die Oberflaeche."""


class RechnungGesperrt(EingangFehler):
    """Zahlungs- und Rechnungsfreigabe ist aus: keine Rechnungsnummer, keine Rechnung (Nacharbeit wartet)."""


FREIGABE_WARTET = 'Wartet auf die Zahlungs- und Rechnungsfreigabe (Einstellungen).'


class _Unklar(Exception):
    """Abfolge passt nicht -> Eingang bleibt ungeklaert (ohne Buchung), Robby sieht den Grund."""


def jetzt():
    return datetime.now(timezone.utc).replace(microsecond=0)


def berlin_zeit(zeitpunkt):
    """Anzeige in deutscher Zeit (gespeichert wird UTC)."""
    if zeitpunkt.tzinfo is None:
        zeitpunkt = zeitpunkt.replace(tzinfo=timezone.utc)
    return zeitpunkt.astimezone(sporist.BERLIN).strftime('%d.%m.%Y %H:%M')


def berlin_datum(zeitpunkt):
    return zeitpunkt.astimezone(sporist.BERLIN).date()


# --------------------------------------------------------------------------------------------------------------
# PayPal-Meldung lesen und roh speichern
# --------------------------------------------------------------------------------------------------------------

_MONATE = {m: i for i, m in enumerate(('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov',
                                       'Dec'), start=1)}
_ZONEN = {'PST': -8, 'PDT': -7, 'GMT': 0, 'UTC': 0}


def paypal_zeit(text):
    """PayPal payment_date („10:12:13 Dec 03, 2026 PST“) -> tz-aware UTC, sonst None."""
    m = re.match(r'\s*(\d{1,2}):(\d{2}):(\d{2})\s+(\w{3})\.?\s+(\d{1,2}),\s+(\d{4})\s+(\w+)', text or '')
    if not m or m.group(4) not in _MONATE or m.group(7) not in _ZONEN:
        return None
    h, mi, se, mon, tag, jahr, zone = m.groups()
    lokal = datetime(int(jahr), _MONATE[mon], int(tag), int(h), int(mi), int(se),
                     tzinfo=timezone(timedelta(hours=_ZONEN[zone])))
    return lokal.astimezone(timezone.utc)


def _cent(text):
    """'12.34' / '-1.50' -> int Cent; leer/ungueltig -> None."""
    try:
        wert = float((text or '').strip())
    except ValueError:
        return None
    if wert != wert:        # NaN
        return None
    return round(wert * 100)


def _sporist_zum_token(token):
    if not token:
        return None
    return Foerderer.query.filter_by(token=token, typ='foerderer').first()


def paypal_meldung_speichern(form):
    """Eine von PayPal bestaetigte Meldung roh speichern (mit Commit). Liefert (eingang, neu) -- neu=False, wenn
    genau diese Meldung schon da war (PayPal wiederholt IPNs). Wirft EingangFehler bei unbrauchbarer Meldung."""
    txn = (form.get('txn_id') or '').strip()
    status = (form.get('payment_status') or '').strip()
    if not txn or not status:
        raise EingangFehler('Meldung ohne Transaktion oder Status.')
    referenz = (form.get('parent_txn_id') or '').strip() or txn
    zeitpunkt = paypal_zeit(form.get('payment_date')) or jetzt()
    roh = json.dumps(dict(form), ensure_ascii=False, sort_keys=True)

    e = Zahlungseingang.query.filter_by(referenz=referenz).first()
    if e is None:
        try:
            with db.session.begin_nested():
                e = Zahlungseingang(quelle='paypal', referenz=referenz, zustand='empfangen', versuche=0,
                                    empfangen_am=jetzt())
                db.session.add(e)
        except IntegrityError:            # gleichzeitig von einer zweiten Meldung angelegt
            e = Zahlungseingang.query.filter_by(referenz=referenz).one()
    doppelt = ZahlungseingangMeldung.query.filter_by(txn_id=txn, status=status).filter(
        (ZahlungseingangMeldung.zeitpunkt == zeitpunkt) | (ZahlungseingangMeldung.rohdaten == roh)).first()
    if doppelt is not None:
        db.session.rollback()
        return e, False
    try:
        with db.session.begin_nested():
            db.session.add(ZahlungseingangMeldung(eingang_id=e.id, txn_id=txn, status=status, zeitpunkt=zeitpunkt,
                                                  betrag_cent=_cent(form.get('mc_gross')),
                                                  gebuehr_cent=_cent(form.get('mc_fee')), rohdaten=roh,
                                                  empfangen_am=jetzt()))
    except IntegrityError:
        db.session.rollback()
        return Zahlungseingang.query.filter_by(referenz=referenz).one(), False
    if txn == referenz:
        _hauptdaten_uebernehmen(e, form, zeitpunkt)
    e.zustand = 'empfangen'
    db.session.commit()
    return e, True


def _hauptdaten_uebernehmen(e, form, zeitpunkt):
    """Betrag, Waehrung, Gebuehr, Zahler aus der Meldung der Ursprungstransaktion (V2.15 Nr. 1: Originalbetrag,
    Waehrung, EUR-Betrag, Kurs + Quelle). Ohne gutgeschriebenen EUR-Betrag bleibt betrag_eur_cent leer."""
    e.token = (form.get('custom') or '').strip()[:128] or e.token
    eintrag = _sporist_zum_token(e.token)
    if eintrag is not None:
        e.foerderer_id = eintrag.id
    waehrung = (form.get('mc_currency') or '').strip().upper()[:3] or None
    brutto = _cent(form.get('mc_gross'))
    e.waehrung = waehrung
    e.betrag_original_cent = abs(brutto) if brutto is not None else None
    if waehrung == 'EUR':
        e.betrag_eur_cent = e.betrag_original_cent
        gebuehr = _cent(form.get('mc_fee'))
        e.gebuehr_cent = abs(gebuehr) if gebuehr else 0
        e.kurs, e.kurs_quelle = None, None
    elif (form.get('settle_currency') or '').strip().upper() == 'EUR' and _cent(form.get('settle_amount')):
        # PayPal hat umgerechnet: settle_amount ist das, was tatsaechlich gutgeschrieben wurde (Gebuehr schon ab)
        e.betrag_eur_cent = abs(_cent(form.get('settle_amount')))
        e.gebuehr_cent = 0
        e.kurs = (form.get('exchange_rate') or '').strip()[:20] or None
        e.kurs_quelle = 'paypal'
    zahler = ' '.join(x for x in ((form.get('first_name') or '').strip(), (form.get('last_name') or '').strip()) if x)
    mail = (form.get('payer_email') or '').strip()
    e.zahler = (f'{zahler} <{mail}>' if zahler and mail else zahler or mail)[:200] or None
    e.zahlungsdatum = berlin_datum(zeitpunkt)


# --------------------------------------------------------------------------------------------------------------
# Verarbeiten (eine Transaktion, wiederholbar)
# --------------------------------------------------------------------------------------------------------------

def rt_sicherstellen():
    """Grunddaten beim allerersten Eingang anlegen. Zwei gleichzeitige erste Eingaenge: der zweite scheitert am
    UNIQUE von rechtstraeger.kurz (PostgreSQL wartet dafuer das Commit des ersten ab) und nimmt dessen Daten."""
    if B.rechtstraeger() is None:
        try:
            with db.session.begin_nested():
                B.grunddaten_sicherstellen(von=SYSTEM)
        except IntegrityError:
            pass
    rt = B.rechtstraeger()
    if rt is None:
        raise B.BuchungsFehler('Finanz-Grunddaten fehlen.')
    return rt


def _konto(rt, art):
    k = FinKonto.query.filter_by(rechtstraeger_id=rt.id, art=art, aktiv=True).order_by(FinKonto.sort, FinKonto.id).first()
    if k is None:
        raise B.BuchungsFehler(f'Es gibt kein aktives Konto der Art „{art}“.')
    return k


def _kategorie(schluessel):
    k = FinKategorie.query.filter_by(schluessel=schluessel).first()
    if k is None:
        raise B.BuchungsFehler(f'Kategorie „{schluessel}“ fehlt.')
    return k


def _gibt_es(quelle, ref):
    return Buchung.query.filter_by(quelle=quelle, quelle_ref=ref).first()


def _buchung(rt, e, beschreibung, **werte):
    """Neue automatische Buchung: angelegt und sofort festgeschrieben (danach unveraenderbar)."""
    b = Buchung(rechtstraeger_id=rt.id, status='entwurf', erfasst_am=jetzt(), erfasst_von=SYSTEM,
                zahlungseingang_id=e.id if e is not None else None, beschreibung=beschreibung, **werte)
    db.session.add(b)
    db.session.flush()
    B.festschreiben([b], SYSTEM)
    return b


def haupt_buchung(e):
    """Die Buchung des eigentlichen Eingangs (Einnahme bzw. ungeklaerter Eingang) oder None."""
    return (Buchung.query.filter(Buchung.zahlungseingang_id == e.id, Buchung.status == 'fest',
                                 Buchung.vorgang.in_(('einnahme', 'ungeklaert')), Buchung.quelle.in_(HAUPT_QUELLEN))
            .order_by(Buchung.kette_nr).first())


def eintrag_von(e):
    if e.foerderer_id:
        return db.session.get(Foerderer, e.foerderer_id)
    return _sporist_zum_token(e.token)


def verarbeiten(eingang_id):
    """Verarbeitet einen Eingang (mit Commit) und fuehrt danach die Nacharbeit aus. Liefert den neuen Zustand."""
    try:
        e = db.session.query(Zahlungseingang).filter_by(id=eingang_id).with_for_update().one()
        e.versuche = (e.versuche or 0) + 1
        neue_nacharbeit = _verarbeiten(e)
        e.verarbeitet_am = jetzt()
        e.letzter_fehler = None
        db.session.commit()
    except Exception as f:          # alles zurueck, Eingang bleibt gespeichert -> spaeter erneut
        db.session.rollback()
        logger.exception('Zahlungseingang %s nicht verarbeitet', eingang_id)
        e = db.session.get(Zahlungseingang, eingang_id)
        war = e.zustand
        e.versuche = (e.versuche or 0) + 1
        e.zustand = 'fehler'
        e.letzter_fehler = f'{type(f).__name__}: {f}'[:2000]
        db.session.commit()
        if war != 'fehler':
            _admin_mail_direkt(f'Zahlungseingang NICHT verarbeitet: {e.referenz}', 'Zahlungseingang mit Fehler', [
                f'Der Zahlungseingang {e.referenz} ist gespeichert, konnte aber nicht verbucht werden.',
                f'Fehler: {e.letzter_fehler}',
                'Der tägliche Lauf versucht es erneut; im Admin gibt es den Knopf „Erneut verarbeiten“.'],
                f'/admin/buchhaltung/eingang/{e.id}')
        return 'fehler'
    nacharbeit_ausfuehren(neue_nacharbeit)
    if e.foerderer_id and e.zustand == 'verarbeitet':
        try:
            sporist.umsatz_warnungen_pruefen()
        except Exception:
            logger.exception('Umsatzwarnung nicht geprueft')
    return e.zustand


def _verarbeiten(e):
    """Spielt die Meldungen nach PayPal-Zeitstempel nach; liefert die IDs neuer Nacharbeit. Ohne Commit."""
    rt = rt_sicherstellen()
    neu = []
    unklar = letzte = None
    if e.quelle == 'ueberweisung':
        try:
            neu += _haupt(e, rt, None)
        except _Unklar as u:
            unklar = str(u)
    else:
        meldungen = (ZahlungseingangMeldung.query.filter_by(eingang_id=e.id)
                     .order_by(ZahlungseingangMeldung.zeitpunkt, ZahlungseingangMeldung.id).all())
        for m in meldungen:
            try:
                if m.status == 'Completed' and m.txn_id == e.referenz:
                    neu += _haupt(e, rt, m)
                elif m.status in ('Refunded', 'Reversed'):
                    neu += _rueck(e, rt, m)
                elif m.status == 'Canceled_Reversal':
                    neu += _wieder(e, rt, m)
                elif m.status in OHNE_GELD:
                    continue
                else:
                    raise _Unklar(f'Unbekannter PayPal-Status „{m.status}“.')
            except _Unklar as u:
                unklar = str(u)
                break                 # spaetere Meldungen haengen von dieser ab -> erst klaeren
        letzte = meldungen[-1].status if meldungen else None
    h = haupt_buchung(e)
    if unklar:
        e.zustand, e.grund = 'ungeklaert', unklar[:300]
    elif h is None and e.quelle == 'paypal' and letzte in ('Pending', 'In-Progress', 'Created'):
        e.zustand = 'wartet'
    elif h is None and e.quelle == 'paypal' and letzte in ('Denied', 'Failed', 'Voided', 'Expired'):
        e.zustand, e.grund = 'verarbeitet', f'Kein Geld eingegangen (PayPal: {letzte}).'
    else:
        e.zustand = _zustand_aus_buchungen(e)
    return neu


def _zustand_aus_buchungen(e):
    h = haupt_buchung(e)
    if h is not None and h.vorgang == 'ungeklaert' and B.ungeklaert_rest(h) > 0:
        return 'ungeklaert'
    if h is None and e.quelle == 'paypal':
        return 'ungeklaert' if e.grund else 'empfangen'
    return 'verarbeitet'


def sporist_grund(e, eintrag):
    """None, wenn der Eingang als Sporist-Beitrag verbucht werden darf; sonst der Grund (-> ungeklaert, V2.4)."""
    if eintrag is None:
        return 'Zahlung ohne Sporist-Bezug (z. B. freiwillige Zuwendung) – bitte zuordnen.'
    if eintrag.status not in ('angenommen', 'active', 'abgelaufen'):
        return f'Die Sporist-Anfrage „{eintrag.firma}“ hat den Status „{eintrag.status}“ (z. B. verfallen).'
    if not E.zahlungen_freigegeben():
        return sporist.PlatzFehler.TEXTE['gesperrt']
    if (e.waehrung or 'EUR') != 'EUR':
        return f'Fremdwährung {e.waehrung}.'
    betrag = e.betrag_eur_cent / 100
    # PayPal: der Betrag ist vorgegeben -> muss passen. Ueberweisung: Robby traegt den eingegangenen Betrag selbst
    # ein (Verlaengerung mit frei gewaehltem Beitrag), dort zaehlen nur die Beitragsgrenzen.
    if e.quelle == 'paypal' and abs(betrag - (eintrag.betrag or 0)) > 0.005:
        return f'Betrag {B.euro(e.betrag_eur_cent)} statt vereinbarter {B.euro(round((eintrag.betrag or 0) * 100))}.'
    if not sporist.beitrag_erlaubt(betrag):
        return 'Betrag außerhalb der Beitragsgrenzen ({} – {} €).'.format(*sporist.beitrag_grenzen())
    tag = e.zahlungsdatum or sporist.heute_berlin()
    if (eintrag.status == 'active' and eintrag.laeuft_ab_am
            and eintrag.laeuft_ab_am - sporist.ERINNERUNG_VORLAUF > tag):
        return (f'„{eintrag.firma}“ ist noch bis {eintrag.laeuft_ab_am.strftime("%d.%m.%Y")} bezahlt – '
                'mögliche doppelte Zahlung.')
    return None


def _haupt(e, rt, m):
    """Der eigentliche Eingang: Sporist-Beitrag oder ungeklaert, dazu die PayPal-Gebuehr."""
    if haupt_buchung(e) is not None:
        return []                         # schon verbucht (wiederholte Verarbeitung)
    if e.betrag_eur_cent is None:
        raise _Unklar(f'Fremdwährung {e.waehrung or "?"} ohne gutgeschriebenen EUR-Betrag – bitte den Betrag laut '
                      'Kontoauszug eintragen.')
    if not e.betrag_eur_cent or e.betrag_eur_cent <= 0:
        raise _Unklar('Betrag fehlt oder ist nicht positiv.')
    e.grund = None
    neu = []
    eintrag = eintrag_von(e)
    grund = sporist_grund(e, eintrag)
    if e.zahlungsdatum is not None and not B.jahr_offen(rt, e.zahlungsdatum.year):
        # B3: Eingang mit Datum in einem schon abgeschlossenen Jahr -> nie automatisch Umsatz; ungeklaert mit
        # heutigem Zahlungsdatum (Korrektur im laufenden Jahr), Robby entscheidet beim Klaeren.
        grund = (f'Zahlungsdatum {e.zahlungsdatum.strftime("%d.%m.%Y")} liegt im bereits abgeschlossenen Jahr '
                 f'{e.zahlungsdatum.year} – gebucht im laufenden Jahr. Bitte prüfen (fehlte er beim Kontenabgleich '
                 'zum 31.12.?) und zuordnen.')
    if grund is None:
        try:
            with db.session.begin_nested():
                _, neu = sporist_buchen(e, rt, eintrag, e.betrag_eur_cent, zeitpunkt=m.zeitpunkt if m else None)
        except sporist.PlatzFehler as f:
            grund = str(f)
    if grund is not None:
        neu = _ungeklaert_buchen(e, rt, grund)
    if e.gebuehr_cent:
        ref = e.referenz
        if _gibt_es('paypal-gebuehr', ref) is None:
            _buchung(rt, e, f'PayPal-Gebühr zu {ref}', vorgang='ausgabe', belegdatum=e.zahlungsdatum,
                     **B.folge_daten(rt, e.zahlungsdatum),
                     betrag_cent=e.gebuehr_cent, konto_id=_konto(rt, 'paypal').id,
                     kategorie_id=_kategorie('gebuehren').id, gegenpartei='PayPal',
                     quelle='paypal-gebuehr', quelle_ref=ref)
    return neu


def _ungeklaert_buchen(e, rt, grund):
    fremd = (e.waehrung or 'EUR') != 'EUR'
    b = Buchung(rechtstraeger_id=rt.id, status='entwurf', erfasst_am=jetzt(), erfasst_von=SYSTEM,
                zahlungseingang_id=e.id, vorgang='ungeklaert', belegdatum=e.zahlungsdatum,
                **B.folge_daten(rt, e.zahlungsdatum), betrag_cent=e.betrag_eur_cent,
                konto_id=_konto(rt, KONTO_ART[e.quelle]).id, gegenpartei=(e.zahler or '')[:160] or None,
                beschreibung=f'Ungeklärter Eingang: {grund}', quelle=e.quelle, quelle_ref=e.referenz,
                betrag_original_cent=e.betrag_original_cent if fremd else None, waehrung=e.waehrung if fremd else None,
                kurs=e.kurs if fremd else None, kurs_quelle=e.kurs_quelle if fremd else None)
    db.session.add(b)
    db.session.flush()
    B.festschreiben([b], SYSTEM)
    e.grund = grund[:300]
    weg = 'PayPal' if e.quelle == 'paypal' else 'Überweisung'
    n = nacharbeit_anlegen('mail_admin', f'zahlungseingang:{e.id}:ungeklaert', {
        'betreff': f'Ungeklärter Zahlungseingang: {B.euro(e.betrag_eur_cent)} ({weg})',
        'titel': 'Zahlung bitte klären',
        'zeilen': [f'Eingang {e.referenz} über {B.euro(e.betrag_eur_cent)} per {weg}'
                   + (f' von {e.zahler}' if e.zahler else '') + f' – gebucht als {B.nummer(b)} (ungeklärt).',
                   f'Grund: {grund}',
                   'Das Geld ist auf dem Konto, zählt aber noch nicht als Projektmittel. Bitte klären: zuordnen '
                   'oder zurückzahlen.'],
        'pfad': f'/admin/buchhaltung/eingang/{e.id}'})
    return [n.id]


def sporist_buchen(e, rt, eintrag, betrag_cent, zeitpunkt=None, klaerung_von=None, von=SYSTEM):
    """Platz belegen + Sporist-Zahlung + Laufzeit/Status/Rolle + festgeschriebene Einnahme (bzw. Klaerung eines
    ungeklaerten Eingangs) + Nacharbeit -- alles OHNE Commit in der laufenden Transaktion. Wirft PlatzFehler.
    Liefert (zahlung, [nacharbeit_ids])."""
    from omn.models import Nutzer
    from omn.roles import sporist_setzen

    # Einzige verbindliche Stelle (Robbys Auflage B2): ohne Freigabe weder Freischaltung noch Rechnung -- egal ob
    # automatisch, per Klaerung oder ueber einen kuenftigen Weg. Die Aufrufer pruefen vorher nur fuer den Text.
    if not E.zahlungen_freigegeben():
        raise sporist.PlatzFehler('gesperrt')
    zahlungsdatum = (klaerung_von.zahlungsdatum if klaerung_von is not None else e.zahlungsdatum) \
        or sporist.heute_berlin()
    heute = sporist.heute_berlin()
    verlaengert = eintrag.status == 'active' and eintrag.laeuft_ab_am and eintrag.laeuft_ab_am >= zahlungsdatum
    beginn = eintrag.laeuft_ab_am + timedelta(days=1) if verlaengert else max(zahlungsdatum, heute)
    ende = sporist.jahr_spaeter(beginn) - timedelta(days=1)
    erste = eintrag.status != 'active' and eintrag.aktiviert_am is None
    betrag = betrag_cent / 100
    platz = sporist.platz_sichern(eintrag, beginn.year, betrag, 'erstzahlung' if erste else 'verlaengerung',
                                  zustand='belegt', zahlungsjahr=zahlungsdatum.year, heute=heute,
                                  abzug_ungeklaert=betrag_cent if klaerung_von is not None else 0)
    art = 'paypal' if e.quelle == 'paypal' else 'ueberweisung'
    zahlung = SporistZahlung(foerderer_id=eintrag.id, betrag=betrag, art=art,
                             paypal_txn_id=e.referenz if e.quelle == 'paypal' else None,
                             bezahlt_am=zeitpunkt or datetime.combine(zahlungsdatum, datetime.min.time(),
                                                                      tzinfo=sporist.BERLIN),
                             zeitraum_von=beginn, zeitraum_bis=ende, erstellt_am=jetzt())
    db.session.add(zahlung)
    db.session.flush()
    platz.sporist_zahlung_id = zahlung.id
    eintrag.status = 'active'
    if erste:
        eintrag.aktiviert_am = utcnow()
    eintrag.status_geaendert_am = utcnow()
    eintrag.laeuft_ab_am = ende
    eintrag.erinnert_am = None
    eintrag.betrag = betrag
    # vorhandenes Konto gleich markieren; ein NEUES Konto (committet + Registrierungsmail) erst als Nacharbeit
    nutzer = Nutzer.query.filter_by(email=eintrag.email).first()
    sporist_setzen(nutzer)
    if nutzer and eintrag.nutzer_id is None:
        eintrag.nutzer_id = nutzer.id
    e.foerderer_id = eintrag.id

    text = (f'Sporist-Beitrag {eintrag.firma}, {beginn.strftime("%d.%m.%Y")} bis {ende.strftime("%d.%m.%Y")}')
    kat = _kategorie('sporist').id
    if klaerung_von is None:
        b = Buchung(rechtstraeger_id=rt.id, status='entwurf', erfasst_am=jetzt(), erfasst_von=von,
                    zahlungseingang_id=e.id, vorgang='einnahme', belegdatum=zahlungsdatum, zahlungsdatum=zahlungsdatum,
                    betrag_cent=betrag_cent, konto_id=_konto(rt, KONTO_ART[e.quelle]).id, kategorie_id=kat,
                    gegenpartei=eintrag.firma[:160], beschreibung=text, quelle='sporist_zahlung',
                    quelle_ref=str(zahlung.id))
    else:
        b = Buchung(rechtstraeger_id=rt.id, status='entwurf', erfasst_am=jetzt(), erfasst_von=von,
                    zahlungseingang_id=e.id, vorgang='klaerung', belegdatum=heute,
                    **B.folge_daten(rt, klaerung_von.zahlungsdatum, klaerung_von.tatsaechlich_am,
                                    klaerung_von.betrifft_jahr),
                    betrag_cent=betrag_cent, kategorie_id=kat, bezug_id=klaerung_von.id,
                    gegenpartei=eintrag.firma[:160], beschreibung=f'Klärung als {text}', quelle='sporist_zahlung',
                    quelle_ref=str(zahlung.id))
    db.session.add(b)
    db.session.flush()
    B.festschreiben([b], von)
    bezug = f'sporist_zahlung:{zahlung.id}'
    ids = [nacharbeit_anlegen('konto', bezug).id] if nutzer is None else []
    ids += [nacharbeit_anlegen('rechnung', bezug).id,
           nacharbeit_anlegen('mail_sporist', bezug, {'verlaengerung': not erste}).id,
           nacharbeit_anlegen('mail_admin', bezug, {
               'betreff': f'Sporist-Zahlung: {eintrag.firma} ({B.euro(betrag_cent)})',
               'titel': 'Sporist-Zahlung verbucht',
               'zeilen': [f'{eintrag.firma}: {B.euro(betrag_cent)} per '
                          f'{"PayPal" if art == "paypal" else "Überweisung"}'
                          + (f' (Transaktion {e.referenz})' if art == 'paypal' else '') + f', gebucht als {B.nummer(b)}.',
                          f'Veröffentlicht bis {ende.strftime("%d.%m.%Y")}; Rechnung und Mail an den Sporist folgen '
                          'automatisch (Stand unter Buchhaltung → Zahlungseingänge).'],
               'pfad': '/admin/foerderer'}).id]
    return zahlung, ids


def _rueck_ziele(e, haupt):
    """[(buchung, rest)] wovon eine Rueckbuchung abgezogen wird: erst der ungeklaerte Rest, dann Klaerungen
    (neueste zuerst) bzw. die Einnahme."""
    rt = db.session.get(Rechtstraeger, haupt.rechtstraeger_id)
    storniert = B.stornierte_ids(rt)

    def rest(b):
        return b.betrag_cent - sum(r.betrag_cent for r in Buchung.query.filter_by(
            bezug_id=b.id, vorgang='rueckerstattung', status='fest') if r.id not in storniert)
    if haupt.vorgang == 'einnahme':
        return [(haupt, rest(haupt))]
    ziele = [(haupt, B.ungeklaert_rest(haupt))]
    for k in (Buchung.query.filter_by(bezug_id=haupt.id, vorgang='klaerung', status='fest')
              .order_by(Buchung.kette_nr.desc())):
        if k.id not in storniert:
            ziele.append((k, rest(k)))
    return ziele


def _rueck(e, rt, m):
    """PayPal Refunded/Reversed: Rueckerstattung(en) zur Ursprungsbuchung + Gebuehr; Mail an Robby."""
    if _gibt_es('paypal-rueck', m.txn_id) is not None:
        return []
    haupt = haupt_buchung(e)
    if haupt is None:
        raise _Unklar(f'PayPal meldet „{m.status}“, aber zu {e.referenz} ist kein Eingang verbucht.')
    if (e.waehrung or 'EUR') != 'EUR':
        raise _Unklar('Rückbuchung einer Fremdwährungszahlung – bitte von Hand buchen (Betrag laut Kontoauszug).')
    betrag = abs(m.betrag_cent or 0)
    if betrag <= 0:
        raise _Unklar(f'PayPal meldet „{m.status}“ ohne Betrag.')
    ziele = _rueck_ziele(e, haupt)
    if sum(r for _, r in ziele) < betrag:
        raise _Unklar(f'Rückbuchung über {B.euro(betrag)} ist höher als der verbuchte Rest.')
    datum = berlin_datum(m.zeitpunkt)
    art = 'Rückbuchung (Käuferschutz/Konflikt)' if m.status == 'Reversed' else 'Rückerstattung'
    rest, i, sporist_ids = betrag, 0, []
    for ziel, frei in ziele:
        if rest <= 0:
            break
        teil = min(rest, frei)
        if teil <= 0:
            continue
        i += 1
        _buchung(rt, e, f'{art} zu {e.referenz} (PayPal {m.txn_id})', vorgang='rueckerstattung', belegdatum=datum, zahlungsdatum=datum, betrag_cent=teil,
                 konto_id=haupt.konto_id, bezug_id=ziel.id, gegenpartei=haupt.gegenpartei,
                 quelle='paypal-rueck', quelle_ref=m.txn_id if i == 1 else f'{m.txn_id}:{i}'
                 )
        if ziel.quelle == 'sporist_zahlung':
            sporist_ids.append(int(ziel.quelle_ref))
        rest -= teil
    _gebuehr_bewegung(e, rt, m, datum)
    zeilen = [f'PayPal meldet {art} über {B.euro(betrag)} zu {e.referenz}' + (f' ({e.zahler})' if e.zahler else '')
              + ' – automatisch als Rückerstattung gebucht.']
    if sporist_ids:
        zeilen.append('Betroffen ist ein Sporist-Beitrag. Der Eintrag bleibt sichtbar, bis du im Admin entscheidest; '
                      'unter „Steht an“ steht der Hinweis „Stornorechnung erstellen“.')
    n = nacharbeit_anlegen('mail_admin', f'zahlungseingang:{e.id}:rueck:{m.txn_id}', {
        'betreff': f'PayPal-{art}: {B.euro(betrag)} ({e.referenz})', 'titel': art, 'zeilen': zeilen,
        'pfad': f'/admin/buchhaltung/eingang/{e.id}'})
    return [n.id]


def _gebuehr_bewegung(e, rt, m, datum):
    """Gebuehr in einer Folgemeldung: negativ = erstattet (Rueckerstattung zur Gebuehren-Buchung), positiv = neu
    berechnet (eigene Ausgabe)."""
    g = m.gebuehr_cent or 0
    if g < 0:
        geb = _gibt_es('paypal-gebuehr', e.referenz)
        if geb is None or _gibt_es('paypal-gebuehr-rueck', m.txn_id) is not None:
            return
        frei = geb.betrag_cent - sum(r.betrag_cent for r in Buchung.query.filter_by(
            bezug_id=geb.id, vorgang='rueckerstattung', status='fest'))
        teil = min(-g, frei)
        if teil > 0:
            _buchung(rt, e, f'PayPal-Gebühr zurück zu {e.referenz}', vorgang='rueckerstattung', belegdatum=datum, zahlungsdatum=datum, betrag_cent=teil,
                     konto_id=geb.konto_id, bezug_id=geb.id, gegenpartei='PayPal', quelle='paypal-gebuehr-rueck',
                     quelle_ref=m.txn_id)
    elif g > 0 and _gibt_es('paypal-gebuehr', m.txn_id) is None:
        _buchung(rt, e, f'PayPal-Gebühr ({m.status}) zu {e.referenz}', vorgang='ausgabe', belegdatum=datum, zahlungsdatum=datum, betrag_cent=g,
                 konto_id=_konto(rt, 'paypal').id, kategorie_id=_kategorie('gebuehren').id, gegenpartei='PayPal',
                 quelle='paypal-gebuehr', quelle_ref=m.txn_id)


def _wieder(e, rt, m):
    """PayPal Canceled_Reversal: Rueckbuchung aufgehoben -> Wiedergutschrift wie die Ursprungsbuchung."""
    if _gibt_es('paypal-wieder', m.txn_id) is not None:
        return []
    haupt = haupt_buchung(e)
    if haupt is None or Buchung.query.filter_by(zahlungseingang_id=e.id, quelle='paypal-rueck').first() is None:
        raise _Unklar('PayPal hebt eine Rückbuchung auf, die hier nicht verbucht ist.')
    betrag = abs(m.betrag_cent or 0)
    if betrag <= 0:
        raise _Unklar('Wiedergutschrift ohne Betrag.')
    datum = berlin_datum(m.zeitpunkt)
    werte = dict(vorgang=haupt.vorgang, belegdatum=datum, zahlungsdatum=datum, betrag_cent=betrag,
                 konto_id=haupt.konto_id, gegenpartei=haupt.gegenpartei, quelle='paypal-wieder', quelle_ref=m.txn_id)
    if haupt.vorgang == 'einnahme':
        werte['kategorie_id'] = haupt.kategorie_id
    _buchung(rt, e, f'Wiedergutschrift zu {e.referenz} (Rückbuchung aufgehoben)', **werte)
    _gebuehr_bewegung(e, rt, m, datum)
    n = nacharbeit_anlegen('mail_admin', f'zahlungseingang:{e.id}:wieder:{m.txn_id}', {
        'betreff': f'PayPal: Rückbuchung aufgehoben ({e.referenz})', 'titel': 'Wiedergutschrift',
        'zeilen': [f'PayPal hat die Rückbuchung zu {e.referenz} aufgehoben: {B.euro(betrag)} wieder gutgeschrieben '
                   'und automatisch gebucht.'], 'pfad': f'/admin/buchhaltung/eingang/{e.id}'})
    return [n.id]


# --------------------------------------------------------------------------------------------------------------
# Ueberweisung + Admin-Aktionen
# --------------------------------------------------------------------------------------------------------------

def ueberweisung_erfassen(eintrag, betrag_cent, datum, von):
    """„Überweisung eingegangen“: Eingang speichern (Doppelschutz: gleicher Eintrag, Tag und Betrag) und
    verarbeiten. Liefert den Eingang."""
    if not betrag_cent or betrag_cent <= 0:
        raise EingangFehler('Bitte den eingegangenen Betrag angeben.')
    if datum is None or datum > sporist.heute_berlin():
        raise EingangFehler('Bitte das Datum laut Kontoauszug angeben (nicht in der Zukunft).')
    rt = B.rechtstraeger()
    if rt is not None and not B.jahr_offen(rt, datum.year):
        raise EingangFehler(f'Das Jahr {datum.year} ist abgeschlossen – eine Überweisung mit diesem Datum kann nicht '
                            'mehr erfasst werden. Bitte Datum und Kontoauszug prüfen.')
    referenz = f'ueberweisung:{eintrag.id}:{datum.isoformat()}:{betrag_cent}'
    e = Zahlungseingang(quelle='ueberweisung', referenz=referenz, zustand='empfangen', foerderer_id=eintrag.id,
                        token=eintrag.token, betrag_original_cent=betrag_cent, waehrung='EUR', betrag_eur_cent=betrag_cent,
                        gebuehr_cent=0, zahlungsdatum=datum, zahler=eintrag.firma[:200], versuche=0, empfangen_am=jetzt(),
                        erfasst_von=von)
    db.session.add(e)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise EingangFehler('Diese Überweisung (gleicher Tag, gleicher Betrag) ist schon erfasst.') from None
    verarbeiten(e.id)
    return db.session.get(Zahlungseingang, e.id)


def _eingang_sperren(e):
    return db.session.query(Zahlungseingang).filter_by(id=e.id).with_for_update().one()


def _grund_pruefen(grund):
    grund = (grund or '').strip()
    if len(grund) < 5:
        raise EingangFehler('Bitte eine Begründung angeben (mindestens 5 Zeichen).')
    return grund[:300]


def _offener_rest(e):
    h = haupt_buchung(e)
    if h is None or h.vorgang != 'ungeklaert':
        raise EingangFehler('Dieser Eingang hat keinen ungeklärten Betrag.')
    rest = B.ungeklaert_rest(h)
    if rest <= 0:
        raise EingangFehler('An diesem Eingang ist nichts mehr ungeklärt.')
    return h, rest


def klaeren_zuordnen(e, kategorie_id, betrag_cent, grund, von):
    """Ungeklaerten Betrag (ganz oder teilweise) einer Einnahme-Kategorie zuordnen (mit Commit)."""
    grund = _grund_pruefen(grund)
    e = _eingang_sperren(e)
    h, rest = _offener_rest(e)
    kat = db.session.get(FinKategorie, kategorie_id) if kategorie_id else None
    if kat is None or kat.art != 'einnahme' or not kat.aktiv:
        raise EingangFehler('Bitte eine Einnahme-Kategorie wählen.')
    if kat.schluessel == 'sporist':
        raise EingangFehler('Sporist-Beiträge bitte über „Als Sporist-Beitrag zuordnen“ (mit Freischaltung + Rechnung).')
    if not betrag_cent or betrag_cent <= 0 or betrag_cent > rest:
        raise EingangFehler(f'Betrag zwischen 0,01 € und {B.euro(rest)} angeben.')
    b = Buchung(rechtstraeger_id=h.rechtstraeger_id, status='entwurf', erfasst_am=jetzt(), erfasst_von=von,
                zahlungseingang_id=e.id, vorgang='klaerung', belegdatum=sporist.heute_berlin(),
                **B.folge_daten(db.session.get(Rechtstraeger, h.rechtstraeger_id), h.zahlungsdatum,
                                h.tatsaechlich_am, h.betrifft_jahr),
                betrag_cent=betrag_cent, kategorie_id=kat.id, bezug_id=h.id,
                gegenpartei=h.gegenpartei, beschreibung=f'Klärung: {grund}')
    db.session.add(b)
    db.session.flush()
    try:
        B.festschreiben([b], von)
    except B.BuchungsFehler as f:
        db.session.rollback()
        raise EingangFehler(str(f)) from None
    e.zustand = _zustand_aus_buchungen(e)
    db.session.commit()
    return b


def klaeren_sporist_moeglich(e):
    """(True, eintrag) oder (False, Grund) -- fuer den Knopf „Als Sporist-Beitrag zuordnen“."""
    if not E.zahlungen_freigegeben():
        return False, sporist.PlatzFehler.TEXTE['gesperrt']
    eintrag = eintrag_von(e)
    if eintrag is None:
        return False, 'Kein Sporist-Eintrag zu diesem Eingang bekannt.'
    if eintrag.status not in ('angenommen', 'active', 'abgelaufen', 'verfallen'):
        return False, f'Der Sporist-Eintrag hat den Status „{eintrag.status}“.'
    return True, eintrag


def klaeren_sporist(e, grund, von):
    """Ungeklaerten Rest als Sporist-Beitrag zuordnen: Platz, Laufzeit, Klaerung, Rechnung + Mail (mit Commit)."""
    grund = _grund_pruefen(grund)
    ok, eintrag = klaeren_sporist_moeglich(e)
    if not ok:
        raise EingangFehler(eintrag)
    e = _eingang_sperren(e)
    h, rest = _offener_rest(e)
    if not sporist.beitrag_erlaubt(rest / 100):
        raise EingangFehler('Der ungeklärte Betrag liegt außerhalb der Beitragsgrenzen ({} – {} €).'
                            .format(*sporist.beitrag_grenzen()))
    rt = db.session.get(Rechtstraeger, h.rechtstraeger_id)
    try:
        zahlung, ids = sporist_buchen(e, rt, eintrag, rest, klaerung_von=h, von=von)
    except (sporist.PlatzFehler, B.BuchungsFehler) as f:
        db.session.rollback()
        raise EingangFehler(f'Nicht zugeordnet: {f}') from None
    e.zustand = _zustand_aus_buchungen(e)
    e.grund = f'{e.grund or ""} · zugeordnet: {grund}'[:300]
    db.session.commit()
    nacharbeit_ausfuehren(ids)
    return zahlung


def klaeren_zurueck(e, betrag_cent, datum, grund, von):
    """Ueberweisung zurueckgezahlt: Rueckerstattung zum ungeklaerten Eingang (mit Commit). PayPal-Erstattungen
    kommen dagegen als Meldung von PayPal zurueck und werden automatisch gebucht."""
    grund = _grund_pruefen(grund)
    if e.quelle == 'paypal':
        raise EingangFehler('PayPal-Zahlungen bitte in PayPal erstatten – die Rückbuchung kommt automatisch.')
    e = _eingang_sperren(e)
    h, rest = _offener_rest(e)
    if not betrag_cent or betrag_cent <= 0 or betrag_cent > rest:
        raise EingangFehler(f'Betrag zwischen 0,01 € und {B.euro(rest)} angeben.')
    if datum is None or datum > sporist.heute_berlin() or datum < h.zahlungsdatum:
        raise EingangFehler('Bitte das Datum der Rücküberweisung angeben.')
    b = Buchung(rechtstraeger_id=h.rechtstraeger_id, status='entwurf', erfasst_am=jetzt(), erfasst_von=von,
                zahlungseingang_id=e.id, vorgang='rueckerstattung', belegdatum=datum, zahlungsdatum=datum,
                betrag_cent=betrag_cent, konto_id=h.konto_id, bezug_id=h.id, gegenpartei=h.gegenpartei,
                beschreibung=f'Zurückgezahlt: {grund}')
    db.session.add(b)
    db.session.flush()
    try:
        B.festschreiben([b], von)
    except B.BuchungsFehler as f:
        db.session.rollback()
        raise EingangFehler(str(f)) from None
    e.zustand = _zustand_aus_buchungen(e)
    db.session.commit()
    return b


def klaerung_zuruecknehmen(klaerung, grund, von):
    """Storno einer (nicht-Sporist-)Klaerung -> der Betrag ist wieder ungeklaert (mit Commit)."""
    if klaerung.vorgang != 'klaerung':
        raise EingangFehler('Das ist keine Klärung.')
    if klaerung.quelle:
        raise EingangFehler('Eine Sporist-Zuordnung wird nicht zurückgenommen – bei Bedarf Rückerstattung + '
                            'Stornorechnung.')
    e = db.session.get(Zahlungseingang, klaerung.zahlungseingang_id) if klaerung.zahlungseingang_id else None
    if e is not None:
        e = _eingang_sperren(e)
    try:
        B.stornieren(klaerung, grund, von, klaerung_erlaubt=True)
    except B.BuchungsFehler as f:
        db.session.rollback()
        raise EingangFehler(str(f)) from None
    if e is not None:
        e.zustand = _zustand_aus_buchungen(e)
    db.session.commit()


def eur_betrag_eintragen(e, betrag_cent, von):
    """Fremdwaehrung ohne EUR-Betrag: gutgeschriebenen Betrag laut Kontoauszug eintragen, dann verarbeiten."""
    if e.betrag_eur_cent is not None:
        raise EingangFehler('Der EUR-Betrag steht schon fest.')
    if not betrag_cent or betrag_cent <= 0:
        raise EingangFehler('Bitte den gutgeschriebenen EUR-Betrag angeben.')
    e = _eingang_sperren(e)
    e.betrag_eur_cent = betrag_cent
    e.gebuehr_cent = 0
    e.kurs_quelle = 'kontoauszug'
    if e.betrag_original_cent:
        e.kurs = f'{betrag_cent / e.betrag_original_cent:.6f}'
    e.erfasst_von = von
    db.session.commit()
    return verarbeiten(e.id)


def abhaken(e, grund, von):
    """Ungeklaerte Abfolge ohne Buchung (z. B. Rueckbuchung zu einer fremden Zahlung) als geprueft abhaken."""
    grund = _grund_pruefen(grund)
    e = _eingang_sperren(e)
    h = haupt_buchung(e)
    if h is not None and h.vorgang == 'ungeklaert' and B.ungeklaert_rest(h) > 0:
        db.session.rollback()
        raise EingangFehler('Es ist noch Geld ungeklärt – bitte zuordnen oder zurückzahlen.')
    e.zustand = 'verarbeitet'
    e.grund = f'Abgehakt von {von}: {grund}'[:300]
    db.session.commit()


# --------------------------------------------------------------------------------------------------------------
# Nacharbeit: Rechnung, Mails, Stornorechnung (wiederholbar)
# --------------------------------------------------------------------------------------------------------------

def nacharbeit_anlegen(art, bezug, daten=None):
    n = FinNacharbeit.query.filter_by(art=art, bezug=bezug).first()
    if n is None:
        n = FinNacharbeit(art=art, bezug=bezug, zustand='offen', versuche=0, erstellt_am=jetzt(),
                          daten=json.dumps(daten, ensure_ascii=False) if daten is not None else None)
        db.session.add(n)
        db.session.flush()
    return n


def nacharbeit_ausfuehren(ids=None):
    """Fuehrt offene/fehlgeschlagene Nacharbeit aus (ids=None: alle). Liefert (erledigt, fehler)."""
    q = FinNacharbeit.query.filter(FinNacharbeit.zustand != 'erledigt')
    if ids is not None:
        if not ids:
            return 0, 0
        q = q.filter(FinNacharbeit.id.in_(ids))
    erledigt = fehler = 0
    # Rechnung vor der Mail an den Sporist (die Mail enthaelt den Rechnungslink)
    reihe = {'konto': 0, 'rechnung': 0, 'stornorechnung': 0, 'mail_sporist': 1, 'mail_admin': 2}
    for n_id, _ in sorted(((n.id, reihe.get(n.art, 9)) for n in q.all()), key=lambda x: (x[1], x[0])):
        n = db.session.get(FinNacharbeit, n_id)
        try:
            _nacharbeit_eine(n)
            n = db.session.get(FinNacharbeit, n_id)
            n.zustand, n.erledigt_am, n.letzter_fehler = 'erledigt', jetzt(), None
            n.versuche = (n.versuche or 0) + 1
            db.session.commit()
            erledigt += 1
        except RechnungGesperrt:
            db.session.rollback()
            n = db.session.get(FinNacharbeit, n_id)
            n.zustand, n.letzter_fehler = 'offen', FREIGABE_WARTET      # kein Fehlversuch, keine Mail
            db.session.commit()
        except Exception as f:
            db.session.rollback()
            logger.exception('Nacharbeit %s (%s %s) fehlgeschlagen', n_id, n.art, n.bezug)
            n = db.session.get(FinNacharbeit, n_id)
            n.versuche = (n.versuche or 0) + 1
            n.zustand, n.letzter_fehler = 'fehler', f'{type(f).__name__}: {f}'[:2000]
            db.session.commit()
            fehler += 1
            if n.versuche == NACHARBEIT_MAX:
                _admin_mail_direkt(f'Nacharbeit scheitert: {NACHARBEIT_TEXT.get(n.art, n.art)} ({n.bezug})',
                                   'Bitte nachsehen', [
                                       f'„{NACHARBEIT_TEXT.get(n.art, n.art)}“ zu {n.bezug} ist {NACHARBEIT_MAX}-mal '
                                       'gescheitert. Die Buchung selbst steht fest.',
                                       f'Letzter Fehler: {n.letzter_fehler}'], '/admin/buchhaltung/eingaenge')
    return erledigt, fehler


NACHARBEIT_TEXT = {'konto': 'Sporist-Konto anlegen', 'rechnung': 'Rechnung', 'mail_sporist': 'Mail an den Sporist', 'mail_admin': 'Mail an dich',
                   'stornorechnung': 'Stornorechnung'}


def nacharbeit_titel(n):
    """Lesbarer Name eines Schritts (Mail an dich: mit Betreff)."""
    text = NACHARBEIT_TEXT.get(n.art, n.art)
    if n.art == 'mail_admin':
        betreff = _daten(n).get('titel')
        return f'{text} „{betreff}“' if betreff else text
    return text


def bezug_text(n):
    """Wozu gehoert der Schritt -- fuer Menschen statt 'sporist_zahlung:3'."""
    art, _, rest = n.bezug.partition(':')
    nr = rest.split(':')[0]
    if art == 'sporist_zahlung' and nr.isdigit():
        z = db.session.get(SporistZahlung, int(nr))
        f = db.session.get(Foerderer, z.foerderer_id) if z else None
        return f'{f.firma if f else "Sporist"}{" · " + z.rechnung_nr if z and z.rechnung_nr else ""}'
    if art == 'zahlungseingang' and nr.isdigit():
        e = db.session.get(Zahlungseingang, int(nr))
        return f'Zahlungseingang {e.referenz if e and e.quelle == "paypal" else (e.zahler if e else nr)}'
    if art == 'buchung' and nr.isdigit():
        b = db.session.get(Buchung, int(nr))
        return f'Rückerstattung {B.nummer(b)}' if b else n.bezug
    return n.bezug


def _daten(n):
    return json.loads(n.daten) if n.daten else {}


def _zahlung_aus(bezug):
    art, _, nr = bezug.partition(':')
    if art != 'sporist_zahlung' or not nr.isdigit():
        raise RuntimeError(f'Unbekannter Bezug {bezug}.')
    z = db.session.get(SporistZahlung, int(nr))
    if z is None:
        raise RuntimeError(f'Sporist-Zahlung {nr} gibt es nicht mehr.')
    return z


def _nacharbeit_eine(n):
    if n.art == 'konto':
        from omn.roles import nutzer_finden_oder_anlegen, sporist_setzen
        z = _zahlung_aus(n.bezug)
        eintrag = db.session.get(Foerderer, z.foerderer_id)
        nutzer = nutzer_finden_oder_anlegen(eintrag.ansprechpartner or eintrag.firma, eintrag.email, sprache='de')
        if nutzer is None:
            raise RuntimeError('Konto konnte nicht angelegt werden.')
        if eintrag.status == 'active':
            sporist_setzen(nutzer)
        if eintrag.nutzer_id is None:
            eintrag.nutzer_id = nutzer.id
    elif n.art == 'rechnung':
        _rechnung(n)
    elif n.art == 'mail_sporist':
        z = _zahlung_aus(n.bezug)
        r = FinNacharbeit.query.filter_by(art='rechnung', bezug=n.bezug).first()
        if not z.rechnung_nr or (r is not None and r.zustand != 'erledigt'):
            if not E.zahlungen_freigegeben():
                raise RechnungGesperrt(FREIGABE_WARTET)
            raise RuntimeError('Die Rechnung ist noch nicht fertig.')
        eintrag = db.session.get(Foerderer, z.foerderer_id)
        sporist._mail_veroeffentlicht(eintrag, z, _daten(n).get('verlaengerung', False), werfen=True)
    elif n.art == 'mail_admin':
        d = _daten(n)
        _admin_mail_direkt(d['betreff'], d['titel'], d['zeilen'], d.get('pfad'), werfen=True)
    elif n.art == 'stornorechnung':
        _stornorechnung(n)
    else:
        raise RuntimeError(f'Unbekannte Nacharbeit {n.art}.')


def rechnung_nr_vergeben():
    """Naechste Rechnungsnummer OMN-JJJJ-NNNN (Jahr in deutscher Zeit), Zaehlerzeile gesperrt. OHNE Commit.
    Ohne Zahlungs- und Rechnungsfreigabe wird keine Nummer vergeben (RechnungGesperrt)."""
    if not E.zahlungen_freigegeben():
        raise RechnungGesperrt(FREIGABE_WARTET)
    jahr = sporist.heute_berlin().year
    if db.session.get(RechnungsZaehler, jahr) is None:
        try:
            with db.session.begin_nested():
                db.session.add(RechnungsZaehler(jahr=jahr, zaehler=0))
        except IntegrityError:
            pass
    z = db.session.query(RechnungsZaehler).filter_by(jahr=jahr).with_for_update().one()
    db.session.refresh(z)
    z.zaehler = (z.zaehler or 0) + 1
    return f'OMN-{jahr}-{z.zaehler:04d}'


def _rechnung(n):
    from omn.foerderer import _rechnung_pdf_pfad
    z = _zahlung_aus(n.bezug)
    if not z.rechnung_nr:                 # Nummer + Schluessel einmalig, sofort committet -> nie neu vergeben
        z = db.session.query(SporistZahlung).filter_by(id=z.id).with_for_update().one()
        if not z.rechnung_nr:
            z.rechnung_nr = rechnung_nr_vergeben()
            z.rechnung_token = secrets.token_urlsafe(32)
            n.ergebnis = z.rechnung_nr
            db.session.commit()
    eintrag = db.session.get(Foerderer, z.foerderer_id)
    pfad = _rechnung_pdf_pfad(z.rechnung_nr)
    if not os.path.exists(pfad):          # aus den gespeicherten Daten neu erzeugen (V2.15 Nr. 3)
        sporist.rechnung_pdf(z, eintrag)
    b = _gibt_es('sporist_zahlung', str(z.id))
    if b is not None:
        _beleg_anhaengen(b, pfad, f'Rechnung_{z.rechnung_nr}.pdf')
    n.ergebnis = z.rechnung_nr


def _beleg_anhaengen(buchung, pfad, name):
    with open(pfad, 'rb') as f:
        inhalt = f.read()
    sha = hashlib.sha256(inhalt).hexdigest()
    if Beleg.query.filter_by(buchung_id=buchung.id, sha256=sha).first() is not None:
        return
    B.beleg_speichern(buchung, FileStorage(io.BytesIO(inhalt), filename=name), 'ausgangsrechnung', SYSTEM)


def stornorechnung_offen(rt):
    """[(sporist_zahlung, rueckerstattung)] -- Rueckerstattungen zu Sporist-Beitraegen ohne Stornorechnung."""
    erg = []
    for r in Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                  Buchung.vorgang == 'rueckerstattung'):
        o = db.session.get(Buchung, r.bezug_id) if r.bezug_id else None
        if o is None or o.quelle != 'sporist_zahlung':
            continue
        if FinNacharbeit.query.filter_by(art='stornorechnung', bezug=f'buchung:{r.id}').first() is None:
            z = db.session.get(SporistZahlung, int(o.quelle_ref))
            if z is not None:
                erg.append((z, r))
    return erg


def stornorechnung_anlegen(rueck, von):
    """Knopf „Stornorechnung erstellen“ zu einer Rueckerstattung eines Sporist-Beitrags (mit Commit)."""
    o = db.session.get(Buchung, rueck.bezug_id) if rueck.bezug_id else None
    if rueck.vorgang != 'rueckerstattung' or o is None or o.quelle != 'sporist_zahlung':
        raise EingangFehler('Stornorechnungen gibt es nur zu Rückerstattungen von Sporist-Beiträgen.')
    z = db.session.get(SporistZahlung, int(o.quelle_ref))
    if not z.rechnung_nr:
        raise EingangFehler('Zur ursprünglichen Zahlung gibt es noch keine Rechnung.')
    n = nacharbeit_anlegen('stornorechnung', f'buchung:{rueck.id}', {
        'zahlung_id': z.id, 'betrag_cent': rueck.betrag_cent, 'original': z.rechnung_nr, 'von': von})
    db.session.commit()
    nacharbeit_ausfuehren([n.id])
    return db.session.get(FinNacharbeit, n.id)


def _stornorechnung(n):
    from omn.foerderer import _rechnung_pdf_erzeugen, _rechnung_pdf_pfad
    d = _daten(n)
    if not n.ergebnis:
        n = db.session.query(FinNacharbeit).filter_by(id=n.id).with_for_update().one()
        if not n.ergebnis:
            n.ergebnis = rechnung_nr_vergeben()
            db.session.commit()
    z = db.session.get(SporistZahlung, d['zahlung_id'])
    eintrag = db.session.get(Foerderer, z.foerderer_id)
    pfad = _rechnung_pdf_pfad(n.ergebnis)
    if not os.path.exists(pfad):
        _rechnung_pdf_erzeugen(
            eintrag, n.ergebnis, -d['betrag_cent'] / 100, z.paypal_txn_id or '',
            leistung=f'Stornorechnung zu Rechnung {d["original"]} (Sporist-Eintrag OpenMycoNet)',
            bezahlt_text='Der Betrag wurde zurückerstattet.',
            schluss='Diese Stornorechnung hebt die genannte Rechnung im angegebenen Umfang auf.', pfad=pfad)
    rueck = db.session.get(Buchung, int(n.bezug.split(':')[1]))
    _beleg_anhaengen(rueck, pfad, f'Stornorechnung_{n.ergebnis}.pdf')


# --------------------------------------------------------------------------------------------------------------
# Mails an Robby
# --------------------------------------------------------------------------------------------------------------

def _admin_mail_direkt(betreff, titel, zeilen, pfad=None, werfen=False):
    from omn.foerderer import _base_url
    sporist._senden(sporist._admin_adresse(), betreff, titel, zeilen, 'Im Admin ansehen' if pfad else None,
                    f'{_base_url()}{pfad}' if pfad else None, werfen=werfen)


# --------------------------------------------------------------------------------------------------------------
# Nachbuchung, Kettenanker, Pruefung, taeglicher Lauf
# --------------------------------------------------------------------------------------------------------------

def nachbuchen():
    """Sporist-Zahlungen ohne Einnahme-Buchung nachbuchen (B8 Einfuehrung; Doppelschutz ueber den Bezug)."""
    rt = rt_sicherstellen()
    gebucht = {b.quelle_ref for b in Buchung.query.filter_by(quelle='sporist_zahlung')}
    neu = 0
    for z in SporistZahlung.query.order_by(SporistZahlung.id):
        if str(z.id) in gebucht:
            continue
        eintrag = db.session.get(Foerderer, z.foerderer_id)
        tag = berlin_datum(z.bezahlt_am if z.bezahlt_am.tzinfo else z.bezahlt_am.replace(tzinfo=timezone.utc))
        _buchung(rt, None, (
            f'Sporist-Beitrag (nachgebucht), Rechnung {z.rechnung_nr or "–"}'), vorgang='einnahme', belegdatum=tag, zahlungsdatum=tag, betrag_cent=round(z.betrag * 100),
                 konto_id=_konto(rt, 'paypal' if z.art == 'paypal' else 'bank').id,
                 kategorie_id=_kategorie('sporist').id, gegenpartei=(eintrag.firma if eintrag else '')[:160] or None,
                 quelle='sporist_zahlung', quelle_ref=str(z.id))
        neu += 1
    db.session.commit()
    return neu


def kettenanker_speichern(rt, heute=None):
    heute = heute or sporist.heute_berlin()
    letzte = (Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest').order_by(Buchung.kette_nr.desc()).first())
    if letzte is None or FinKettenanker.query.filter_by(rechtstraeger_id=rt.id, datum=heute).first() is not None:
        return None
    from omn import veroeffentlichung as V
    v_nr, v_summe = V.ende('fin', rt)          # Stufe B4a: Ende der Kette der Finanz-Veroeffentlichungen
    a = FinKettenanker(rechtstraeger_id=rt.id, datum=heute, kette_nr=letzte.kette_nr, nummer=B.nummer(letzte),
                       pruefsumme=letzte.pruefsumme, erstellt_am=jetzt(), veroeffentlichung_nr=v_nr,
                       veroeffentlichung_pruefsumme=v_summe)
    db.session.add(a)
    db.session.commit()
    return a


def kettenanker_mailen(rt):
    """Woechentlich den neuesten Anker an Robby (Zeitstempel beim Mailanbieter, V2.7). Seit Stufe EL3a (07.12.2026)
    mit eigenem Abschnitt fuer die Eigenleistung -- EINE Mail fuer beide Bereiche; gesendet wird auch, wenn nur einer
    der beiden schon einen Anker hat."""
    from omn import eigenleistung_anker as EA
    a = (FinKettenanker.query.filter_by(rechtstraeger_id=rt.id).order_by(FinKettenanker.datum.desc()).first())
    el = EA.neuester(rt) if _el_tabellen_da() else None
    if a is None and el is None:
        return False
    zuletzt = (db.session.query(db.func.max(FinKettenanker.versendet_am))
               .filter_by(rechtstraeger_id=rt.id).scalar())
    if el is not None:
        _, el_zuletzt = EA.zuletzt_versendet(rt)
        if el_zuletzt is not None:
            el_zuletzt = el_zuletzt if el_zuletzt.tzinfo else el_zuletzt.replace(tzinfo=timezone.utc)
            zuletzt = el_zuletzt if zuletzt is None else max(
                zuletzt if zuletzt.tzinfo else zuletzt.replace(tzinfo=timezone.utc), el_zuletzt)
    if zuletzt is not None:
        if zuletzt.tzinfo is None:
            zuletzt = zuletzt.replace(tzinfo=timezone.utc)
        if jetzt() - zuletzt < timedelta(days=ANKER_MAIL_TAGE) - timedelta(hours=2):
            return False
    zeilen = [f'Rechtsträger: {rt.name}']
    if a is not None:
        zeilen += [f'Finanzverwaltung, Stand {a.datum.strftime("%d.%m.%Y")}: letzte Buchung {a.nummer} '
                   f'(Kette Nr. {a.kette_nr})', f'Prüfsumme: {a.pruefsumme}']
        if a.veroeffentlichung_nr:
            zeilen.append(f'Veröffentlichungsstände Finanzen: Nr. {a.veroeffentlichung_nr} · '
                          f'{a.veroeffentlichung_pruefsumme}')
    if el is not None:
        zeilen += EA.mail_zeilen(rt, el)
    zeilen.append('Diese Mail ist die externe Sicherung der Prüfsummen-Ketten: Weicht eine Kette später davon ab, '
                  'meldet die Prüfung „rot“. Einfach im Postfach liegen lassen.')
    datum = max(x.datum for x in (a, el) if x is not None)
    bereich = ('Finanzverwaltung + Eigenleistung' if a is not None and el is not None
               else 'Finanzverwaltung' if a is not None else 'Eigenleistung')
    _admin_mail_direkt(f'Kettenanker {bereich} {datum.strftime("%d.%m.%Y")}', 'Kettenanker (bitte aufheben)', zeilen,
                       '/admin/buchhaltung/pruefung' if a is not None else '/admin/eigenleistung/pruefung',
                       werfen=True)
    if a is not None:
        a.versendet_am = jetzt()
    if el is not None:
        EA.versand_vermerken(el)
    db.session.commit()
    return True


def _el_tabellen_da():
    return db.inspect(db.engine).has_table('el_anker')


def anker_pruefen(rt):
    from omn import veroeffentlichung as V
    fehler = []
    liste = FinKettenanker.query.filter_by(rechtstraeger_id=rt.id).order_by(FinKettenanker.datum).all()
    for a in liste:
        b = Buchung.query.filter_by(rechtstraeger_id=rt.id, status='fest', kette_nr=a.kette_nr).first()
        if b is None or b.pruefsumme != a.pruefsumme:
            fehler.append(f'Anker vom {a.datum.strftime("%d.%m.%Y")} (Kette Nr. {a.kette_nr}) passt nicht mehr.')
    return fehler + V.anker_pruefen('fin', rt, liste)       # Stufe B4a: Kette der Veroeffentlichungen


def rechnungsnummern_pruefen():
    """OMN-JJJJ-NNNN lueckenlos 1..Zaehlerstand, keine doppelt (Rechnungen + Stornorechnungen + alte Foerderer)."""
    nummern = [z.rechnung_nr for z in SporistZahlung.query.filter(SporistZahlung.rechnung_nr.isnot(None))]
    nummern += [n.ergebnis for n in FinNacharbeit.query.filter_by(art='stornorechnung').filter(
        FinNacharbeit.ergebnis.isnot(None))]
    nummern += [f.rechnung_nr for f in Foerderer.query.filter(Foerderer.rechnung_nr.isnot(None),
                                                              Foerderer.rechnung_nr != '')]
    fehler = []
    je_jahr = {}
    for nr in nummern:
        m = re.fullmatch(r'OMN-(\d{4})-(\d{4,})', nr or '')
        if not m:
            fehler.append(f'Ungewöhnliche Rechnungsnummer {nr}.')
            continue
        je_jahr.setdefault(int(m.group(1)), []).append(int(m.group(2)))
    for z in RechnungsZaehler.query.all():
        da = je_jahr.get(z.jahr, [])
        doppelt = sorted({x for x in da if da.count(x) > 1})
        luecken = sorted(set(range(1, (z.zaehler or 0) + 1)) - set(da))
        if doppelt:
            fehler.append(f'{z.jahr}: doppelt vergeben {", ".join(f"OMN-{z.jahr}-{x:04d}" for x in doppelt)}.')
        if luecken:
            fehler.append(f'{z.jahr}: vergeben, aber nicht zugeordnet: '
                          f'{", ".join(f"OMN-{z.jahr}-{x:04d}" for x in luecken[:10])}'
                          + (' …' if len(luecken) > 10 else '') + ' (Rechnung scheiterte? → Nacharbeit).')
    return fehler


def pruefung_b2(rt):
    """Zusaetzliche Punkte der Pruefung (B8) ab Stufe B2: (integritaet, vollstaendigkeit) als Listen von
    (titel, zustand, meldungen)."""
    storniert = B.stornierte_ids(rt)
    einnahmen = {}
    for b in Buchung.query.filter(Buchung.rechtstraeger_id == rt.id, Buchung.status == 'fest',
                                  Buchung.quelle == 'sporist_zahlung'):
        if b.id not in storniert:
            einnahmen.setdefault(b.quelle_ref, []).append(b)
    sz = []
    for z in SporistZahlung.query.order_by(SporistZahlung.id):
        n = len(einnahmen.get(str(z.id), []))
        if n != 1:
            sz.append(f'Sporist-Zahlung {z.id} ({z.rechnung_nr or "ohne Rechnung"}): {n} Einnahme-Buchungen.')
    integritaet = [
        ('Prüfsummen-Kette passt zu den gespeicherten Kettenankern', *B._ergebnis(anker_pruefen(rt))),
        ('Rechnungsnummern OMN-JJJJ-NNNN lückenlos', *B._ergebnis(rechnungsnummern_pruefen())),
        ('Jede Sporist-Zahlung hat genau eine Einnahme-Buchung', *B._ergebnis(sz)),
        ('Veröffentlichungsstände unverändert, Dateien unverändert und aus den Buchungen exakt nachrechenbar',
         *B._ergebnis(_veroeffentlichung_pruefen(rt))),
    ]
    ohne_gebuehr = []
    for e in Zahlungseingang.query.filter(Zahlungseingang.quelle == 'paypal', Zahlungseingang.gebuehr_cent > 0):
        if haupt_buchung(e) is not None and _gibt_es('paypal-gebuehr', e.referenz) is None:
            ohne_gebuehr.append(f'{e.referenz}: Gebühr {B.euro(e.gebuehr_cent)} nicht gebucht.')
    for z in SporistZahlung.query.filter_by(art='paypal'):
        b = _gibt_es('sporist_zahlung', str(z.id))
        if b is not None and b.zahlungseingang_id is None and not _gibt_es('paypal-gebuehr', z.paypal_txn_id or '-'):
            ohne_gebuehr.append(f'Nachgebuchte Zahlung {z.rechnung_nr or z.id}: Gebühr nachtragen (Ausgabe '
                                '„Zahlungs- und Bankgebühren“, Konto PayPal).')
    ungeklaert = [f'{e.referenz if e.quelle == "paypal" else "Überweisung " + (e.zahler or "")} '
                  f'({B.euro(e.betrag_eur_cent) if e.betrag_eur_cent else e.waehrung or "?"}): '
                  f'{e.grund or ZUSTAND_TEXT[e.zustand]}' for e in
                  Zahlungseingang.query.filter(Zahlungseingang.zustand.in_(('ungeklaert', 'fehler', 'empfangen')))
                  .order_by(Zahlungseingang.empfangen_am)]
    nach = [f'{nacharbeit_titel(n)} – {bezug_text(n)}: {n.letzter_fehler or "offen"}' for n in
            FinNacharbeit.query.filter(FinNacharbeit.zustand != 'erledigt').order_by(FinNacharbeit.id)]
    alt = [f'{B.nummer(a)} vom {a.zahlungsdatum.strftime("%d.%m.%Y")}: {B.euro(rest)} offen'
           for a, rest in B.offene_auslagen(rt) if (sporist.heute_berlin() - a.zahlungsdatum).days > 365]
    vollstaendigkeit = [
        ('PayPal-Gebühren gebucht', 'ok' if not ohne_gebuehr else 'hinweis', ohne_gebuehr),
        ('Alle Zahlungseingänge verbucht und geklärt', 'ok' if not ungeklaert else 'hinweis', ungeklaert),
        ('Rechnungen und Mails verschickt', 'ok' if not nach else 'hinweis', nach),
        ('Keine offene Auslage älter als 12 Monate', 'ok' if not alt else 'hinweis', alt),
    ]
    return integritaet, vollstaendigkeit


def _veroeffentlichung_pruefen(rt):
    """Stufe B4a: Kette + Dateien + Neuberechnung jedes Finanz-Stands aus seinen gespeicherten Positionen."""
    from omn import veroeffentlichung as V
    from omn import veroeffentlichung_fin as VF
    fehler = V.kette_pruefen('fin', rt)
    for s in V.staende('fin', rt):
        fehler += VF.neu_berechnen(rt, s)
    return fehler


def prueflauf_speichern(rt):
    erg = B.pruefung(rt)
    fehler = sum(1 for _, _, punkte in erg for _, z, _ in punkte if z == 'fehler')
    hinweise = sum(1 for _, _, punkte in erg for _, z, _ in punkte if z == 'hinweis')
    lauf = FinPrueflauf(zeitpunkt=jetzt(), fehler=fehler, hinweise=hinweise,
                        ergebnis=json.dumps(erg, ensure_ascii=False))
    db.session.add(lauf)
    FinPrueflauf.query.filter(FinPrueflauf.zeitpunkt < jetzt() - timedelta(days=90)).delete(synchronize_session=False)
    db.session.commit()
    return lauf


def taeglich(heute=None):
    """flask finanzen-taeglich: wiederholen, pruefen, Kettenanker. Liefert Zahlen fuers Journal."""
    zahlen = {}
    if Rechtstraeger.query.first() is None and not SporistZahlung.query.first() \
            and not Zahlungseingang.query.first():
        return {'uebersprungen': 'Finanzverwaltung noch nicht eingerichtet'}
    zahlen['nachgebucht'] = nachbuchen()
    offen = [e.id for e in Zahlungseingang.query.filter(Zahlungseingang.zustand.in_(('empfangen', 'fehler')))]
    zahlen['eingaenge'] = {i: verarbeiten(i) for i in offen}
    zahlen['nacharbeit_erledigt'], zahlen['nacharbeit_fehler'] = nacharbeit_ausfuehren()
    rt = B.rechtstraeger()
    lauf = prueflauf_speichern(rt)
    zahlen['pruefung'] = {'fehler': lauf.fehler, 'hinweise': lauf.hinweise}
    zahlen['anker'] = bool(kettenanker_speichern(rt, heute))
    try:                    # Stufe EL3a: Anker der Eigenleistung -- ein Fehler hier stoppt die Finanzen nicht
        from omn import eigenleistung_anker as EA
        zahlen['el_anker'] = bool(EA.anker_speichern(rt, heute)) if _el_tabellen_da() else False
    except Exception as f:
        db.session.rollback()
        logger.error('Kettenanker Eigenleistung nicht gespeichert: %s', f)
        zahlen['el_anker'] = f'Fehler: {f}'
    try:
        zahlen['anker_mail'] = kettenanker_mailen(rt)
    except Exception as f:
        db.session.rollback()
        logger.error('Kettenanker-Mail nicht gesendet: %s', f)
        zahlen['anker_mail'] = f'Fehler: {f}'
    return zahlen


def letzter_prueflauf():
    return FinPrueflauf.query.order_by(FinPrueflauf.zeitpunkt.desc()).first()


def steht_an_b2(rt):
    """Eintraege fuer „Steht an“ (ganz oben): ungeklaerte/fehlerhafte Eingaenge, Nacharbeit, Stornorechnungen."""
    erg = []
    ungeklaert = Zahlungseingang.query.filter_by(zustand='ungeklaert').order_by(Zahlungseingang.empfangen_am).all()
    if ungeklaert:
        summe = sum(rest for _, rest in B.offene_ungeklaerte(rt))
        erg.append(('❓', f'{len(ungeklaert)} ungeklärte{"r" if len(ungeklaert) == 1 else ""} Zahlungseingang'
                    f'{"" if len(ungeklaert) == 1 else "e"}' + (f' über {B.euro(summe)}' if summe else ''),
                    'zählt noch nicht als Projektmittel – bitte klären', f'eingang:{ungeklaert[0].id}'
                    if len(ungeklaert) == 1 else 'eingaenge'))
    kaputt = Zahlungseingang.query.filter_by(zustand='fehler').all()
    if kaputt:
        erg.append(('⚠️', f'{len(kaputt)} Zahlungseingang/-eingänge mit Fehler', 'erneut verarbeiten',
                    f'eingang:{kaputt[0].id}' if len(kaputt) == 1 else 'eingaenge'))
    haengt = FinNacharbeit.query.filter(FinNacharbeit.zustand == 'fehler',
                                        FinNacharbeit.versuche >= NACHARBEIT_MAX).all()
    if haengt:
        erg.append(('📮', f'{len(haengt)} Rechnung/Mail nach {NACHARBEIT_MAX} Versuchen nicht erledigt',
                    ', '.join(f'{NACHARBEIT_TEXT.get(n.art, n.art)} {n.bezug}' for n in haengt[:3]), 'eingaenge'))
    for z, r in stornorechnung_offen(rt):
        erg.append(('🧾', f'Stornorechnung erstellen zu {z.rechnung_nr or "Sporist-Zahlung " + str(z.id)}',
                    f'Rückerstattung {B.nummer(r)} über {B.euro(r.betrag_cent)}', f'buchung:{r.id}'))
    return erg


def eingang_verlauf(e):
    """[(zeitpunkt, text)] fuer die Detailseite: Meldungen + Buchungen + Nacharbeit, zeitlich sortiert."""
    zeilen = []
    for m in ZahlungseingangMeldung.query.filter_by(eingang_id=e.id):
        betrag = f' {B.euro(abs(m.betrag_cent))}' if m.betrag_cent else ''
        zeilen.append((m.zeitpunkt, f'PayPal meldet „{m.status}“{betrag} (Transaktion {m.txn_id})'))
    for b in Buchung.query.filter_by(zahlungseingang_id=e.id, status='fest'):
        zeilen.append((b.festgeschrieben_am, f'{B.nummer(b)} {B.VORGANG_KURZ[b.vorgang]} {B.euro(b.betrag_cent)}'
                       f' – {b.beschreibung}'))
    for n in nacharbeit_zu(e):
        zeilen.append((n.erledigt_am or n.erstellt_am, f'{nacharbeit_titel(n)}: '
                       f'{"erledigt" if n.zustand == "erledigt" else n.zustand}' + (f' ({n.ergebnis})' if n.ergebnis
                                                                                     else '')))
    return sorted(((z if z.tzinfo else z.replace(tzinfo=timezone.utc)).astimezone(sporist.BERLIN), t)
                  for z, t in zeilen if z is not None)


def nacharbeit_zu(e):
    bezuege = [f'sporist_zahlung:{z.id}' for z in SporistZahlung.query.filter(
        SporistZahlung.id.in_([int(b.quelle_ref) for b in Buchung.query.filter_by(
            zahlungseingang_id=e.id, quelle='sporist_zahlung')]))]
    q = FinNacharbeit.query.filter(db.or_(FinNacharbeit.bezug.in_(bezuege),
                                          FinNacharbeit.bezug.like(f'zahlungseingang:{e.id}:%')))
    return q.order_by(FinNacharbeit.id).all()

