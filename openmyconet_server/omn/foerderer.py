"""
foerderer.py — Foerderer-Antrag + PayPal-Checkout + IPN + PDF-Rechnung.
Portierung von foerderer-antrag.php/foerderer-ipn.php/foerderer-danke.php/
foerderer-rechnung.php (separater PHP/MySQL-Datentopf) nach Flask/SQLite.

PayPal Classic/NVP (_xclick + IPN), wie im Original — keine moderne Checkout-API.
PAYPAL_SANDBOX steuert Sandbox- vs. Live-Endpunkte, per Default sandbox (true).

Einbinden in app.py: from foerderer import foerderer_bp; app.register_blueprint(foerderer_bp)
"""
import logging
import os
import re
import secrets
import uuid
# defusedxml statt xml.etree: die geparste Datei ist ein vom Nutzer hochgeladenes
# SVG -- ein bösartiges SVG mit <!DOCTYPE ... <!ENTITY>> koennte sonst per XXE
# lokale Dateien lesen oder SSRF ausloesen. defusedxml deaktiviert Entities,
# externe DTDs und Entity-Expansion und wirft dann eine DefusedXmlException.
import defusedxml.ElementTree as ET
import xml.etree.ElementTree as _stdET  # nur fuers Serialisieren (tostring), kein Parsen
from defusedxml.common import DefusedXmlException
from urllib.parse import urlencode, quote

import requests
from flask import Blueprint, request, render_template, redirect, current_app, send_file, abort, session, url_for
from flask_mail import Message
from PIL import Image, UnidentifiedImageError

from omn import sporist
from omn.bildgroessen import logo_fassung_erzeugen
from omn.extensions import db, mail
from omn.models import Foerderer, RechnungsZaehler
from omn.roles import nutzer_finden_oder_anlegen
from omn.spam_schutz import ip_erlaubt
from omn.zeit import utcnow

logger = logging.getLogger(__name__)

foerderer_bp = Blueprint("foerderer", __name__)

BETRAG_OPTIONEN = [50, 100, 200, 500]
KATEGORIEN = [
    'Pilzzucht & Mykologie',
    'Landwirtschaft & Gartenbau',
    'Forstwirtschaft & Waldschutz',
    'Wissenschaft & Forschung',
    'Bildung & Medien',
    'Nachhaltige Produkte',
    'Technologie & Software',
    'Citizen Science & Bürgerforschung',
    'Behörden & Institutionen',
    'Schulen & Ausbildungsstätten',
    'Sonstiges',
]
ALLOWED_LOGO_EXT = {'jpg', 'jpeg', 'png', 'webp', 'svg', 'gif'}
LOGO_UPLOAD_SUBDIR = 'foerderer'  # unter app.config['UPLOAD_ROOT']
MAX_LOGO_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_LOGO_DIMENSION = 4000  # px, nur fuer Raster-Formate -- verhindert ueberdimensionierte Dateien

LIVE_FOERDERER_URL = 'https://www.openmyconet.de/foerderer.html'


MIN_BETRAG = 50
MAX_BETRAG = 10000
# Dateiname einer Vorschau-Datei (siehe antrag(), action 'preview')
_LOGO_VORSCHAU = re.compile(r'prev_[0-9a-f]{32}\.(?:jpg|jpeg|png|webp|svg|gif)')


def _parse_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _fehler(kennung, **werte):
    """Fehlermeldung als Kennung + Werte; die Formularvorlage (site/_fo_rahmen.html, fehlerliste)
    zeigt den Text aus omn/daten/seiten/formulare.json in der Seitensprache (seit 29.11.2026,
    vorher feste deutsche Sätze auch auf den Seiten in anderen Sprachen)."""
    return {'kennung': kennung, 'werte': {k: str(v) for k, v in werte.items()}}


def _antrag_pruefen(data):
    """Fehlertexte fuer die Felder eines Foerderer-Antrags (Vorschau UND Checkout).
    `not (a <= x <= b)` statt `x < a`: so faellt auch NaN durch."""
    fehler = []
    if len(data['firma']) < 2:
        fehler.append(_fehler('fehler_firma'))
    if len(data['beschreibung']) < 20:
        fehler.append(_fehler('fehler_beschreibung'))
    if not _email_gueltig(data['email']):
        fehler.append(_fehler('fehler_email'))
    if not (MIN_BETRAG <= data['betrag'] <= MAX_BETRAG):
        fehler.append(_fehler('fehler_betrag', min=MIN_BETRAG, max=MAX_BETRAG))
    return fehler


def _email_gueltig(email):
    return bool(re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email or ''))


# SVG-Sanitisierung: hochgeladene Logos werden per <img> eingebunden (dort keine
# Skriptausfuehrung), liegen aber unter einer oeffentlichen URL unter
# www.openmyconet.de/ -- ohne CSP-Header (nginx liefert /uploads/ direkt aus).
# Wird die .svg-Datei direkt aufgerufen, laeuft eingebettetes <script>/on*= in
# unserer eigenen Origin -> Stored XSS. Deshalb: strikte Allowlist an Elementen,
# keine Event-Handler, keine externen/js-Referenzen, keine url() in Styles.
_SVG_NS = 'http://www.w3.org/2000/svg'
_SVG_TAGS_OK = {
    'svg', 'g', 'defs', 'title', 'desc', 'style', 'symbol', 'use',
    'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon',
    'text', 'tspan', 'textpath',
    'lineargradient', 'radialgradient', 'stop', 'clippath', 'mask', 'pattern',
}
_SVG_URL_GIFT = re.compile(r'url\s*\(|@import|expression\s*\(|javascript:', re.I)


def _svg_lokalname(tag):
    return tag.rsplit('}', 1)[-1].lower() if isinstance(tag, str) else ''


