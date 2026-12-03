"""sporist.py -- Sporist-Ablauf seit 27.11.2026 (Robby, Text „Sporist werden“).

Anfrage ohne Zahlung (`eingereicht`) -> Pruefung im Admin -> `annehmen()` (Mail mit Link zur
Zahlungsseite /foerderer/zahlung/<schluessel>, PayPal oder Ueberweisung) -> `zahlung_verbuchen()`
(PayPal-IPN automatisch oder Admin „Ueberweisung eingegangen“): Eintrag `active`, Laufzeit
12 Monate ab Veroeffentlichung bzw. nahtlos ab dem bisherigen Ende, Rechnung je Zahlung
(Tabelle sporist_zahlung) -> `laufzeit_pruefen()` taeglich (flask sporist-laufzeit): Erinnerung
30 Tage vor Ablauf mit Verlaengerungslink, danach `abgelaufen`; unbezahlte Annahmen nach 30 Tagen
`verfallen`. Verlaengerung ohne neue Pruefung, solange der Eintrag gleich bleibt (Robby 27.11.).

Zeiten: Foerderer-Spalten sind naiv-UTC (zeit.utcnow()), sporist_zahlung ist neu und tz-aware --
beide werden nie miteinander verglichen. Mails sind Transaktionsmails (direkt, nicht ueber die
Rund-Mail-Queue), Anrede „du“ wie die Seite „Sporist werden“.

Stufe A (03.12.2026, Spezifikation im Kontrollzentrum 03_Website_Backend/Buchhaltung):
- Grenzen, Plaetze, Reservierungsfrist, Umsatzgrenze und der Schalter „Zahlungen + Rechnungen
  freigegeben“ kommen aus omn/einstellungen.py (jede fuer sich, keine Kopplung an die Steuernummer).
- Plaetze je Kalenderjahr des Laufzeitbeginns, Umsatz je Kalenderjahr des Zahlungseingangs (Europe/Berlin).
  `platz_sichern()` prueft beides in EINER Transaktion: Sperrzeilen `sporist_kontingent` beider Jahre in
  aufsteigender Reihenfolge (PostgreSQL SELECT ... FOR UPDATE), dazu UNIQUE(jahr, nr) als zweite Sicherung.
- Annahme reserviert Platz + Umsatz bis zum Ende der Reservierungsfrist; die Erinnerung 30 Tage vor
  Ablauf reserviert den Platz fuer die Verlaengerung (30 Tage Vorlauf, Robby 03.12.); die Zahlung belegt ihn.
- Vormerkung (Status 'vorgemerkt'): Sitz ausserhalb DE oder Plaetze voll; 2 Jahre, Erinnerung mit
  Bestaetigungslink, sonst Loeschung (aufbewahrung.py).
"""
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import render_template
from flask_mail import Message
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from omn import einstellungen as E
from omn.extensions import db, mail
from omn.models import Foerderer, SporistKontingent, SporistPlatz, SporistZahlung
from omn.zeit import utcnow

logger = logging.getLogger(__name__)

ERINNERUNG_VORLAUF = timedelta(days=30)   # Erinnerung vor Ablauf, einmalig (Robby 27.11.); = Verlaengerungs-Vorlauf
VORMERK_ERINNERUNG = timedelta(days=30)   # Erinnerung vor Ende einer Vormerkung (Datenschutzerklaerung: „etwa 30 Tage“)
SPORIST_SEITE = 'https://www.openmyconet.de/sporist-werden'
BERLIN = ZoneInfo('Europe/Berlin')


def zahlungsfrist():
    """Reservierungsfrist unbezahlter Plaetze (Einstellung, Start 30 Tage)."""
    return timedelta(days=int(E.wert('sporist_reservierung_tage')))


def beitrag_grenzen():
    return E.beitrag_grenzen()


def beitrag_erlaubt(betrag):
    unten, oben = beitrag_grenzen()
    return unten <= betrag <= oben          # NaN faellt durch


# --- Plaetze + Umsatz (transaktionssicher) ---------------------------------------------------

class PlatzFehler(Exception):
    """Annahme/Zahlung nicht moeglich. grund: gesperrt | voll | umsatz | gleichzeitig."""
    TEXTE = {
        'gesperrt': 'Zahlungen und Rechnungen sind noch nicht freigegeben (Einstellungen).',
        'voll': 'Alle Sporist-Plätze des Jahres sind vergeben.',
        'umsatz': 'Mit diesem Beitrag würde die Jahresumsatzgrenze überschritten.',
        'gleichzeitig': 'Ein anderer Vorgang hat gleichzeitig den letzten Platz bekommen.',
        'folgejahr': 'Die Vormerkung gilt für ein späteres Jahr.',
    }

    def __init__(self, grund):
        super().__init__(self.TEXTE.get(grund, grund))
        self.grund = grund


