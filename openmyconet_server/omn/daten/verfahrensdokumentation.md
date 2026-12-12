# Verfahrensdokumentation Finanzverwaltung

Stand 12.12.2026 · Version 1.3 · gilt für die Finanzverwaltung unter /admin/buchhaltung (Stufen A bis B4)

## 1. Zweck und Rechtsträger

Die Finanzverwaltung hält fest, woher die Mittel von OpenMycoNet kommen und wofür sie verwendet werden. Sie ist die
interne Projektbuchhaltung; sie ersetzt keine steuerliche Beratung.

- **Rechtsträger:** „Robert Jank – Projekt OpenMycoNet (privat)“. Ein späterer zweiter Rechtsträger (z. B. eine gUG)
  bekommt eigene Konten, einen eigenen Nummernkreis und eine eigene Übersicht; Buchungen werden nie gemischt.
- **Konten:** Bank, PayPal, Bargeld (Projektkonten) und „Privat“ (eigene Tasche, kein Projektkonto).
- **Beträge** werden in Cent als ganze Zahl gespeichert, immer positiv; die Wirkung ergibt sich aus dem Vorgang.
- **Zahlungen und Rechnungen an Sporists bleiben produktiv abgeschaltet** (Schalter „zahlungen_freigegeben“), bis die
  steuerliche Frage geklärt ist. Nur Robby schaltet, mit dokumentierter Grundlage im Audit-Log.
- **Abgrenzung zur Eigenleistung:** Unbezahlte Arbeitszeit wird in einer getrennten Dokumentation mit eigenen Ketten
  geführt. Sie ist kein Geldfluss, keine Forderung und nie Teil der Finanzsummen. Ihr kalkulatorischer Wert wird nicht
  veröffentlicht (Schalter gesperrt).

## 2. Wer bucht, wann und womit

- Gebucht wird ausschließlich von Robby im Admin-Bereich (Rolle Superadmin). Andere Rollen sehen die Finanzen nicht.
- Erfasst wird zeitnah nach dem Geldfluss; Entwürfe älter als 10 Tage mahnt die Übersicht an. Ältere Belege ab
  Projektbeginn werden über die Sammelerfassung nachgetragen und tragen sichtbar „nachträglich erfasst“, wenn die
  Erfassung mehr als 30 Tage nach der Zahlung lag.
- Werkzeug: die Web-Anwendung von OpenMycoNet (Flask, PostgreSQL 18 auf dem eigenen Server). Jede Änderung steht mit
  Zeit und Person im Audit-Log.
- **Drei Datumsangaben je Buchung:** Belegdatum (auf der Rechnung), Zahlungsdatum (Geld geflossen; bestimmt Jahr und
  Nummer) und Erfassungszeitpunkt (automatisch). Bei Korrekturen nach einem Jahresabschluss kommen das tatsächliche
  Zahlungsdatum und das Ursprungsjahr als eigene Felder hinzu (Abschnitt 5).

## 3. Vorgänge und Kategorien

| Vorgang | Wirkung | zählt als |
|---|---|---|
| Geld eingenommen | + Projektkonto | Projektmittel (Sporist, Zuwendung, Fördermittel, Sonstiges) |
| Ausgabe vom Projektkonto | − Projektkonto | Projektausgabe |
| Privat bezahlt | Konto „Privat“ | Projektausgabe; Erstattung offen oder private Geldleistung |
| Private Einlage | Privat → Projektkonto | private Geldleistung |
| Erstattung an mich | Projektkonto → Privat | schließt offene Auslagen, keine neue Ausgabe |
| Umbuchung | zwischen Projektkonten | nur Verschiebung |
| Rückerstattung | Bezug auf die Ursprungsbuchung | mindert Einnahme bzw. Ausgabe |

Automatisch entstehen: Sporist-Zahlung, PayPal-Gebühr (eigene Ausgabe, die Einnahme bleibt brutto), PayPal-
Rückerstattung bzw. -Rückbuchung, Storno, ungeklärter Eingang und Klärung.

