"""adressen.py -- alle eigenen Webadressen an EINER Stelle (Umstellung auf www.openmyconet.org, 25.12.2026).

Umgeschaltet wird nur ueber die .env, ohne Deploy:

    OMN_HAUPTDOMAIN=openmyconet.org      (fehlt die Zeile: openmyconet.de, wie bisher)

Danach `systemctl --user restart omn`. Rueckweg: Zeile entfernen, neu starten.

Was wohin zeigt (Festlegungen Robby, Plan Fassung 2):
  WEBSITE     kanonische Website (Canonical, Sitemap, Links in Mails und PDFs)
  LIVE        Website der laufenden Umgebung (auf Staging: staging.openmyconet.de)
  MITGLIEDER  Links in Mitglieder-Mails: heute api.openmyconet.de, nach dem Umschalten www.openmyconet.org
  ADMIN       Admin + Server-MCC: bleibt api.openmyconet.de (Client-Zertifikat)
  PAYPAL_IPN  PayPal-Meldungen: bleibt api.openmyconet.de
E-Mail-Adressen bleiben auf .de und kommen hier bewusst nicht vor.
"""
import os
import re

from dotenv import load_dotenv

load_dotenv()   # die Werte unten werden beim Import gelesen

DOMAIN_ALT = 'openmyconet.de'
DOMAIN_NEU = 'openmyconet.org'

HAUPTDOMAIN = (os.getenv('OMN_HAUPTDOMAIN') or DOMAIN_ALT).strip().lower()
if HAUPTDOMAIN not in (DOMAIN_ALT, DOMAIN_NEU):
    # lieber gar nicht starten als falsche Links verschicken
    raise RuntimeError(f'OMN_HAUPTDOMAIN muss {DOMAIN_ALT} oder {DOMAIN_NEU} sein, nicht {HAUPTDOMAIN!r}')
UMGEZOGEN = HAUPTDOMAIN == DOMAIN_NEU

_STAGING = 'https://staging.openmyconet.de' if os.getenv('OMN_ENV', '').strip() == 'staging' else None
_API_ALT = f'https://api.{DOMAIN_ALT}'

WEBSITE = f'https://www.{HAUPTDOMAIN}'
WEBSITE_TEXT = f'www.{HAUPTDOMAIN}'          # sichtbarer Text ohne https://
LIVE = _STAGING or WEBSITE
MITGLIEDER = _STAGING or (WEBSITE if UMGEZOGEN else _API_ALT)
ADMIN = _STAGING or _API_ALT
PAYPAL_IPN = f'{ADMIN}/foerderer/ipn'

API_HOST_ALT = f'api.{DOMAIN_ALT}'
WEBSITE_HOSTS = frozenset(f'{vor}{d}' for d in (DOMAIN_ALT, DOMAIN_NEU) for vor in ('', 'www.'))
# Beide Domains gleichzeitig erlaubt (CORS, CSP): im Uebergang und fuer den Rueckweg noetig.
EIGENE_URSPRUENGE = tuple(f'https://{vor}{d}' for d in (DOMAIN_ALT, DOMAIN_NEU) for vor in ('www.', '', 'api.'))

# Nur die Website selbst, mit oder ohne www: nie E-Mail-Adressen (@ davor), nie api./staging.
_WEBSITE_IM_TEXT = re.compile(r'(?<![@\w.-])(www\.)?openmyconet\.de(?![\w-]|\.\w)')


def anpassen(text):
    """Website-Adressen in einem eigenen Text auf die Hauptdomain umstellen. Formularlinks auf
    api.openmyconet.de/foerderer/ folgen der Adresse der Mitglieder-Links."""
    text = text.replace(f'{_API_ALT}/foerderer/', f'{MITGLIEDER}/foerderer/')
    return _WEBSITE_IM_TEXT.sub(lambda m: (m.group(1) or '') + HAUPTDOMAIN, text)


def anpassen_alle(wert):
    """Wie anpassen(), fuer geladene JSON-Texte (dict/list verschachtelt)."""
    if isinstance(wert, str):
        return anpassen(wert)
    if isinstance(wert, dict):
        return {k: anpassen_alle(v) for k, v in wert.items()}
    if isinstance(wert, list):
        return [anpassen_alle(v) for v in wert]
    return wert


def host_von(request):
    """Angefragter Host ohne Port, klein, ohne Punkt am Ende."""
    return (request.host or '').split(':')[0].rstrip('.').lower()


def ist_neue_domain(host):
    return host == DOMAIN_NEU or host.endswith('.' + DOMAIN_NEU)