def heute_berlin():
    return datetime.now(BERLIN).date()


def jahr_von(zeitpunkt):
    """Kalenderjahr eines tz-aware Zeitpunkts in deutscher Zeit (Silvester-Zahlungen!)."""
    if zeitpunkt.tzinfo is None:
        zeitpunkt = zeitpunkt.replace(tzinfo=timezone.utc)
    return zeitpunkt.astimezone(BERLIN).year


def _jahresgrenzen(jahr):
    return (datetime(jahr, 1, 1, tzinfo=BERLIN).astimezone(timezone.utc),
            datetime(jahr + 1, 1, 1, tzinfo=BERLIN).astimezone(timezone.utc))


def _cent(betrag):
    return round(float(betrag) * 100)


def umsatz_cent(jahr):
    """Bezahlte Sporist-Beitraege mit Zahlungseingang im Kalenderjahr. (Ab Stufe B2 aus der Buchhaltung.)"""
    von, bis = _jahresgrenzen(jahr)
    summe = db.session.query(func.coalesce(func.sum(SporistZahlung.betrag), 0.0)).filter(
        SporistZahlung.bezahlt_am >= von, SporistZahlung.bezahlt_am < bis).scalar()
    return _cent(summe or 0)


def ungeklaert_cent(jahr):
    """Ungeklaerte Zahlungseingaenge zaehlen vorsorglich mit (V2.15 Punkt 1). Gibt es erst ab Stufe B2."""
    return 0


def _aktive_plaetze(jahr, heute):
    return SporistPlatz.query.filter(
        SporistPlatz.jahr == jahr,
        db.or_(SporistPlatz.zustand == 'belegt',
               db.and_(SporistPlatz.zustand == 'reserviert', SporistPlatz.reserviert_bis >= heute)))


def reserviert_cent(jahr, heute=None):
    heute = heute or heute_berlin()
    summe = db.session.query(func.coalesce(func.sum(SporistPlatz.betrag_cent), 0)).filter(
        SporistPlatz.zustand == 'reserviert', SporistPlatz.zahlungsjahr == jahr,
        SporistPlatz.reserviert_bis >= heute).scalar()
    return int(summe or 0)


def plaetze_stand(jahr, heute=None):
    """{'belegt', 'reserviert', 'frei', 'gesamt'} fuer Admin und Formular."""
    heute = heute or heute_berlin()
    gesamt = int(E.wert('sporist_plaetze'))
    zeilen = _aktive_plaetze(jahr, heute).all()
    belegt = sum(1 for p in zeilen if p.zustand == 'belegt')
    reserviert = len(zeilen) - belegt
    return {'belegt': belegt, 'reserviert': reserviert, 'gesamt': gesamt, 'frei': max(0, gesamt - len(zeilen))}


def umsatz_stand(jahr, heute=None):
    """Umsatz + Reservierungen + ungeklaert gegen die Grenze (Cent und Prozent)."""
    grenze = int(E.wert('umsatz_grenze')) * 100
    u, r, k = umsatz_cent(jahr), reserviert_cent(jahr, heute), ungeklaert_cent(jahr)
    def prozent(x):
        return round(100 * x / grenze, 1) if grenze else 0.0
    return {'umsatz': u, 'reserviert': r, 'ungeklaert': k, 'grenze': grenze, 'prozent': prozent(u + k),
            'prozent_mit_reserviert': prozent(u + r + k), 'schwellen': list(E.wert('umsatz_warnschwellen'))}


def _sperren(jahre):
    """Sperrzeilen der Jahre anlegen (falls noetig) und in fester Reihenfolge sperren."""
    for jahr in sorted(set(jahre)):
        if db.session.get(SporistKontingent, jahr) is None:
            try:
                with db.session.begin_nested():
                    db.session.add(SporistKontingent(jahr=jahr))
            except IntegrityError:
                pass                     # gleichzeitig von einem anderen Vorgang angelegt
        db.session.execute(select(SporistKontingent).where(SporistKontingent.jahr == jahr).with_for_update())


