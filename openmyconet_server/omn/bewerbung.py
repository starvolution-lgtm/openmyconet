"""
bewerbung.py — OpenMycoNet Knotenbetreiber-Bewerbungen
Einbinden in app.py: from bewerbung import bewerbung_bp; app.register_blueprint(bewerbung_bp)
"""

import logging
import math
import os

from flask import Blueprint, jsonify, render_template, request
from flask_mail import Message

from omn.extensions import db, mail
from omn.i18n import LANGS
from omn.models import Bewerbung, Nutzer
from omn.registrierung import register_nutzer_core
from omn.spam_schutz import email_gueltig, ip_erlaubt, kuerzen

logger = logging.getLogger(__name__)

bewerbung_bp = Blueprint("bewerbung", __name__)

MOTIVATION_MAX = 5000   # wie maxlength im Formular (mitmachen.html)


def _konto_hinweis_senden(nutzer):
    """Kurze Mail an den Inhaber eines bestehenden Kontos: Eine Bewerbung mit seiner Adresse ist
    eingegangen. Texte in omn/daten/seiten/mitglieder.json (mail_bew_*), Sprache des Kontos."""
    from omn.seitentexte import Seitentexte
    lang = nutzer.sprache if nutzer.sprache in LANGS else "de"
    M = Seitentexte("mitglieder", lang)
    team = M("mail_bew_team")
    zeilen = [M("mail_bew_hallo").replace("{name}", nutzer.name or ""), M("mail_bew_text"), M("mail_bew_nicht_du")]
    msg = Message(subject=M("mail_bew_betreff"), recipients=[nutzer.email])
    msg.body = "\n\n".join([*zeilen, team + "\nhttps://www.openmyconet.de"]) + "\n"
    msg.html = render_template("transaktions_email.html", mail_lang=lang, fusszeile=team,
                               titel=M("mail_bew_betreff"), zeilen=zeilen)
    try:
        mail.send(msg)
    except Exception as e:
        logger.error("Hinweis-Mail zur Bewerbung konnte nicht gesendet werden (%s): %s", nutzer.email, e)


