"""
registrierung.py — OpenMycoNet allgemeine Registrierung (Double-Opt-in)
Einbinden in app.py: from registrierung import registrierung_bp, register_nutzer_core;
app.register_blueprint(registrierung_bp)
"""

import logging
import os
import re
import secrets
from datetime import timedelta

from flask import Blueprint, request, jsonify, render_template
from flask_mail import Message

from omn.extensions import db, mail
from omn.models import Nutzer
from omn.i18n import LANGS
from omn.spam_schutz import email_gueltig, ip_erlaubt, kuerzen
from omn.zeit import utcnow

logger = logging.getLogger(__name__)

registrierung_bp = Blueprint("registrierung", __name__)

NAME_MAX_LAENGE = 100   # wie Nutzer.name
FEHLER_BEREITS_REGISTRIERT = 'Diese E-Mail ist bereits registriert.'
FEHLER_EMAIL_UNGUELTIG = 'Bitte eine gültige E-Mail-Adresse angeben.'

# Antworten von /api/register: "code" waehlt im Formular die uebersetzte Meldung
# (translations.json a_err_<code>). Die Rohmeldung des Mailservers geht nie an den
# Browser, sie steht nur im Log.
API_FEHLER = {
    'email': 'E-Mail-Adresse fehlt.',
    'limit': 'Zu viele Anfragen — bitte später erneut versuchen.',
    'mail': 'Die Bestätigungsmail konnte nicht verschickt werden.',
}


def _api_fehler(code, status):
    return jsonify({"error": API_FEHLER[code], "code": code}), status


def _maskiert(email):
    """Fuers Log: genug, um eine Meldung zuzuordnen (Domain), ohne die volle Adresse."""
    name, _, domain = (email or '').partition('@')
    return f'{name[:1]}***@{domain}'


