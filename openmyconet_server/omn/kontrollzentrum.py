"""
kontrollzentrum.py — technisches Health-Dashboard (2-Farben-Ampel: gruen/rot)

Getrennt vom lokalen Desktop-Kontrollzentrum (OpenMycoNet_Kontrollzentrum\\_App,
10 breite Geschaefts-/Hardware-/IP-Bereiche, manuell per Markdown gepflegt).
Dieses Dashboard prueft ausschliesslich live erreichbare technische Systeme
und ist seit 07.10.2026 Teil des Server-MCC: Seite /mcc/server (omn/mcc/server.py),
/admin/kontrollzentrum leitet dorthin weiter. Hier bleiben nur die Checks + Cache.

Jeder Check: () -> (status: 'ok'|'fehler'|'neutral'|'warnung', detail: str) | None. None =
Kachel wird weggelassen (z.B. "noch nicht konfiguriert" ist kein Fehler).
'neutral' (graue Kachel) ist bewusst nur fuer den Presse-Feed-Check gedacht:
ein valide ladender, aber inhaltlich leerer Feed ist kein Fehler, aber auch
kein "alles gut" -- alle anderen Checks liefern ausschliesslich ok/fehler
(strikte 2-Farben-Ampel). Ausnahme 'warnung' (gelb): nur der Wiederherstellungstest der Finanzen, solange die
Erstpruefung aussteht (Auflage 05.12.2026).
"""

import glob
import os
import smtplib
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import feedparser
import requests
from flask import Blueprint, current_app, redirect, request, url_for

from omn.extensions import db
from omn.models import Knoten, MailQueue, Suchbegriff
from omn.zeit import utcnow

kontrollzentrum_bp = Blueprint('kontrollzentrum', __name__)

CACHE_TTL = 300           # Sekunden, wie lange ein Ergebnis als frisch gilt
CHECK_TIMEOUT = 5         # Sekunden pro Einzel-Check (Netzwerk-Checks)
MIN_REFRESH_ABSTAND = 30  # Sekunden, Mindestabstand auch fuer ?refresh=1

REQUEST_HEADERS = {
    # Gleicher User-Agent wie presse_suche.py -- manche Feeds/Endpunkte
    # antworten auf den Standard-requests-User-Agent mit 4xx.
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/124.0 Safari/537.36',
}


# --- Einzel-Checks ----------------------------------------------------------

def check_startseite_erreichbar():
    resp = current_app.test_client().get('/')
    if resp.status_code == 200:
        return 'ok', ''
    return 'fehler', f'Startseite antwortet mit Status {resp.status_code}'


def check_csp_domains():
    resp = current_app.test_client().get('/')
    csp = resp.headers.get('Content-Security-Policy', '')
    connect_src = ''
    for teil in csp.split(';'):
        if teil.strip().startswith('connect-src'):
            connect_src = teil
            break
    # Leaflet/Quill liegen seit 09/2026 selbst gehostet ('self') -- kein unpkg mehr.
    benoetigt = ['tile.openstreetmap.org', 'nominatim.openstreetmap.org']
    fehlend = [d for d in benoetigt if d not in connect_src]
    if fehlend:
        return 'fehler', f'CSP: connect-src fehlt {", ".join(fehlend)} (Kartenkacheln/Geocoding laden dann nicht)'
    return 'ok', ''


def check_sw_admin_ausschluss():
    resp = current_app.test_client().get('/sw.js')
    if resp.status_code != 200:
        return 'fehler', f'sw.js antwortet mit Status {resp.status_code}'
    text = resp.get_data(as_text=True)
    if "indexOf('/admin/')" not in text and "'/admin/'" not in text:
        return 'fehler', 'sw.js schliesst /admin/* evtl. nicht mehr vom Caching aus'
    if "indexOf('/mcc/')" not in text:
        return 'fehler', 'sw.js schliesst /mcc/* (Server-MCC, personenbezogen) evtl. nicht mehr vom Caching aus'
    return 'ok', ''


def check_datenbank():
    Knoten.query.count()
    return 'ok', ''