Kategorien (Einnahmen mit Finanzierungsart, Ausgaben) sind **versioniert**: Ändert sich Name, Finanzierungsart,
„zählt zum Umsatz“ oder die EÜR-Zeile, entsteht eine neue Version. Jede festgeschriebene Buchung verweist auf die
Version, die beim Festschreiben galt; Vergangenes ändert sich dadurch nie. Eine Neuzuordnung alter Buchungen geht nur
über eine Korrektur.

## 4. Belegablage und Aufbewahrung

- Belege (PDF, JPG, PNG, WebP, HEIC, höchstens 20 MB) werden **unverändert** gespeichert, Dateiname = SHA-256 des
  Inhalts, Ordner instance/belege/<Rechtsträger>/<Jahr>/, schreibgeschützt. Für Bilder entsteht zusätzlich eine
  verkleinerte Vorschau; das Original bleibt daneben.
- Der Dateityp wird am Dateikopf geprüft, nicht an der Endung. Abruf nur über den Admin, nie öffentlich.
- Belege dürfen an festgeschriebene Buchungen **nachgereicht**, aber nicht entfernt werden.
- Kontoauszüge gehören zum Kontenabgleich (Abschnitt 7), nicht zu einer Buchung.
- **Aufbewahrung** je Belegart einstellbar (Start: 10 Jahre ab Ende des Belegjahres). Es wird **nie automatisch
  gelöscht**: abgelaufene Belege erscheinen in einer Liste; Löschen nur per Knopf mit Rückfrage und Audit-Log. Die
  Zeile bleibt mit dem Vermerk „nach Fristablauf gelöscht am …“.

## 5. Festschreibung, Korrektur und Jahresabschluss

- **Entwurf:** frei änderbar, ohne Nummer, zählt nirgends verbindlich mit (nur als Hinweis).
- **Festschreiben:** fortlaufende Nummer B-JJJJ-NNNN je Rechtsträger und Jahr des Zahlungsdatums, lückenlos. Ab dann
  unveränderbar, dreifach gesichert: die Oberfläche bietet kein Bearbeiten, ein Datenbank-Trigger lehnt Ändern und
  Löschen ab, und jede Buchung trägt eine Prüfsumme über ihren Inhalt und die Prüfsumme der vorigen (Buchungskette).
- **Korrektur:** Storno (hebt die alte Buchung auf, eigene Nummer) und berichtigte Buchung werden **gemeinsam**
  festgeschrieben, mit Pflicht-Grund; alle verweisen aufeinander. Eine durch einen Kontoauszug bestätigte Zahlung wird
  nur saldoneutral berichtigt; echtes Rückgeld ist eine eigene Rückerstattung mit echtem Datum.
- **Jahresabschluss:** erst möglich, wenn das Jahr vorbei ist, alle Vorjahre abgeschlossen sind, kein Entwurf mit
  Zahlungsdatum im Jahr offen ist, die Prüfung keinen Fehler zeigt, jedes Projektkonto zum 31.12. durch einen gültigen
  Abgleich bestätigt ist und keine Zahlung hängt (ungeklärte Eingänge, Fremdwährung ohne EUR-Betrag, unverarbeitete
  Eingänge, offene Rechnungen, offene Berichtigung). Bestätigt wird durch Eintippen der Jahreszahl.
- Der Abschluss **friert ein**: Gegenüberstellung, Kontostände, Bestände, Kategorien, Bereiche, Monatsverlauf und die
  damals gültigen Namen, mit Prüfsumme; ein Trigger verhindert Ändern und Löschen. Kein Zurücknehmen.
- **Übertrag:** der gespeicherte Geldbestand zum 31.12. ist der Mittelübertrag ins Folgejahr (kein Buchungssatz);
  offene Auslagen und ungeklärte Eingänge laufen als Anfangsbestand weiter.