def _svg_bereinigen(roh_bytes):
    """Gibt bereinigte SVG-Bytes zurueck oder None, wenn das Ergebnis kein
    brauchbares SVG mehr ist."""
    try:
        root = ET.fromstring(roh_bytes)
    except (ET.ParseError, DefusedXmlException):
        return None
    if _svg_lokalname(root.tag) != 'svg':
        return None

    def saeubere(el):
        for kind in list(el):
            if _svg_lokalname(kind.tag) not in _SVG_TAGS_OK:
                el.remove(kind)
            else:
                saeubere(kind)
        for name in list(el.attrib):
            lname = _svg_lokalname(name)
            wert = el.attrib[name]
            if lname.startswith('on'):
                del el.attrib[name]
            elif lname in ('href', 'xlink:href') or name.endswith('}href'):
                # nur interne Fragment-Referenzen (#id) erlauben
                if not wert.strip().startswith('#'):
                    del el.attrib[name]
            elif lname == 'style' and _SVG_URL_GIFT.search(wert):
                del el.attrib[name]

    saeubere(root)
    # <style>-Elemente mit externen/aktiven Konstrukten komplett leeren
    for el in root.iter():
        if _svg_lokalname(el.tag) == 'style' and el.text and _SVG_URL_GIFT.search(el.text):
            el.text = ''

    _stdET.register_namespace('', _SVG_NS)
    return _stdET.tostring(root, encoding='utf-8')


def _logo_inhalt_gueltig(logo_file, ext):
    """Prueft, ob die hochgeladene Datei ein echtes, nicht beschaedigtes Bild ist
    und (bei Raster-Formaten) keine unsinnig hohe Aufloesung hat. Bei SVG wird
    der Inhalt zusaetzlich bereinigt und in den Stream zurueckgeschrieben.
    Gibt (True, '') bei Erfolg zurueck, sonst (False, Fehlermeldung)."""
    if ext == 'svg':
        roh = logo_file.read()
        logo_file.seek(0)
        sauber = _svg_bereinigen(roh)
        if sauber is None:
            return False, _fehler('fehler_logo_svg')
        # bereinigte Fassung fuer den nachfolgenden .save()-Aufruf hinterlegen
        logo_file.stream.seek(0)
        logo_file.stream.truncate(0)
        logo_file.stream.write(sauber)
        logo_file.stream.seek(0)
        return True, ''

    try:
        img = Image.open(logo_file)
        img.verify()  # wirft bei beschaedigten/keinen Bilddaten
    except (UnidentifiedImageError, OSError):
        return False, _fehler('fehler_logo_bild')
    finally:
        logo_file.seek(0)

    # verify() invalidiert das Image-Objekt fuer weitere Zugriffe -- neu oeffnen fuer die Groessenpruefung.
    img = Image.open(logo_file)
    width, height = img.size
    logo_file.seek(0)
    if width > MAX_LOGO_DIMENSION or height > MAX_LOGO_DIMENSION:
        return False, f'Logo: Aufloesung zu hoch (max. {MAX_LOGO_DIMENSION}×{MAX_LOGO_DIMENSION} Pixel).'
    return True, ''


def _paypal_sandbox():
    return os.getenv('PAYPAL_SANDBOX', 'true').strip().lower() == 'true'


def _base_url():
    return os.getenv('BASE_URL', 'https://api.openmyconet.de')


# --- Antragsformular: Vorschau + Checkout (2-Schritt-Flow wie im Original) ---

