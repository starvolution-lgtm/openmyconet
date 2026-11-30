"""
Unterstützer auf der Website (seit 28.11.2026, Textentwurf freigegeben von Robby 28.11.2026):
Seiten /unsere-sporists und /unsere-hyphists, Blöcke auf der Startseite und die Zeile
„Gefördert von“ über dem Fuß der neuen Seiten (site/kombi_base.html).

- Sporists = Förderer-Einträge typ 'foerderer' mit status 'active' (bezahlte Nennung).
- Hyphists = Kooperationen typ 'kooperation' mit status 'active' UND Einverständnis zur
  Nennung (oeffentlich_nennen). Andere Hyphists (Nutzer.ist_hyphist) erscheinen hier nicht.
- Alle werden gleich oft gezogen: jede Auswahl ist eine gleichverteilte Zufallsstichprobe
  (random.sample), die Seiten zeigen alle in zufälliger Reihenfolge. Keine Gewichtung nach Beitrag.
- Links nur mit http(s) (Website-Feld wird beim Antrag nicht geprüft; ein ``javascript:``-Link
  darf nie im href landen). Sporist-Links tragen rel="sponsored" (Vorlagen).
"""
import random
from urllib.parse import urlparse

from omn.models import Foerderer


def sporists():
    return Foerderer.query.filter_by(status='active', typ='foerderer').all()


def hyphists():
    return (Foerderer.query.filter_by(status='active', typ='kooperation')
            .filter(Foerderer.oeffentlich_nennen.is_(True)).all())


def zufall(eintraege, anzahl=None):
    """Gleichverteilte Zufallsauswahl (ohne Wiederholung); ohne anzahl alle, gemischt."""
    eintraege = list(eintraege)
    anzahl = len(eintraege) if anzahl is None else min(anzahl, len(eintraege))
    return random.sample(eintraege, anzahl)


def sichere_url(url):
    """Nur vollständige http(s)-Adressen; sonst '' (dann ohne Link anzeigen)."""
    url = (url or '').strip()
    if not url:
        return ''
    if '://' not in url and not url.startswith('//') and '.' in url.split('/')[0]:
        url = 'https://' + url          # „www.beispiel.de“ ohne Schema
    teile = urlparse(url)
    if teile.scheme not in ('http', 'https') or not teile.netloc:
        return ''
    return url


def anzeige_url(url):
    """Kurzform für die Anzeige: ohne Schema, ohne www., ohne Schrägstrich am Ende."""
    teile = urlparse(url)
    return (teile.netloc.removeprefix('www.') + teile.path).rstrip('/')


def _zufalls_sporists(anzahl=None):
    return zufall(sporists(), anzahl)


def _zufalls_hyphists(anzahl=None):
    return zufall(hyphists(), anzahl)


def _zufalls_unterstuetzer(anzahl=None):
    """Sporists und Hyphists gemeinsam (Startseite, Leiste „Unterstützt von“; Robby 30.11.2026), gleichverteilt
    gemischt. ``f.typ`` unterscheidet sie in der Vorlage (rel="sponsored" nur bei Sporists)."""
    return zufall(list(sporists()) + list(hyphists()), anzahl)


def register(app):
    app.jinja_env.globals['zufalls_unterstuetzer'] = _zufalls_unterstuetzer
    app.jinja_env.globals['zufalls_sporists'] = _zufalls_sporists
    app.jinja_env.globals['zufalls_hyphists'] = _zufalls_hyphists
    app.jinja_env.filters['sichere_url'] = sichere_url
    app.jinja_env.filters['anzeige_url'] = anzeige_url