- **Nach dem Abschluss:** keine Buchung mehr mit Zahlungsdatum im abgeschlossenen Jahr. Korrekturen und verspätete
  Eingänge werden im laufenden Jahr gebucht; das **Buchungsdatum** ist dann das Korrekturdatum, das **tatsächliche
  Zahlungsdatum** und das **Ursprungsjahr** bleiben als eigene Felder erhalten (beide in der Prüfsumme).
- **Offene steuerliche Frage:** Wie solche Korrekturen steuerlich einem Jahr zuzuordnen sind, ist nicht geklärt
  (Frage für die steuerliche Beratung). Die Buchhaltung dokumentiert die Daten und legt keine Zuordnung fest.

## 6. Automatik (PayPal, Sporist) und Doppelschutz

- Jede PayPal-Meldung wird **zuerst roh gespeichert** und erst danach verarbeitet; scheitert die Verarbeitung, holt
  der tägliche Lauf sie nach. Echtheit: Rückfrage bei PayPal (nur „VERIFIED“) und Prüfung des Empfängerkontos.
- Passt eine Zahlung zu einem Sporist-Eintrag (Token, Status, Betrag, Freigabe, Platz und Umsatzgrenze), entstehen
  Platz, Sporist-Zahlung, Einnahme und Gebühr in einer Transaktion. Sonst wird der Betrag als **ungeklärter Eingang**
  auf dem echten Konto gebucht: er zählt weder als Projektmittel noch als Umsatz, bis er zugeordnet oder
  zurückgezahlt ist.
- **Doppelschutz:** jede automatische Buchung trägt Quelle und Bezug (z. B. paypal-gebuehr:TXN) mit eindeutigem
  Schlüssel in der Datenbank. Wiederholte Meldungen werden still übergangen; die Verarbeitung ist beliebig oft
  wiederholbar.
- Rechnung und Mails sind eigene, wiederholbare Schritte. Eine vergebene Rechnungsnummer wird nie neu vergeben.

## 7. Prüfungen

- **Kontenabgleich:** Stichtag und Stand laut Auszug (Bank, PayPal: Auszug Pflicht) bzw. gezählter Kassenstand
  (Bargeld). Abweichungen werden gespeichert, nicht abgewiesen. Ein Abgleich bestätigt genau die Buchungen, die beim
  Speichern festgeschrieben waren; kommt später eine Bewegung bis zum Stichtag hinzu, gilt er nicht mehr. Ein
  nachweislich falscher Abgleich wird mit Begründung **für ungültig erklärt**; Abgleich und Ungültigerklärung bleiben
  beide unverändert erhalten und erscheinen in Übersicht und Exporten. Empfehlung monatlich; nach 45 Tagen erscheint
  ein Hinweis.
- **Prüfseite und täglicher Lauf** (Ergebnis in der Server-Ampel): Buchungskette, lückenlose Buchungs- und
  Rechnungsnummern, Prüfsummen aller Belegdateien, Schutz-Trigger vorhanden, Gegenüberstellung stimmt mit den
  Kontoständen überein, kein Bargeld unter 0, jede Sporist-Zahlung genau eine Einnahme, Jahresabschlüsse unverändert
  und von den Buchungen bestätigt. Dazu die Vollständigkeit (fehlende Belege, unbezahlte Entwürfe, ungeklärte
  Eingänge, Nacharbeit).
- **Kettenanker:** täglich wird der letzte Prüfsummenwert der Kette gespeichert und wöchentlich per Mail an Robby
  geschickt (Zeitstempel außerhalb des Servers). Weicht die Kette davon ab, meldet die Prüfung „rot“.
- **Veröffentlichungsstände** (Abschnitt 11) haben eine eigene Prüfsummen-Kette und eigene Anker. Der tägliche Lauf
  prüft Kette und Dateien und rechnet jeden Finanz-Stand aus den damals enthaltenen Buchungen exakt nach.