@foerderer_bp.route('/foerderer/antrag', methods=['GET', 'POST'])
def antrag():
    fehler = []
    preview = False
    data = {}

    action = request.form.get('action') if request.method == 'POST' else None

    if action in ('preview', 'submit', 'checkout'):
        if request.form.get('website_url'):
            # Honeypot getroffen — stiller Leerlauf, kein Fehler, keine Speicherung.
            return render_template(
                'site/fo_antrag.html', fehler=[], preview=False, data={},
                betrag_optionen=BETRAG_OPTIONEN, kategorien=KATEGORIEN, current_page='foerderer',
            )
        ip = request.remote_addr
        if not ip_erlaubt(ip, 'foerderer_antrag', limit=10, window=3600):
            fehler.append(_fehler('fehler_zu_viele'))

    if action == 'preview' and not fehler:
        data = {
            'firma': (request.form.get('firma') or '').strip(),
            'ansprechpartner': (request.form.get('ansprechpartner') or '').strip(),
            'beschreibung': (request.form.get('beschreibung') or '').strip(),
            'website': (request.form.get('website') or '').strip(),
            'kategorie': (request.form.get('kategorie') or '').strip(),
            'email': (request.form.get('email') or '').strip(),
            'betrag': _parse_float(request.form.get('betrag'), 50),
        }
        fehler.extend(_antrag_pruefen(data))

        logo_datei = ''
        logo_file = request.files.get('logo')
        if logo_file and logo_file.filename:
            ext = logo_file.filename.rsplit('.', 1)[-1].lower() if '.' in logo_file.filename else ''
            if ext not in ALLOWED_LOGO_EXT:
                fehler.append(_fehler('fehler_logo_typ'))
            else:
                logo_file.seek(0, os.SEEK_END)
                size = logo_file.tell()
                logo_file.seek(0)
                if size > MAX_LOGO_BYTES:
                    fehler.append(_fehler('fehler_logo_gross'))
                else:
                    gueltig, fehlermeldung = _logo_inhalt_gueltig(logo_file, ext)
                    if not gueltig:
                        fehler.append(fehlermeldung)
                    else:
                        upload_dir = os.path.join(current_app.config['UPLOAD_ROOT'], LOGO_UPLOAD_SUBDIR)
                        os.makedirs(upload_dir, exist_ok=True)
                        logo_datei = f'prev_{uuid.uuid4().hex}.{ext}'
                        logo_file.save(os.path.join(upload_dir, logo_datei))
                        logo_fassung_erzeugen(os.path.join(upload_dir, logo_datei))   # 320x200-WebP

        if not fehler:
            preview = True
            data['logo'] = logo_datei

    elif action in ('submit', 'checkout') and not fehler:
        # Seit 27.11.2026 (Robby, „Sporist werden“): Anfrage OHNE Zahlung. Gezahlt wird erst nach
        # der Annahme auf der Zahlungsseite (omn/sporist.py). 'checkout' bleibt als Alias fuer
        # Formulare, die vor dem Deploy geoeffnet wurden.
        data = {
            'firma': (request.form.get('firma') or '').strip(),
            'ansprechpartner': (request.form.get('ansprechpartner') or '').strip(),
            'beschreibung': (request.form.get('beschreibung') or '').strip(),
            'website': (request.form.get('website') or '').strip(),
            'kategorie': (request.form.get('kategorie') or '').strip(),
            'email': (request.form.get('email') or '').strip(),
            'betrag': _parse_float(request.form.get('betrag'), 50),
            'logo': (request.form.get('logo_datei') or '').strip(),
        }
        # Das Absenden laesst sich ohne die Vorschau direkt schicken -- deshalb hier
        # dieselben Pruefungen wie dort, nicht dem Formular vertrauen.
        fehler.extend(_antrag_pruefen(data))
        if data['logo'] and not _LOGO_VORSCHAU.fullmatch(data['logo']):
            fehler.append(_fehler('fehler_logo_vorschau'))
        if fehler:
            return render_template(
                'site/fo_antrag.html', fehler=fehler, preview=False, data=data, eingereicht=False,
                betrag_optionen=BETRAG_OPTIONEN, kategorien=KATEGORIEN, current_page='foerderer',
            )

        foerderer = Foerderer(
            token=secrets.token_hex(32),
            status='eingereicht',
            typ='foerderer',
            firma=data['firma'],
            ansprechpartner=data['ansprechpartner'],
            beschreibung=data['beschreibung'],
            website=data['website'],
            kategorie=data['kategorie'],
            email=data['email'],
            betrag=data['betrag'],
            logo_datei=data['logo'],
        )
        db.session.add(foerderer)
        db.session.commit()
        # Konto jetzt anlegen/verknuepfen (wie bei Kooperationen); Sporist erst mit der Zahlung.
        nutzer_finden_oder_anlegen(data['ansprechpartner'] or data['firma'], data['email'], sprache=_seitensprache(), ip=ip)
        sporist.mail_anfrage_eingegangen(foerderer)
        return render_template(
            'site/fo_antrag.html', fehler=[], preview=False, data={}, eingereicht=True,
            betrag_optionen=BETRAG_OPTIONEN, kategorien=KATEGORIEN, current_page='foerderer',
        )

    return render_template(
        'site/fo_antrag.html',
        fehler=fehler, preview=preview, data=data, eingereicht=False,
        betrag_optionen=BETRAG_OPTIONEN, kategorien=KATEGORIEN, current_page='foerderer',
    )


def _paypal_weiterleitung(eintrag, betrag):
    """PayPal-Checkout fuer einen angenommenen bzw. zu verlaengernden Sporist-Eintrag."""
    paypal_base = (
        'https://www.sandbox.paypal.com/cgi-bin/webscr' if _paypal_sandbox()
        else 'https://www.paypal.com/cgi-bin/webscr'
    )
    params = {
        'cmd': '_xclick',
        'business': os.getenv('PAYPAL_EMAIL', ''),
        'item_name': f'OpenMycoNet Sporist-Eintrag: {eintrag.firma}',
        'item_number': f'SPORIST-{eintrag.id}',
        'amount': f'{betrag:.2f}',
        'currency_code': 'EUR',
        'no_shipping': '1',
        'notify_url': f'{_base_url()}/foerderer/ipn',
        # Token NICHT in die Ruecksprung-URL (Browserverlauf, Logs, Referer): die
        # Danke-Seite findet den Eintrag ueber die Session (SameSite=Lax, Top-Level-GET).
        'return': f'{_base_url()}/foerderer/danke',
        'cancel_return': sporist.zahlungsseite_url(eintrag),
        'custom': eintrag.token,
        'charset': 'UTF-8',
        'lc': 'DE',
    }
    return redirect(f'{paypal_base}?{urlencode(params)}')


@foerderer_bp.route('/foerderer/zahlung/<schluessel>', methods=['GET', 'POST'])
def zahlung(schluessel):
    """Zahlungsseite nach der Annahme bzw. zur Verlaengerung (Link aus der Mail). Erste Zahlung:
    Betrag aus der Anfrage, fest. Verlaengerung: Betrag waehlbar ab 50 EUR, ohne neue Pruefung."""
    eintrag = Foerderer.query.filter_by(zahlung_schluessel=schluessel, typ='foerderer').first() \
        if schluessel else None
    if not eintrag or not sporist.zahlung_erwartet(eintrag):
        return render_template('site/fo_zahlung.html', zustand='ungueltig', e={}, fehler=[]), 404
    verlaengerung = sporist.ist_verlaengerung(eintrag)
    fehler = []
    if request.method == 'POST':
        if not ip_erlaubt(request.remote_addr, 'sporist_zahlung', limit=20, window=3600):
            fehler.append(_fehler('fehler_zu_viele'))
        betrag = eintrag.betrag
        if verlaengerung and not fehler:
            betrag = _parse_float(request.form.get('betrag'), 0)
            if not (sporist.MIN_BETRAG <= betrag <= sporist.MAX_BETRAG):
                fehler.append(_fehler('fehler_jahresbeitrag', min=sporist.MIN_BETRAG))
            else:
                eintrag.betrag = betrag       # IPN prueft gegen diesen Betrag
                db.session.commit()
        if not fehler:
            session['foerderer_token'] = eintrag.token
            return _paypal_weiterleitung(eintrag, betrag)
    return render_template('site/fo_zahlung.html', zustand='verlaengerung' if verlaengerung else 'erste',
                           e=_zahlung_angaben(eintrag), bank=sporist.bankdaten(),
                           zweck=sporist.verwendungszweck(eintrag), fehler=fehler, min_betrag=sporist.MIN_BETRAG)


