# DB-Backup & Restore

Seit dem Postgres-Cutover (2026-09) läuft die App auf **PostgreSQL 18**
(`omn_prod` / `omn_staging`, Rolle `omn`, localhost). `deploy/backup_db.sh`
erkennt an der `.env`, welche Engine aktiv ist, und macht das Passende — die
SQLite-Pfade bleiben für den Altbestand drin.

## Was läuft

| Wann | Was | Skript |
|---|---|---|
| täglich 02:30 (Cron `omn`) | `pg_dump -Fc` → `/home/omn/backups/openmyconet-<ts>.dump`, `pg_restore --list`-Check, Rotation (letzte **3**, schnelle Rückfallebene; Historie auf der Storage Box) | `deploy/backup_db.sh` |
| bei jedem Deploy, vor den Migrationen | dasselbe (Schritt 6 in `release.sh`) | `deploy/backup_db.sh` |
| montags 04:15 (Cron) / manuell | beweist, dass das neueste Backup wiederherstellbar ist | `deploy/restore_check.sh` |

`pg_dump -Fc` ist das *custom format* (komprimiert, für `pg_restore`).
Verbindung über `/home/omn/.pgpass` (von `setup_postgres.sh` angelegt, Mode 600).

## Cron einrichten (einmalig, als `omn`)

```
bash /home/omn/app/deploy/install_backup_cron.sh
```