@bewerbung_bp.route("/api/bewerbung", methods=["POST"])
def bewerbung_einreichen():
    """
    Erwartet Formulardaten (multipart/form-data oder x-www-form-urlencoded):
        name, email, rolle, profession, node_substrat, adresse, lat, lon, motivation, lang
    Gibt zurück:
        { "ok": true } oder { "error": "..." }
    """
    if request.form.get("website"):
        # Honeypot getroffen — stiller Erfolg vortäuschen, nichts speichern.
        return jsonify({"ok": True})

    ip = request.remote_addr
    if not ip_erlaubt(ip, "bewerbung"):
        return jsonify({"error": "Zu viele Anfragen — bitte später erneut versuchen."}), 429

    # Grenzen wie die Datenbankspalten (Sicherheitspruefung 30.11.2026: vorher ungekuerzt -> auf
    # PostgreSQL Fehler 500 bei zu langen Feldern, Bewerbungstext bis 12 MB)
    email = (request.form.get("email") or "").strip().lower()
    motivation = (request.form.get("motivation") or "").strip()
    substrat = kuerzen(request.form.get("node_substrat"), 200)
    name = kuerzen(request.form.get("name"), 100)

    if not email or not motivation or not substrat or not name:
        return jsonify({"error": "Pflichtfelder fehlen (Ansprechpartner, E-Mail, Substrat, Motivation)"}), 400
    if not email_gueltig(email):
        return jsonify({"error": "Bitte eine gültige E-Mail-Adresse angeben."}), 400
    if len(motivation) > MOTIVATION_MAX:
        return jsonify({"error": f"Der Bewerbungstext ist zu lang (höchstens {MOTIVATION_MAX} Zeichen)."}), 400

    def parse_float(value, grenze):
        """Koordinate nur als endliche Zahl im gueltigen Bereich (kein NaN/inf)."""
        try:
            wert = float(value)
        except (TypeError, ValueError):
            return None
        return wert if math.isfinite(wert) and -grenze <= wert <= grenze else None

    sprache = (request.form.get("lang") or "de").strip()
    if sprache not in LANGS:
        sprache = "de"

    # Eine Knoten-Bewerbung ist immer auch eine Registrierung: bestehenden Nutzer
    # verknüpfen, oder einen neuen anlegen (Mailfehler bei der Bestätigungsmail
    # darf die Bewerbung selbst nicht verhindern — daher rollback_on_mail_fail=False).
    nutzer = Nutzer.query.filter_by(email=email).first()
    if nutzer:
        # Wer die Adresse eines bestehenden Kontos angibt, muss nicht dessen Inhaber sein: Die
        # Bewerbung erscheint in diesem Konto, deshalb erfährt der Inhaber per Mail davon (30.11.2026).
        _konto_hinweis_senden(nutzer)
    else:
        nutzer, fehler = register_nutzer_core(
            name, email, sprache, land="", gruppe="biocomm",
            ip=ip, rollback_on_mail_fail=False,
        )
        if fehler:
            logger.error("Automatische Registrierung aus Knoten-Bewerbung fehlgeschlagen (%s): %s", email, fehler)

    bewerbung = Bewerbung(
        name=name,
        email=email,
        rolle=kuerzen(request.form.get("rolle"), 50),
        profession=kuerzen(request.form.get("profession"), 200),
        substrat=substrat,
        adresse=kuerzen(request.form.get("adresse"), 300),
        lat=parse_float(request.form.get("lat"), 90),
        lon=parse_float(request.form.get("lon"), 180),
        motivation=motivation,
        sprache=sprache,
        nutzer_id=nutzer.id if nutzer else None,
        ip=ip,
    )
    db.session.add(bewerbung)
    db.session.commit()

    # Fürs Frontend: nur dann "bitte bestätige deine E-Mail" anzeigen, wenn
    # tatsächlich noch eine Bestätigung aussteht (nicht bei bereits bestätigten
    # Bestandsnutzern, sonst wäre der Hinweis irreführend).
    bestaetigung_erforderlich = bool(nutzer and not nutzer.bestaetigt)

    admin_email = os.getenv("ADMIN_NOTIFY_EMAIL") or os.getenv("MAIL_USERNAME")
    if admin_email:
        try:
            subject_name = (bewerbung.name or bewerbung.email).replace("\r", " ").replace("\n", " ")
            msg = Message(
                subject=f"Neue Knotenbetreiber-Bewerbung — {subject_name}",
                recipients=[admin_email],
            )
            msg.body = f"""Neue Bewerbung für einen BioComm-Knoten:

Name: {bewerbung.name or '(nicht angegeben)'}
E-Mail: {bewerbung.email}
Rolle: {bewerbung.rolle or '(nicht angegeben)'}
Beruf/Hintergrund: {bewerbung.profession or '(nicht angegeben)'}
Substrat: {bewerbung.substrat}
Adresse: {bewerbung.adresse or '(nicht angegeben)'}
Koordinaten: {bewerbung.lat}, {bewerbung.lon}

Bewerbungstext:
{bewerbung.motivation}

Verwalten unter /admin/bewerbungen
"""
            base_url = os.getenv('BASE_URL', 'https://api.openmyconet.de')
            msg.html = render_template(
                'transaktions_email.html',
                titel='Neue Knotenbetreiber-Bewerbung',
                zeilen=[
                    f'Name: {bewerbung.name or "(nicht angegeben)"}',
                    f'E-Mail: {bewerbung.email}',
                    f'Rolle: {bewerbung.rolle or "(nicht angegeben)"}',
                    f'Beruf/Hintergrund: {bewerbung.profession or "(nicht angegeben)"}',
                    f'Substrat: {bewerbung.substrat}',
                    f'Adresse: {bewerbung.adresse or "(nicht angegeben)"}',
                    f'Koordinaten: {bewerbung.lat}, {bewerbung.lon}',
                    f'Bewerbungstext: {bewerbung.motivation}',
                ],
                cta_text='Bewerbung verwalten',
                cta_url=f'{base_url}/admin/bewerbungen',
            )
            mail.send(msg)
        except Exception as e:
            logger.error("Bewerbungs-Benachrichtigung konnte nicht gesendet werden: %s", e)

    return jsonify({"ok": True, "bestaetigung_erforderlich": bestaetigung_erforderlich})