def _zahlung_angaben(eintrag, rechnung=None):
    """Angaben für site/fo_zahlung.html (Betrag und Datum vorformatiert)."""
    heute = utcnow().date()
    bis = eintrag.laeuft_ab_am
    return {'firma': eintrag.firma, 'betrag': f'{(eintrag.betrag or 0):.2f}'.replace('.', ',') + ' €',
            'betrag_zahl': int(eintrag.betrag or sporist.MIN_BETRAG),
            'bis': bis.strftime('%d.%m.%Y') if bis else '', 'aktiv': bool(bis and bis >= heute),
            'rechnung': bool(rechnung or eintrag.rechnung_nr)}


def _seitensprache():
    """Sprache der Seite, auf der das Formular abgeschickt wurde (für das neue Konto)."""
    from flask import g
    return getattr(g, 'lang', 'de')


# --- Kooperationsanfrage: ohne PayPal, landet als 'pending' zur manuellen Freigabe ---

@foerderer_bp.route('/foerderer/kooperation', methods=['GET', 'POST'])
def kooperation():
    fehler = []
    preview = False
    eingereicht = False
    data = {}

    action = request.form.get('action') if request.method == 'POST' else None

    if action in ('preview', 'submit'):
        if request.form.get('website_url'):
            # Honeypot getroffen — stiller Leerlauf, kein Fehler, keine Speicherung.
            return render_template(
                'site/fo_kooperation.html', fehler=[], preview=False, eingereicht=False,
                data={}, kategorien=KATEGORIEN, current_page='foerderer',
            )
        ip = request.remote_addr
        if not ip_erlaubt(ip, 'foerderer_kooperation', limit=10, window=3600):
            fehler.append(_fehler('fehler_zu_viele'))

    if action == 'preview' and not fehler:
        data = {
            'firma': (request.form.get('firma') or '').strip(),
            'ansprechpartner': (request.form.get('ansprechpartner') or '').strip(),
            'beschreibung': (request.form.get('beschreibung') or '').strip(),
            'gegenleistung_erwartet': (request.form.get('gegenleistung_erwartet') or '').strip(),
            'website': (request.form.get('website') or '').strip(),
            'kategorie': (request.form.get('kategorie') or '').strip(),
            'email': (request.form.get('email') or '').strip(),
            # Einverstaendnis zur Nennung auf der Webseite (seit 27.11.2026, Robby)
            'oeffentlich_nennen': bool(request.form.get('oeffentlich_nennen')),
        }
        if len(data['firma']) < 2:
            fehler.append(_fehler('fehler_firma'))
        if not data['ansprechpartner']:
            fehler.append(_fehler('fehler_ansprechpartner'))
        if len(data['beschreibung']) < 20:
            fehler.append(_fehler('fehler_beschreibung'))
        if not _email_gueltig(data['email']):
            fehler.append(_fehler('fehler_email'))

        logo_datei = ''
        logo_file = request.files.get('logo')
        if logo_file and logo_file.filename:
            ext = logo_file.filename.rsplit('.', 1)[-1].lower() if '.' in logo_file.filename else ''
            if ext not in ALLOWED_LOGO_EXT:
                fehler.append(_fehler('fehler_logo_typ'))
            else:
                logo_file.seek(0, os.SEEK_END)
                size = logo_file.tell()
                logo_file.seek(0)
                if size > MAX_LOGO_BYTES:
                    fehler.append(_fehler('fehler_logo_gross'))
                else:
                    gueltig, fehlermeldung = _logo_inhalt_gueltig(logo_file, ext)
                    if not gueltig:
                        fehler.append(fehlermeldung)
                    else:
                        upload_dir = os.path.join(current_app.config['UPLOAD_ROOT'], LOGO_UPLOAD_SUBDIR)
                        os.makedirs(upload_dir, exist_ok=True)
                        logo_datei = f'prev_{uuid.uuid4().hex}.{ext}'
                        logo_file.save(os.path.join(upload_dir, logo_datei))
                        logo_fassung_erzeugen(os.path.join(upload_dir, logo_datei))   # 320x200-WebP

        if not fehler:
            preview = True
            data['logo'] = logo_datei

    elif action == 'submit' and not fehler:
        data = {
            'firma': (request.form.get('firma') or '').strip(),
            'ansprechpartner': (request.form.get('ansprechpartner') or '').strip(),
            'beschreibung': (request.form.get('beschreibung') or '').strip(),
            'gegenleistung_erwartet': (request.form.get('gegenleistung_erwartet') or '').strip(),
            'website': (request.form.get('website') or '').strip(),
            'kategorie': (request.form.get('kategorie') or '').strip(),
            'email': (request.form.get('email') or '').strip(),
            'logo': (request.form.get('logo_datei') or '').strip(),
            'oeffentlich_nennen': bool(request.form.get('oeffentlich_nennen')),
        }

        foerderer = Foerderer(
            token=secrets.token_hex(32),
            status='pending',
            typ='kooperation',
            oeffentlich_nennen=data['oeffentlich_nennen'],
            firma=data['firma'],
            ansprechpartner=data['ansprechpartner'],
            beschreibung=data['beschreibung'],
            gegenleistung_erwartet=data['gegenleistung_erwartet'],
            website=data['website'],
            kategorie=data['kategorie'],
            email=data['email'],
            betrag=0,
            logo_datei=data['logo'],
        )
        db.session.add(foerderer)
        db.session.commit()

        # Nutzer-Account bereits jetzt anlegen/verknuepfen (E-Mail-Abgleich) --
        # rolle bleibt bewusst mycelist, das Hyphist-Upgrade erfolgt erst bei
        # manueller Freigabe im Admin-Panel (siehe admin.py, action='activate').
        nutzer_finden_oder_anlegen(data['ansprechpartner'], data['email'], sprache=_seitensprache(), ip=ip)

        _mail_kooperationsanfrage_admin(foerderer)
        eingereicht = True
        data = {}

    return render_template(
        'site/fo_kooperation.html',
        fehler=fehler, preview=preview, eingereicht=eingereicht, data=data,
        kategorien=KATEGORIEN, current_page='foerderer',
    )


