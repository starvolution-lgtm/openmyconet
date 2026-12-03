#!/bin/bash
# ---------------------------------------------------------------------------
# aufbewahrung.sh -- loescht Chat-Verlaeufe, Fehlerprotokoll und Kontaktanfragen
# nach Ablauf der Frist (omn/aufbewahrung.py), Sporist-Laufzeiten und der taegliche
# Finanzen-Lauf (flask finanzen-taeglich, auch wenn die beiden davor scheitern). Server.
#
#   bash /home/omn/app/deploy/aufbewahrung.sh
#
# Laeuft taeglich per Cron (install_backup_cron.sh). flock wie beim
# Mail-Drain; APP aus dem Skript-Pfad -> gleiches Skript fuer Prod + Staging.
# ---------------------------------------------------------------------------
set -euo pipefail
export PATH="/usr/local/bin:/usr/bin:/bin:${PATH:-}"
export PGPASSFILE="${PGPASSFILE:-/home/omn/.pgpass}"

APP=$(cd "$(dirname "$0")/.." && pwd)
LOCK="/tmp/omn-aufbewahrung-$(echo "$APP" | tr -c 'A-Za-z0-9' _).lock"

flock -n "$LOCK" \
    bash -c "cd '$APP' && (FLASK_APP=wsgi venv/bin/python -m flask aufbewahrung-bereinigen && FLASK_APP=wsgi venv/bin/python -m flask sporist-laufzeit); FLASK_APP=wsgi venv/bin/python -m flask finanzen-taeglich" \
    || exit 0
