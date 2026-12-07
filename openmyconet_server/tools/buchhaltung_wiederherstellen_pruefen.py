"""Wiederherstellungstest der Finanzverwaltung (V2.11 + V2.15 Nr. 4, Stufe B3b) -- prueft eine ZURUECKGESPIELTE
Sicherung, nie die Live-Datenbank.

    venv/bin/python tools/buchhaltung_wiederherstellen_pruefen.py \
        --db postgresql://omn@127.0.0.1/omn_rc_sb_... \
        --belege <entpacktes Archiv>/home/omn/app/instance/belege \
        --kennzahlen <entpacktes Archiv>/home/omn/.cache/omn-backup-staging/finanzen_kennzahlen.json         --eigenleistung <entpacktes Archiv>/home/omn/app/instance/eigenleistung \
        [--anker KETTE_NR:PRUEFSUMME] [--ergebnis /home/omn/app/instance/finanzen_wiederherstellung.json] \
        [--archiv omn-2026-12-08_0315]

Wird von deploy/restore_check_storagebox.sh aufgerufen (woechentlich). --anker: Wert aus der letzten
Kettenanker-Mail (unabhaengig vom Server), fuer die Pruefung von Hand. Exit 0 = alles in Ordnung, 1 = Fehler.
Logik: omn/finanz_wiederherstellung.py.
"""
import argparse
import json
import os
import sys
from pathlib import Path


def main(argv=None):
    p = argparse.ArgumentParser(description='Wiederherstellungstest der Finanzverwaltung')
    p.add_argument('--db', required=True, help='URL der wiederhergestellten Wegwerf-Datenbank')
    p.add_argument('--belege', required=True, help='Belegordner aus dem entpackten Archiv')
    p.add_argument('--kennzahlen', help='Kennzahl-Datei aus dem Archiv (fehlt sie, ist das ein Fehler)')
    p.add_argument('--eigenleistung', help='Ordner der Eigenleistungs-Dateien aus dem Archiv (Stufe EL3a)')
    p.add_argument('--anker', help='Kettenanker aus der Mail: KETTE_NR:PRUEFSUMME')
    p.add_argument('--ergebnis', help='Ergebnis als JSON hierhin schreiben (Server-Ampel)')
    p.add_argument('--archiv', default='', help='Name des Archivs (nur zur Anzeige)')
    a = p.parse_args(argv)

    # VOR dem Import von omn: die App soll die wiederhergestellte DB oeffnen (load_dotenv ueberschreibt nicht)
    os.environ['DATABASE_URL'] = a.db
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from omn import create_app
    from omn import finanz_wiederherstellung as W
    from omn.buchhaltung import jetzt

    kenn = None
    if a.kennzahlen and os.path.exists(a.kennzahlen):
        with open(a.kennzahlen, encoding='utf-8') as f:
            kenn = json.load(f)
    app = create_app()
    with app.app_context():
        ergebnis = W.pruefen(kenn, a.belege, anker=a.anker, el_wurzel=a.eigenleistung)
    ergebnis.update(zeitpunkt=jetzt().isoformat(), archiv=a.archiv,
                    kennzahlen_von=(kenn or {}).get('zeitpunkt'))
    for zeile in ergebnis['fehler']:
        print('  FEHLER ', zeile)
    for zeile in ergebnis['hinweise']:
        print('  Hinweis', zeile)
    print(f'  Finanzverwaltung: {"ok" if ergebnis["ok"] else "FEHLER"} {json.dumps(ergebnis["zahlen"], ensure_ascii=False)}')
    el = ergebnis.get('eigenleistung') or {}
    print(f'  Eigenleistung: {"ok" if el.get("ok") else "FEHLER"} {json.dumps(el.get("zahlen"), ensure_ascii=False)}')
    if a.ergebnis:
        tmp = a.ergebnis + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(ergebnis, f, ensure_ascii=False, indent=1)
        os.replace(tmp, a.ergebnis)
    return 0 if ergebnis['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