def platz_sichern(eintrag, laufzeitjahr, betrag, art, zustand='reserviert', reserviert_bis=None,
                  zahlungsjahr=None, heute=None):
    """Platz im Laufzeitjahr + Umsatz im Zahlungsjahr pruefen und eintragen -- ohne Commit, der
    Aufrufer committet zusammen mit seinen eigenen Aenderungen (oder rollt bei PlatzFehler zurueck).
    Eigene offene Reservierungen des Eintrags werden dabei ersetzt (nie doppelt gezaehlt)."""
    heute = heute or heute_berlin()
    zahlungsjahr = zahlungsjahr or heute.year
    _sperren({laufzeitjahr, zahlungsjahr})
    SporistPlatz.query.filter_by(foerderer_id=eintrag.id, zustand='reserviert').delete(synchronize_session=False)
    # abgelaufene Reservierungen geben ihre Nummer frei
    SporistPlatz.query.filter(SporistPlatz.jahr == laufzeitjahr, SporistPlatz.zustand == 'reserviert',
                              SporistPlatz.reserviert_bis < heute).delete(synchronize_session=False)
    db.session.flush()

    gesamt = int(E.wert('sporist_plaetze'))
    vergeben = {p.nr for p in _aktive_plaetze(laufzeitjahr, heute).all()}
    if len(vergeben) >= gesamt:
        raise PlatzFehler('voll')
    if E.wert('umsatz_bei_100') == 'sperren':
        summe = (umsatz_cent(zahlungsjahr) + reserviert_cent(zahlungsjahr, heute) + ungeklaert_cent(zahlungsjahr)
                 + _cent(betrag))
        if summe > int(E.wert('umsatz_grenze')) * 100:
            raise PlatzFehler('umsatz')
    nr = min(set(range(1, gesamt + 1)) - vergeben)
    platz = SporistPlatz(jahr=laufzeitjahr, nr=nr, foerderer_id=eintrag.id, zustand=zustand, art=art,
                         reserviert_bis=reserviert_bis, zahlungsjahr=zahlungsjahr, betrag_cent=_cent(betrag))
    try:
        with db.session.begin_nested():
            db.session.add(platz)
    except IntegrityError:
        raise PlatzFehler('gleichzeitig') from None
    return platz


def reservierungen_freigeben(eintrag):
    SporistPlatz.query.filter_by(foerderer_id=eintrag.id, zustand='reserviert').delete(synchronize_session=False)


def umsatz_warnungen_pruefen(jahr=None):
    """Einmalige Mail je Warnschwelle und Jahr (Umsatz + Reservierungen + ungeklaert)."""
    jahr = jahr or heute_berlin().year
    stand = umsatz_stand(jahr)
    schluessel = f'_umsatz_gewarnt_{jahr}'
    schon = set(E.wert(schluessel) or [])
    neu = [s for s in stand['schwellen'] + [100] if stand['prozent_mit_reserviert'] >= s and s not in schon]
    if not neu:
        return []
    try:
        E.setzen(schluessel, sorted(schon | set(neu)), von='system')
        db.session.commit()
    except IntegrityError:
        # zwei Vorgaenge haben die Schwelle gleichzeitig ueberschritten: der andere warnt schon
        db.session.rollback()
        return []
    from omn.foerderer import _base_url
    _senden(_admin_adresse(), f'Sporist-Umsatz {jahr}: {max(neu)} % der Grenze erreicht',
            'Umsatzgrenze: Warnschwelle erreicht', [
                f'Umsatz {jahr}: {_euro(stand["umsatz"] / 100)}, dazu reserviert {_euro(stand["reserviert"] / 100)}'
                f' – zusammen {stand["prozent_mit_reserviert"]:.1f} % der Grenze von {_euro(stand["grenze"] / 100)}.',
                'Bei 100 % werden weitere Annahmen gesperrt (Einstellung „Bei 100 %“).',
            ], 'Einstellungen ansehen', f'{_base_url()}/admin/einstellungen')
    return neu


def jahr_spaeter(tag):
    """Gleicher Kalendertag ein Jahr spaeter; 29.02. -> 28.02."""
    try:
        return tag.replace(year=tag.year + 1)
    except ValueError:
        return tag.replace(year=tag.year + 1, day=28)


def _euro(betrag):
    return f'{betrag:.2f}'.replace('.', ',') + ' €'


def _datum(tag):
    return tag.strftime('%d.%m.%Y')


def bankdaten():
    """Bankverbindung aus der .env des Servers (traegt Robby selbst ein). Fehlt IBAN oder
    Kontoinhaber -> None, dann zeigt die Zahlungsseite nur PayPal."""
    iban = (os.getenv('BANK_IBAN') or '').strip()
    inhaber = (os.getenv('BANK_INHABER') or '').strip()
    if not iban or not inhaber:
        return None
    return {'inhaber': inhaber, 'iban': iban, 'bic': (os.getenv('BANK_BIC') or '').strip(),
            'bank': (os.getenv('BANK_NAME') or '').strip()}


def verwendungszweck(eintrag):
    return f'OMN-S-{eintrag.id}'


def zahlungsseite_url(eintrag):
    from omn.foerderer import _base_url
    return f'{_base_url()}/foerderer/zahlung/{eintrag.zahlung_schluessel}'


