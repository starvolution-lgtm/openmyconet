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
"""
import logging
import os
import secrets
from datetime import datetime, timedelta

from flask import render_template
from flask_mail import Message

from omn.extensions import db, mail
from omn.models import Foerderer, SporistZahlung
from omn.zeit import utcnow

logger = logging.getLogger(__name__)

ZAHLUNGSFRIST = timedelta(days=30)        # Annahme -> Zahlung (Robby 27.11.)
ERINNERUNG_VORLAUF = timedelta(days=30)   # Erinnerung vor Ablauf, einmalig (Robby 27.11.)
MIN_BETRAG = 50
MAX_BETRAG = 10000
SPORIST_SEITE = 'https://www.openmyconet.de/sporist-werden'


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


# --- Zustandswechsel -------------------------------------------------------------------------

def annehmen(eintrag):
    """Admin nimmt eine Sporist-Anfrage an: Schluessel fuer die Zahlungsseite, Mail mit Link."""
    eintrag.status = 'angenommen'
    eintrag.angenommen_am = utcnow()
    eintrag.status_geaendert_am = utcnow()
    if not eintrag.zahlung_schluessel:
        eintrag.zahlung_schluessel = secrets.token_urlsafe(32)
    db.session.commit()
    _mail_annahme(eintrag)


def zahlung_verbuchen(eintrag, betrag, art, txn_id=None):
    """Zahlung (erste oder Verlaengerung) verbuchen: Laufzeit, Status, Rolle, Rechnung + Mail.
    Liefert die neue SporistZahlung."""
    from omn.roles import nutzer_finden_oder_anlegen, sporist_setzen

    heute = utcnow().date()
    verlaengert = eintrag.status == 'active' and eintrag.laeuft_ab_am and eintrag.laeuft_ab_am >= heute
    von = eintrag.laeuft_ab_am + timedelta(days=1) if verlaengert else heute
    bis = jahr_spaeter(von) - timedelta(days=1)

    zahlung = SporistZahlung(foerderer_id=eintrag.id, betrag=float(betrag), art=art,
                             paypal_txn_id=txn_id or None, zeitraum_von=von, zeitraum_bis=bis)
    db.session.add(zahlung)
    erste = eintrag.status != 'active' and eintrag.aktiviert_am is None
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
    zahlen = {'verfallen': 0, 'erinnert': 0, 'abgelaufen': 0}

    for e in Foerderer.query.filter_by(typ='foerderer', status='angenommen').all():
        if e.angenommen_am and e.angenommen_am + ZAHLUNGSFRIST < jetzt:
            e.status = 'verfallen'
            e.status_geaendert_am = utcnow()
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
            db.session.commit()
            zahlen['abgelaufen'] += 1
        elif e.erinnert_am is None and e.laeuft_ab_am - ERINNERUNG_VORLAUF <= heute:
            if not e.zahlung_schluessel:
                e.zahlung_schluessel = secrets.token_urlsafe(32)
            e.erinnert_am = utcnow()
            db.session.commit()
            _mail_erinnerung(e)
            zahlen['erinnert'] += 1
    return zahlen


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
    """Nach dem Absenden: Bestaetigung an den Antragsteller + Hinweis an den Admin."""
    from omn.foerderer import _base_url
    lang, T = _texte(eintrag)
    _senden(eintrag.email, T('mail_sp_eingang_betreff'), T('mail_sp_eingang_titel'), [
        T('mail_sp_hallo'), T('mail_sp_eingang_1', firma=eintrag.firma), T('mail_sp_eingang_2'),
    ], lang=lang)
    _senden(_admin_adresse(), f'Neue Sporist-Anfrage: {eintrag.firma}', 'Neue Sporist-Anfrage', [
        'Eine neue Sporist-Anfrage wartet auf Prüfung (noch keine Zahlung).',
        f'Unternehmen: {eintrag.firma}', f'Ansprechpartner: {eintrag.ansprechpartner or "(nicht angegeben)"}',
        f'E-Mail: {eintrag.email}', f'Website: {eintrag.website or "(nicht angegeben)"}',
        f'Jahresbeitrag: {_euro(eintrag.betrag)}', f'Beschreibung: {eintrag.beschreibung}',
        f'Sprache des Kontos: {lang}',
    ], 'Im Admin prüfen', f'{_base_url()}/admin/foerderer')


def _mail_annahme(eintrag):
    lang, T = _texte(eintrag)
    _senden(eintrag.email, T('mail_sp_annahme_betreff'), T('mail_sp_annahme_titel'), [
        T('mail_sp_hallo'), T('mail_sp_annahme_1', firma=eintrag.firma),
        T('mail_sp_annahme_2', betrag=_euro_in(eintrag.betrag, lang), tage=ZAHLUNGSFRIST.days),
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


def _mail_erinnerung(eintrag):
    lang, T = _texte(eintrag)
    _senden(eintrag.email, T('mail_sp_erinnerung_betreff'), T('mail_sp_erinnerung_titel'), [
        T('mail_sp_hallo'),
        T('mail_sp_erinnerung_1', firma=eintrag.firma, datum=_datum_in(eintrag.laeuft_ab_am, lang)),
        T('mail_sp_erinnerung_2'),
    ], T('mail_sp_erinnerung_knopf'), zahlungsseite_url(eintrag), lang=lang)


def _mail_verfallen(eintrag):
    lang, T = _texte(eintrag)
    seite = SPORIST_SEITE + ('' if lang == 'de' else f'?lang={lang}')
    _senden(eintrag.email, T('mail_sp_verfallen_betreff'), T('mail_sp_verfallen_titel'), [
        T('mail_sp_hallo'), T('mail_sp_verfallen_1', firma=eintrag.firma, tage=ZAHLUNGSFRIST.days),
        T('mail_sp_verfallen_2', seite=seite),
    ], lang=lang)


def _mail_admin_zahlung(eintrag, zahlung):
    from omn.foerderer import _base_url
    weg = 'PayPal' if zahlung.art == 'paypal' else 'Überweisung'
    _senden(_admin_adresse(), f'Sporist-Zahlung: {eintrag.firma} ({_euro(zahlung.betrag)})', 'Sporist-Zahlung verbucht', [
        f'{eintrag.firma}: {_euro(zahlung.betrag)} per {weg}' + (f' (Transaktion {zahlung.paypal_txn_id})'
                                                                 if zahlung.paypal_txn_id else '') + '.',
        f'Veröffentlicht bis {_datum(zahlung.zeitraum_bis)}, Rechnung {zahlung.rechnung_nr} verschickt.',
    ], 'Im Admin ansehen', f'{_base_url()}/admin/foerderer')