def check_anthropic_key():
    if os.getenv('ANTHROPIC_API_KEY'):
        return 'ok', ''
    return 'fehler', 'ANTHROPIC_API_KEY nicht gesetzt -- Chatbot kann nicht antworten'


BACKUP_DIR = os.getenv('BACKUP_DIR', '/home/omn/backups')
BACKUP_MAX_ALTER_H = 26   # taeglicher Cron 02:30 -> alles unter 26 h ist frisch


def _juengstes_backup():
    # *.dump = Postgres (pg_dump -Fc), *.db.gz = SQLite (Altbestand)
    dateien = (glob.glob(os.path.join(BACKUP_DIR, 'openmyconet-*.dump'))
               + glob.glob(os.path.join(BACKUP_DIR, 'openmyconet-*.db.gz')))
    if not dateien:
        return None, 0, 0
    neuste = max(dateien, key=os.path.getmtime)
    alter_h = (time.time() - os.path.getmtime(neuste)) / 3600
    gesamt_mb = sum(os.path.getsize(d) for d in dateien) / 1024 / 1024
    return alter_h, len(dateien), gesamt_mb


def check_backup():
    """DB-Backup: ist ein frischer lokaler Snapshot da? (deploy/backup_db.sh)"""
    if not os.path.isdir(BACKUP_DIR):
        return None   # Verzeichnis fehlt (z.B. lokal) -> Kachel weglassen
    alter_h, anzahl, gesamt_mb = _juengstes_backup()
    if alter_h is None:
        return 'fehler', f'Kein Backup in {BACKUP_DIR} -- Cron eingerichtet? (deploy/install_backup_cron.sh)'
    detail = f'{anzahl} Backups, {gesamt_mb:.1f} MB, letztes vor {alter_h:.0f} h'
    if alter_h > BACKUP_MAX_ALTER_H:
        return 'fehler', f'Juengstes Backup ist {alter_h:.0f} h alt (> {BACKUP_MAX_ALTER_H} h) -- {detail}'
    return 'ok', detail


def check_backup_offsite():
    """Offsite-Kopie zu All-inkl -- nur wenn konfiguriert (.env BACKUP_FTP_HOST)."""
    if not os.path.isdir(BACKUP_DIR):
        return None
    marker = os.path.join(BACKUP_DIR, '.offsite-letzter-erfolg')
    konfiguriert = bool(os.getenv('BACKUP_FTP_HOST'))
    if not konfiguriert and not os.path.exists(marker):
        return None   # nicht eingerichtet -> kein Fehler, Kachel weglassen
    if not os.path.exists(marker):
        return 'fehler', 'Offsite konfiguriert, aber noch kein erfolgreicher Upload'
    alter_h = (time.time() - os.path.getmtime(marker)) / 3600
    if alter_h > BACKUP_MAX_ALTER_H:
        return 'fehler', f'Letzter Offsite-Upload vor {alter_h:.0f} h (> {BACKUP_MAX_ALTER_H} h)'
    return 'ok', f'letzter Upload vor {alter_h:.0f} h'


def check_mailqueue():
    """MailQueue (Rund-Mails): der Cron-Drain (jede Minute) sollte 'offen' schnell
    abbauen. 'fehler'-Zeilen sind endgueltig gescheiterte Rund-Mails, alte
    'offen'/'sendet' heissen: der Drain laeuft nicht."""
    if not db.inspect(db.engine).has_table('mail_queue'):
        return None   # noch nicht migriert (z.B. alte lokale DB) -> Kachel weglassen
    n_fehler = MailQueue.query.filter_by(status='fehler').count()
    if n_fehler:
        return 'fehler', f'{n_fehler} Rund-Mail(s) endgueltig fehlgeschlagen -- journalctl --user -u omn'
    n_haenger = (MailQueue.query
                 .filter(MailQueue.status.in_(('offen', 'sendet')),
                         MailQueue.erstellt_am < utcnow() - timedelta(minutes=15))
                 .count())
    if n_haenger:
        return 'fehler', (f'{n_haenger} Mail(s) seit >15 min unversandt -- Cron-Drain aktiv? '
                          f'(deploy/install_backup_cron.sh)')
    offen = MailQueue.query.filter_by(status='offen').count()
    return 'ok', f'{offen} in Warteschlange' if offen else 'leer'