def ist_verlaengerung(eintrag):
    return eintrag.status in ('active', 'abgelaufen')


def zahlung_erwartet(eintrag):
    """Darf auf der Zahlungsseite gezahlt werden? Erste Zahlung nach Annahme oder Verlaengerung."""
    return eintrag.typ == 'foerderer' and eintrag.status in ('angenommen', 'active', 'abgelaufen')


def annehmen_moeglich(eintrag):
    """(True, '') oder (False, Grund) -- fuer den Knopf im Admin."""
    if not E.zahlungen_freigegeben():
        return False, PlatzFehler.TEXTE['gesperrt']
    if eintrag.status == 'vorgemerkt' and eintrag.vormerk_grund == 'ausland' and E.wert('sporist_ausland') != 'zulassen':
        return False, 'Sitz außerhalb Deutschlands – erst möglich, wenn die Einstellung auf „zulassen“ steht.'
    if eintrag.status not in ('eingereicht', 'vorgemerkt'):
        return False, 'Nur eingereichte oder vorgemerkte Anfragen.'
    fuer = vormerkung_fuer_jahr(eintrag)
    if fuer and fuer > heute_berlin().year:
        # nie ins laufende Jahr (Robby 03.12.2026): Platz + Laufzeit erst im vorgemerkten Jahr
        return False, f'Vorgemerkt für {fuer} – Annehmen ab 01.01.{fuer}.'
    if not (eintrag.rechnungsanschrift or '').strip():
        return False, 'Rechnungsanschrift fehlt – bitte zuerst eintragen (oben auf der Karte).'
    return True, ''


def vormerkung_fuer_jahr(eintrag):
    """Jahr einer Folgejahr-Vormerkung (Plaetze voll) oder None."""
    if eintrag.status == 'vorgemerkt' and eintrag.vormerk_grund == 'kontingent':
        return eintrag.vorgemerkt_fuer_jahr
    return None


# --- Zustandswechsel -------------------------------------------------------------------------

def annehmen(eintrag):
    """Admin nimmt eine Sporist-Anfrage an: Platz + Umsatz reservieren (Reservierungsfrist), Schluessel
    fuer die Zahlungsseite, Mail mit Link. Wirft PlatzFehler (dann ist nichts geaendert)."""
    ok, grund = annehmen_moeglich(eintrag)
    if not ok:
        if not E.zahlungen_freigegeben():
            raise PlatzFehler('gesperrt')
        if (vormerkung_fuer_jahr(eintrag) or 0) > heute_berlin().year:
            raise PlatzFehler('folgejahr')
        raise PlatzFehler(grund)
    heute = heute_berlin()
    laufzeitjahr = max(heute.year, vormerkung_fuer_jahr(eintrag) or 0)
    if laufzeitjahr != heute.year:            # durch annehmen_moeglich ausgeschlossen, doppelt haelt besser
        raise PlatzFehler('folgejahr')
    try:
        platz_sichern(eintrag, laufzeitjahr, eintrag.betrag or 0, 'erstzahlung',
                      reserviert_bis=heute + zahlungsfrist(), heute=heute)
    except PlatzFehler:
        db.session.rollback()
        raise
    eintrag.status = 'angenommen'
    eintrag.angenommen_am = utcnow()
    eintrag.status_geaendert_am = utcnow()
    eintrag.vorgemerkt_bis = None
    if not eintrag.zahlung_schluessel:
        eintrag.zahlung_schluessel = secrets.token_urlsafe(32)
    db.session.commit()
    _mail_annahme(eintrag)
    umsatz_warnungen_pruefen(heute.year)


def vormerken(eintrag, grund, fuer_jahr=None):
    """Anfrage vormerken (ohne Commit): Sitz ausserhalb DE ('ausland') oder Plaetze voll ('kontingent')."""
    heute = utcnow().date()
    eintrag.status = 'vorgemerkt'
    eintrag.vormerk_grund = grund
    eintrag.vorgemerkt_fuer_jahr = fuer_jahr
    eintrag.vorgemerkt_bis = jahr_spaeter(jahr_spaeter(heute))
    eintrag.vormerk_erinnert_am = None
    eintrag.vormerk_schluessel = secrets.token_urlsafe(32)
    eintrag.status_geaendert_am = utcnow()


def vormerkung_verlaengern(eintrag):
    """Bestaetigung aus der Erinnerungsmail: weitere zwei Jahre ab dem bisherigen Ende."""
    basis = max(eintrag.vorgemerkt_bis or utcnow().date(), utcnow().date())
    eintrag.vorgemerkt_bis = jahr_spaeter(jahr_spaeter(basis))
    eintrag.vormerk_erinnert_am = None
    db.session.commit()