def _mail_kooperationsanfrage_admin(foerderer):
    admin_email = os.getenv('ADMIN_NOTIFY_EMAIL') or os.getenv('MAIL_USERNAME')
    if not admin_email:
        return
    msg = Message(
        subject=f'Neue Kooperationsanfrage: {foerderer.firma}',
        recipients=[admin_email],
    )
    msg.body = f"""Neue Kooperationsanfrage (unbezahlt, wartet auf Freigabe):

Firma:                  {foerderer.firma}
Ansprechpartner:        {foerderer.ansprechpartner or '(nicht angegeben)'}
E-Mail:                 {foerderer.email}
Website:                {foerderer.website or '(nicht angegeben)'}
Kategorie:              {foerderer.kategorie}

Was wird angeboten:
{foerderer.beschreibung}

Was wird von OpenMycoNet erwartet:
{foerderer.gegenleistung_erwartet or '(nicht angegeben)'}

Freigeben unter: {_base_url()}/admin/foerderer
"""
    msg.html = render_template(
        'transaktions_email.html',
        titel='Neue Kooperationsanfrage',
        zeilen=[
            'Unbezahlt, wartet auf Freigabe.',
            f'Firma: {foerderer.firma}',
            f'Ansprechpartner: {foerderer.ansprechpartner or "(nicht angegeben)"}',
            f'E-Mail: {foerderer.email}',
            f'Website: {foerderer.website or "(nicht angegeben)"}',
            f'Kategorie: {foerderer.kategorie}',
            f'Was wird angeboten: {foerderer.beschreibung}',
            f'Was wird von OpenMycoNet erwartet: {foerderer.gegenleistung_erwartet or "(nicht angegeben)"}',
        ],
        cta_text='Anfrage freigeben',
        cta_url=f'{_base_url()}/admin/foerderer',
    )
    try:
        mail.send(msg)
    except Exception as e:
        logger.error("Kooperationsanfrage-Benachrichtigung konnte nicht gesendet werden: %s", e)


# --- PayPal IPN ---

@foerderer_bp.route('/foerderer/ipn', methods=['POST'])
def ipn():
    raw_post = request.get_data(as_text=True)
    verify_url = (
        'https://ipnpb.sandbox.paypal.com/cgi-bin/webscr' if _paypal_sandbox()
        else 'https://ipnpb.paypal.com/cgi-bin/webscr'
    )
    try:
        resp = requests.post(
            verify_url,
            data='cmd=_notify-validate&' + raw_post,
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
            timeout=30,
        )
    except requests.RequestException as e:
        logger.error("PayPal-IPN-Verifizierung fehlgeschlagen: %s", e)
        return '', 400

    if resp.text != 'VERIFIED':
        logger.warning("PayPal-IPN ungültig (nicht VERIFIED): %s", raw_post[:500])
        return '', 400

    payment_status = request.form.get('payment_status', '')
    receiver_email = request.form.get('receiver_email', '')
    token = request.form.get('custom', '')
    txn_id = request.form.get('txn_id', '')
    betrag = _parse_float(request.form.get('mc_gross'), 0)

    if payment_status != 'Completed':
        return '', 200
    if receiver_email != os.getenv('PAYPAL_EMAIL', ''):
        logger.warning("PayPal-IPN: receiver_email stimmt nicht überein (%s)", receiver_email)
        return '', 200
    if not token or not txn_id:
        return '', 200

    # Neuer Ablauf (27.11.2026): angenommene Anfrage oder Verlaengerung -> sofort verbuchen,
    # die inhaltliche Pruefung war vorher (Robby). Doppelte IPN derselben Transaktion: ignorieren.
    from omn.models import SporistZahlung
    neu = Foerderer.query.filter(Foerderer.token == token, Foerderer.typ == 'foerderer',
                                 Foerderer.status.in_(['angenommen', 'active', 'abgelaufen'])).first()
    if neu:
        if SporistZahlung.query.filter_by(paypal_txn_id=txn_id).first():
            return '', 200
        if request.form.get('mc_currency', '') != 'EUR' or betrag < (neu.betrag or MIN_BETRAG) - 0.005:
            logger.error("PayPal-IPN: Zahlung passt nicht zum Sporist-Eintrag (%s, erwartet %s EUR, erhalten "
                         "%s %s, txn %s)", neu.id, neu.betrag, betrag, request.form.get('mc_currency', ''), txn_id)
            return '', 200
        sporist.zahlung_verbuchen(neu, betrag, 'paypal', txn_id)
        return '', 200

    # Alt-Weg (Antraege von vor dem 27.11.2026, Status 'pending'): wie bisher.
    foerderer = Foerderer.query.filter_by(token=token, status='pending').first()
    if not foerderer:
        return '', 200  # bereits verarbeitet oder ungültig

    # Der Betrag steht in der PayPal-Weiterleitung und ist im Browser aenderbar:
    # nur eine Zahlung in der angeforderten Hoehe und Waehrung zaehlt. Sonst
    # bliebe der Eintrag 'pending'; die Zahlung ist dann nur bei PayPal sichtbar
    # und muss von Hand geprueft werden (daher ERROR im Log).
    waehrung = request.form.get('mc_currency', '')
    if waehrung != 'EUR' or betrag < (foerderer.betrag or MIN_BETRAG) - 0.005:
        logger.error("PayPal-IPN: Zahlung passt nicht zum Antrag (Foerderer %s, erwartet %s EUR, erhalten %s %s, txn %s)",
                     foerderer.id, foerderer.betrag, betrag, waehrung, txn_id)
        return '', 200

    # Zahlung ist eingegangen, aber der Eintrag geht NICHT automatisch live --
    # OpenMycoNet prueft erst, ob die Foerderung thematisch passt (siehe f_steps
    # in translations.json, "Kurze Pruefung", max. 48h). Freischaltung + Sporist-
    # Rollen-Upgrade erfolgen erst durch die Admin-Aktion 'activate' (admin/foerderer.py),
    # exakt wie beim manuellen Freigabe-Weg fuer Kooperationsanfragen.
    # Seit 23.10.2026 auch die Rechnung (Nummer, PDF, Mail) erst dort -- eine
    # abgelehnte Foerderung bekommt keine Rechnung (Robby), sondern eine Erstattung.
    foerderer.status = 'zahlung_eingegangen'
    foerderer.status_geaendert_am = utcnow()
    foerderer.bezahlt_am = utcnow()
    foerderer.paypal_txn_id = txn_id
    foerderer.betrag = betrag
    db.session.commit()

    _mail_zahlung_eingegangen(foerderer)
    _mail_admin(foerderer, betrag)

    return '', 200