def check_finanzen():
    """Taeglicher Finanzen-Lauf (flask finanzen-taeglich, Stufe B2): letzte Pruefung rot -> fehler; aelter als
    zwei Tage -> der Lauf haengt. Ohne eingerichtete Finanzverwaltung keine Kachel."""
    from datetime import datetime, timezone

    from omn.zahlungseingang import letzter_prueflauf
    if not db.inspect(db.engine).has_table('fin_prueflauf'):
        return None
    lauf = letzter_prueflauf()
    if lauf is None:
        return None
    zeit = lauf.zeitpunkt if lauf.zeitpunkt.tzinfo else lauf.zeitpunkt.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - zeit > timedelta(hours=50):
        return 'fehler', f'Letzter Lauf {zeit:%d.%m.%Y %H:%M} UTC – läuft deploy/aufbewahrung.sh noch?'
    if lauf.fehler:
        return 'fehler', f'{lauf.fehler} Prüfpunkt(e) rot – /admin/buchhaltung/pruefung'
    return 'ok', 'Prüfung grün' + (f', {lauf.hinweise} offene(r) Punkt(e)' if lauf.hinweise else '')


def check_finanzen_wiederherstellung():
    """Wiederherstellungstest der Finanzverwaltung (Stufe B3b): Ergebnis des woechentlichen Restore-Checks
    (deploy/restore_check_storagebox.sh -> instance/finanzen_wiederherstellung.json). Noch nie gelaufen -> auf dem
    Prod-Server ausdruecklich gelb „Erstprüfung ausstehend“ (Auflage 05.12.2026, keine fehlende Kachel); lokal und
    auf Staging (dort laeuft der Test nie) keine Kachel. Fehler oder aelter als 9 Tage -> fehler."""
    from datetime import datetime, timezone

    from flask import current_app

    from omn import finanz_wiederherstellung as W
    e = W.letztes_ergebnis(current_app.instance_path)
    if e is None:
        if os.getenv('OMN_ENV', 'prod') != 'prod' or not os.path.isdir(STAGING_DIR):
            return None
        return 'warnung', ('Erstprüfung ausstehend – noch kein Wiederherstellungstest durchgeführt. Erster Lauf nach '
                           'der ersten Sicherung mit Kennzahl-Datei (deploy/restore_check_storagebox.sh).')
    try:
        zeit = datetime.fromisoformat(e.get('zeitpunkt') or '')
    except ValueError:
        return 'fehler', 'Ergebnis ohne gültigen Zeitpunkt'
    if zeit.tzinfo is None:
        zeit = zeit.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - zeit > timedelta(days=W.ERGEBNIS_ALTER_TAGE):
        return 'fehler', f'Letzter Test {zeit:%d.%m.%Y} – läuft der Restore-Check noch?'
    if not e.get('ok'):
        return 'fehler', '; '.join(e.get('fehler') or ['fehlgeschlagen'])[:300]
    return 'ok', f'Sicherung {e.get("archiv") or ""} wiederhergestellt und geprüft ({zeit:%d.%m.%Y})'


def check_mailserver():
    server = os.getenv('MAIL_SERVER')
    port = int(os.getenv('MAIL_PORT', 587))
    if not server or not os.getenv('MAIL_USERNAME') or not os.getenv('MAIL_PASSWORD'):
        return 'fehler', 'Mail-Konfiguration (Server/Nutzername/Passwort) unvollstaendig'
    # Nur Verbindung + STARTTLS pruefen, kein echter Versand und kein login() --
    # wiederholte automatisierte Login-Versuche alle paar Minuten koennten den
    # Mail-Account beim Provider als verdaechtig markieren.
    smtp = smtplib.SMTP(server, port, timeout=CHECK_TIMEOUT)
    try:
        smtp.starttls()
    finally:
        smtp.quit()
    return 'ok', ''