def zahlung_verbuchen(eintrag, betrag, art, txn_id=None):
    """Zahlung (erste oder Verlaengerung) verbuchen: Platz belegen (Laufzeitjahr) + Umsatz (Zahlungsjahr)
    in einer Transaktion, Laufzeit, Status, Rolle, dann Rechnung + Mail. Liefert die neue SporistZahlung.
    Wirft PlatzFehler, wenn Zahlungen gesperrt sind, kein Platz frei ist oder die Umsatzgrenze erreicht
    ist -- dann ist nichts geaendert (der Aufrufer meldet es dem Admin; das Geld ist ggf. schon da)."""
    from omn.roles import nutzer_finden_oder_anlegen, sporist_setzen

    if not E.zahlungen_freigegeben():
        raise PlatzFehler('gesperrt')
    heute = utcnow().date()
    verlaengert = eintrag.status == 'active' and eintrag.laeuft_ab_am and eintrag.laeuft_ab_am >= heute
    von = eintrag.laeuft_ab_am + timedelta(days=1) if verlaengert else heute
    bis = jahr_spaeter(von) - timedelta(days=1)
    erste = eintrag.status != 'active' and eintrag.aktiviert_am is None

    try:
        platz = platz_sichern(eintrag, von.year, betrag, 'erstzahlung' if erste else 'verlaengerung',
                              zustand='belegt', zahlungsjahr=heute_berlin().year)
    except PlatzFehler:
        db.session.rollback()
        raise
    zahlung = SporistZahlung(foerderer_id=eintrag.id, betrag=float(betrag), art=art,
                             paypal_txn_id=txn_id or None, zeitraum_von=von, zeitraum_bis=bis)
    db.session.add(zahlung)
    db.session.flush()
    platz.sporist_zahlung_id = zahlung.id
    eintrag.status = 'active'
    if erste:
        eintrag.aktiviert_am = utcnow()
    eintrag.status_geaendert_am = utcnow()
    eintrag.laeuft_ab_am = bis
    eintrag.erinnert_am = None
    eintrag.betrag = float(betrag)
    nutzer = nutzer_finden_oder_anlegen(eintrag.ansprechpartner or eintrag.firma, eintrag.email, sprache='de')
    sporist_setzen(nutzer)
    if nutzer and eintrag.nutzer_id is None:
        eintrag.nutzer_id = nutzer.id
    db.session.commit()

    rechnung_ausstellen(zahlung, eintrag, verlaengerung=not erste)
    _mail_admin_zahlung(eintrag, zahlung)
    umsatz_warnungen_pruefen(heute_berlin().year)
    return zahlung


def rechnung_ausstellen(zahlung, eintrag, verlaengerung=False):
    """Rechnungsnummer + Download-Schluessel, PDF, Mail an den Sporist."""
    from omn.foerderer import _naechste_rechnung_nr

    zahlung.rechnung_nr = _naechste_rechnung_nr()
    zahlung.rechnung_token = secrets.token_urlsafe(32)
    db.session.commit()
    rechnung_pdf(zahlung, eintrag)
    _mail_veroeffentlicht(eintrag, zahlung, verlaengerung)
    return zahlung.rechnung_nr


def rechnung_pdf(zahlung, eintrag):
    from omn.foerderer import _rechnung_pdf_erzeugen
    weg = 'per PayPal' if zahlung.art == 'paypal' else 'per Überweisung'
    return _rechnung_pdf_erzeugen(
        eintrag, zahlung.rechnung_nr, zahlung.betrag, zahlung.paypal_txn_id or '',
        leistung=f'Sporist-Eintrag OpenMycoNet, {_datum(zahlung.zeitraum_von)} bis {_datum(zahlung.zeitraum_bis)}',
        bezahlt_text=f'Bezahlt {weg} am {_datum(zahlung.bezahlt_am)}.',
        schluss=('Vielen Dank für die Unterstützung von OpenMycoNet!\n'
                 'Der Eintrag ist im angegebenen Zeitraum auf der Webseite sichtbar.'),
    )


