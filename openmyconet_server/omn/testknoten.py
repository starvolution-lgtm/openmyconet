"""Messknotenübersicht, Schritt 1: Testknoten Hoherodskopf (Auftrag Nody, 31.12.2026).

Zeigt, wie die Übersicht eines Messknotens aussehen soll. Am Hoherodskopf steht KEIN Messgerät von uns.
Wetter- und Satellitendaten sind echt und liegen als fertige Dateien vor, es gibt keinen Abruf im Betrieb.

Zugang: nur Superadmin (Admin-Sitzung) und die Mitgliedskonten aus TESTKNOTEN_NUTZER (.env, Nummern mit
Komma). Geprüft wird auf der Seite UND bei jeder Datendatei. Andere erhalten 404, ohne Anmeldung führt die
Seite zum Login. Nach dem Umzug gilt die Admin-Sitzung nur auf api.openmyconet.de; dort leitet umzug.py
/dashboard nach .org weiter. Auf Prod geht der Weg also über ein eingetragenes Mitgliedskonto.

Die Dateien liegen in instance/testknoten/, NICHT im Repository: das ist öffentlich, dort könnte sie jeder
abrufen. Die Adressen haben absichtlich keine Endung (nginx behandelt .webp usw. gesondert).
"""
import os

from flask import Blueprint, abort, current_app, redirect, render_template, send_file, session, url_for

from omn.extensions import db
from omn.models import AdminUser, Nutzer

testknoten_bp = Blueprint('testknoten', __name__)

DATEIEN = {   # Name in der Adresse -> (Datei in instance/testknoten/, Typ)
    'wetter': ('daten.json', 'application/json'),
    'satellit': ('sat.json', 'application/json'),
    'bilder': ('sat.webp', 'image/webp'),
}


def _mitglied():
    """Angemeldetes Mitglied oder None."""
    if not session.get('nutzer_logged_in'):
        return None
    return db.session.get(Nutzer, session.get('nutzer_id') or 0)


def _ist_superadmin():
    """Wie omn/admin/core.py: Konto, Rolle und 2FA bei jeder Anfrage gegen die Datenbank, nie nur das Cookie."""
    if not session.get('admin_logged_in'):
        return False
    konto = db.session.get(AdminUser, session.get('admin_user_id') or 0)
    return bool(konto and konto.role == 'superadmin'
                and (konto.totp_aktiviert or not current_app.config.get('ADMIN_2FA_ERZWINGEN', True)))


def zugang(nutzer):
    """Darf diese Anfrage den Testknoten sehen? Auch für den Reiter in dashboard_base.html."""
    if nutzer and nutzer.bestaetigt and nutzer.id in current_app.config.get('TESTKNOTEN_NUTZER', ()):
        return True
    return _ist_superadmin()


@testknoten_bp.app_context_processor
def _helfer():
    return {'testknoten_zugang': zugang}


@testknoten_bp.after_request
def _nicht_speichern(antwort):
    # no-cache: der Browser fragt jedes Mal nach, die Zugriffsprüfung läuft also auch bei gemerkten Dateien
    antwort.headers['Cache-Control'] = 'private, no-cache'
    antwort.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return antwort


@testknoten_bp.route('/dashboard/knotenbetreiber/testknoten')
def seite():
    nutzer = _mitglied()
    if not zugang(nutzer):
        if nutzer is None:
            return redirect(url_for('dashboard.login', weiter=url_for('testknoten.seite')))
        abort(404)
    return render_template('dashboard_testknoten.html', nutzer=nutzer)


@testknoten_bp.route('/dashboard/knotenbetreiber/testknoten/daten/<name>')
def daten(name):
    if not zugang(_mitglied()) or name not in DATEIEN:
        abort(404)
    datei, typ = DATEIEN[name]
    pfad = os.path.join(current_app.instance_path, 'testknoten', datei)
    if not os.path.isfile(pfad):
        abort(404)
    return send_file(pfad, mimetype=typ, conditional=True, etag=True)