def check_paypal():
    if not os.getenv('PAYPAL_EMAIL'):
        return 'fehler', 'PAYPAL_EMAIL nicht gesetzt'
    sandbox = os.getenv('PAYPAL_SANDBOX', 'true').strip().lower() == 'true'
    url = ('https://ipnpb.sandbox.paypal.com/cgi-bin/webscr' if sandbox
           else 'https://ipnpb.paypal.com/cgi-bin/webscr')
    # Jede Antwort (auch 404/405 auf ein GET ohne IPN-Payload) zaehlt als
    # "erreichbar" -- nur ein Verbindungsfehler/Timeout ist ein echtes Problem.
    requests.get(url, headers=REQUEST_HEADERS, timeout=CHECK_TIMEOUT)
    return 'ok', ''


STAGING_HEALTH_URL = os.getenv('STAGING_HEALTH_URL', 'http://127.0.0.1:5001/')
STAGING_DIR = '/home/omn/app-staging'


def check_staging():
    """Staging-Instanz (systemd-Unit omn-staging, gunicorn :5001) erreichbar?
    Nur auf dem Prod-Server relevant -- lokal (kein STAGING_DIR) und auf Staging
    selbst (OMN_ENV != prod) wird die Kachel weggelassen. Geht direkt an :5001
    (an nginx/Basic-Auth vorbei) -- prueft "laeuft der Prozess", nicht TLS."""
    if os.getenv('OMN_ENV', 'prod') != 'prod' or not os.path.isdir(STAGING_DIR):
        return None
    try:
        resp = requests.get(STAGING_HEALTH_URL, headers=REQUEST_HEADERS, timeout=CHECK_TIMEOUT)
    except requests.RequestException as e:
        return 'fehler', f'Staging (:5001) nicht erreichbar -- omn-staging aus? ({e})'
    if resp.status_code == 200:
        return 'ok', f'omn-staging laeuft (X-OMN-Env: {resp.headers.get("X-OMN-Env", "?")})'
    return 'fehler', f'Staging antwortet mit Status {resp.status_code}'


def _presse_feed_pruefen(feed_url, sprache):
    """Reine Netzwerk-Funktion ohne DB-/App-Zugriff -- die Suchbegriff-Abfrage
    passiert VOR dem Thread-Pool im Hauptthread (siehe _alle_checks_ausfuehren),
    damit kein Worker-Thread eine eigene SQLAlchemy-Session braucht.

    Einziger Check mit 'neutral' (grau) als moeglichem Ergebnis: ein Feed, der
    sauber laedt und gueltiges XML liefert, aber (noch) keine Treffer enthaelt,
    ist kein Fehler -- 'fehler'/rot bleibt echten Problemen vorbehalten
    (Feed nicht erreichbar, HTTP-Fehler, kaputtes XML)."""
    resp = requests.get(feed_url, headers=REQUEST_HEADERS, timeout=CHECK_TIMEOUT)
    resp.raise_for_status()
    feed = feedparser.parse(resp.content)
    if feed.bozo:
        return 'fehler', f'Presse-Feed ({sprache}) liefert kein gueltiges XML'
    if not feed.entries:
        return 'neutral', f'Presse-Feed ({sprache}) lädt korrekt, aber noch keine Treffer'
    return 'ok', ''


# Schnelle, rein lokale Checks (kein echter Netzwerk-Hop, DB-Zugriffe
# eingeschlossen) -- laufen sequenziell im Hauptthread, der bereits im
# Flask-Request-/App-Context der Route steckt. Absichtlich NICHT in
# Worker-Threads: mehrere Threads mit je eigenem app_context() gegen
# dieselbe SQLAlchemy-Session sind mit SQLite fragil (bei der Entwicklung
# vereinzelt zu einem IntegrityError unter Zeitdruck gefuehrt).
SCHNELLE_CHECKS = [
    ('startseite', 'Website erreichbar', check_startseite_erreichbar),
    ('csp', 'CSP-Header (Kartenkacheln/Geocoding)', check_csp_domains),
    ('sw', 'Service-Worker: Admin + MCC nie gecacht', check_sw_admin_ausschluss),
    ('db', 'Datenbank', check_datenbank),
    ('anthropic', 'Chatbot-API-Key', check_anthropic_key),
    ('backup', 'Datenbank-Backup', check_backup),
    ('backup_offsite', 'Backup Offsite (All-inkl)', check_backup_offsite),
    ('mailqueue', 'Mail-Queue (Rund-Mails)', check_mailqueue),
    ('finanzen', 'Finanzverwaltung (täglicher Prüflauf)', check_finanzen),
    ('finanzen_wiederherstellung', 'Finanzen: Wiederherstellungstest', check_finanzen_wiederherstellung),
]