def register_nutzer_core(name, email, sprache, land, gruppe, ip=None, rollback_on_mail_fail=True,
                         newsletter=False):
    """
    Legt einen neuen Nutzer an und verschickt die Bestätigungsmail (Double-Opt-in).
    Gibt (nutzer, fehlertext) zurück.

    newsletter: nur True, wenn die Person ausdrücklich eingewilligt hat (Häkchen
    „Ja, ich möchte per E-Mail … informiert werden“ auf der Startseite). Sonst
    `keine_mails=True` — Rund-Mails (Newsletter, News-Benachrichtigung) gehen nur
    an bestätigte Nutzer MIT Einwilligung. Bewerbung, Förderer- und
    Kooperationsanträge haben kein solches Häkchen und legen daher ohne
    Einwilligung an. Transaktionale Mails sind davon unberührt.

    rollback_on_mail_fail=True (Standard, für die eigenständige Registrierung, wo die
    Bestätigungsmail der ganze Zweck der Anfrage ist): schlägt der Mailversand fehl,
    wird der Nutzer wieder gelöscht und (None, fehlertext) zurückgegeben.

    rollback_on_mail_fail=False (für den Fall, dass die Registrierung nur ein
    Nebeneffekt einer anderen Anfrage ist, z.B. einer Knoten-Bewerbung): der Nutzer
    bleibt bestehen (unbestätigt) auch wenn die Mail fehlschlägt, der Fehler wird nur
    geloggt, (nutzer, fehlertext) wird zurückgegeben.
    """
    # Name landet in Mails mit unserem Absender: Zeilenumbrueche raus, Laenge begrenzen.
    name = re.sub(r'\s+', ' ', name or '').strip()[:NAME_MAX_LAENGE]
    # Sicherheitspruefung 30.11.2026: Adresse pruefen, uebrige Felder auf die Spaltenlaenge bzw. bekannte
    # Werte begrenzen (vorher ungeprueft -> auf PostgreSQL Fehler 500, beliebige Werte in sprache/gruppe).
    email = (email or '').strip().lower()
    if not email_gueltig(email):
        return None, FEHLER_EMAIL_UNGUELTIG
    sprache = sprache if sprache in LANGS else 'de'
    land = kuerzen(land, 100)
    gruppe = kuerzen(gruppe, 50) or 'allgemein'
    if Nutzer.query.filter_by(email=email).first():
        return None, FEHLER_BEREITS_REGISTRIERT

    token = secrets.token_urlsafe(32)
    nutzer = Nutzer(
        name=name, email=email, sprache=sprache,
        land=land, gruppe=gruppe, token=token, ip=ip,
        keine_mails=not newsletter,
        newsletter_einwilligung_am=utcnow() if newsletter else None,
    )
    db.session.add(nutzer)
    db.session.commit()

    base_url = os.getenv('BASE_URL', 'https://api.openmyconet.de')
    confirm_url = f'{base_url}/confirm/{token}'
    # Seit 30.11.2026 in der Sprache der Registrierung (vorher nur Deutsch), Texte in
    # omn/daten/seiten/mitteilungen.json (mail_reg_*); der Link fuehrt mit ?lang= auf die Bestaetigungsseite.
    from omn.seitentexte import Seitentexte
    M = Seitentexte('mitteilungen', sprache)
    if sprache != 'de':
        confirm_url += f'?lang={sprache}'
    hallo = M('mail_reg_hallo').replace('{name}', name)
    msg = Message(subject=M('mail_reg_betreff'), recipients=[email])
    msg.body = '\n\n'.join([hallo, M('mail_reg_text'), confirm_url, M('mail_reg_hinweis'),
                            M('mail_team') + '\nhttps://www.openmyconet.de']) + '\n'
    msg.html = render_template(
        'transaktions_email.html',
        mail_lang=sprache,
        fusszeile=M('mail_team'),
        titel=M('mail_reg_titel'),
        zeilen=[hallo, M('mail_reg_text')],
        cta_text=M('mail_reg_knopf'),
        cta_url=confirm_url,
        hinweis=M('mail_reg_hinweis'),
    )
    try:
        mail.send(msg)
    except Exception as e:
        fehler = f'Mailversand fehlgeschlagen: {e!s}'
        if rollback_on_mail_fail:
            db.session.delete(nutzer)
            db.session.commit()
            # Ohne diese Zeile bleibt kein Hinweis: das Konto ist ja wieder geloescht
            # (Anlass: Registrierung eines Doktoranden scheiterte im Nov. 2026 spurlos).
            logger.error("Registrierung zurückgenommen, Bestätigungsmail an %s fehlgeschlagen: %s",
                         _maskiert(email), e)
            return None, fehler
        logger.error("Registrierungs-Bestätigungsmail konnte nicht gesendet werden (%s): %s", email, e)
        return nutzer, fehler

    return nutzer, None


# Hoechstens ein Einwilligungslink je Nutzer in diesem Zeitraum (sonst koennte
# jemand eine fremde Adresse ueber das Formular mit Mails fluten).
EINWILLIGUNG_SPERRE = timedelta(hours=1)


def einwilligung_url(nutzer):
    base_url = os.getenv('BASE_URL', 'https://api.openmyconet.de')
    return f'{base_url}/newsletter/einwilligen/{nutzer.token}'


def einwilligung_nachricht(nutzer, bestand=False):
    """Mail mit dem Einwilligungslink. Erst der Klick (und das Bestaetigen auf der
    Seite) meldet an; wer nichts tut, bekommt keine Rund-Mails.
    bestand=True: einmalige Nachfrage an Bestandsnutzer (`flask einwilligung-anfragen`)."""
    url = einwilligung_url(nutzer)
    if bestand:
        zeilen = [
            f'Hallo {nutzer.name},',
            'wir haben unsere E-Mail-Einstellungen überarbeitet: Newsletter und '
            'News-Benachrichtigungen schicken wir ab sofort nur noch, wenn du '
            'ausdrücklich zugestimmt hast.',
            'Möchtest du weiterhin über Neuigkeiten von OpenMycoNet informiert werden? '
            'Dann bestätige das bitte über den Knopf unten. Wenn nicht, musst du nichts '
            'tun: Du bekommst dann keine weiteren Rund-Mails, dein Konto bleibt bestehen.',
        ]
        betreff = 'OpenMycoNet — Möchtest du weiter Neuigkeiten bekommen?'
    else:
        zeilen = [
            f'Hallo {nutzer.name},',
            'du möchtest per E-Mail über Neuigkeiten von OpenMycoNet informiert werden. '
            'Bitte bestätige das über den Knopf unten.',
            'Warst du das nicht? Dann ignoriere diese Mail einfach, es passiert nichts.',
        ]
        betreff = 'OpenMycoNet — Bitte bestätige: Neuigkeiten per E-Mail'
    msg = Message(subject=betreff, recipients=[nutzer.email])
    msg.body = '\n\n'.join([*zeilen, url, 'Das OpenMycoNet-Team\nhttps://www.openmyconet.de']) + '\n'
    msg.html = render_template(
        'transaktions_email.html',
        titel='Neuigkeiten per E-Mail',
        zeilen=zeilen,
        cta_text='Ja, ich möchte Neuigkeiten bekommen',
        cta_url=url,
        hinweis='Du kannst dich in jeder Rund-Mail mit einem Klick wieder abmelden.',
    )
    return msg


