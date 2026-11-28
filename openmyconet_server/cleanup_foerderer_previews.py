"""
Raeumt verwaiste Logo-Vorschaudateien auf: Dateien mit 'prev_'-Praefix im
Foerderer-Upload-Ordner, die aelter als 24 Stunden sind (Vorschau ohne
abgeschlossenen Antrag). Fuer den taeglichen Aufruf per Cron gedacht.

Seit 28.11.2026: Dateien, auf die ein Foerderer-Eintrag verweist (logo_datei), bleiben
stehen -- auch mit 'prev_'-Praefix. Seit dem neuen Sporist-Ablauf (27.11.2026) speichert ein
eingereichter Antrag den Vorschau-Dateinamen und wartet Tage bis zur Annahme und Zahlung;
vorher haette das Skript dessen Logo nach 24 Stunden geloescht. Dasselbe gilt fuer die
dazugehoerige kleine Fassung '<name>-logo.webp'.

Aufruf: python cleanup_foerderer_previews.py
"""
import os
import time

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app', 'static', 'uploads', 'foerderer')
MAX_AGE_SECONDS = 24 * 3600


def verwendete_dateien():
    """Alle Logo-Dateien (samt kleiner Fassung), auf die ein Eintrag verweist."""
    from omn import create_app
    from omn.bildgroessen import _logo_name
    from omn.models import Foerderer
    app = create_app()
    with app.app_context():
        namen = {f.logo_datei for f in Foerderer.query.filter(Foerderer.logo_datei.isnot(None)).all() if f.logo_datei}
    return namen | {_logo_name(n) for n in namen}


def aufraeumen(upload_dir, verwendet, jetzt=None, max_alter=MAX_AGE_SECONDS):
    """Loescht unbenutzte, alte prev_-Dateien; gibt die Namen der geloeschten Dateien zurueck."""
    geloescht = []
    if not os.path.isdir(upload_dir):
        return geloescht
    jetzt = jetzt or time.time()
    for name in os.listdir(upload_dir):
        if not name.startswith('prev_') or name in verwendet:
            continue
        pfad = os.path.join(upload_dir, name)
        try:
            alter = jetzt - os.path.getmtime(pfad)
        except OSError:
            continue
        if alter > max_alter:
            os.remove(pfad)
            geloescht.append(name)
    return geloescht


def main():
    geloescht = aufraeumen(UPLOAD_DIR, verwendete_dateien())
    for name in geloescht:
        print(f"Geloescht (alt, unbenutzt): {name}")
    print(f"Fertig. {len(geloescht)} verwaiste Vorschaudatei(en) geloescht.")


if __name__ == "__main__":
    main()