def laufzeit_pruefen(heute=None):
    """Taeglicher Lauf (flask sporist-laufzeit). Liefert die Zahlen je Vorgang."""
    heute = heute or utcnow().date()
    jetzt = datetime.combine(heute, datetime.min.time())
    zahlen = {'verfallen': 0, 'erinnert': 0, 'abgelaufen': 0, 'vormerk_erinnert': 0}
    frist = zahlungsfrist()

    for e in Foerderer.query.filter_by(typ='foerderer', status='angenommen').all():
        if e.angenommen_am and e.angenommen_am + frist < jetzt:
            e.status = 'verfallen'
            e.status_geaendert_am = utcnow()
            reservierungen_freigeben(e)
            db.session.commit()
            _mail_verfallen(e)
            zahlen['verfallen'] += 1

    for e in Foerderer.query.filter_by(typ='foerderer', status='active').all():
        if not e.laeuft_ab_am:
            continue
        if e.laeuft_ab_am < heute:
            e.status = 'abgelaufen'
            e.status_geaendert_am = utcnow()
            _sporist_rolle_pruefen(e)
            reservierungen_freigeben(e)
            db.session.commit()
            zahlen['abgelaufen'] += 1
        elif e.erinnert_am is None and e.laeuft_ab_am - ERINNERUNG_VORLAUF <= heute:
            if not e.zahlung_schluessel:
                e.zahlung_schluessel = secrets.token_urlsafe(32)
            mit_link = _verlaengerung_reservieren(e, heute)
            e.erinnert_am = utcnow()
            db.session.commit()
            _mail_erinnerung(e, mit_link)
            zahlen['erinnert'] += 1

    for e in Foerderer.query.filter_by(typ='foerderer', status='vorgemerkt').all():
        if e.vorgemerkt_bis and e.vormerk_erinnert_am is None and e.vorgemerkt_bis - VORMERK_ERINNERUNG <= heute:
            if not e.vormerk_schluessel:
                e.vormerk_schluessel = secrets.token_urlsafe(32)
            e.vormerk_erinnert_am = utcnow()
            db.session.commit()
            _mail_vormerk_erinnerung(e)
            zahlen['vormerk_erinnert'] += 1

    # abgelaufene Reservierungen aufraeumen (geben Platz + Umsatz frei)
    SporistPlatz.query.filter(SporistPlatz.zustand == 'reserviert',
                              SporistPlatz.reserviert_bis < heute).delete(synchronize_session=False)
    db.session.commit()
    return zahlen


def _verlaengerung_reservieren(eintrag, heute):
    """30 Tage Vorlauf (Robby 03.12.): Platz im Jahr des neuen Laufzeitbeginns bis zum Ablauftag
    reservieren. Liefert True, wenn die Erinnerung einen Verlaengerungslink bekommen darf."""
    if not E.zahlungen_freigegeben():
        return False
    try:
        platz_sichern(eintrag, (eintrag.laeuft_ab_am + timedelta(days=1)).year, eintrag.betrag or 0,
                      'verlaengerung', reserviert_bis=eintrag.laeuft_ab_am, heute=heute)
        return True
    except PlatzFehler as fehler:
        db.session.rollback()
        _senden(_admin_adresse(), f'Verlängerung ohne Platz: {eintrag.firma}', 'Verlängerung nicht reserviert', [
            f'Für die Verlängerung von „{eintrag.firma}“ (Ablauf {_datum(eintrag.laeuft_ab_am)}) konnte kein Platz '
            f'reserviert werden: {fehler}', 'Die Erinnerung geht ohne Verlängerungslink hinaus.'])
        return False


def _sporist_rolle_pruefen(eintrag):
    """Nach Ablauf: Sporist-Markierung weg, wenn kein anderer aktiver Sporist-Eintrag dranhaengt."""
    from omn.models import Nutzer
    nutzer = Nutzer.query.get(eintrag.nutzer_id) if eintrag.nutzer_id else Nutzer.query.filter_by(
        email=eintrag.email).first()
    if not nutzer:
        return
    andere = Foerderer.query.filter(
        Foerderer.typ == 'foerderer', Foerderer.status == 'active', Foerderer.id != eintrag.id,
        db.or_(Foerderer.nutzer_id == nutzer.id, Foerderer.email == nutzer.email),
    ).first()
    if not andere:
        nutzer.ist_sporist = False


# --- Mails -------------------------------------------------------------------------------------

def _senden(empfaenger, betreff, titel, zeilen, cta_text=None, cta_url=None, lang='de'):
    if not empfaenger:
        return
    from omn.seitentexte import Seitentexte
    gruss = Seitentexte('mitteilungen', lang)('mail_sp_gruss')
    msg = Message(subject=betreff, recipients=[empfaenger])
    msg.body = '\n\n'.join([*zeilen, *([f'{cta_text}: {cta_url}'] if cta_url else []),
                            f'{gruss}\nRobert Jank\nOpenMycoNet'])
    msg.html = render_template('transaktions_email.html', titel=titel, zeilen=zeilen, cta_text=cta_text,
                               cta_url=cta_url, unterschrift=[gruss, 'Robert Jank', 'OpenMycoNet'], mail_lang=lang)
    try:
        mail.send(msg)
    except Exception as e:   # Mailfehler duerfen den Ablauf nicht anhalten
        logger.error('Sporist-Mail „%s“ an %s nicht gesendet: %s', betreff, empfaenger, e)


