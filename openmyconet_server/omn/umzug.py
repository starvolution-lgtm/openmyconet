"""umzug.py -- Regeln fuer den Umzug auf www.openmyconet.org (25.12.2026), gelten vor allen Routen.

1. Admin-Sperre: /admin, /mcc, /login, /logout gibt es auf KEINER .org-Adresse -- 404, keine Weiterleitung.
   Der Schutz per Client-Zertifikat haengt an api.openmyconet.de. Gilt immer, auch vor dem Umschalten und
   auch fuer angemeldete Admins; nginx sperrt zusaetzlich.
2. Alte Mitglieder-Links: nach dem Umschalten (OMN_HAUPTDOMAIN=openmyconet.org) leitet api.openmyconet.de
   Seitenaufrufe des Mitgliederbereichs auf dieselbe Seite unter .org. Nur GET/HEAD und nur Seiten, deren
   Oeffnen nichts verbraucht -- eingeloest wird erst auf .org, dort entsteht dann auch die Sitzung.
   Wer beim Umschalten eine Einloese-Seite (Anmeldelink, Einladung) noch offen hat und dort absendet, kommt
   per 303 auf dieselbe Seite unter .org; auf .de wird dabei nichts eingeloest.
   NICHT dabei: /api/, PayPal-IPN, /foerderer/danke + /foerderer/rechnung (laufende Zahlung haengt an der
   alten Sitzung), /confirm (bestaetigt schon beim Oeffnen), /abmelden, /newsletter, /themen-folgen-beenden.
"""
import re

from flask import abort, redirect, request

from omn import adressen

_ADMIN_BLUEPRINTS = {'admin', 'mcc', 'kontrollzentrum'}
_ADMIN_PFAD = re.compile(r'^/+(admin|mcc|login|logout)(/|$)', re.IGNORECASE)
_EINLOESEN_PFAD = re.compile(r'^/(dashboard/auth|austausch/einladung)/')
_MITGLIEDER_PFAD = re.compile(r'^/(dashboard|austausch|themen|foerderer/(zahlung|vormerkung|antrag|kooperation))(/|$)')


def _admin_sperre():
    if adressen.ist_neue_domain(adressen.host_von(request)) and (
            request.blueprint in _ADMIN_BLUEPRINTS or _ADMIN_PFAD.match(request.path)):
        abort(404)


def _alte_mitglieder_links():
    if not adressen.UMGEZOGEN or adressen.host_von(request) != adressen.API_HOST_ALT:
        return None
    if request.method in ('GET', 'HEAD') and _MITGLIEDER_PFAD.match(request.path):
        code = 302
    elif request.method == 'POST' and _EINLOESEN_PFAD.match(request.path):
        code = 303
    else:
        return None
    antwort = redirect(adressen.WEBSITE + request.full_path.rstrip('?'), code=code)
    antwort.headers['Cache-Control'] = 'no-store'
    return antwort


def register(app):
    """Nach init_i18n (die Fehlerseite braucht die Sprache), vor allen Blueprint-Pruefungen."""
    app.before_request(_admin_sperre)
    app.before_request(_alte_mitglieder_links)
    app.jinja_env.globals.update(website=adressen.WEBSITE, website_text=adressen.WEBSITE_TEXT,
                                 umgezogen=adressen.UMGEZOGEN, website_hosts=adressen.WEBSITE_HOSTS,
                                 api_host_alt=adressen.API_HOST_ALT)