def _einwilligung_anfragen(nutzer):
    """Bestehender Nutzer ohne Einwilligung setzt beim erneuten Registrieren das
    Haekchen: nichts direkt umstellen, sondern Einwilligungslink schicken
    (Robby, 28.09.2026). Innerhalb der Sperre still nichts tun."""
    jetzt = utcnow()
    if nutzer.einwilligung_angefragt_am and jetzt - nutzer.einwilligung_angefragt_am < EINWILLIGUNG_SPERRE:
        return None
    try:
        mail.send(einwilligung_nachricht(nutzer))
    except Exception as e:
        logger.error("Einwilligungsmail konnte nicht gesendet werden (%s): %s", nutzer.email, e)
        return f'Mailversand fehlgeschlagen: {e!s}'
    nutzer.einwilligung_angefragt_am = jetzt
    db.session.commit()
    return None


@registrierung_bp.route("/api/register", methods=["POST"])
def api_register():
    """
    Erwartet Formulardaten (multipart/form-data oder x-www-form-urlencoded):
        name, email, land, gruppe, newsletter (Checkbox, nur bei Einwilligung
        mitgeschickt), sowie die Sprache entweder als "lang" (so
        sendet es index.html, wie auch bei /api/bewerbung) oder als "sprache"
        (so sendet es das eigenständige register.html-Formular).
    Gibt zurück:
        { "ok": true } oder { "error": "..." }
    """
    if request.form.get("website"):
        # Honeypot getroffen — stiller Erfolg vortäuschen, nichts speichern.
        return jsonify({"ok": True})

    ip = request.remote_addr
    if not ip_erlaubt(ip, "register"):
        return _api_fehler('limit', 429)

    name = (request.form.get("name") or "").strip()
    email = (request.form.get("email") or "").strip().lower()
    sprache = (request.form.get("lang") or request.form.get("sprache") or "de").strip()
    land = (request.form.get("land") or "").strip()
    gruppe = (request.form.get("gruppe") or "allgemein").strip()
    # Browser schicken eine angehakte Checkbox als "on" mit, eine leere gar nicht.
    newsletter = (request.form.get("newsletter") or "").strip().lower() in ("on", "1", "true", "ja")

    if not email_gueltig(email):
        return _api_fehler('email', 400)

    vorhanden = Nutzer.query.filter_by(email=email).first()
    if vorhanden and newsletter and vorhanden.keine_mails:
        if _einwilligung_anfragen(vorhanden):
            return _api_fehler('mail', 400)
        return jsonify({"ok": True, "einwilligung_angefragt": True})

    if vorhanden:
        # Keine Auskunft, ob die Adresse schon registriert ist (sonst laesst sich
        # das Formular als Abfrage fuer fremde Adressen missbrauchen).
        return jsonify({"ok": True})

    _nutzer, fehler = register_nutzer_core(
        name, email, sprache, land, gruppe, ip=ip, newsletter=newsletter,
    )
    if fehler and fehler != FEHLER_BEREITS_REGISTRIERT:   # Doppelklick-Rennen: wie oben, keine Auskunft
        return _api_fehler('mail', 400)
    return jsonify({"ok": True})