def _admin_adresse():
    return os.getenv('ADMIN_NOTIFY_EMAIL') or os.getenv('MAIL_USERNAME')


# Seit 30.11.2026 in der Sprache des Kontos (Robby: Sporists koennen bald auch aus dem Ausland kommen).
# Texte in omn/daten/seiten/mitteilungen.json (mail_sp_*); Admin-Mails bleiben deutsch.
_DATUM = {'de': '%d.%m.%Y', 'en': '%d/%m/%Y', 'nl': '%d-%m-%Y', 'fr': '%d/%m/%Y', 'es': '%d/%m/%Y'}


def _sprache(eintrag):
    from omn.i18n import LANGS
    from omn.models import Nutzer
    konto = Nutzer.query.filter_by(email=(eintrag.email or '').lower()).first()
    return konto.sprache if konto is not None and konto.sprache in LANGS else 'de'


def _texte(eintrag):
    from omn.seitentexte import Seitentexte
    lang = _sprache(eintrag)
    M = Seitentexte('mitteilungen', lang)

    def T(key, **werte):
        text = M(key)
        for name, wert in werte.items():
            text = text.replace('{' + name + '}', str(wert))
        return text
    return lang, T


def _euro_in(betrag, lang):
    return f'€{betrag:.2f}' if lang == 'en' else _euro(betrag)


def _datum_in(tag, lang):
    return tag.strftime(_DATUM.get(lang, '%d.%m.%Y'))


def mail_anfrage_eingegangen(eintrag):
    """Nach dem Absenden: Bestaetigung an den Antragsteller + Hinweis an den Admin. Vorgemerkte Anfragen
    (Sitz ausserhalb DE / Plaetze voll) bekommen die Vormerkungs-Mail statt der Eingangsbestaetigung."""
    from omn.foerderer import _base_url
    lang, T = _texte(eintrag)
    if eintrag.status == 'vorgemerkt':
        satz = (T('mail_sp_vorgemerkt_ausland', firma=eintrag.firma) if eintrag.vormerk_grund == 'ausland'
                else T('mail_sp_vorgemerkt_kontingent', firma=eintrag.firma, jahr=eintrag.vorgemerkt_fuer_jahr or ''))
        _senden(eintrag.email, T('mail_sp_vorgemerkt_betreff'), T('mail_sp_vorgemerkt_titel'), [
            T('mail_sp_hallo'), satz,
            T('mail_sp_vorgemerkt_2', datum=_datum_in(eintrag.vorgemerkt_bis, lang)),
        ], lang=lang)
        kopf = (f'Neue Vormerkung ({"Sitz außerhalb Deutschlands: " + (eintrag.land or "?") if eintrag.vormerk_grund == "ausland" else "Plätze voll, für " + str(eintrag.vorgemerkt_fuer_jahr)})')
    else:
        _senden(eintrag.email, T('mail_sp_eingang_betreff'), T('mail_sp_eingang_titel'), [
            T('mail_sp_hallo'), T('mail_sp_eingang_1', firma=eintrag.firma), T('mail_sp_eingang_2'),
        ], lang=lang)
        kopf = 'Eine neue Sporist-Anfrage wartet auf Prüfung (noch keine Zahlung).'
    _senden(_admin_adresse(), f'Neue Sporist-{"Vormerkung" if eintrag.status == "vorgemerkt" else "Anfrage"}: '
            f'{eintrag.firma}', 'Neue Sporist-Anfrage', [
        kopf, f'Sitz: {eintrag.land or "(nicht angegeben)"}',
        f'Unternehmen: {eintrag.firma}', f'Ansprechpartner: {eintrag.ansprechpartner or "(nicht angegeben)"}',
        f'E-Mail: {eintrag.email}', f'Website: {eintrag.website or "(nicht angegeben)"}',
        f'Jahresbeitrag: {_euro(eintrag.betrag)}', f'Beschreibung: {eintrag.beschreibung}',
        f'Sprache des Kontos: {lang}',
    ], 'Im Admin prüfen', f'{_base_url()}/admin/foerderer')


def _mail_annahme(eintrag):
    lang, T = _texte(eintrag)
    _senden(eintrag.email, T('mail_sp_annahme_betreff'), T('mail_sp_annahme_titel'), [
        T('mail_sp_hallo'), T('mail_sp_annahme_1', firma=eintrag.firma),
        T('mail_sp_annahme_2', betrag=_euro_in(eintrag.betrag, lang), tage=zahlungsfrist().days),
        T('mail_sp_annahme_3'),
    ], T('mail_sp_annahme_knopf'), zahlungsseite_url(eintrag), lang=lang)


