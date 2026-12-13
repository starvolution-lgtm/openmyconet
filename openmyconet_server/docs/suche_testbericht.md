# Testbericht: Suche und Projekte/Themen (Fachlicher Austausch, Themenräume)

Stand 13.12.2026 · Grundlage: Arbeitsstand auf Commit `9811e1d` mit den noch nicht committeten Änderungen ·
Beschreibung der Umsetzung: `docs/claude/austausch.md`, Abschnitt „Suche + Projekte/Themen“.

## Ergebnis
Die drei Prüfpunkte der Abnahme sind erfüllt. In den Tests wurde kein Zugriff auf fremde oder verborgene Inhalte
gefunden.

| Lauf | Umgebung | Ergebnis |
|---|---|---|
| Gesamte Testsuite | lokal, SQLite | 1850 bestanden, 0 fehlgeschlagen, 137 übersprungen |
| Suche, Schutz, Themenräume, Austausch, Migrationen | lokal, PostgreSQL 18.6 | 196 bestanden, 0 fehlgeschlagen, 3 übersprungen |
| davon Schutztests `tests/test_suche_schutz.py` | beide | 43 bestanden |
| davon Funktionstests `tests/test_suche.py` | beide | 28 bestanden |
| Codeprüfung (ruff) | lokal | ohne Befund |

Übersprungene Tests gehören überwiegend zur jeweils anderen Datenbank; in den beiden Suchdateien wurde keiner übersprungen.

## Prüfpunkte

### 1. Berechtigungsschutz: manipulierte Anfragen liefern nichts Fremdes
**Methode:** Dieselbe Anfrage wird zweimal gestellt, einmal ohne und einmal mit fremden Inhalten in der Datenbank.
Beide Antwortseiten müssen Zeichen für Zeichen gleich sein (nur die zufällige Sicherheitskennung der Skripte wird
ausgenommen). Damit fallen auch indirekte Hinweise auf: Trefferzahlen, Titel, Dateinamen.

| Geprüft | Ergebnis |
|---|---|
| Austausch: 21 Anfragen, u. a. fremde `austausch_id`/`nutzer_id`, `status=gesperrt`, doppelte und ungültige Parameter, SQL-Versuche, Platzhalter `%` und `_`, Nullzeichen, überlange Eingabe | identisch |
| Themenräume: 13 Anfragen, u. a. Nummer eines verborgenen Gebiets, `sichtbar=0`, `entfernt=1`, SQL-Versuche | identisch |
| Ohne Anmeldung, als Mitglied ohne Austausch, als Admin-Rolle „Editor“ | kein Zugriff, kein Treffer |
| Eingeschleustes HTML im Suchfeld und in markierten Texten | wird als Text angezeigt |

### 2. Vertraulichkeit: Gesperrtes, Ausgeblendetes, Entferntes
| Geprüft | Ergebnis |
|---|---|
| Austausch gesperrt, beendet, eingeladen oder vorbereitet | kein Treffer, auch nicht für die eingeladene Person |
| Sperren oder Beenden während der Nutzung | Suche und Datei-Download sofort ohne Zugriff |
| Ausgeblendete Gebiete, Diskussionen und Beiträge, entfernte Beiträge, jeweils samt Dateinamen | kein Treffer |
| Vertrauliche Nachrichten aus dem Austausch | erscheinen nie in der Themenraum-Suche, auch nicht die eigenen |

Der Superadmin findet unter `/admin/austausch` gewollt alle Austausche, auch gesperrte und beendete.

### 3. Schlagwortfilter erweitert nie die Rechte
| Geprüft | Ergebnis |
|---|---|
| Treffer mit Schlagwort sind eine Teilmenge der Treffer ohne Schlagwort | ja |
| Fremde und verborgene Inhalte mit demselben Schlagwort | kein Treffer (Teil der Vergleiche oben) |
| Fremder Nachricht oder verborgener Diskussion ein Schlagwort zuordnen | abgelehnt (403/404), nichts geändert |
| Ohne berechtigten Bereich suchen | nie ein Treffer |

Gemeinsam sichtbar sind nur die Bezeichnungen der Projekte und Themen, nicht die Zuordnungen.

## Gegenprobe: Schlagen die Tests wirklich an?
Der Schutz wurde an sieben Stellen einzeln absichtlich ausgebaut und danach wiederhergestellt (per Prüfsumme bestätigt).

| Ausgebaut | Fehlgeschlagene Schutztests |
|---|---|
| Austausch: Bindung an die Person | 21 von 43 |
| Austausch: nur Status „aktiv“ | 20 von 43 |
| Themenräume: Diskussion sichtbar | 10 von 43 |
| Themenräume: Gebiet sichtbar | 8 von 43 |
| Themenräume: Beitrag sichtbar | 6 von 43 |
| Themenräume: Beitrag nicht entfernt | 6 von 43 |
| Suche lädt Nachrichten aller Bereiche | 0 von 43 |

Im letzten Fall bleibt die Ausgabe trotzdem richtig: Die Suche ordnet Treffer danach noch einmal nur den berechtigten
Bereichen zu. Es gibt hier also zwei Schutzstufen. Der Ausfall allein der ersten würde von den Tests nicht gemeldet,
hätte aber auch keine Wirkung nach außen.

## Datenschutz
- Suchbegriffe stehen in der aufgerufenen Adresse (GET) und damit laut Datenschutzerklärung (Abschnitt 2) 14 Tage in
  den Server-Logs, zusammen mit der IP-Adresse. In der Datenbank speichert die Suche sie nicht.
- **Offen, Entscheidung Robby:** datenschutzrechtliche Bewertung dieses Punkts. Die Abschnitte 9 und 10 nennen die
  Zuordnung zu Projekten/Themen noch nicht.

## Nicht Teil dieser Prüfung
- GitHub-Prüfung (CI), Staging und Prod: erst nach dem Push bzw. Deploy möglich.
- Antwortzeit auf dem Produktivserver: nicht gemessen. Messwerte vom Entwicklungs-PC und die Entscheidung zur späteren
  Optimierung (Trigramm-Index statt Volltextsuche) stehen in `docs/claude/austausch.md`.
- Keine externe Sicherheitsprüfung.

## Wiederholen
```
venv/Scripts/python.exe -m pytest -q -p no:warnings tests/test_suche.py tests/test_suche_schutz.py
```