## 8. Datensicherung und Wiederherstellung

- **Sicherung:** täglich verschlüsselt und dedupliziert auf eine Hetzner Storage Box (BorgBackup): Datenbank-Dump,
  instance/ mit allen Belegen, Konfiguration. Aufbewahrung 14 tägliche, 8 wöchentliche, 12 monatliche Stände;
  zusätzlich tägliche Snapshots der Box. Passphrase und Schlüssel liegen zusätzlich offline bei Robby.
- **Kennzahl-Datei:** jede Sicherung schreibt vor dem Datenbank-Dump eine Datei mit Zeitpunkt, je Rechtsträger Anzahl
  und Summe der Buchungen, letzter Nummer, Kettenende, Jahresabschlüssen mit Prüfsumme, Kontenabgleichen und den
  Prüfsummen aller Belege, dazu dem zuletzt per Mail versandten Kettenanker.
- **Einheitlicher Sicherungsstand:** Reihenfolge Kennzahl-Datei (ein Datenbank-Schnappschuss) → Datenbank-Dump (ein
  Schnappschuss) → Dateien. Läuft während der Sicherung eine Buchung, ist sie höchstens im neueren Dump zusätzlich
  enthalten; der Test prüft die gesicherte Kette bis zum Stand der Kennzahl-Datei exakt und den Rest über die Kette.
  Belegdateien werden vor ihrer Datenbankzeile abgelegt, Kettennummern unter Sperre vergeben. Einzige zulässige Lücke:
  ein Beleg, dessen Aufbewahrungsfrist abgelaufen ist und der genau zwischen Dump und Dateisicherung gelöscht wird
  (wird als Hinweis gemeldet, nicht als Fehler).
- **Wiederherstellungstest** (wöchentlich, dienstags, automatisch; Skript tools/buchhaltung_wiederherstellen_pruefen.py):
  das neueste Archiv wird in ein Temp-Verzeichnis entpackt und in eine Wegwerf-Datenbank geladen. Geprüft wird darauf:
  Buchungskette und Nummern, Kettenanker, Jahresabschlüsse, jede Belegdatei gegen ihre Prüfsumme und der Bestand gegen
  die **Kennzahl-Datei der Sicherung** (nicht gegen den Live-Stand, der inzwischen weiter sein kann) sowie gegen den
  zuletzt per Mail versandten Kettenanker. Ein Fehler löst eine Alarm-Mail aus und färbt die Server-Ampel rot.
  Solange noch kein Test gelaufen ist, zeigt die Server-Ampel gelb „Erstprüfung ausstehend“.
  Der Test umfasst auch Eigenleistung und Veröffentlichungsstände samt ihren Dateien.
- **Erste Durchführung von Hand:** 06.12.2026, Archiv omn-2026-12-06_0320 (erste Sicherung mit Kennzahl-Datei):
  borg check, Rückspielen in eine Wegwerf-Datenbank, 116 Tabellen, 71 Uploads, 20 Medien, Schritt 5
  Finanzverwaltung ohne Fehler; Server-Ampel danach grün. Die Finanzverwaltung war zu diesem Zeitpunkt noch leer
  (kein Rechtsträger, keine Buchungen, keine Belege); geprüft ist damit der vollständige Ablauf. Nach Robbys
  Entscheidung vom 05.12.2026 gilt die Wiederherstellung damit als betrieblich abgenommen; ab den ersten Buchungen
  prüft der wöchentliche Test sie automatisch mit.

## 9. Zugriffsschutz

- Zugang nur für die Rolle Superadmin; die Zwei-Faktor-Anmeldung ist für den Superadmin Pflicht.
- Zusätzlich ist der gesamte Admin-Bereich (/admin, also auch die Finanzverwaltung) nur mit einem Client-Zertifikat
  erreichbar, das auf Robbys PC liegt (nginx prüft es gegen eine eigene Zertifizierungsstelle; ohne Zertifikat:
  Ablehnung). Der Schlüssel der Zertifizierungsstelle liegt nur am PC, nicht auf dem Server.