def _mail_veroeffentlicht(eintrag, zahlung, verlaengerung):
    from urllib.parse import quote

    from omn.foerderer import _base_url
    lang, T = _texte(eintrag)
    datum = _datum_in(zahlung.zeitraum_bis, lang)
    if verlaengerung:
        titel, satz = T('mail_sp_verlaengert_titel'), T('mail_sp_verlaengert_1', firma=eintrag.firma, datum=datum)
    else:
        titel, satz = T('mail_sp_online_titel'), T('mail_sp_online_1', firma=eintrag.firma, datum=datum)
    _senden(eintrag.email, T('mail_sp_rechnung_betreff', titel=titel, nr=zahlung.rechnung_nr), titel, [
        T('mail_sp_hallo'), satz, T('mail_sp_online_2'),
    ], T('mail_sp_rechnung_knopf', nr=zahlung.rechnung_nr),
        f'{_base_url()}/foerderer/rechnung?t={quote(zahlung.rechnung_token)}', lang=lang)


def _mail_erinnerung(eintrag, mit_link=True):
    """Ohne Link, solange Zahlungen nicht freigegeben sind oder kein Platz reserviert werden konnte."""
    lang, T = _texte(eintrag)
    _senden(eintrag.email, T('mail_sp_erinnerung_betreff'), T('mail_sp_erinnerung_titel'), [
        T('mail_sp_hallo'),
        T('mail_sp_erinnerung_1', firma=eintrag.firma, datum=_datum_in(eintrag.laeuft_ab_am, lang)),
        T('mail_sp_erinnerung_2' if mit_link else 'mail_sp_erinnerung_2_ohne'),
    ], *((T('mail_sp_erinnerung_knopf'), zahlungsseite_url(eintrag)) if mit_link else (None, None)), lang=lang)


def vormerkung_url(eintrag):
    from omn.foerderer import _base_url
    return f'{_base_url()}/foerderer/vormerkung/{eintrag.vormerk_schluessel}'


def _mail_vormerk_erinnerung(eintrag):
    lang, T = _texte(eintrag)
    _senden(eintrag.email, T('mail_sp_vormerk_erinnerung_betreff'), T('mail_sp_vormerk_erinnerung_titel'), [
        T('mail_sp_hallo'),
        T('mail_sp_vormerk_erinnerung_1', firma=eintrag.firma, datum=_datum_in(eintrag.vorgemerkt_bis, lang)),
        T('mail_sp_vormerk_erinnerung_2'),
    ], T('mail_sp_vormerk_erinnerung_knopf'), vormerkung_url(eintrag), lang=lang)


def _mail_verfallen(eintrag):
    lang, T = _texte(eintrag)
    seite = SPORIST_SEITE + ('' if lang == 'de' else f'?lang={lang}')
    _senden(eintrag.email, T('mail_sp_verfallen_betreff'), T('mail_sp_verfallen_titel'), [
        T('mail_sp_hallo'), T('mail_sp_verfallen_1', firma=eintrag.firma, tage=zahlungsfrist().days),
        T('mail_sp_verfallen_2', seite=seite),
    ], lang=lang)


def mail_zahlung_ungeklaert(eintrag, betrag, waehrung, txn_id, grund):
    """Geld ist eingegangen, wurde aber nicht verbucht (Stufe A) -- Robby klaert von Hand."""
    from omn.foerderer import _base_url
    _senden(_admin_adresse(), f'Sporist-Zahlung NICHT verbucht: {eintrag.firma}', 'Zahlung prüfen', [
        f'Für „{eintrag.firma}“ ist eine Zahlung eingegangen, die nicht automatisch verbucht wurde.',
        f'Betrag: {betrag:.2f} {waehrung or ""}'.strip() + (f' · PayPal-Transaktion {txn_id}' if txn_id else ''),
        f'Grund: {grund}',
        'Der Eintrag ist nicht freigeschaltet, es gibt keine Rechnung. Bitte klären: zuordnen oder zurückzahlen.',
    ], 'Im Admin ansehen', f'{_base_url()}/admin/foerderer')


def _mail_admin_zahlung(eintrag, zahlung):
    from omn.foerderer import _base_url
    weg = 'PayPal' if zahlung.art == 'paypal' else 'Überweisung'
    _senden(_admin_adresse(), f'Sporist-Zahlung: {eintrag.firma} ({_euro(zahlung.betrag)})', 'Sporist-Zahlung verbucht', [
        f'{eintrag.firma}: {_euro(zahlung.betrag)} per {weg}' + (f' (Transaktion {zahlung.paypal_txn_id})'
                                                                 if zahlung.paypal_txn_id else '') + '.',
        f'Veröffentlicht bis {_datum(zahlung.zeitraum_bis)}, Rechnung {zahlung.rechnung_nr} verschickt.',
    ], 'Im Admin ansehen', f'{_base_url()}/admin/foerderer')