Trägt idempotent ein: DB-Backup 02:30, Restore-Check Mo 04:15, **Mail-Queue-Drain
jede Minute** (`deploy/mailqueue_drain.sh`, Prod + Staging, `flock` gegen
Überlappung — siehe docs/claude/mails-und-news.md, „Rund-Mails an Nutzer").

## Vom Kontrollzentrum aus (`/admin/kontrollzentrum`)

- Kachel **Datenbank-Backup**: frischer lokaler Snapshot < 26 h? (`openmyconet-*.dump` **oder** `*.db.gz`)
- Kachel **Backup Offsite (All-inkl)**: entfällt seit 2026-09-24 (FTPS abgeschaltet, s. u.)
- Buttons **💾 Backup jetzt** / **🔁 Restore-Check jetzt** — führen die Skripte direkt aus.

## Restore-Check (greift die Live-DB NIE an)

```
ssh -i ~/.ssh/omn_deploy omn@77.42.64.162 'cd /home/omn/app && bash deploy/restore_check.sh'
```

`*.dump` → `pg_restore` in eine Wegwerf-DB `omn_rc_<ts>` (die Rolle `omn` hat
`CREATEDB`), prüft Tabellen + Zeilen + lädt die SQLAlchemy-Models, dann `dropdb`.
`*.db.gz` → SQLite-Variante (Altbestand). Exit != 0 = Problem.

## Echte Wiederherstellung in die Produktion (Notfall)

```
ssh -i ~/.ssh/omn_deploy omn@77.42.64.162
cd /home/omn/app

# 1. Backup auswählen + prüfen
ls -lt /home/omn/backups/*.dump
B=/home/omn/backups/openmyconet-<ts>.dump
bash deploy/restore_check.sh "$B"

# 2. App stoppen (keine Schreibzugriffe während des Restore)
systemctl --user stop omn

# 3. omn_prod leeren + Dump einspielen
#    (kein dropdb -- omn ist nicht Owner des Clusters; stattdessen Schema neu)
FLASK_APP=wsgi venv/bin/python - <<'PY'
from omn import create_app
from omn.extensions import db
with create_app().app_context():
    db.drop_all()
    with db.engine.begin() as c:
        c.exec_driver_sql('DROP TABLE IF EXISTS alembic_version')
PY
#    NUR das Website-Schema public einspielen (die BioComm-Schemas gehören
#    omn_owner und werden -- falls nötig -- getrennt zurückgespielt, s. u.)
pg_restore -h 127.0.0.1 -U omn -d omn_prod --no-owner --no-acl -n public "$B"

# 4. App starten + prüfen
systemctl --user start omn
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5000/
FLASK_APP=wsgi venv/bin/python -m flask db current
```

### Sandbox-Daten sind NICHT im Backup (seit 2026-09-24)

`backup_db.sh` und `backup_storagebox.sh` nehmen die **Inhalte** der generierten
Sandbox-Tabellen aus (`pg_dump --filter`, Liste zur Laufzeit aus `pg_tables`:
alles in `sandbox`/`sandbox_private` außer `ref_*`, `substrate`, `coverage_mapping*`).
Struktur und Stammdaten bleiben im Dump. Grund: Der versionierte Generator
erzeugt dieselben Daten jederzeit bytegleich neu (Jahr 2025: ~430 MB, 5–15 min),
das spart Platz und Backup-Zeit (lokal getestet: Dump 144 MB → 0,4 MB).
**Nach jeder Wiederherstellung** deshalb einmal:
```
cd /home/omn/app && FLASK_APP=wsgi venv/bin/python -m flask sandbox-generieren
```

### BioComm-Schemas (sandbox/live) zurückspielen — nur wenn sie selbst beschädigt sind

Seit der Migration `3f1b2c4d5e6a` gehören `biocomm_common`, `sandbox*`, `live*`
der Rolle `omn_owner` (Rollen-Variante A, `deploy/biocomm_roles_setup.sql`).
Dumps laufen deshalb als `omn_owner` (Leserecht `pg_read_all_data`); `omn`
allein kann die DB nicht mehr vollständig sichern (keine Rechte auf `*_private`).
Wiederherstellung der BioComm-Teile als `omn_owner` (Passwort in `~/.pgpass`):
```
pg_restore -h 127.0.0.1 -U omn_owner -d omn_prod --clean --if-exists --no-owner \
  -n biocomm_common -n sandbox -n sandbox_private -n live -n live_private "$B"
```
Die Schemas selbst und die Erweiterung `btree_gist` legt das Rollen-Skript an
(`root_biocomm_rollen.sh`); `-n` spielt nur deren Inhalt ein. Die Restore-Checks
(`restore_check*.sh`) spielen dagegen den ganzen Dump als `omn` in eine
Wegwerf-DB, mit `--no-owner --no-acl` (Rechte sind dort unnötig).

## Rollback auf SQLite (falls Postgres grundsätzlich Probleme macht)

Die SQLite-Datei (`instance/openmyconet.db`, Stand Cutover-Zeitpunkt) liegt
unangetastet daneben (`deploy-exclude.txt` schützt sie).

```
systemctl --user stop omn
sed -i '/^DATABASE_URL=/d' /home/omn/app/.env
systemctl --user start omn        # läuft wieder auf SQLite
```

Achtung: alle Schreibzugriffe **seit dem Cutover** sind dann nur in Postgres,
nicht in dieser SQLite-Datei. Nur als Not-Aus gedacht, solange PG frisch ist.

## Storage Box (Hetzner BX11, BorgBackup) — externes Haupt-Backup

Verschlüsselt (`repokey-blake2`), dedupliziert, komprimiert (zstd), täglich.
Werkzeug **BorgBackup 1.4** (Ubuntu-Paket), Gegenstelle `borg-1.4` auf der Box.

| Wann | Was | Skript / Unit (systemd **User**-Timer von `omn`) |
|---|---|---|
| täglich 03:15 | frische Dumps `omn_prod` + `omn_staging`, `.env`s, `.pgpass`, Uploads, mp3/pdf, `instance/`, Crontab, User-Units, `/etc/nginx` → `borg create`; Aufbewahrung 14 täglich / 8 wöchentlich / 12 monatlich | `deploy/backup_storagebox.sh`, `omn-backup-storagebox.timer` |
| dienstags 04:30 | `borg check` + neuestes Archiv in Wegwerf-DB `omn_rc_sb_<ts>` zurückspielen, Zeilenzahlen/Dateien prüfen | `deploy/restore_check_storagebox.sh`, `omn-restore-check-storagebox.timer` |
| täglich 12:00 | Alarm, wenn letzter Erfolg > 30 h | `deploy/backup_waechter.sh`, `omn-backup-waechter.timer` |

**Belege der Finanzverwaltung** (seit Stufe B1, 03.12.2026): `instance/belege/<rechtsträger>/<jahr>/<sha256>.<endung>`
(Prod: `/home/omn/app/instance/belege`). Liegt damit im täglichen Borg-Archiv (`/home/omn/app/instance`) und ist vom
`rsync --delete` des Deploys ausgenommen (`/instance/` in `deploy/deploy-exclude.txt`). Dateien sind schreibgeschützt
(0444) und werden nie automatisch gelöscht. Staging-Belege werden nicht gesichert (nur Testdaten).

**Wiederherstellungstest der Finanzverwaltung** (seit Stufe B3b): `backup_storagebox.sh` schreibt **vor** dem
Prod-Dump `flask finanzen-kennzahlen "$ARBEIT/finanzen_kennzahlen.json"` (Anzahl/Summe/Kettenende/Abschlüsse/
Abgleiche/Kettenanker je Rechtsträger + SHA-256 aller Belege; Fehler dabei nur Warnung). Der Restore-Check hat
**Schritt 5**: `tools/buchhaltung_wiederherstellen_pruefen.py --db <Wegwerf-DB> --belege <entpacktes instance/belege>
--kennzahlen <Kennzahl-Datei des Archivs>` prüft Kette, Nummern, Kettenanker, Jahresabschlüsse, jede Belegdatei und
den Bestand **gegen die Kennzahl-Datei der Sicherung** (Präfix-Vergleich, nicht gegen live). Fehler → zählt als
Problem des Restore-Checks (Alarm-Mail). Ergebnis: `/home/omn/app/instance/finanzen_wiederherstellung.json`
→ Finanzen → Prüfung und Server-Ampel (rot bei Fehler oder älter als 9 Tage, gelb „Erstprüfung ausstehend“,
solange es noch kein Ergebnis gibt). Die Kennzahl-Datei liest PostgreSQL in einem Schnappschuss (REPEATABLE READ),
der Dump ist ebenfalls ein Schnappschuss, danach liest borg die Dateien: eine Buchung während der Sicherung erzeugt
keine scheinbare Abweichung (Begründung in `omn/finanz_wiederherstellung.py`). **Seit Stufe EL3a (07.12.2026)** prüft Schritt 5
zusätzlich die Eigenleistung (`--eigenleistung <entpacktes instance/eigenleistung>`): Eintrags-, Ergebnis-, Bewertungs-
und Jahresstand-Kette, Rekonstruktion der Jahresstände, zuletzt versandter Kettenanker sowie jede Nachweis- und
Fundstellendatei der wiederhergestellten Kopie (Vorhandensein + SHA-256); externe Fundstellen (nur Prüfsumme) werden
nur gezählt. Archive von vor EL3a haben in der Kennzahl-Datei keinen Abschnitt `eigenleistung` → nur Hinweis.
Archive von vor B3b haben keine
Kennzahl-Datei → Schritt 5 meldet das zu Recht als Fehler; erster Handlauf daher erst nach der ersten Sicherung
mit B3b.

Fehler → Mail (`deploy/backup_alarm.py`, SMTP aus `.env`, ohne DB) und, falls
`HC_PING_URL` gesetzt, healthchecks.io. Status: `systemctl --user list-timers`,
`journalctl --user -u omn-backup-storagebox -n 50`.

Konfiguration (nicht im Git): `/home/omn/.config/omn-backup/` (Mode 700):
`borg.env` (Unterkonto, Host), `passphrase`, `known_hosts`, `borg-key-export.txt`;
SSH-Schlüssel `/home/omn/.ssh/storagebox_backup` (nur für Backups).
**Passphrase + Repo-Schlüssel liegen zusätzlich offline bei Robby** — ohne beide
ist das Repository nicht lesbar, auch nicht für Hetzner.

Einrichtung (einmalig): root `deploy/root_backup_vorbereitung.sh` →
`deploy/borg_einrichten.sh schluessel <unterkonto> <host>` →
`schluessel-hochladen` (interaktiv, Passwort des Unterkontos) → `pruefen` →
`init` → `deploy/install_storagebox_timer.sh`.

### Notfallplan: Wiederherstellung aus der Storage Box

**Fall A — VPS lebt, Datenbank kaputt:**
```
ssh -i ~/.ssh/omn_deploy omn@77.42.64.162
cd /home/omn/app && . deploy/borg_common.sh && konf_laden
borg list                                   # Archive ansehen
A=omn-2026-09-24_0315                       # gewünschtes Archiv
mkdir -p ~/restore && cd ~/restore
borg extract ::$A home/omn/.cache/omn-backup-staging/prod.dump
# dann weiter wie oben "Echte Wiederherstellung in die Produktion", Schritt 1-4,
# mit B=~/restore/home/omn/.cache/omn-backup-staging/prod.dump
```

**Fall B — VPS weg (neuer Server):** neuen Server aufsetzen (Ubuntu, `setup_postgres.sh`,
App per `release.sh`), `apt install borgbackup`, dann **mit Passphrase und
Repo-Schlüssel aus Robbys Offline-Ablage**:
```
export BORG_REPO=ssh://<unterkonto>@<host>:23/./omn-borg
export BORG_REMOTE_PATH=borg-1.4
# neuen SSH-Schlüssel erzeugen und per install-ssh-key hinterlegen (Passwort des Unterkontos)
borg key import "$BORG_REPO" borg-key-export.txt   # nur falls der Schlüssel fehlt (repokey liegt im Repo)
borg list                                          # fragt nach der Passphrase
borg extract ::<archiv>                            # stellt /home/omn/... und /etc/nginx wieder her
```
Danach `.env`, `.pgpass`, Uploads, Medien an ihren Platz, `prod.dump` per `pg_restore` einspielen,
nginx-Konfiguration übernehmen, Zertifikate per certbot neu ausstellen.

**Snapshots der Storage Box** (Hetzner-Konsole, automatisch täglich, 10 Stände) schützen zusätzlich:
Das Backup-Unterkonto `u675874-sub1` sieht das Snapshot-Verzeichnis `.zfs` gar nicht (geprüft
2026-09-24); beim Hauptkonto ist es laut Hetzner schreibgeschützt. Snapshots lassen sich also nur in
der Hetzner-Konsole löschen oder zurückspielen. Löscht ein Angreifer mit dem VPS-Schlüssel das
Repository, liegt es in den Snapshots noch bis zu 10 Tage zurück vor (Wiederherstellung dann über
die Konsole: Snapshot zurücksetzen).

Geprüft am 2026-09-24: erster Lauf 125 MB Original → 85 MB auf der Box (5 s); zweiter Lauf
+69 kB (Deduplizierung). Restore-Check auf der VPS und zusätzlich auf einem anderen Rechner
(lokales PostgreSQL 18): 21/21 Tabellen mit identischen Zeilenzahlen, 24/24 Uploads, 16 Medien.

## Offsite (All-inkl) — abgeschaltet seit 2026-09-24

Ersetzt durch die Storage Box (verschlüsselt, vollständiger Umfang). Die
`BACKUP_FTP_*`-Einträge sind aus der Prod-`.env` entfernt, der Statusmarker
`.offsite-letzter-erfolg` gelöscht; dadurch überspringt `backup_db.sh` den Upload
und die Kachel „Backup Offsite (All-inkl)“ im Kontrollzentrum entfällt.
`deploy/backup_offsite.sh` bleibt im Repo (wirkt nur, wenn `BACKUP_FTP_HOST`
wieder gesetzt wird). Die dort bis 24.09.2026 liegenden unverschlüsselten Dumps
(`/omn-backups`, 92 Dateien) löscht Robby im All-inkl-KAS.