def rechnung_ausstellen(foerderer):
    """Bei der Admin-Freigabe: Rechnungsnummer + Download-Schluessel vergeben,
    PDF erzeugen, Mail mit Rechnungslink. Nur fuer per PayPal bezahlte
    Foerderer-Eintraege ohne Rechnung; sonst None. Liefert die Rechnungsnummer."""
    if foerderer.typ != 'foerderer' or not foerderer.paypal_txn_id or foerderer.rechnung_nr:
        return None
    rechnung_nr = _naechste_rechnung_nr()
    foerderer.rechnung_nr = rechnung_nr
    foerderer.rechnung_token = secrets.token_urlsafe(32)
    db.session.commit()
    _rechnung_pdf_erzeugen(foerderer, rechnung_nr, foerderer.betrag, foerderer.paypal_txn_id)
    _mail_foerderer(foerderer, rechnung_nr)
    return rechnung_nr


def _naechste_rechnung_nr():
    jahr = utcnow().year
    zaehler = RechnungsZaehler.query.get(jahr)
    if not zaehler:
        zaehler = RechnungsZaehler(jahr=jahr, zaehler=0)
        db.session.add(zaehler)
    zaehler.zaehler += 1
    db.session.commit()
    return f'OMN-{jahr}-{zaehler.zaehler:04d}'


def _rechnung_pdf_pfad(nr):
    directory = os.path.join(current_app.instance_path, 'rechnungen')
    os.makedirs(directory, exist_ok=True)
    return os.path.join(directory, f'{nr}.pdf')


def _rechnung_pdf_erzeugen(foerderer, nr, betrag, txn_id, leistung=None, bezahlt_text=None, schluss=None):
    """Rechnungs-PDF. Ohne die Schluesselwoerter der alte Wortlaut (Foerderer-Rechnungen vor dem
    27.11.2026); der neue Sporist-Ablauf (omn/sporist.py) uebergibt Leistung mit Zeitraum, Zahlungsweg
    und Schlusstext. txn_id leer -> Zeile 'PayPal Transakt.-ID' entfaellt (Ueberweisung)."""
    from fpdf import FPDF

    pfad = _rechnung_pdf_pfad(nr)
    pdf = FPDF('P', 'mm', 'A4')
    pdf.add_page()
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, 20)

    pdf.set_font('Helvetica', 'B', 18)
    pdf.set_text_color(2, 69, 48)
    pdf.cell(0, 10, 'OpenMycoNet', ln=1)
    pdf.set_font('Helvetica', '', 9)
    pdf.set_text_color(80, 120, 80)
    pdf.cell(0, 5, 'Robert Jank · Maintal, Deutschland · kontakt@openmyconet.de · www.openmyconet.de', ln=1)
    pdf.ln(6)

    pdf.set_draw_color(10, 96, 64)
    pdf.line(20, pdf.get_y(), 190, pdf.get_y())
    pdf.ln(8)

    pdf.set_font('Helvetica', 'B', 14)
    pdf.set_text_color(0, 0, 0)
    pdf.cell(0, 8, 'Rechnung / Invoice', ln=1)
    pdf.ln(2)

    pdf.set_font('Helvetica', '', 10)
    felder = [
        ('Rechnungsnummer', nr),
        ('Datum', utcnow().strftime('%d.%m.%Y')),
    ]
    if txn_id:
        felder.append(('PayPal Transakt.-ID', txn_id))
    for lbl, val in felder:
        pdf.set_font('Helvetica', 'B', 10)
        pdf.cell(60, 7, f'{lbl}:', ln=0)
        pdf.set_font('Helvetica', '', 10)
        pdf.cell(0, 7, val, ln=1)
    pdf.ln(6)

    pdf.set_font('Helvetica', 'B', 10)
    pdf.cell(0, 7, 'Rechnungsempfänger:', ln=1)
    pdf.set_font('Helvetica', '', 10)
    pdf.cell(0, 6, foerderer.firma, ln=1)
    pdf.cell(0, 6, foerderer.email, ln=1)
    if foerderer.website:
        pdf.cell(0, 6, foerderer.website, ln=1)
    pdf.ln(6)

    pdf.set_fill_color(240, 248, 240)
    pdf.set_font('Helvetica', 'B', 10)
    pdf.cell(120, 8, 'Leistung', border=1, fill=True)
    pdf.cell(0, 8, 'Betrag (EUR)', border=1, ln=1, align='R', fill=True)

    betrag_str = f'{betrag:.2f}'.replace('.', ',') + ' EUR'
    pdf.set_font('Helvetica', '', 10)
    pdf.cell(120, 8, leistung or 'Förderer-Partnerschaft OpenMycoNet (1 Jahr)', border=1)
    pdf.cell(0, 8, betrag_str, border=1, ln=1, align='R')

    pdf.ln(2)
    pdf.set_font('Helvetica', 'B', 11)
    pdf.cell(120, 8, 'Gesamtbetrag')
    pdf.cell(0, 8, betrag_str, ln=1, align='R')
    pdf.ln(4)

    pdf.set_font('Helvetica', 'I', 9)
    pdf.set_text_color(100, 100, 100)
    pdf.multi_cell(
        0, 5,
        'Gemäß § 19 UStG wird keine Umsatzsteuer berechnet (Kleinunternehmerregelung).\n'
        + (bezahlt_text or (f'Bezahlt via PayPal am {foerderer.bezahlt_am.strftime("%d.%m.%Y")}.'
                            if foerderer.bezahlt_am else 'Bezahlt via PayPal.')),
    )
    pdf.ln(4)
    pdf.set_font('Helvetica', '', 9)
    pdf.multi_cell(
        0, 5,
        schluss or ('Vielen Dank für Ihre Unterstützung von OpenMycoNet!\n'
                    'Ihr Eintrag ist jetzt in der Fördererliste sichtbar.'),
    )

    pdf.output(pfad)
    return pfad