- Jede ändernde Aktion ist per CSRF-Token geschützt und steht im Audit-Log (wer, wann, was), ebenso jeder Export.
- Anmeldungen werden protokolliert; bei Anmeldung von einer neuen IP oder bei einer IP-Sperre geht eine Alarm-Mail
  an Robby. Vor dem Server begrenzen nginx und fail2ban wiederholte Anmeldeversuche.
- Belege, interne Exporte und Berichte sind nur im Admin abrufbar und werden nie öffentlich ausgeliefert. Die
  Transparenzseite liest ausschließlich freigegebene Stände (Abschnitt 11), nie Buchungen oder Belege.

## 10. Exporte

Je Jahr im Admin unter „Jahresübersicht → Exporte“: Buchungen, Belege, Kontenabgleiche und Jahresübersicht als CSV,
ein interner PDF-Bericht „Mittelverwendung“ mit Einzelposten und ein ZIP-Paket (alle CSV, alle Belegdateien,
Bericht, diese Dokumentation, Prüfsummenliste).

- Für ein **abgeschlossenes Jahr** entstehen alle Exporte aus dem eingefrorenen Abschluss (Zahlen und damalige
  Namen), nie aus heutigen Buchungen oder Namen neu gerechnet. Spätere Korrekturen zu diesem Jahr stehen getrennt und
  ausdrücklich als „nach dem Abschluss gebucht“ gekennzeichnet.
- Ein noch offenes Jahr wird als **vorläufig** mit Standdatum exportiert.
- Buchungsdatum, tatsächliches Zahlungsdatum und Ursprungsjahr stehen in eigenen Spalten; die steuerliche
  Jahreszuordnung bleibt offen.
- CSV: Semikolon, UTF-8, deutsche Dezimalzahlen. Textfelder, die mit = + - @ beginnen, bekommen ein ' vorangestellt
  (keine Formeln beim Öffnen); Beträge, Daten und Nummern bleiben unverändert, auch negative Zahlen.

## 11. Veröffentlichung

- **Schalter:** Die Seite „Finanzen & Transparenz“ ist gebaut, aber ausgeschaltet („transparenz_sichtbar“). Sie wird
  erst nach der rechtlichen Klärung und Aktualisierung der Datenschutzerklärung eingeschaltet, nur von Robby, mit
  dokumentierter Grundlage und mindestens einem gültigen Stand. Ausgeschaltet antworten alle Adressen mit „nicht gefunden“.
- **Ablauf:** Vorschau, Prüfung, ausdrückliche Freigabe. Finanzen und Eigenleistung werden getrennt freigegeben. Die
  Vorschau ist Byte für Byte das, was später ausgeliefert wird (Seite, PDF und JSON in fünf Sprachen). Haben sich die
  Daten seit der Vorschau geändert oder ist sie von einem anderen Tag, wird die Freigabe abgelehnt. Der Stichtag liegt
  nie nach dem Freigabedatum.
- **Veröffentlichungsstand:** nummeriert je Jahr, unveränderbar (Datenbank-Trigger, Prüfsummen-Kette). Neue Zahlen
  erscheinen nur mit einem neuen Stand. Nicht abgeschlossene Jahre heißen „vorläufig“.
- **Schutz vor Rückrechnung:** Gezeigt werden nur Summen in vollen Euro. Vor jeder Freigabe wird gerechnet, ob sich aus
  diesem Stand zusammen mit allen früheren eine einzelne Zahlung oder ein einzelner Unterstützer bestimmen lässt. Solche
  Zeilen werden zusammengefasst oder weggelassen, sonst wird der Stand zurückgestellt. Eine Bestätigung kann das nicht
  übergehen.