# Echte Netzwerk-Checks (spuerbare Latenz moeglich) -- diese duerfen parallel
# laufen, da sie weder DB noch Flask-App-Context brauchen.
NETZ_CHECKS = [
    ('paypal', 'PayPal-Erreichbarkeit', check_paypal),
    ('mail', 'Mailserver', check_mailserver),
    ('staging', 'Staging-Instanz (:5001)', check_staging),
]


# --- Runner + Cache ----------------------------------------------------------

_cache_lock = threading.Lock()
_cache = {'ergebnisse': None, 'zeitpunkt': 0.0}


def _einzel_check_sicher(fn):
    """Isoliert Exceptions pro Check -- ein kaputter Check darf nicht die
    restlichen, evtl. gruenen Kacheln mitreissen."""
    try:
        return fn()
    except Exception as e:
        return 'fehler', f'Check-Fehler: {e}'


def _alle_checks_ausfuehren():
    ergebnisse = []

    for id_, titel, fn in SCHNELLE_CHECKS:
        res = _einzel_check_sicher(fn)
        if res is not None:
            status, detail = res
            ergebnisse.append({'id': id_, 'titel': titel, 'status': status, 'detail': detail})

    # Presse-Feed-URL im Hauptthread aus der DB holen (falls konfiguriert),
    # der eigentliche Netzwerk-Check laeuft dann DB-frei im Thread-Pool mit.
    netz_checks = list(NETZ_CHECKS)
    try:
        sb = Suchbegriff.query.filter_by(aktiv=True).first()
    except Exception as e:
        ergebnisse.append({'id': 'presse', 'titel': 'Presse-Feed', 'status': 'fehler', 'detail': f'Check-Fehler: {e}'})
        sb = None
    if sb:
        feed_url, sprache = sb.begriff, sb.sprache
        netz_checks.append(('presse', 'Presse-Feed', lambda: _presse_feed_pruefen(feed_url, sprache)))

    with ThreadPoolExecutor(max_workers=max(len(netz_checks), 1)) as ex:
        futures = {ex.submit(_einzel_check_sicher, fn): (id_, titel) for id_, titel, fn in netz_checks}
        for fut in futures:
            id_, titel = futures[fut]
            res = fut.result(timeout=CHECK_TIMEOUT + 2)
            if res is not None:
                status, detail = res
                ergebnisse.append({'id': id_, 'titel': titel, 'status': status, 'detail': detail})
    return ergebnisse


def _ergebnisse_holen(erzwungen=False):
    with _cache_lock:
        alt = time.time() - _cache['zeitpunkt']
        darf_erzwingen = erzwungen and alt > MIN_REFRESH_ABSTAND
        if _cache['ergebnisse'] is None or alt > CACHE_TTL or darf_erzwingen:
            _cache['ergebnisse'] = _alle_checks_ausfuehren()
            _cache['zeitpunkt'] = time.time()
        return _cache['ergebnisse'], _cache['zeitpunkt']


# --- Route --------------------------------------------------------------

@kontrollzentrum_bp.route('/admin/kontrollzentrum')
def kontrollzentrum():
    """Seit 07.10.2026 im Server-MCC (/mcc/server, omn/mcc/server.py). Alte Adresse
    (Lesezeichen, als App aufs Handy gelegt) leitet dauerhaft weiter."""
    ziel = url_for('mcc.server', refresh=request.args.get('refresh') or None)
    return redirect(ziel, code=301)