def _mail_foerderer(foerderer, rechnung_nr):
    download_url = f'{_base_url()}/foerderer/rechnung?t={quote(foerderer.rechnung_token)}'
    msg = Message(
        subject=f'Ihr OpenMycoNet Förderer-Eintrag ist online – Rechnung {rechnung_nr}',
        recipients=[foerderer.email],
    )
    msg.body = f"""Sehr geehrte Damen und Herren,

vielen Dank für Ihre Unterstützung von OpenMycoNet! Ihr Eintrag für "{foerderer.firma}"
ist geprüft und jetzt auf der Fördererseite zu sehen:
{LIVE_FOERDERER_URL}

Ihre Rechnung ({rechnung_nr}) können Sie hier herunterladen:
{download_url}

Die Partnerschaft läuft ab Veröffentlichung ein Jahr.
Ca. 2–3 Monate vor Ablauf melden wir uns zur Verlängerung.

Mit freundlichen Grüßen
Robert Jank
OpenMycoNet
"""
    msg.html = render_template(
        'transaktions_email.html',
        titel='Ihr Förderer-Eintrag ist online',
        zeilen=[
            'Sehr geehrte Damen und Herren,',
            (f'vielen Dank für Ihre Unterstützung von OpenMycoNet! Ihr Eintrag für "{foerderer.firma}" '
             f'ist geprüft und jetzt auf der Fördererseite zu sehen: {LIVE_FOERDERER_URL}'),
            ('Die Partnerschaft läuft ab Veröffentlichung ein Jahr. Ca. 2–3 Monate vor Ablauf '
             'melden wir uns zur Verlängerung.'),
        ],
        cta_text=f'Rechnung {rechnung_nr} herunterladen',
        cta_url=download_url,
        unterschrift=['Mit freundlichen Grüßen', 'Robert Jank', 'OpenMycoNet'],
    )
    try:
        mail.send(msg)
    except Exception as e:
        logger.error("Förderer-Bestätigungsmail konnte nicht gesendet werden (%s): %s", foerderer.email, e)


def _mail_zahlung_eingegangen(foerderer):
    """Direkt nach der Zahlung (IPN): Eingang bestaetigen, Rechnung folgt mit der Freigabe."""
    msg = Message(
        subject='Zahlungseingang bestätigt – Ihr OpenMycoNet Förderer-Eintrag',
        recipients=[foerderer.email],
    )
    msg.body = f"""Sehr geehrte Damen und Herren,

vielen Dank für Ihre Unterstützung von OpenMycoNet! Ihre Zahlung ist eingegangen.

Wir prüfen kurz, ob Ihre Förderung thematisch zu OpenMycoNet passt (in der Regel
maximal 48 Stunden). Sobald Ihr Eintrag für "{foerderer.firma}" auf der
Fördererseite veröffentlicht ist, erhalten Sie Ihre Rechnung per E-Mail.

Mit freundlichen Grüßen
Robert Jank
OpenMycoNet
"""
    msg.html = render_template(
        'transaktions_email.html',
        titel='Zahlungseingang bestätigt',
        zeilen=[
            'Sehr geehrte Damen und Herren,',
            'vielen Dank für Ihre Unterstützung von OpenMycoNet! Ihre Zahlung ist eingegangen.',
            (f'Wir prüfen kurz, ob Ihre Förderung thematisch zu OpenMycoNet passt (in der Regel '
             f'maximal 48 Stunden). Sobald Ihr Eintrag für "{foerderer.firma}" auf der '
             f'Fördererseite veröffentlicht ist, erhalten Sie Ihre Rechnung per E-Mail.'),
        ],
        unterschrift=['Mit freundlichen Grüßen', 'Robert Jank', 'OpenMycoNet'],
    )
    try:
        mail.send(msg)
    except Exception as e:
        logger.error("Zahlungseingangs-Mail konnte nicht gesendet werden (%s): %s", foerderer.email, e)