- **Hinweistexte** zu einem Stand werden in allen fünf Sprachen auf Beträge, Stundenzahlen und bekannte Namen geprüft,
  der deutsche Text schon vor der Übermittlung an die Übersetzung.
- **Rückzug:** protokolliert, mit Pflichtgrund und endgültig. Öffentlich bleiben nur Standnummer und Datum; ein älterer
  Stand rückt nicht nach. Wird ein veröffentlichtes Ergebnis der Eigenleistung nachträglich vertraulich, sperrt das
  System den Stand selbst. Eine Wiederfreigabe ist ein eigener Vorgang mit Pflichtgrund.
- **Unterstützungsbalken:** nur im Admin sichtbar. Quelle ist ein Betrag von Hand oder die freigegebene Zeile
  „Freiwillige Zuwendungen“ des neuesten Stands im gewählten Kalenderjahr, nie ein Live-Wert. Ob der Stand geeignet ist,
  bestimmen die Kategorie-Versionen seiner eigenen Buchungen; spätere Änderungen an Kategorien wirken nicht zurück. Ist
  kein geeigneter Stand da, zeigt der Balken keinen Wert. Die öffentliche Schnittstelle gibt nie einen Betrag aus.

## 12. Bekannte Grenzen

- Der Schutz gilt für die Kombination der von OpenMycoNet veröffentlichten Zahlen. Wer Zusatzwissen hat, etwa die eigene
  Zuwendung, weiß mehr. Es gibt deshalb kein absolutes Anonymitätsversprechen.
- Es gibt keine uneingeschränkte Zusicherung dauerhafter Speicherung oder Abrufbarkeit. Kopien, die jemand vor einem
  Rückzug geladen hat, lassen sich nicht zurückholen.
- Die Hinweisprüfung erkennt Namen aus dem System, Beträge und Stundenzahlen, aber nicht jede Schreibweise oder
  Umschreibung. Die Durchsicht durch Robby bleibt nötig.
- Festgeschriebene Einträge sind unlöschbar. Wie sich damit Löschansprüche externer Mitwirkender erfüllen lassen, ist
  offen; bis dahin werden keine externen Personen erfasst.
- Vor einer Freigabe des kalkulatorischen Werts der Eigenleistung ist zu klären, ob Finanzen und Eigenleistung gemeinsam
  auf Rückrechnung geprüft werden müssen.
- Die steuerlichen Fragen (Abschnitte 1 und 5) sind offen. Diese Dokumentation ersetzt keine steuerliche oder rechtliche
  Beratung.

## 13. Änderungshistorie

Stand der Software: Alle vereinbarten Stufen der Finanzverwaltung (A bis B4) und der Eigenleistungsdokumentation (EL1 bis
EL4) sind umgesetzt. Commits, Migrationen und Deploymenttermine je Stufe stehen in der technischen Dokumentation
(docs/claude/buchhaltung.md, „Versions- und Deploymentstand“).

| Datum | Version | Änderung |
|---|---|---|
| 05.12.2026 | 1 | Erste Fassung mit Stufe B3b (Exporte, Wiederherstellungstest) |
| 05.12.2026 | 1.1 | Auflagen zur Freigabe: einheitlicher Sicherungsstand, Ampel „Erstprüfung ausstehend“, Client-Zertifikat, Zahlen im CSV |
| 06.12.2026 | 1.2 | Erster Wiederherstellungstest aus der Produktion (omn-2026-12-06_0320) ohne Fehler, Stand ohne Finanzdaten; betriebliche Abnahme |
| 12.12.2026 | 1.3 | Stufe B4: Veröffentlichung, Unterstützungsbalken und bekannte Grenzen (Abschnitte 11 und 12), Abgrenzung zur Eigenleistung, Prüfungen und Wiederherstellung ergänzt; einheitlich „private Geldleistung“ für Einlagen und privat bezahlte, nicht erstattete Ausgaben (Abschnitt 3, Masken, Berichte, Exporte) |