def _mail_admin(foerderer, betrag):
    admin_email = os.getenv('ADMIN_NOTIFY_EMAIL') or os.getenv('MAIL_USERNAME')
    if not admin_email:
        return
    msg = Message(
        subject=f'Prüfung ausstehend: Förderer-Zahlung von {foerderer.firma}',
        recipients=[admin_email],
    )
    msg.body = f"""Neue Förderer-Zahlung eingegangen, wartet auf Freigabe (max. 48h):

Firma:    {foerderer.firma}
Ansprechpartner: {foerderer.ansprechpartner or '(nicht angegeben)'}
E-Mail:   {foerderer.email}
Website:  {foerderer.website or '(nicht angegeben)'}
Betrag:   {betrag:.2f} EUR
PayPal:   {foerderer.paypal_txn_id}
Kategorie: {foerderer.kategorie}

Im Admin-Panel prüfen und freischalten: {_base_url()}/admin/foerderer
Die Rechnung wird erst bei der Freischaltung erstellt und verschickt. Bei
Ablehnung: Zahlung in PayPal erstatten.
"""
    msg.html = render_template(
        'transaktions_email.html',
        titel='Förderer-Zahlung wartet auf Freigabe',
        zeilen=[
            'Neue Förderer-Zahlung eingegangen, wartet auf Freigabe (max. 48h).',
            f'Firma: {foerderer.firma}',
            f'Ansprechpartner: {foerderer.ansprechpartner or "(nicht angegeben)"}',
            f'E-Mail: {foerderer.email}',
            f'Website: {foerderer.website or "(nicht angegeben)"}',
            f'Betrag: {betrag:.2f} EUR',
            f'PayPal-Transaktion: {foerderer.paypal_txn_id}',
            f'Kategorie: {foerderer.kategorie}',
        ],
        cta_text='Im Admin-Panel prüfen',
        cta_url=f'{_base_url()}/admin/foerderer',
    )
    try:
        mail.send(msg)
    except Exception as e:
        logger.error("Admin-Benachrichtigung (Förderer) konnte nicht gesendet werden: %s", e)


# --- Danke-Landingpage + gesicherter PDF-Download ---

@foerderer_bp.route('/foerderer/danke')
def danke():
    # Seit 23.10.2026 ohne ?token= in der URL (Session, gesetzt beim Checkout).
    # Alte Ruecksprung-Links mit ?token= (Zahlungen, die vor dem Deploy begonnen
    # haben): Token in die Session uebernehmen und auf die saubere URL umleiten.
    alt = (request.args.get('token') or '').strip()
    if alt:
        session['foerderer_token'] = alt
        return redirect(url_for('foerderer.danke'))
    token = session.get('foerderer_token')
    foerderer = Foerderer.query.filter_by(token=token).first() if token else None
    # Neuer Ablauf: Rechnung haengt an der juengsten Zahlung -> Download-Schluessel in die Session.
    neue_rechnung = None
    if foerderer:
        from omn.models import SporistZahlung
        neue_rechnung = (SporistZahlung.query.filter_by(foerderer_id=foerderer.id)
                         .order_by(SporistZahlung.id.desc()).first())
        if neue_rechnung and neue_rechnung.rechnung_token:
            session['rechnung_token'] = neue_rechnung.rechnung_token
    if foerderer and foerderer.status == 'active':
        zustand = 'danke'
    elif foerderer and foerderer.status in ('angenommen', 'abgelaufen', 'pending'):
        zustand = 'wartet'            # PayPal-IPN steht noch aus (pending: Antraege vor dem 27.11.2026)
    else:
        zustand = 'danke_allgemein'   # u. a. zahlung_eingegangen (alter Ablauf) oder ohne Sitzung
    return render_template('site/fo_zahlung.html', zustand=zustand,
                           e=_zahlung_angaben(foerderer, neue_rechnung) if foerderer else {})


def _rechnung_foerderer():
    """Wem gehoert die Rechnung? Nur ueber Schluessel aus der Session -- die
    Rechnungsnummer kommt danach aus der DB, nie aus der URL."""
    rt = session.get('rechnung_token')
    if rt:
        f = Foerderer.query.filter_by(rechnung_token=rt).first()
        if f:
            return f
    ft = session.get('foerderer_token')   # direkt von der Danke-Seite
    if ft:
        return Foerderer.query.filter_by(token=ft).first()
    return None


@foerderer_bp.route('/foerderer/rechnung')
def rechnung():
    # Link aus der Mail: ?t=<rechnung_token>. Schluessel in die Session, dann sofort
    # auf die URL ohne Schluessel umleiten (Verlauf, Logs, Referer bleiben sauber).
    t = (request.args.get('t') or '').strip()
    nr_alt = (request.args.get('nr') or '').strip()
    token_alt = (request.args.get('token') or '').strip()
    if t:
        session['rechnung_token'] = t
        return redirect(url_for('foerderer.rechnung'))
    if nr_alt and token_alt:
        # Mails von vor dem 23.10.2026: ?nr=&token= (PayPal-Token) -- weiter gueltig.
        f = Foerderer.query.filter_by(rechnung_nr=nr_alt, token=token_alt).first()
        if not f or not f.rechnung_token:
            abort(403)
        session['rechnung_token'] = f.rechnung_token
        return redirect(url_for('foerderer.rechnung'))

    # Rechnungen je Jahresbeitrag (seit 27.11.2026, Tabelle sporist_zahlung) zuerst.
    from omn.models import SporistZahlung
    rt = session.get('rechnung_token')
    zahlung = SporistZahlung.query.filter_by(rechnung_token=rt).first() if rt else None
    if zahlung and zahlung.rechnung_nr:
        eintrag = Foerderer.query.get(zahlung.foerderer_id)
        pfad = _rechnung_pdf_pfad(zahlung.rechnung_nr)
        if not os.path.exists(pfad) and eintrag:
            sporist.rechnung_pdf(zahlung, eintrag)
        if not os.path.exists(pfad):
            abort(500)
        antwort = send_file(pfad, mimetype='application/pdf', as_attachment=True,
                            download_name=f'Rechnung_{zahlung.rechnung_nr}.pdf')
        antwort.headers['Cache-Control'] = 'no-store'
        return antwort

    foerderer = _rechnung_foerderer()
    if not foerderer or not foerderer.rechnung_nr:
        abort(403)

    nr = foerderer.rechnung_nr
    pfad = _rechnung_pdf_pfad(nr)
    if not os.path.exists(pfad):
        _rechnung_pdf_erzeugen(foerderer, nr, foerderer.betrag, foerderer.paypal_txn_id)
    if not os.path.exists(pfad):
        abort(500)

    antwort = send_file(pfad, mimetype='application/pdf', as_attachment=True, download_name=f'Rechnung_{nr}.pdf')
    antwort.headers['Cache-Control'] = 'no-store'
    return antwort
