from datetime import datetime, timezone

from omn.zeit import utcnow
from omn.extensions import db

# --- Bestehende Modelle ---

class Nutzer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    sprache = db.Column(db.String(10), default='de')
    land = db.Column(db.String(100), default='')
    gruppe = db.Column(db.String(50), default='allgemein')
    bestaetigt = db.Column(db.Boolean, default=False)
    token = db.Column(db.String(100), unique=True)
    ip = db.Column(db.String(45), nullable=True)
    registriert_am = db.Column(db.DateTime, default=utcnow)
    knoten = db.relationship('Knoten', backref='nutzer', lazy=True)

    # Fachrolle: reine Klassifizierung fuer spaetere Forum-Badges (Wissenschaftler/
    # wiss. Mitarbeiter/Student), KEINE Berechtigungsstufe -- orthogonal zu gruppe/
    # Bewerbung.rolle, da z.B. ein Knotenbetreiber gleichzeitig Wissenschaftler sein
    # kann. Wird vom Admin nachgepflegt, kein Registrierungsformular-Feld.
    fachrolle = db.Column(db.String(30), nullable=True)  # 'wissenschaftler' | 'wiss_mitarbeiter' | 'student' | NULL

    # Community-Rollen-Namenssystem (Eigennamen, unuebersetzt). Orthogonale
    # Felder statt Rang-Spalte: Mycelist ist der implizite Basisstatus jedes
    # registrierten Nutzers (kein eigenes Feld noetig), Hyphist (Kooperations-
    # partner) und Sporist (Foerderer) sind unabhaengig voneinander -- man kann
    # beides gleichzeitig sein. Gesetzt/entfernt ueber roles.py, siehe dort.
    # Hyphist faellt bei Inaktivitaet einer noch nicht freigegebenen Kooperations-
    # anfrage automatisch zurueck (foerderer_verfall_pruefen.py), Sporist nicht (echte
    # Zahlung).
    ist_hyphist = db.Column(db.Boolean, nullable=False, default=False)
    ist_sporist = db.Column(db.Boolean, nullable=False, default=False)

    # Magic-Link-Login: eigener Token getrennt vom Double-Opt-in-Token oben.
    # Jede neue Anfrage ueberschreibt den vorherigen Token (macht alte Links
    # automatisch ungueltig); Ablauf + Einmalgebrauch werden in dashboard.py geprueft.
    login_token = db.Column(db.String(100), unique=True, nullable=True)
    login_token_angefordert_am = db.Column(db.DateTime, nullable=True)

    # Keine Rund-Mails. Neue Nutzer bekommen es in register_nutzer_core gesetzt,
    # wenn sie das Newsletter-Haekchen NICHT gesetzt haben (Einwilligung, 28.09.2026;
    # der Model-Default False gilt nur fuer direkt angelegte Zeilen, z.B. Tests).
    # Abmeldung ueber den tokengesicherten
    # /abmelden/<token>-Link (token = Double-Opt-in-Token oben), der in jeder
    # Rundmail steht (Newsletter + News-Benachrichtigung). Transaktionale Mails
    # (Doppel-Opt-in-Bestaetigung, Magic-Link-Login) ignorieren das Flag.
    keine_mails = db.Column(db.Boolean, nullable=False, default=False)
    # Nachweis der Einwilligung in Rund-Mails (naiv-UTC): Haekchen bei der
    # Registrierung oder Klick auf den Einwilligungslink /newsletter/einwilligen/<token>.
    # NULL = keine dokumentierte Einwilligung.
    newsletter_einwilligung_am = db.Column(db.DateTime, nullable=True)
    # Wann zuletzt ein Einwilligungslink verschickt wurde (Sperre gegen Mail-Flut).
    einwilligung_angefragt_am = db.Column(db.DateTime, nullable=True)

class Knoten(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    knoten_id = db.Column(db.String(50), unique=True, nullable=False)
    nutzer_id = db.Column(db.Integer, db.ForeignKey('nutzer.id'), nullable=False, index=True)
    lat_grob = db.Column(db.Float)
    lon_grob = db.Column(db.Float)
    substrat = db.Column(db.String(100), default='')
    aktiv = db.Column(db.Boolean, default=True)
    erstellt_am = db.Column(db.DateTime, default=utcnow)
    # Geheimschluessel, mit dem sich das Geraet bei /api/v1/messung ausweist
    # (Header X-Api-Key). Wird beim Anlegen erzeugt, kann im Admin neu generiert
    # werden (bei Leak). nullable fuer Alt-Zeilen; migrate_add_columns.py fuellt sie.
    api_key = db.Column(db.String(64), unique=True, index=True, nullable=True)
    # Prototyp-/Testknoten des alten Messwegs (/api/v1/messung). Seit 29.09.2026 sind
    # alle Zeilen dieser Tabelle so gekennzeichnet (Migration 2b6f1c9e7a30): das echte
    # Messnetz laeuft ueber den BioComm-Dateneingang (Schema live). Prototypen zaehlen
    # nirgends als "aktiver Knoten" (api_status, Startseite).
    prototyp = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    messungen = db.relationship('Messung', backref='knoten', lazy=True)

class Bewerbung(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    email = db.Column(db.String(150), nullable=False)
    rolle = db.Column(db.String(50))
    profession = db.Column(db.String(200))
    substrat = db.Column(db.String(200))
    adresse = db.Column(db.String(300))
    lat = db.Column(db.Float, nullable=True)
    lon = db.Column(db.Float, nullable=True)
    motivation = db.Column(db.Text)
    sprache = db.Column(db.String(10), default='de')
    status = db.Column(db.String(20), default='neu', index=True)  # neu | in_pruefung | angenommen | abgelehnt | warteliste
    nutzer_id = db.Column(db.Integer, db.ForeignKey('nutzer.id'), nullable=True, index=True)
    nutzer = db.relationship('Nutzer')
    ip = db.Column(db.String(45), nullable=True)
    erstellt_am = db.Column(db.DateTime, default=utcnow)
    # Zeitpunkt der letzten Statusaenderung im Admin (naiv-UTC); ab hier laeuft die
    # Loeschfrist abgelehnter Bewerbungen (omn/aufbewahrung.py). NULL bei Alt-Zeilen.
    status_geaendert_am = db.Column(db.DateTime, nullable=True)


class Kontaktanfrage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    email = db.Column(db.String(150), nullable=False)
    telefon = db.Column(db.String(30))
    anliegen = db.Column(db.String(50), nullable=False)
    nachricht = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), default='neu', index=True)  # neu | bearbeitet | erledigt
    ip = db.Column(db.String(45), nullable=True)
    erstellt_am = db.Column(db.DateTime, default=utcnow)
    # Antworten aus /admin/kontakt; werden mit der Anfrage geloescht (ORM-Cascade
    # beim Loeschen im Admin, DB-FK ON DELETE CASCADE, Loeschfrist in omn/aufbewahrung.py)
    antworten = db.relationship('KontaktAntwort', backref='anfrage', lazy=True,
                                cascade='all, delete-orphan', order_by='KontaktAntwort.gesendet_am')


def _jetzt_utc():
    return datetime.now(timezone.utc)


class KontaktAntwort(db.Model):
    """Antwort auf eine Kontaktanfrage, verschickt aus /admin/kontakt (seit 23.11.2026).
    Neue Tabelle -> gesendet_am als timestamptz, tz-aware (Regel 23.09.2026); nie mit
    Kontaktanfrage.erstellt_am (naiv-UTC) direkt vergleichen. Loeschfrist: zusammen
    mit der Anfrage 6 Monate nach deren Eingang (Datenschutzerklaerung 'kontaktformular')."""
    __tablename__ = 'kontakt_antwort'
    id = db.Column(db.Integer, primary_key=True)
    anfrage_id = db.Column(db.Integer, db.ForeignKey('kontaktanfrage.id', ondelete='CASCADE'),
                           nullable=False, index=True)
    gesendet_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc)
    an = db.Column(db.String(150), nullable=False)
    betreff = db.Column(db.String(200), nullable=False)
    text = db.Column(db.Text, nullable=False)
    gesendet_von = db.Column(db.String(80), nullable=False, default='')


class Messung(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    knoten_id = db.Column(db.Integer, db.ForeignKey('knoten.id'), nullable=False)
    zeitstempel = db.Column(db.DateTime, default=utcnow)
    kanal = db.Column(db.Integer)
    wert_uv = db.Column(db.Float)
    # Umgebungsdaten (optional)
    boden_temp = db.Column(db.Float, nullable=True)      # °C
    boden_feuchte = db.Column(db.Float, nullable=True)   # %
    luft_temp = db.Column(db.Float, nullable=True)       # °C
    luft_feuchte = db.Column(db.Float, nullable=True)    # %
    licht = db.Column(db.Float, nullable=True)           # Lux optional

    # Zeitreihen-Tabelle: waechst mit jedem Knoten-Upload. Die typische Abfrage
    # ist "Messungen eines Knotens, nach Zeit sortiert" -- dafuer ein
    # zusammengesetzter Index (knoten_id, zeitstempel).
    __table_args__ = (db.Index('ix_messung_knoten_zeit', 'knoten_id', 'zeitstempel'),)

class News(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    titel = db.Column(db.String(200), nullable=False)
    untertitel = db.Column(db.String(300), nullable=True)
    inhalt = db.Column(db.Text, nullable=False)
    tags = db.Column(db.String(255), nullable=True)
    slug = db.Column(db.String(250), unique=True, nullable=True)
    sprache = db.Column(db.String(10), default='de')
    bild_dateiname = db.Column(db.String(255), nullable=True)
    veroeffentlicht = db.Column(db.DateTime, default=utcnow, index=True)
    # Verknuepft die 5 Sprachversionen EINER Story (gemeinsame UUID-Hex-String,
    # von news_admin() bei jedem neuen Artikel frisch vergeben). Alte, vor
    # dieser Funktion angelegte Zeilen bleiben NULL/ungruppiert -- harmlos,
    # der Admin sieht dort nur keine "andere Sprachen"-Vorschlaege. Siehe
    # omn/admin/news.py::news_uebersetzen.
    uebersetzung_gruppe = db.Column(db.String(36), nullable=True, index=True)
    # Manuelle Sortierung (hoeher = weiter oben), UNABHAENGIG von
    # `veroeffentlicht` -- absichtlich getrennt, damit Umsortieren nicht das
    # angezeigte Veroeffentlichungsdatum verfaelscht. Neue Artikel bekommen
    # max(reihenfolge)+1 (landen oben, wie zuvor per Datum). ▲/▼ in
    # news_admin.html vertauscht den Wert mit dem jeweiligen Nachbarn. Siehe
    # omn/admin/news.py::news_verschieben.
    reihenfolge = db.Column(db.Integer, nullable=True, index=True)

# --- Neue Modelle ---

class AdminUser(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='editor')  # 'superadmin' | 'editor'
    erstellt_am = db.Column(db.DateTime, default=utcnow)
    # Zwei-Faktor (TOTP, RFC 6238). totp_secret ist der Base32-Seed (leer = nie
    # eingerichtet), totp_aktiviert wird erst nach dem ersten bestaetigten Code
    # gesetzt. totp_recovery: JSON-Liste von Passwort-Hashes der Einmal-Codes
    # (fuer den Fall eines verlorenen Authenticators).
    totp_secret = db.Column(db.String(32))
    totp_aktiviert = db.Column(db.Boolean, default=False)
    totp_recovery = db.Column(db.Text)

class ChatLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.Text, nullable=False)
    answer = db.Column(db.Text, nullable=False)
    lang = db.Column(db.String(10), default='de')
    chunks_used = db.Column(db.Text, default='')
    erstellt_am = db.Column(db.DateTime, default=utcnow, index=True)

class Spende(db.Model):
    """Unterstuetzungsbalken, nur im Admin (omn/balken.py). `sichtbar` ist seit B4c (12.12.2026) ohne Wirkung:
    /api/v1/spenden ist abgeschaltet (P10)."""
    id = db.Column(db.Integer, primary_key=True)
    ziel_betrag = db.Column(db.Float, default=0)
    aktueller_betrag = db.Column(db.Float, default=0)
    sichtbar = db.Column(db.Boolean, default=False)
    aktualisiert_am = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

class ContentBlock(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    schluessel = db.Column(db.String(100), nullable=False)
    sprache = db.Column(db.String(10), default='de')
    inhalt = db.Column(db.Text, nullable=False)
    aktualisiert_am = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (db.UniqueConstraint('schluessel', 'sprache', name='uq_contentblock_key_lang'),)

class Foerderer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), unique=True, nullable=False)
    # pending (noch keine Zahlung/Antrag unbearbeitet) | zahlung_eingegangen (PayPal-
    # Zahlung eingegangen, wartet auf inhaltliche Pruefung -- siehe foerderer.py ipn())
    # | active | expired | rejected | verfallen
    status = db.Column(db.String(20), default='pending', index=True)
    # Zeitpunkt des letzten Statuswechsels (nicht erstellt_am!) -- Basis fuer die
    # automatische Verfalls-Pruefung bei Kooperationsanfragen (2 Monate ohne
    # Aktivitaet -> status='verfallen', siehe foerderer_verfall_pruefen.py;
    # freigegebene ('active') Kooperationen verfallen nicht).
    # 'verfallen' ist nur fuer typ='kooperation' relevant; bezahlte foerderer-
    # Eintraege verfallen nicht automatisch ueber dieses Feld.
    status_geaendert_am = db.Column(db.DateTime, default=utcnow)
    firma = db.Column(db.String(120), nullable=False)
    beschreibung = db.Column(db.Text, nullable=False)
    website = db.Column(db.String(255), default='')
    kategorie = db.Column(db.String(80), default='')
    typ = db.Column(db.String(20), default='foerderer')  # foerderer (bezahlt) | kooperation (manuell, ohne Zahlung)
    gegenleistung_erwartet = db.Column(db.Text, default='')  # nur bei Kooperationsanfragen: was sich der Antragsteller von OpenMycoNet wuenscht
    ansprechpartner = db.Column(db.String(120), default='')  # Pflicht bei kooperation, optional bei foerderer
    email = db.Column(db.String(180), nullable=False)
    rechnungsanschrift = db.Column(db.Text, default='')  # Sporist: Anschrift fuer die Rechnung (Pflicht seit 02.12.2026)
    betrag = db.Column(db.Float, default=50.0)
    logo_datei = db.Column(db.String(255), default='')
    paypal_txn_id = db.Column(db.String(128), default='')
    rechnung_nr = db.Column(db.String(32), default='')
    # Eigener Schluessel nur fuer den Rechnungs-Download (seit 23.10.2026). Getrennt
    # von `token`, das als PayPal-`custom` auch bei PayPal liegt; wird zusammen mit
    # der Rechnungsnummer vergeben (IPN), Alt-Zeilen per Migration nachgezogen.
    rechnung_token = db.Column(db.String(64), unique=True, nullable=True)
    # Zeitpunkt der bestaetigten PayPal-Zahlung (IPN), naiv-UTC wie der Rest der
    # Tabelle. Seit 23.10.2026 entsteht die Rechnung erst bei der Freigabe -- das
    # Zahlungsdatum auf der Rechnung kommt deshalb von hier, nicht von "heute".
    bezahlt_am = db.Column(db.DateTime, nullable=True)
    erstellt_am = db.Column(db.DateTime, default=utcnow)
    aktiviert_am = db.Column(db.DateTime, nullable=True)
    laeuft_ab_am = db.Column(db.Date, nullable=True)
    # Eindeutige Zuordnung zum Nutzer-Account des Ansprechpartners. Wird bei der
    # Admin-Freigabe (admin.py action='activate') gesetzt, damit der Hyphist-
    # Kollaborationsbereich (kollaboration.py) nicht mehr nur ueber E-Mail-
    # Gleichheit joinen muss. NULL bei Alt-Eintraegen ohne Nutzer-Match.
    nutzer_id = db.Column(db.Integer, db.ForeignKey('nutzer.id'), nullable=True, index=True)
    # Sporist-Ablauf seit 27.11.2026 (Robby): Anfrage ohne Zahlung -> Pruefung ->
    # 'angenommen' (Mail mit Link zur Zahlungsseite) -> Zahlung -> 'active' fuer 12 Monate
    # -> Erinnerung 30 Tage vor Ablauf -> 'abgelaufen'. Zustaende fuer typ='foerderer':
    # eingereicht | angenommen | active | abgelaufen | rejected | verfallen (unbezahlt
    # nach 30 Tagen); Alt-Zustaende pending/zahlung_eingegangen bleiben gueltig.
    # Zahlungen + Rechnungen je Jahresbeitrag in sporist_zahlung (omn/sporist.py).
    angenommen_am = db.Column(db.DateTime, nullable=True)
    erinnert_am = db.Column(db.DateTime, nullable=True)
    # Schluessel der Zahlungsseite /foerderer/zahlung/<schluessel> (Annahme + Verlaengerung);
    # getrennt von `token` (liegt als PayPal-custom bei PayPal).
    zahlung_schluessel = db.Column(db.String(64), unique=True, nullable=True)
    # Nur Kooperationen (Hyphists): Einverstaendnis zur Nennung auf der Webseite.
    # Bestand per Migration True (heute Sichtbares bleibt), neue Anfragen aus dem Formular.
    oeffentlich_nennen = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    # Stufe A (03.12.2026, Spezifikation Kontrollzentrum 03_Website_Backend/Buchhaltung): Sitz des
    # Unternehmens (ISO-Code, z. B. 'DE'; leer bei Alt-Eintraegen) und Vormerkung. Status 'vorgemerkt'
    # mit Grund 'ausland' (Sitz ausserhalb DE) oder 'kontingent' (Plaetze des Jahres voll, dann
    # vorgemerkt_fuer_jahr). Frist 2 Jahre (vorgemerkt_bis), Erinnerung 30 Tage vorher mit Link
    # /foerderer/vormerkung/<vormerk_schluessel>; ohne Bestaetigung Loeschung (aufbewahrung.py).
    land = db.Column(db.String(2), nullable=True)
    vormerk_grund = db.Column(db.String(20), nullable=True)
    vorgemerkt_fuer_jahr = db.Column(db.Integer, nullable=True)
    vorgemerkt_bis = db.Column(db.Date, nullable=True)
    vormerk_erinnert_am = db.Column(db.DateTime, nullable=True)
    vormerk_schluessel = db.Column(db.String(64), unique=True, nullable=True)


def _sz_jetzt():
    return datetime.now(timezone.utc)


class SporistZahlung(db.Model):
    """Ein Jahresbeitrag eines Sporists (erste Zahlung oder Verlaengerung) mit eigener
    Rechnung. Neue Tabelle -> Zeitpunkte timestamptz + tz-aware (Regel vom 23.09.2026);
    zeitraum_von/-bis sind reine Kalenderdaten wie Foerderer.laeuft_ab_am."""
    __tablename__ = 'sporist_zahlung'
    id = db.Column(db.Integer, primary_key=True)
    foerderer_id = db.Column(db.Integer, db.ForeignKey('foerderer.id', ondelete='CASCADE'), nullable=False, index=True)
    betrag = db.Column(db.Float, nullable=False)
    art = db.Column(db.String(20), nullable=False)            # paypal | ueberweisung
    paypal_txn_id = db.Column(db.String(128), unique=True, nullable=True)
    bezahlt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    zeitraum_von = db.Column(db.Date, nullable=False)
    zeitraum_bis = db.Column(db.Date, nullable=False)
    rechnung_nr = db.Column(db.String(32), unique=True, nullable=True)
    rechnung_token = db.Column(db.String(64), unique=True, nullable=True)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)


class Einstellung(db.Model):
    """Im Admin aenderbare Einstellungen (/admin/einstellungen, omn/einstellungen.py). Wert als JSON-Text;
    fehlt eine Zeile, gilt der Startwert aus omn/einstellungen.py. Neue Tabelle -> timestamptz."""
    __tablename__ = 'einstellung'
    schluessel = db.Column(db.String(60), primary_key=True)
    wert = db.Column(db.Text, nullable=False)
    geaendert_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    geaendert_von = db.Column(db.String(80), nullable=True)


class SporistKontingent(db.Model):
    """Eine Zeile je Kalenderjahr -- dient nur als Sperre: wer einen Sporist-Platz oder Umsatz eines
    Jahres reserviert, sperrt diese Zeile in seiner Transaktion (omn/sporist.py::platz_sichern)."""
    __tablename__ = 'sporist_kontingent'
    jahr = db.Column(db.Integer, primary_key=True, autoincrement=False)


class SporistPlatz(db.Model):
    """Ein Sporist-Platz im Jahr des Laufzeitbeginns: 'reserviert' (angenommen bzw. Verlaengerung
    angekuendigt, bis reserviert_bis) oder 'belegt' (bezahlt). UNIQUE(jahr, nr) verhindert, dass zwei
    gleichzeitige Vorgaenge denselben Platz bekommen. betrag_cent + zahlungsjahr = reservierter Umsatz."""
    __tablename__ = 'sporist_platz'
    __table_args__ = (db.UniqueConstraint('jahr', 'nr', name='uq_sporist_platz_jahr_nr'),)
    id = db.Column(db.Integer, primary_key=True)
    jahr = db.Column(db.Integer, nullable=False, index=True)
    nr = db.Column(db.Integer, nullable=False)
    foerderer_id = db.Column(db.Integer, db.ForeignKey('foerderer.id', ondelete='CASCADE'), nullable=False, index=True)
    zustand = db.Column(db.String(12), nullable=False)          # reserviert | belegt
    art = db.Column(db.String(14), nullable=False)              # erstzahlung | verlaengerung
    reserviert_bis = db.Column(db.Date, nullable=True)
    zahlungsjahr = db.Column(db.Integer, nullable=False)
    betrag_cent = db.Column(db.Integer, nullable=False)
    sporist_zahlung_id = db.Column(db.Integer, db.ForeignKey('sporist_zahlung.id', ondelete='SET NULL'), nullable=True)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)


class RechnungsZaehler(db.Model):
    jahr = db.Column(db.Integer, primary_key=True)
    zaehler = db.Column(db.Integer, default=0)

class Presseeintrag(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    titel = db.Column(db.String(300), nullable=False)  # Originaltitel der Quelle, darf unveraendert uebernommen werden
    url = db.Column(db.String(500), nullable=False)
    quelle = db.Column(db.String(200), nullable=False)  # Publikation, z.B. "Spektrum der Wissenschaft"
    anreissertext = db.Column(db.Text, nullable=False)  # eigene Einordnung, kein Zitat aus dem Original
    datum = db.Column(db.Date, nullable=True)  # Veroeffentlichungsdatum des Presseartikels
    sprache = db.Column(db.String(10), default='de')
    veroeffentlicht = db.Column(db.Boolean, default=False, index=True)
    erstellt_am = db.Column(db.DateTime, default=utcnow)
    # Stufe P3: 'openmyconet' = unabhaengiger Bericht ueber das Projekt, 'thema' = Mykorrhiza allgemein. Eigene
    # Mitteilungen auf Portalen gehoeren nie hierher (PressemitteilungLink).
    bezug = db.Column(db.String(12), nullable=False, default='thema', server_default='thema')
    art = db.Column(db.String(12), nullable=False, default='artikel', server_default='artikel')  # artikel|interview|podcast|video

class Pressekandidat(db.Model):
    """Von der GDELT-Suche automatisch gefundene, noch nicht freigegebene Presse-
    Treffer -- werden NIE automatisch veroeffentlicht, sondern warten hier auf
    manuelle Sichtung im Admin (siehe presse_kandidaten in admin.py)."""
    id = db.Column(db.Integer, primary_key=True)
    titel = db.Column(db.String(300), nullable=False)
    url = db.Column(db.String(500), unique=True, nullable=False)  # dedupliziert wiederholte Cronjob-Laeufe
    quelle = db.Column(db.String(200), default='')
    datum = db.Column(db.Date, nullable=True)
    sprache = db.Column(db.String(10), default='de')
    gefunden_am = db.Column(db.DateTime, default=utcnow)
    status = db.Column(db.String(20), default='pending', index=True)  # pending | uebernommen | verworfen

class Pressemitteilung(db.Model):
    """Eigene Pressemitteilung: Klammer um ihre Sprachfassungen (Stufe P1, 13.12.2026). Bewusst getrennt von
    Presseeintrag (Berichte Dritter). Regeln in omn/presse.py."""
    __tablename__ = 'pressemitteilung'
    id = db.Column(db.Integer, primary_key=True)
    original_sprache = db.Column(db.String(2), nullable=False, default='de')
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc)
    erstellt_von = db.Column(db.String(80), nullable=True)
    fassungen = db.relationship('PressemitteilungFassung', backref='mitteilung', lazy=True,
                                cascade='all, delete-orphan')


class PressemitteilungFassung(db.Model):
    """Eine Sprachfassung mit eigenem Status. Zwei Textstaende: titel/untertitel/teaser/inhalt sind die
    ARBEITSFASSUNG (nur im Admin), oeff_* der oeffentliche Text. Nur omn/presse.py uebernimmt den einen in den
    anderen -- Speichern im Admin aendert deshalb nie etwas Oeffentliches. Oeffentliche Ausgaben lesen nur oeff_*."""
    __tablename__ = 'pressemitteilung_fassung'
    __table_args__ = (db.UniqueConstraint('mitteilung_id', 'sprache', name='uq_pressemitteilung_fassung_sprache'),)
    id = db.Column(db.Integer, primary_key=True)
    mitteilung_id = db.Column(db.Integer, db.ForeignKey('pressemitteilung.id', ondelete='CASCADE'), nullable=False)
    sprache = db.Column(db.String(2), nullable=False)
    status = db.Column(db.String(16), nullable=False, default='entwurf', index=True)  # entwurf|veroeffentlicht|archiviert
    # Adressname: entsteht bei der ersten Veroeffentlichung und bleibt danach fuer immer vergeben
    slug = db.Column(db.String(220), unique=True, nullable=True)
    titel = db.Column(db.String(200), nullable=False)
    untertitel = db.Column(db.String(300), nullable=False, default='')
    teaser = db.Column(db.String(600), nullable=False, default='')
    inhalt = db.Column(db.Text, nullable=False, default='')
    oeff_titel = db.Column(db.String(200), nullable=True)
    oeff_untertitel = db.Column(db.String(300), nullable=True)
    oeff_teaser = db.Column(db.String(600), nullable=True)
    oeff_inhalt = db.Column(db.Text, nullable=True)
    herkunft = db.Column(db.String(10), nullable=False, default='original')           # original | ki | hand
    quelle_hash = db.Column(db.String(64), nullable=True)   # Stand des Originals, zu dem die Uebersetzung gehoert
    geprueft_am = db.Column(db.DateTime(timezone=True), nullable=True)
    geprueft_von = db.Column(db.String(80), nullable=True)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc)
    bearbeitet_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc)  # Arbeitsfassung
    veroeffentlicht_am = db.Column(db.DateTime(timezone=True), nullable=True)   # erste Veroeffentlichung
    geaendert_am = db.Column(db.DateTime(timezone=True), nullable=True)         # letzte oeffentliche Aenderung
    # Pressebild, ebenfalls in zwei Staenden. Oeffentlich nur ueber presse.oeffentliches_bild() ausgeben.
    bild_id = db.Column(db.Integer, db.ForeignKey('pressebild.id', name='fk_pressemitteilung_fassung_bild',
                                                  ondelete='SET NULL'), nullable=True)
    oeff_bild_id = db.Column(db.Integer, db.ForeignKey('pressebild.id', name='fk_pressemitteilung_fassung_oeff_bild',
                                                       ondelete='SET NULL'), nullable=True)
    bild = db.relationship('Pressebild', foreign_keys=[bild_id])
    oeff_bild = db.relationship('Pressebild', foreign_keys=[oeff_bild_id])
    links = db.relationship('PressemitteilungLink', backref='fassung', lazy=True, cascade='all, delete-orphan',
                            order_by='PressemitteilungLink.id')


class Pressebild(db.Model):
    """Pressebild (Stufe P2, 13.12.2026). Bildart (wie entstanden) und Entwicklungsstand (was es zeigt) sind getrennte
    Angaben. Oeffentlich nur mit freigegeben_am; Regeln und Dateien in omn/presse_bilder.py."""
    __tablename__ = 'pressebild'
    id = db.Column(db.Integer, primary_key=True)
    ordner = db.Column(db.String(32), unique=True, nullable=False)      # Zufallsname unter instance/uploads/presse
    format = db.Column(db.String(8), nullable=False)                    # jpg | png | webp | svg
    breite = db.Column(db.Integer, nullable=False)
    hoehe = db.Column(db.Integer, nullable=False)
    groesse = db.Column(db.Integer, nullable=False)
    kategorie = db.Column(db.String(20), nullable=False, default='')
    art = db.Column(db.String(30), nullable=False, default='')
    entwicklungsstand = db.Column(db.String(20), nullable=False, default='')
    ki_werkzeug = db.Column(db.String(120), nullable=False, default='')
    urheber = db.Column(db.String(200), nullable=False, default='')
    bildnachweis = db.Column(db.String(200), nullable=False, default='')
    nutzung = db.Column(db.String(20), nullable=False, default='')
    nutzung_text = db.Column(db.String(500), nullable=False, default='')
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc)
    erstellt_von = db.Column(db.String(80), nullable=True)
    rechte_geprueft_am = db.Column(db.DateTime(timezone=True), nullable=True)
    rechte_geprueft_von = db.Column(db.String(80), nullable=True)
    freigegeben_am = db.Column(db.DateTime(timezone=True), nullable=True)
    freigegeben_von = db.Column(db.String(80), nullable=True)
    texte = db.relationship('PressebildText', backref='bild', lazy=True, cascade='all, delete-orphan')


class PressebildText(db.Model):
    """Texte eines Pressebilds je Sprache."""
    __tablename__ = 'pressebild_text'
    __table_args__ = (db.UniqueConstraint('bild_id', 'sprache', name='uq_pressebild_text_sprache'),)
    id = db.Column(db.Integer, primary_key=True)
    bild_id = db.Column(db.Integer, db.ForeignKey('pressebild.id', ondelete='CASCADE'), nullable=False)
    sprache = db.Column(db.String(2), nullable=False)
    titel = db.Column(db.String(150), nullable=False)
    beschreibung = db.Column(db.String(1000), nullable=False, default='')
    unterschrift = db.Column(db.String(400), nullable=False)
    alternativtext = db.Column(db.String(400), nullable=False)
    quelle_hash = db.Column(db.String(64), nullable=True)   # Stand der deutschen Texte, zu dem die Uebersetzung gehoert


class PressemitteilungLink(db.Model):
    """Wo dieselbe eigene Mitteilung noch steht (z. B. openPR). Nie unabhaengige Berichterstattung."""
    __tablename__ = 'pressemitteilung_link'
    id = db.Column(db.Integer, primary_key=True)
    fassung_id = db.Column(db.Integer, db.ForeignKey('pressemitteilung_fassung.id', ondelete='CASCADE'),
                           nullable=False, index=True)
    portal = db.Column(db.String(100), nullable=False)
    url = db.Column(db.String(500), nullable=False)
    datum = db.Column(db.Date, nullable=True)


class Aufgabe(db.Model):
    """Kollaborationsbereich: gemeinsame Aufgabenliste zwischen einem Partner und
    dem OpenMycoNet-Team. EIN Kontext-FK ist gesetzt -- foerderer_id fuer den
    Hyphist-Bereich (Foerderer.typ='kooperation'), knoten_id fuer den technisch
    orientierten Knotenbetreiber-Bereich. knoten_id ist in v1 noch ungenutzt,
    das Schema ist aber bereits vorbereitet. Die 'genau ein Kontext'-Invariante
    wird beim Anlegen im Code erzwungen (kollaboration.py), nicht per DB-Constraint
    (SQLite ALTER TABLE kann keine CHECKs nachtraeglich anlegen).
    Kein Admin-Freigabeschritt -- rein interner Austausch, beide Seiten duerfen
    Aufgaben anlegen und abschliessen.
    Dritter Kontext seit 25.10.2026: austausch_id fuer den fachlichen Austausch mit
    eingeladenen Fachkontakten (Modell Austausch, docs/austausch_phase1_plan.md)."""
    id = db.Column(db.Integer, primary_key=True)
    foerderer_id = db.Column(db.Integer, db.ForeignKey('foerderer.id', ondelete='CASCADE'), nullable=True, index=True)
    knoten_id = db.Column(db.Integer, db.ForeignKey('knoten.id', ondelete='CASCADE'), nullable=True, index=True)
    austausch_id = db.Column(db.Integer, db.ForeignKey('austausch.id', ondelete='CASCADE'), nullable=True, index=True)
    titel = db.Column(db.String(200), nullable=False)
    beschreibung = db.Column(db.Text, default='')
    status = db.Column(db.String(20), default='offen')  # offen | erledigt
    erstellt_von = db.Column(db.String(10), default='team')  # team | partner
    erstellt_am = db.Column(db.DateTime, default=utcnow)
    erledigt_am = db.Column(db.DateTime, nullable=True)

    foerderer = db.relationship('Foerderer', backref=db.backref('aufgaben', lazy=True, cascade='all, delete-orphan'))
    knoten = db.relationship('Knoten', backref=db.backref('aufgaben', lazy=True, cascade='all, delete-orphan'))
    austausch = db.relationship('Austausch', backref=db.backref('aufgaben', lazy=True, cascade='all, delete-orphan'))


class Kommentar(db.Model):
    """Kollaborationsbereich: Kommentar-Thread, sichtbar nur zwischen dem jeweiligen
    Partner und dem OpenMycoNet-Team. Wie Aufgabe an genau einen Kontext gehaengt.
    Optional zusaetzlich an eine Aufgabe gebunden (aufgabe_id) -- sonst allgemeiner
    Bereichs-Kommentar."""
    id = db.Column(db.Integer, primary_key=True)
    foerderer_id = db.Column(db.Integer, db.ForeignKey('foerderer.id', ondelete='CASCADE'), nullable=True, index=True)
    knoten_id = db.Column(db.Integer, db.ForeignKey('knoten.id', ondelete='CASCADE'), nullable=True, index=True)
    austausch_id = db.Column(db.Integer, db.ForeignKey('austausch.id', ondelete='CASCADE'), nullable=True, index=True)
    aufgabe_id = db.Column(db.Integer, db.ForeignKey('aufgabe.id', ondelete='CASCADE'), nullable=True, index=True)
    text = db.Column(db.Text, nullable=False)
    autor = db.Column(db.String(10), default='team')  # team | partner
    erstellt_am = db.Column(db.DateTime, default=utcnow)

    foerderer = db.relationship('Foerderer', backref=db.backref('kommentare', lazy=True, cascade='all, delete-orphan'))
    knoten = db.relationship('Knoten', backref=db.backref('kommentare', lazy=True, cascade='all, delete-orphan'))
    austausch = db.relationship('Austausch', backref=db.backref('kommentare', lazy=True, cascade='all, delete-orphan'))
    aufgabe = db.relationship('Aufgabe', backref=db.backref('kommentare', lazy=True, cascade='all, delete-orphan'))


class KollaborationAnhang(db.Model):
    """Datei-Anhang an einem Kommentar (z.B. Firmware-Log, Foto einer Fehlermeldung).
    Liegt bewusst NICHT unter app/static/ -- die Dateien sind privat und werden nur
    ueber eine auth-gepruefte Route ausgeliefert (dashboard.py / admin.py). Physisch
    unter instance/uploads/kollaboration/."""
    id = db.Column(db.Integer, primary_key=True)
    kommentar_id = db.Column(db.Integer, db.ForeignKey('kommentar.id', ondelete='CASCADE'), nullable=False, index=True)
    dateiname = db.Column(db.String(255), nullable=False)      # gespeicherter, zufaelliger Name
    originalname = db.Column(db.String(255), default='')       # Anzeigename fuer den Download
    groesse = db.Column(db.Integer, default=0)                 # Bytes
    hochgeladen_am = db.Column(db.DateTime, default=utcnow)

    kommentar = db.relationship('Kommentar', backref=db.backref('anhaenge', lazy=True, cascade='all, delete-orphan'))


class Fehlerprotokoll(db.Model):
    """Unbehandelte Exceptions (errors.py) -- Admin-Ansicht unter /admin/fehler.
    Kein Sentry/GlitchTip (weitere Infra, DSGVO-Frage bei externem Hosting),
    aber genug um mitzubekommen, dass/wo auf Prod ueberhaupt ein 500 auftritt --
    vorher liefen gunicorns stdout/stderr ins Leere (kein Terminal, keine Logdatei)."""
    id = db.Column(db.Integer, primary_key=True)
    zeitpunkt = db.Column(db.DateTime, default=utcnow, index=True)
    pfad = db.Column(db.String(300))
    methode = db.Column(db.String(10))
    ip = db.Column(db.String(45))
    fehlertyp = db.Column(db.String(120))
    nachricht = db.Column(db.Text)
    traceback = db.Column(db.Text)


class Suchbegriff(db.Model):
    """Konfiguration fuer presse_suche.py -- im Admin unter /admin/presse-kandidaten
    editierbar, damit Suchbegriffe ohne Code-Deploy angepasst werden koennen."""
    id = db.Column(db.Integer, primary_key=True)
    sprache = db.Column(db.String(10), nullable=False)  # Website-Sprachcode (de/en/nl/fr/es)
    begriff = db.Column(db.String(200), nullable=False)  # GDELT-Suchbegriff
    quellsprache = db.Column(db.String(20), nullable=False)  # GDELT sourcelang-Parameter, z.B. "german"
    aktiv = db.Column(db.Boolean, default=True)


class MailQueue(db.Model):
    """Durable Warteschlange fuer Rund-Mails (Newsletter, News-Benachrichtigung).
    Einzel-/Transaktionsmails (Magic-Link, Doppel-Opt-in, Foerderer, Fehler-Alert)
    gehen weiter direkt ueber mail.send(). Gefuellt von omn.mailer.mailqueue_einreihen,
    geleert vom Cron `flask mail-queue-drain` (deploy/mailqueue_drain.sh, jede Minute,
    flock gegen Ueberlappung). Eine Zeile je Empfaenger. Ueberlebt einen
    gunicorn-Neustart mitten im Versand -- genau das kann der alte Daemon-Thread nicht."""
    id = db.Column(db.Integer, primary_key=True)
    empfaenger = db.Column(db.String(255), nullable=False)
    betreff = db.Column(db.String(300), nullable=False, default='')
    body = db.Column(db.Text, nullable=False, default='')
    html = db.Column(db.Text, nullable=True)
    header_json = db.Column(db.Text, nullable=True)  # Message.extra_headers als JSON (List-Unsubscribe)
    status = db.Column(db.String(10), nullable=False, default='offen', index=True)  # offen | sendet | gesendet | fehler
    versuche = db.Column(db.Integer, nullable=False, default=0)
    letzter_fehler = db.Column(db.String(500), nullable=True)
    erstellt_am = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    claim_am = db.Column(db.DateTime, nullable=True)   # gesetzt beim Claim eines Drains -- Crash-Recovery haengt daran
    gesendet_am = db.Column(db.DateTime, nullable=True)


def _jetzt_utc_aware():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


class KontaktVersand(db.Model):
    """Versandlog des Server-MCC (/mcc/kontakte, seit 07.10.2026): je verschickter
    Vorstellungs-Mail ein Eintrag mit Wiedervorlage. Personenbezogen (Name,
    E-Mail) -> Loeschfrist in omn/aufbewahrung.py (2 Jahre nach letzte_aktivitaet),
    genannt in der Datenschutzerklaerung (Abschnitt 'kontaktaufnahme').
    Neue Tabelle -> Zeitpunkte tz-aware (Regel 2026-09-23); fachliche Tage als Date
    (Ortsdatum Europe/Berlin), damit nichts naiv/aware gemischt wird."""
    __tablename__ = 'kontakt_versand'
    id = db.Column(db.Integer, primary_key=True)
    datum_versand = db.Column(db.Date, nullable=False)
    email = db.Column(db.String(254), nullable=False, index=True)
    titel = db.Column(db.String(60), nullable=False, default='')
    name = db.Column(db.String(200), nullable=False)
    sprache = db.Column(db.String(2), nullable=False)                 # de | en
    vorlage = db.Column(db.String(80), nullable=False)
    status = db.Column(db.String(12), nullable=False, default='offen', index=True)  # offen | positiv | negativ | nachfrage
    wiedervorlage = db.Column(db.Date, nullable=True, index=True)
    nachfragen = db.Column(db.Integer, nullable=False, default=0)
    erledigt_am = db.Column(db.Date, nullable=True)
    versandart = db.Column(db.String(16), nullable=False, default='server')  # server | unterdrueckt | mailprogramm | import
    notiz = db.Column(db.Text, nullable=False, default='')
    letzte_aktivitaet = db.Column(db.Date, nullable=False, index=True)  # Grundlage der Loeschfrist
    angelegt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)


def _jetzt_utc_aware():
    return datetime.now(timezone.utc)


class AdminAudit(db.Model):
    """Protokoll der Anmeldungen und aendernden Aktionen im Admin-Bereich und im
    Server-MCC (seit 23.10.2026, Sicherheitsdurchsicht Paket 2). Ansicht unter
    /admin/audit, geschrieben ueber omn/admin/audit.py::protokollieren().

    Neue Tabelle -> Zeitpunkt als timestamptz und tz-aware (Regel vom 23.09.2026);
    nie mit den naiven zeit.utcnow()-Werten anderer Tabellen vergleichen.
    Kein FK auf admin_user: der Eintrag soll das Loeschen eines Kontos ueberleben
    (benutzername ist deshalb mitgeschrieben). Loeschfristen: omn/aufbewahrung.py."""
    __tablename__ = 'admin_audit'
    id = db.Column(db.Integer, primary_key=True)
    zeitpunkt = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware, index=True)
    admin_user_id = db.Column(db.Integer, nullable=True, index=True)
    benutzername = db.Column(db.String(80), nullable=False, default='')
    aktion = db.Column(db.String(40), nullable=False, index=True)
    ziel = db.Column(db.String(200), nullable=False, default='')
    ip = db.Column(db.String(45), nullable=False, default='')


class Austausch(db.Model):
    """Fachlicher Austausch mit einem eingeladenen Fachkontakt (seit 25.10.2026,
    Plan: docs/austausch_phase1_plan.md). Dritter Kontext des Kollaborationsbereichs
    (Aufgabe/Kommentar.austausch_id) neben Kooperation und Knoten.

    Bewusst NICHT die Tabelle foerderer: aktive foerderer-Zeilen erscheinen oeffentlich
    auf der Website (omn/unterstuetzer.py, /unsere-sporists, /unsere-hyphists) und ihre Freigabe setzt Hyphist.
    Ein Austausch vergibt keine Rolle und keine Mitgliedsstufe; "Fachkontakt" ist nur
    die interne Lesart "hat einen Austausch". Status deshalb auch nie 'active'.

    Zuordnung zum Konto nur ueber nutzer_id (gesetzt beim Einloesen), kein
    E-Mail-Fallback. Einladungstoken und Bestaetigungscode nur als SHA-256-Hash.
    linkedin_url / gespraech_begonnen_am / vorgeschichte_notiz sind admin-only und
    werden nach Frist F3 geleert (deshalb nullable). Fristen F1-F5 + Loeschsperre:
    omn/aufbewahrung.py. Neue Tabelle -> Zeitpunkte als timestamptz, tz-aware."""
    __tablename__ = 'austausch'
    id = db.Column(db.Integer, primary_key=True)
    # fuer beide Seiten sichtbar
    titel = db.Column(db.String(200), nullable=False)
    themenueberblick = db.Column(db.Text, nullable=False, default='')
    # Kontakt (admin-only)
    name = db.Column(db.String(100), nullable=False)
    institution = db.Column(db.String(200), nullable=False, default='')  # leer = privat
    email = db.Column(db.String(150), nullable=False, index=True)
    sprache = db.Column(db.String(10), nullable=False, default='de')     # nur Einladung; danach Nutzer.sprache
    anrede = db.Column(db.String(10), nullable=False, default='formell')  # formell | informell
    persoenliche_einleitung = db.Column(db.Text, nullable=False, default='')
    # vorbereitet | eingeladen | aktiv | beendet | gesperrt
    status = db.Column(db.String(20), nullable=False, default='vorbereitet', index=True)
    status_geaendert_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)
    nutzer_id = db.Column(db.Integer, db.ForeignKey('nutzer.id', ondelete='SET NULL'), nullable=True, index=True)
    # interne Vorgeschichte (admin-only, Frist F3)
    linkedin_url = db.Column(db.String(255), nullable=True)
    gespraech_begonnen_am = db.Column(db.Date, nullable=True)
    vorgeschichte_notiz = db.Column(db.Text, nullable=True)
    # Einladung + Bestaetigungscode
    einladung_token_hash = db.Column(db.String(64), unique=True, nullable=True)
    einladung_gueltig_bis = db.Column(db.DateTime(timezone=True), nullable=True)
    eingeladen_am = db.Column(db.DateTime(timezone=True), nullable=True)
    eingeloest_am = db.Column(db.DateTime(timezone=True), nullable=True)
    code_hash = db.Column(db.String(64), nullable=True)
    code_gueltig_bis = db.Column(db.DateTime(timezone=True), nullable=True)
    code_fehlversuche = db.Column(db.Integer, nullable=False, default=0)
    codes_angefordert = db.Column(db.Integer, nullable=False, default=0)          # im laufenden Stundenfenster
    codes_fenster_beginn = db.Column(db.DateTime(timezone=True), nullable=True)
    # Pflege + Fristen
    geprueft_am = db.Column(db.DateTime(timezone=True), nullable=True)            # Inaktivitaetspruefung F2
    # Admin-Mail "noch nicht eingeladen" vor Frist F1a (1 Monat, Art. 14 Abs. 3 lit. a DSGVO)
    vorbereitet_erinnert_am = db.Column(db.DateTime(timezone=True), nullable=True)
    loeschsperre_bis = db.Column(db.Date, nullable=True)
    loeschsperre_grund = db.Column(db.String(300), nullable=False, default='')
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)
    letzte_aktivitaet = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware, index=True)
    # Seit 26.10.2026 (Robby): Austausch = vertrauliche Nachrichten + Dateien; Aufgaben nur noch
    # auf Wunsch je Austausch (Admin), vorhandene bleiben gespeichert.
    aufgaben_aktiv = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Start-Themenraum: wohin der Kontakt nach dem Login kommt (Gebiet ODER Diskussion).
    # Bewusst OHNE Fremdschluessel -- keine Verbindung von den Themenraeumen zum vertraulichen
    # Austausch; ein geloeschtes/ausgeblendetes Ziel wird beim Aufloesen einfach ignoriert.
    start_gebiet_id = db.Column(db.Integer, nullable=True)
    start_diskussion_id = db.Column(db.Integer, nullable=True)

    nutzer = db.relationship('Nutzer', backref=db.backref('austausche', lazy=True))


# --- Wissenschaftliche Themenraeume (Phase 2a, seit 25.10.2026) ---------------
# Plan: docs/austausch_phase2_plan.md. GEMEINSAMER Bereich fuer alle Berechtigten,
# strikt getrennt vom vertraulichen Austausch (keine FKs zu aufgabe/kommentar/
# austausch, eigene Routen, eigenes Upload-Verzeichnis). Texte werden immer im
# Original gespeichert (+ sprache_original); Darstellungen in anderen Sprachen liegen
# in Uebersetzung. Neue Tabellen -> Zeitpunkte timestamptz, tz-aware.

class Themengebiet(db.Model):
    """Oberste Ebene: 6 vorgegebene Gebiete (Migration) + von Teilnehmenden angelegte."""
    __tablename__ = 'themengebiet'
    id = db.Column(db.Integer, primary_key=True)
    titel = db.Column(db.String(200), nullable=False)
    beschreibung = db.Column(db.Text, nullable=False, default='')
    sprache_original = db.Column(db.String(10), nullable=False, default='de')
    vorgegeben = db.Column(db.Boolean, nullable=False, default=False)
    reihenfolge = db.Column(db.Integer, nullable=False, default=100)
    von_team = db.Column(db.Boolean, nullable=False, default=False)
    erstellt_von = db.Column(db.Integer, db.ForeignKey('nutzer.id', ondelete='SET NULL'), nullable=True, index=True)
    # Nach dem Zusammenfuehren durch den Admin: Verweis aufs Zielgebiet (alte Adresse leitet weiter)
    zusammengefuehrt_in = db.Column(db.Integer, db.ForeignKey('themengebiet.id', ondelete='SET NULL'), nullable=True)
    sichtbar = db.Column(db.Boolean, nullable=False, default=True)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)
    # Phase 2b: False = Verfasser hat der automatischen Uebersetzung widersprochen (Einstellung)
    uebersetzen = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    diskussionen = db.relationship('Diskussion', backref='themengebiet', lazy=True,
                                   cascade='all, delete-orphan')
    # Beziehung zum Konto: beim Loeschen des Kontos setzt die App erstellt_von auf NULL
    # (auch auf SQLite, das ON DELETE SET NULL ohne foreign_keys-Pragma nicht ausfuehrt)
    ersteller = db.relationship('Nutzer', foreign_keys=[erstellt_von],
                                backref=db.backref('themen_gebiete', lazy=True))


class Diskussion(db.Model):
    """Von Teilnehmenden (oder dem Team) angelegtes Thema innerhalb eines Gebiets."""
    __tablename__ = 'diskussion'
    id = db.Column(db.Integer, primary_key=True)
    themengebiet_id = db.Column(db.Integer, db.ForeignKey('themengebiet.id', ondelete='CASCADE'),
                                nullable=False, index=True)
    titel = db.Column(db.String(200), nullable=False)
    beschreibung = db.Column(db.Text, nullable=False, default='')
    sprache_original = db.Column(db.String(10), nullable=False, default='de')
    von_team = db.Column(db.Boolean, nullable=False, default=False)
    erstellt_von = db.Column(db.Integer, db.ForeignKey('nutzer.id', ondelete='SET NULL'), nullable=True, index=True)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)
    letzte_aktivitaet = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware, index=True)
    sichtbar = db.Column(db.Boolean, nullable=False, default=True)
    geschlossen = db.Column(db.Boolean, nullable=False, default=False)   # lesbar, keine neuen Beitraege
    # Phase 2b: False = Verfasser hat der automatischen Uebersetzung widersprochen (Einstellung)
    uebersetzen = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    beitraege = db.relationship('Beitrag', backref='diskussion', lazy=True,
                                cascade='all, delete-orphan')
    ersteller = db.relationship('Nutzer', foreign_keys=[erstellt_von],
                                backref=db.backref('themen_diskussionen', lazy=True))


class Beitrag(db.Model):
    """Beitrag oder Antwort (eine Ebene: antwort_auf zeigt auf einen Beitrag ohne
    eigenes antwort_auf). Klartext, kein HTML. Entfernt (Verfasser, Kontoloeschung)
    = Text geleert + entfernt_am gesetzt, die Zeile bleibt fuer die Antworten anderer."""
    __tablename__ = 'beitrag'
    id = db.Column(db.Integer, primary_key=True)
    diskussion_id = db.Column(db.Integer, db.ForeignKey('diskussion.id', ondelete='CASCADE'), nullable=False, index=True)
    antwort_auf = db.Column(db.Integer, db.ForeignKey('beitrag.id', ondelete='SET NULL'), nullable=True, index=True)
    von_team = db.Column(db.Boolean, nullable=False, default=False)
    # NULL + von_team False = ehemaliges Mitglied (Konto geloescht, Beitrag behalten)
    autor_nutzer_id = db.Column(db.Integer, db.ForeignKey('nutzer.id', ondelete='SET NULL'), nullable=True, index=True)
    text = db.Column(db.Text, nullable=False, default='')
    # Evidenz-Kennzeichnung (optional): hypothese | literatur | beobachtung | messdaten
    art = db.Column(db.String(20), nullable=True)
    sprache_original = db.Column(db.String(10), nullable=False, default='de')
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)
    bearbeitet_am = db.Column(db.DateTime(timezone=True), nullable=True)
    entfernt_am = db.Column(db.DateTime(timezone=True), nullable=True)
    sichtbar = db.Column(db.Boolean, nullable=False, default=True)        # Moderation (Admin)
    # Zeitpunkt des Ausblendens -> nach 6 Monaten endgueltig geloescht (omn/aufbewahrung.py)
    ausgeblendet_am = db.Column(db.DateTime(timezone=True), nullable=True, index=True)
    # Phase 2b: False = Verfasser hat der automatischen Uebersetzung widersprochen (Einstellung)
    uebersetzen = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    anhaenge = db.relationship('BeitragAnhang', backref='beitrag', lazy=True,
                               cascade='all, delete-orphan')
    autor = db.relationship('Nutzer', foreign_keys=[autor_nutzer_id],
                            backref=db.backref('themen_beitraege', lazy=True))


class BeitragAnhang(db.Model):
    """Datei an einem Beitrag. Liegt unter instance/uploads/themen/ (getrennt von den
    vertraulichen Kollaborations-Anhaengen) und wird nur nach Berechtigungspruefung
    ausgeliefert."""
    __tablename__ = 'beitrag_anhang'
    id = db.Column(db.Integer, primary_key=True)
    beitrag_id = db.Column(db.Integer, db.ForeignKey('beitrag.id', ondelete='CASCADE'), nullable=False, index=True)
    dateiname = db.Column(db.String(255), nullable=False)
    originalname = db.Column(db.String(255), nullable=False, default='')
    groesse = db.Column(db.Integer, nullable=False, default=0)
    hochgeladen_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)


class ThemenTeilnahme(db.Model):
    """Alles, was nur die Themenraeume betrifft, je Person -- die Tabelle nutzer
    bleibt unveraendert. Entsteht beim ersten Betreten (Zustimmung zu den Regeln)."""
    __tablename__ = 'themen_teilnahme'
    nutzer_id = db.Column(db.Integer, db.ForeignKey('nutzer.id', ondelete='CASCADE'), primary_key=True)
    anzeigename = db.Column(db.String(100), nullable=False)
    regeln_akzeptiert_am = db.Column(db.DateTime(timezone=True), nullable=True)
    regeln_fassung = db.Column(db.String(20), nullable=False, default='')
    # Nicht genutzt: Robby hat am 25.10.2026 "Wissen bleibt" entschieden (CC BY 4.0,
    # Beitraege bleiben bei Kontoloeschung ohne Namen) -- keine Wahl je Person.
    beitraege_nach_loeschung = db.Column(db.String(10), nullable=False, default='entfernen')
    original_zuerst = db.Column(db.Boolean, nullable=False, default=False)
    # Phase 2b, Widerspruch (E1, Robby 26.10.2026): eigene Texte nicht automatisch uebersetzen
    nicht_uebersetzen = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    zuletzt_gesehen = db.Column(db.DateTime(timezone=True), nullable=True)
    # Mail-Benachrichtigungen ueber neue Beitraege in gefolgten Diskussionen (Robby 28.10.2026)
    benachrichtigungen = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    nutzer = db.relationship('Nutzer', backref=db.backref('themen_teilnahme', uselist=False, lazy=True,
                                                           cascade='all, delete-orphan'))


class ThemenAbo(db.Model):
    """Wer einer Diskussion folgt (Robby 28.10.2026): automatisch nach Anlegen bzw. eigenem
    Beitrag, sonst ueber "Folgen". Gedrosselt: nach einer Mail die naechste erst, wenn die
    Person die Diskussion wieder angesehen hat (gesehen_am >= benachrichtigt_am)."""
    __tablename__ = 'themen_abo'
    __table_args__ = (db.UniqueConstraint('nutzer_id', 'diskussion_id', name='uq_themen_abo'),)
    id = db.Column(db.Integer, primary_key=True)
    nutzer_id = db.Column(db.Integer, db.ForeignKey('nutzer.id', ondelete='CASCADE'), nullable=False, index=True)
    diskussion_id = db.Column(db.Integer, db.ForeignKey('diskussion.id', ondelete='CASCADE'), nullable=False,
                              index=True)
    aktiv = db.Column(db.Boolean, nullable=False, default=True)          # False = "Nicht mehr folgen"
    gesehen_am = db.Column(db.DateTime(timezone=True), nullable=True)
    benachrichtigt_am = db.Column(db.DateTime(timezone=True), nullable=True)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)

    nutzer = db.relationship('Nutzer', backref=db.backref('themen_abos', lazy=True, cascade='all, delete-orphan'))
    diskussion = db.relationship('Diskussion', backref=db.backref('abos', lazy=True, cascade='all, delete-orphan'))


class VorwortKenntnis(db.Model):
    """Kenntnisnahme des persoenlichen Vorworts des Initiators (Robby 29.10.2026,
    docs/vorwort_plan.md): je Konto die zuletzt bestaetigte Fassung + Zeitpunkt. Nur durch
    das Absenden des Hakens, nie durch blosses Aufrufen der (auch oeffentlichen) Seite."""
    __tablename__ = 'vorwort_kenntnis'
    nutzer_id = db.Column(db.Integer, db.ForeignKey('nutzer.id', ondelete='CASCADE'), primary_key=True)
    fassung = db.Column(db.String(20), nullable=False)
    gelesen_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)

    nutzer = db.relationship('Nutzer', backref=db.backref('vorwort_kenntnis', uselist=False, lazy=True,
                                                           cascade='all, delete-orphan'))


class Uebersetzung(db.Model):
    """Darstellung eines Nutzertexts in einer anderen Sprache. Gilt nur fuer genau
    die Originalfassung mit diesem quelltext_hash (Aenderung des Originals -> alte
    Uebersetzung wird nicht mehr genommen). anbieter 'manuell' = von Hand (z. B. die
    6 vorgegebenen Gebiete); automatische Eintraege erst ab Phase 2b. Kein echter FK
    (mehrere Inhaltstypen) -> beim Loeschen eines Inhalts per Code mitloeschen."""
    __tablename__ = 'uebersetzung'
    __table_args__ = (
        db.UniqueConstraint('inhalt_typ', 'inhalt_id', 'feld', 'ziel_sprache', 'quelltext_hash',
                            name='uq_uebersetzung_fassung'),
        db.Index('ix_uebersetzung_inhalt', 'inhalt_typ', 'inhalt_id'),
    )
    id = db.Column(db.Integer, primary_key=True)
    inhalt_typ = db.Column(db.String(20), nullable=False)      # themengebiet | diskussion | beitrag
    inhalt_id = db.Column(db.Integer, nullable=False)
    feld = db.Column(db.String(20), nullable=False)            # titel | beschreibung | text
    ziel_sprache = db.Column(db.String(10), nullable=False)
    quelltext_hash = db.Column(db.String(64), nullable=False)
    text = db.Column(db.Text, nullable=False)
    anbieter = db.Column(db.String(20), nullable=False, default='manuell')
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)


# --- Projekte & Themen zum Ordnen und Filtern (13.12.2026) -----------------------
# Eine gemeinsame, vom Team gepflegte Liste (/admin/schlagworte) fuer Nachrichten im fachlichen
# Austausch und Diskussionen der Themenraeume. Zwei getrennte Zuordnungstabellen: zwischen den
# beiden Bereichen entsteht keine Verbindung, gemeinsam sind nur die Bezeichnungen.

kommentar_schlagwort = db.Table(
    'kommentar_schlagwort',
    db.Column('kommentar_id', db.Integer, db.ForeignKey('kommentar.id', ondelete='CASCADE'), primary_key=True),
    db.Column('schlagwort_id', db.Integer, db.ForeignKey('schlagwort.id', ondelete='CASCADE'), primary_key=True,
              index=True),
)
diskussion_schlagwort = db.Table(
    'diskussion_schlagwort',
    db.Column('diskussion_id', db.Integer, db.ForeignKey('diskussion.id', ondelete='CASCADE'), primary_key=True),
    db.Column('schlagwort_id', db.Integer, db.ForeignKey('schlagwort.id', ondelete='CASCADE'), primary_key=True,
              index=True),
)


class Schlagwort(db.Model):
    """Ein Projekt oder Thema, z. B. "Firmware". Bezeichnungen in 5 Sprachen (leer -> deutsch).
    aktiv False = nicht mehr waehlbar, bestehende Zuordnungen bleiben sichtbar."""
    __tablename__ = 'schlagwort'
    id = db.Column(db.Integer, primary_key=True)
    art = db.Column(db.String(10), nullable=False, default='thema')      # projekt | thema
    name_de = db.Column(db.String(80), nullable=False)
    name_en = db.Column(db.String(80), nullable=False, default='')
    name_nl = db.Column(db.String(80), nullable=False, default='')
    name_fr = db.Column(db.String(80), nullable=False, default='')
    name_es = db.Column(db.String(80), nullable=False, default='')
    reihenfolge = db.Column(db.Integer, nullable=False, default=100)
    aktiv = db.Column(db.Boolean, nullable=False, default=True)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_jetzt_utc_aware)

    kommentare = db.relationship('Kommentar', secondary=kommentar_schlagwort,
                                 backref=db.backref('schlagworte', lazy=True))
    diskussionen = db.relationship('Diskussion', secondary=diskussion_schlagwort,
                                   backref=db.backref('schlagworte', lazy=True))

    def name(self, lang='de'):
        return getattr(self, f'name_{lang}', '') or self.name_de


# --- Finanzverwaltung (Stufe B1, 03.12.2026; Spezifikation Kontrollzentrum 03_Website_Backend/Buchhaltung) ---
# Neue Tabellen -> timestamptz + tz-aware. Betraege in Cent als ganze Zahl. Festgeschriebene Buchungen
# schuetzen Datenbank-Trigger (omn/buchhaltung_schutz.py) und eine Pruefsummen-Kette (omn/buchhaltung.py).

class Rechtstraeger(db.Model):
    """Wem die Buchungen gehoeren. Start: „Robert Jank – Projekt OpenMycoNet (privat)“; spaeter eine gUG als
    zweiter, mit eigenen Konten und Nummernkreis -- nie gemischt. Die Zeile dient beim Festschreiben als
    Sperre fuer die lueckenlose Nummernvergabe."""
    __tablename__ = 'rechtstraeger'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    kurz = db.Column(db.String(40), unique=True, nullable=False)
    aktiv_ab = db.Column(db.Date, nullable=False)
    aktiv_bis = db.Column(db.Date, nullable=True)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)


class FinKonto(db.Model):
    """Wo das Geld liegt: bank | paypal | bar (Projektkonten) oder privat (Robbys eigene Tasche)."""
    __tablename__ = 'fin_konto'
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    art = db.Column(db.String(10), nullable=False)
    hinweis = db.Column(db.String(120), nullable=True)
    aktiv = db.Column(db.Boolean, nullable=False, default=True)
    sort = db.Column(db.Integer, nullable=False, default=0)


class FinKategorie(db.Model):
    """Wofuer. Was die Bedeutung aendert (Namen, Finanzierungsart, Umsatz, EUeR) steht versioniert in
    FinKategorieVersion; festgeschriebene Buchungen zeigen auf die Version, die beim Festschreiben galt."""
    __tablename__ = 'fin_kategorie'
    id = db.Column(db.Integer, primary_key=True)
    schluessel = db.Column(db.String(30), unique=True, nullable=False)
    art = db.Column(db.String(10), nullable=False)               # einnahme | ausgabe
    version = db.Column(db.Integer, nullable=False, default=1)   # aktuelle Version
    oeffentlich = db.Column(db.Boolean, nullable=False, default=True)
    aktiv = db.Column(db.Boolean, nullable=False, default=True)
    sort = db.Column(db.Integer, nullable=False, default=0)


class FinKategorieVersion(db.Model):
    __tablename__ = 'fin_kategorie_version'
    __table_args__ = (db.UniqueConstraint('kategorie_id', 'version', name='uq_fin_kategorie_version'),)
    id = db.Column(db.Integer, primary_key=True)
    kategorie_id = db.Column(db.Integer, db.ForeignKey('fin_kategorie.id'), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    namen = db.Column(db.Text, nullable=False)                   # JSON {de, en, nl, fr, es}
    finanzierungsart = db.Column(db.String(20), nullable=True)   # sporist | zuwendung | foerdermittel | sonstiges
    umsatz = db.Column(db.Boolean, nullable=False, default=False)
    balken = db.Column(db.Boolean, nullable=False, default=False)
    euer_zeile = db.Column(db.String(20), nullable=True)
    gueltig_ab = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)


class FinBereich(db.Model):
    """Optional: welcher Forschungs-/Entwicklungsbereich (frei pflegbar)."""
    __tablename__ = 'fin_bereich'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    aktiv = db.Column(db.Boolean, nullable=False, default=True)
    sort = db.Column(db.Integer, nullable=False, default=0)


class Buchung(db.Model):
    """Ein Vorgang (einnahme | ausgabe | privat | einlage | erstattung | umbuchung | rueckerstattung | storno).
    betrag_cent immer positiv, die Wirkung ergibt sich aus dem Vorgang (omn/buchhaltung.py::wirkung).
    Entwurf: frei aenderbar, ohne Nummer. Fest: Nummer B-JJJJ-NNNN (lueckenlos je Rechtstraeger + Jahr des
    Zahlungsdatums), kette_nr + pruefsumme (Kette je Rechtstraeger in Festschreib-Reihenfolge), unveraenderbar."""
    __tablename__ = 'buchung'
    __table_args__ = (
        db.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_buchung_nr'),
        db.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_buchung_kette'),
        db.UniqueConstraint('quelle', 'quelle_ref', name='uq_buchung_quelle'),
    )
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    status = db.Column(db.String(8), nullable=False, default='entwurf')
    jahr = db.Column(db.Integer, nullable=True)
    nr = db.Column(db.Integer, nullable=True)
    kette_nr = db.Column(db.Integer, nullable=True)
    vorgang = db.Column(db.String(16), nullable=False)
    belegdatum = db.Column(db.Date, nullable=False)
    zahlungsdatum = db.Column(db.Date, nullable=True)
    erfasst_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    erfasst_von = db.Column(db.String(80), nullable=True)
    betrag_cent = db.Column(db.Integer, nullable=False)
    konto_id = db.Column(db.Integer, db.ForeignKey('fin_konto.id'), nullable=True)
    gegenkonto_id = db.Column(db.Integer, db.ForeignKey('fin_konto.id'), nullable=True)
    kategorie_id = db.Column(db.Integer, db.ForeignKey('fin_kategorie.id'), nullable=True)
    kategorie_version_id = db.Column(db.Integer, db.ForeignKey('fin_kategorie_version.id'), nullable=True)
    bereich_id = db.Column(db.Integer, db.ForeignKey('fin_bereich.id'), nullable=True)
    gegenpartei = db.Column(db.String(160), nullable=True)
    beschreibung = db.Column(db.Text, nullable=False, default='')
    erstattung = db.Column(db.String(8), nullable=True)          # privat: offen | keine
    bezug_id = db.Column(db.Integer, db.ForeignKey('buchung.id'), nullable=True, index=True)   # Storno/Rueckerstattung
    ersetzt_id = db.Column(db.Integer, db.ForeignKey('buchung.id'), nullable=True, index=True)  # Berichtigung von
    korrektur_grund = db.Column(db.String(300), nullable=True)
    berichtigung_folgt = db.Column(db.Boolean, nullable=False, default=False)
    quelle = db.Column(db.String(30), nullable=True)
    quelle_ref = db.Column(db.String(120), nullable=True)
    pruefsumme = db.Column(db.String(64), nullable=True)
    festgeschrieben_am = db.Column(db.DateTime(timezone=True), nullable=True)
    festgeschrieben_von = db.Column(db.String(80), nullable=True)
    # Stufe B2: Herkunft aus einem Zahlungseingang (ohne DB-FK: per ADD COLUMN nachgeruestet, siehe Migration)
    # und Fremdwaehrung (V2.15 Nr. 1) -- betrag_cent ist immer der tatsaechlich gutgeschriebene EUR-Betrag.
    zahlungseingang_id = db.Column(db.Integer, nullable=True, index=True)
    betrag_original_cent = db.Column(db.Integer, nullable=True)
    waehrung = db.Column(db.String(3), nullable=True)
    kurs = db.Column(db.String(20), nullable=True)
    kurs_quelle = db.Column(db.String(20), nullable=True)      # paypal | kontoauszug
    # Stufe B3a (Auflage 05.12.2026): Korrektur/verspaeteter Eingang zu einem ABGESCHLOSSENEN Jahr. zahlungsdatum ist
    # dann das Buchungs-(Korrektur-)Datum im laufenden Jahr; das tatsaechliche Zahlungsdatum bleibt unveraendert hier
    # erhalten, betrifft_jahr = das abgeschlossene Ursprungsjahr (steuerliche Jahreszuordnung offen bis zur Klaerung).
    tatsaechlich_am = db.Column(db.Date, nullable=True)
    betrifft_jahr = db.Column(db.Integer, nullable=True)


class Beleg(db.Model):
    """Original unveraendert unter instance/belege/<rechtstraeger>/<jahr>/<sha256>.<endung>, schreibgeschuetzt.
    Nie automatisch geloescht: nach Fristablauf nur per Knopf (geloescht_am gesetzt, Zeile bleibt)."""
    __tablename__ = 'beleg'
    id = db.Column(db.Integer, primary_key=True)
    buchung_id = db.Column(db.Integer, db.ForeignKey('buchung.id'), nullable=True, index=True)
    # Stufe B3: ein Kontoauszug gehoert zu einem Kontenabgleich statt zu einer Buchung (genau eines von beiden)
    abgleich_id = db.Column(db.Integer, db.ForeignKey('fin_abgleich.id'), nullable=True, index=True)
    original_name = db.Column(db.String(255), nullable=False)
    mime = db.Column(db.String(80), nullable=False)
    groesse = db.Column(db.Integer, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False, index=True)
    pfad = db.Column(db.String(255), nullable=False)
    belegart = db.Column(db.String(20), nullable=False)
    aufbewahren_bis = db.Column(db.Date, nullable=False)
    nachgereicht = db.Column(db.Boolean, nullable=False, default=False)
    hochgeladen_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    hochgeladen_von = db.Column(db.String(80), nullable=True)
    geloescht_am = db.Column(db.DateTime(timezone=True), nullable=True)
    geloescht_von = db.Column(db.String(80), nullable=True)


class ErstattungZuordnung(db.Model):
    """Welche offenen Auslagen eine Erstattung (ganz oder teilweise) begleicht (V2.3)."""
    __tablename__ = 'erstattung_zuordnung'
    id = db.Column(db.Integer, primary_key=True)
    erstattung_id = db.Column(db.Integer, db.ForeignKey('buchung.id'), nullable=False, index=True)
    auslage_id = db.Column(db.Integer, db.ForeignKey('buchung.id'), nullable=False, index=True)
    betrag_cent = db.Column(db.Integer, nullable=False)


class Zahlungseingang(db.Model):
    """Eine Zahlung von aussen (V2.6): PayPal-Transaktion oder „Überweisung eingegangen“. Wird ZUERST roh
    gespeichert, dann verarbeitet (omn/zahlungseingang.py) -- beliebig oft wiederholbar, nie doppelt gebucht.
    zustand: empfangen | wartet (PayPal Pending) | verarbeitet | ungeklaert | fehler."""
    __tablename__ = 'zahlungseingang'
    id = db.Column(db.Integer, primary_key=True)
    quelle = db.Column(db.String(12), nullable=False)               # paypal | ueberweisung
    referenz = db.Column(db.String(128), unique=True, nullable=False)   # paypal: txn_id; ueberweisung: u-<zufall>
    zustand = db.Column(db.String(12), nullable=False, default='empfangen')
    foerderer_id = db.Column(db.Integer, db.ForeignKey('foerderer.id', ondelete='SET NULL'), nullable=True,
                             index=True)
    token = db.Column(db.String(128), nullable=True)                 # PayPal „custom“
    betrag_original_cent = db.Column(db.Integer, nullable=True)
    waehrung = db.Column(db.String(3), nullable=True)
    betrag_eur_cent = db.Column(db.Integer, nullable=True)          # tatsaechlich gutgeschrieben (EUR)
    gebuehr_cent = db.Column(db.Integer, nullable=True)
    kurs = db.Column(db.String(20), nullable=True)
    kurs_quelle = db.Column(db.String(20), nullable=True)
    zahlungsdatum = db.Column(db.Date, nullable=True)               # Berliner Datum des Zahlungseingangs
    zahler = db.Column(db.String(200), nullable=True)               # Name/E-Mail laut PayPal (intern, fuer Klaerung)
    grund = db.Column(db.String(300), nullable=True)                # warum ungeklaert / Fehlertext
    versuche = db.Column(db.Integer, nullable=False, default=0)
    letzter_fehler = db.Column(db.Text, nullable=True)
    empfangen_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    verarbeitet_am = db.Column(db.DateTime(timezone=True), nullable=True)
    erfasst_von = db.Column(db.String(80), nullable=True)           # bei Ueberweisung: wer im Admin


class ZahlungseingangMeldung(db.Model):
    """Jede einzelne PayPal-Meldung (IPN) roh, in Empfangsreihenfolge; verarbeitet wird nach PayPal-Zeitstempel
    (V2.15 Nr. 3). Eindeutig ueber txn_id + Status + Zeitpunkt -> wiederholte IPNs werden nicht doppelt gespeichert."""
    __tablename__ = 'zahlungseingang_meldung'
    __table_args__ = (db.UniqueConstraint('txn_id', 'status', 'zeitpunkt', name='uq_zahlungseingang_meldung'),)
    id = db.Column(db.Integer, primary_key=True)
    eingang_id = db.Column(db.Integer, db.ForeignKey('zahlungseingang.id', ondelete='CASCADE'), nullable=False,
                           index=True)
    txn_id = db.Column(db.String(128), nullable=False)
    status = db.Column(db.String(30), nullable=False)               # PayPal payment_status
    zeitpunkt = db.Column(db.DateTime(timezone=True), nullable=False)   # PayPal payment_date (UTC)
    betrag_cent = db.Column(db.Integer, nullable=True)              # mc_gross (vorzeichenbehaftet)
    gebuehr_cent = db.Column(db.Integer, nullable=True)             # mc_fee (vorzeichenbehaftet)
    rohdaten = db.Column(db.Text, nullable=False)
    empfangen_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)


class FinNacharbeit(db.Model):
    """Wiederholbare Schritte NACH dem Verbuchen (V2.15 Nr. 3): Rechnung, Mails, Stornorechnung.
    zustand offen | erledigt | fehler; nach 3 Fehlversuchen Hinweis unter „Steht an“ + Mail an Robby."""
    __tablename__ = 'fin_nacharbeit'
    __table_args__ = (db.UniqueConstraint('art', 'bezug', name='uq_fin_nacharbeit'),)
    id = db.Column(db.Integer, primary_key=True)
    art = db.Column(db.String(24), nullable=False)      # rechnung | mail_sporist | mail_admin | stornorechnung
    bezug = db.Column(db.String(60), nullable=False)    # z. B. sporist_zahlung:17
    zustand = db.Column(db.String(10), nullable=False, default='offen')
    versuche = db.Column(db.Integer, nullable=False, default=0)
    letzter_fehler = db.Column(db.Text, nullable=True)
    daten = db.Column(db.Text, nullable=True)           # JSON (z. B. Stornorechnung: Betrag, Original-Nr.)
    ergebnis = db.Column(db.String(60), nullable=True)  # z. B. vergebene Rechnungsnummer
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    erledigt_am = db.Column(db.DateTime(timezone=True), nullable=True)


class FinKettenanker(db.Model):
    """Taeglicher Stand der Buchungskette (V2.7): letzter Pruefsummenwert; woechentlich per Mail an Robby."""
    __tablename__ = 'fin_kettenanker'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'datum', name='uq_fin_kettenanker'),)
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    datum = db.Column(db.Date, nullable=False)
    kette_nr = db.Column(db.Integer, nullable=False)
    nummer = db.Column(db.String(20), nullable=True)
    pruefsumme = db.Column(db.String(64), nullable=False)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    versendet_am = db.Column(db.DateTime(timezone=True), nullable=True)
    # Stufe B4a (08.12.2026): Ende der Kette der Finanz-Veroeffentlichungen (leer, solange es keine gibt)
    veroeffentlichung_nr = db.Column(db.Integer, nullable=True)
    veroeffentlichung_pruefsumme = db.Column(db.String(64), nullable=True)


class FinPrueflauf(db.Model):
    """Ergebnis des taeglichen Pruefaufs (B8) fuer Server-Ampel und Admin."""
    __tablename__ = 'fin_prueflauf'
    id = db.Column(db.Integer, primary_key=True)
    zeitpunkt = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt, index=True)
    fehler = db.Column(db.Integer, nullable=False, default=0)
    hinweise = db.Column(db.Integer, nullable=False, default=0)
    ergebnis = db.Column(db.Text, nullable=False)       # JSON wie buchhaltung.pruefung()


class FinAbgleich(db.Model):
    """Kontenabgleich (V2.8, Stufe B3): Stand laut Auszug (bzw. gezaehlte Handkasse) zum Stichtag gegen den gebuchten
    Stand. Wird nie geaendert oder geloescht (Trigger) -- ein neuer Abgleich ersetzt den alten. Ob ein Abgleich noch
    gilt, wird immer neu gerechnet (eine nachtraeglich erfasste Buchung kann ihn ungueltig machen)."""
    __tablename__ = 'fin_abgleich'
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    konto_id = db.Column(db.Integer, db.ForeignKey('fin_konto.id'), nullable=False, index=True)
    stichtag = db.Column(db.Date, nullable=False)
    stand_auszug_cent = db.Column(db.Integer, nullable=False)       # laut Auszug / gezaehlt (kann negativ sein)
    stand_gebucht_cent = db.Column(db.Integer, nullable=False)      # festgeschriebene Buchungen zum Stichtag
    ergebnis = db.Column(db.String(12), nullable=False)             # abgestimmt | differenz
    art = db.Column(db.String(10), nullable=False)                  # auszug | zaehlung
    bemerkung = db.Column(db.String(300), nullable=True)
    erfasst_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    erfasst_von = db.Column(db.String(80), nullable=True)
    # hoechste kette_nr, die der gebuchte Stand umfasst: spaeter festgeschriebene Buchungen mit Zahlungsdatum bis
    # zum Stichtag (auch saldoneutrale) verlangen einen neuen Abgleich -- ausser einer reinen Berichtigung.
    kette_bis = db.Column(db.Integer, nullable=False, default=0)


class FinAbgleichWiderruf(db.Model):
    """Dokumentierte Ungueltigerklaerung eines nachweislich fehlerhaften Kontenabgleichs (Auflage 05.12.2026): ein
    stimmender Endbetrag beweist nicht jede Einzelbuchung. Der Abgleich selbst bleibt unveraendert; diese Zeile
    (nie aendern/loeschen, Trigger) macht ihn ungueltig. abschluss_jahr gesetzt = das Jahr des Stichtags war beim
    Widerruf schon abgeschlossen -- der Abschluss bleibt eingefroren, der Widerruf wird dort sichtbar angezeigt."""
    __tablename__ = 'fin_abgleich_widerruf'
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    abgleich_id = db.Column(db.Integer, db.ForeignKey('fin_abgleich.id'), nullable=False, unique=True)
    grund = db.Column(db.String(500), nullable=False)
    beleg_id = db.Column(db.Integer, db.ForeignKey('beleg.id'), nullable=True)   # Nachweis (freiwillig)
    abschluss_jahr = db.Column(db.Integer, nullable=True)
    erfasst_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    erfasst_von = db.Column(db.String(80), nullable=True)


class FinJahresabschluss(db.Model):
    """Jahresabschluss (B7, Stufe B3): eingefrorene Kennzahlen + Kontostaende zum 31.12. Danach keine Buchung mehr
    mit Zahlungsdatum in diesem (oder einem frueheren) Jahr; Fehler -> Korrektur im laufenden Jahr. Nie geaendert
    oder geloescht (Trigger); pruefsumme = SHA-256 ueber die gespeicherten Werte."""
    __tablename__ = 'fin_jahresabschluss'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'jahr', name='uq_fin_jahresabschluss'),)
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    jahr = db.Column(db.Integer, nullable=False)
    geldbestand_cent = db.Column(db.Integer, nullable=False)        # = Mittelübertrag ins Folgejahr (Zeile A)
    offen_cent = db.Column(db.Integer, nullable=False)              # offene Erstattungen 31.12. (Endbestand)
    ungeklaert_cent = db.Column(db.Integer, nullable=False)
    frei_cent = db.Column(db.Integer, nullable=False)
    kontostaende = db.Column(db.Text, nullable=False)               # JSON {konto_id: {name, art, cent, abgleich_id}}
    kennzahlen = db.Column(db.Text, nullable=False)                 # JSON (Gegenueberstellung, Auslagen, Kette, ...)
    pruefsumme = db.Column(db.String(64), nullable=False)
    abgeschlossen_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    abgeschlossen_von = db.Column(db.String(80), nullable=True)


def _buchhaltung_schutz(target, verbindung, **kw):
    if {'buchung', 'beleg', 'erstattung_zuordnung'} <= set(target.tables):
        from omn.buchhaltung_schutz import schutz_anlegen
        schutz_anlegen(verbindung)
    if {'el_eintrag', 'el_nachweis'} <= set(target.tables):
        from omn.eigenleistung_schutz import schutz_anlegen as el_schutz_anlegen
        el_schutz_anlegen(verbindung)


db.event.listen(db.metadata, 'after_create', _buchhaltung_schutz)


# --- Eigenleistungsdokumentation, Stufe EL1a (06.12.2026; Spezifikation V2.2, Kontrollzentrum
# 03_Website_Backend/Buchhaltung/Arbeitsleistung). Kalkulatorisch: KEINE Verbindung in die Finanzzahlen -- keine
# Tabelle hier schreibt in buchung/beleg, buchung kennt keine el_*-Tabelle. Neue Tabellen -> timestamptz, Minuten als
# ganze Zahl. Festgeschriebene Eintraege schuetzen Trigger (omn/eigenleistung_schutz.py) und eine eigene
# Pruefsummen-Kette (omn/eigenleistung.py), getrennt von der Buchungskette. Der Eintrag enthaelt keinen Wert (16.3).

class ElRahmen(db.Model):
    """Projektbeginn je Rechtstraeger (Spezifikation 3): ohne Vorgabewert; solange keine Zeile da ist, wird nichts
    erfasst. Aenderungen landen im Audit-Log; Eintraege werden dabei nie veraendert."""
    __tablename__ = 'el_rahmen'
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), primary_key=True)
    projektbeginn = db.Column(db.Date, nullable=False)
    gesetzt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    gesetzt_von = db.Column(db.String(80), nullable=True)


class ElPerson(db.Model):
    """Wer gearbeitet hat: intern (du, automatisch angelegt) oder extern (Dritte, beim Erfassen angelegt).
    Gespeichert werden nur Name bzw. Organisation (Spezifikation 5); veroeffentlicht nur mit Einwilligung."""
    __tablename__ = 'el_person'
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    name = db.Column(db.String(160), nullable=False)
    rolle = db.Column(db.String(80), nullable=True)
    art = db.Column(db.String(8), nullable=False)                 # intern | extern
    admin_username = db.Column(db.String(80), nullable=True)
    einwilligung_veroeffentlichung = db.Column(db.Boolean, nullable=False, default=False)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    erstellt_von = db.Column(db.String(80), nullable=True)


class ElTaetigkeitsart(db.Model):
    """Taetigkeitsarten (4.5): Namen versioniert in ElTaetigkeitsartVersion, deaktivierbar, nie loeschen."""
    __tablename__ = 'el_taetigkeitsart'
    id = db.Column(db.Integer, primary_key=True)
    schluessel = db.Column(db.String(30), unique=True, nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    aktiv = db.Column(db.Boolean, nullable=False, default=True)
    sort = db.Column(db.Integer, nullable=False, default=0)


class ElTaetigkeitsartVersion(db.Model):
    """Nie geaendert oder geloescht (Trigger). Festgeschriebene Eintraege zeigen auf die Version beim Festschreiben."""
    __tablename__ = 'el_taetigkeitsart_version'
    __table_args__ = (db.UniqueConstraint('taetigkeitsart_id', 'version', name='uq_el_taetigkeitsart_version'),)
    id = db.Column(db.Integer, primary_key=True)
    taetigkeitsart_id = db.Column(db.Integer, db.ForeignKey('el_taetigkeitsart.id'), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    namen = db.Column(db.Text, nullable=False)                    # JSON {de, en, nl, fr, es}
    gueltig_ab = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)


class ElEintrag(db.Model):
    """Ein Eintrag der Eigenleistung (4.1). art 'eintrag' oder 'storno' (hebt bezug_id auf, eigene Nummer).
    Entwurf: frei aenderbar. Fest: Nummer EL-JJJJ-NNNN (lueckenlos je Rechtstraeger + Jahr von `von`), kette_nr +
    pruefsumme, unveraenderbar. Jahresuebergreifend (4.3): beim Festschreiben in Teile je Jahr zerlegt; jeder Teil
    traegt teil_nr/teil_anzahl, gesamt_* (der urspruengliche Eintrag) und teil_von_id (= Teil 1)."""
    __tablename__ = 'el_eintrag'
    __table_args__ = (
        db.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_el_eintrag_nr'),
        db.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_el_eintrag_kette'),
    )
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    person_id = db.Column(db.Integer, db.ForeignKey('el_person.id'), nullable=False, index=True)
    status = db.Column(db.String(8), nullable=False, default='entwurf')     # entwurf | fest
    art = db.Column(db.String(8), nullable=False, default='eintrag')        # eintrag | storno
    jahr = db.Column(db.Integer, nullable=True)
    nr = db.Column(db.Integer, nullable=True)
    kette_nr = db.Column(db.Integer, nullable=True)
    zeitraum_art = db.Column(db.String(6), nullable=False)                  # tag | woche | monat | frei
    von = db.Column(db.Date, nullable=False)
    bis = db.Column(db.Date, nullable=False)
    uhr_von = db.Column(db.Integer, nullable=True)                          # Minuten ab Mitternacht (16.2, optional)
    uhr_bis = db.Column(db.Integer, nullable=True)
    minuten = db.Column(db.Integer, nullable=True)                          # None nur bei Beitrag Dritter: unbekannt
    taetigkeit = db.Column(db.String(300), nullable=False)
    taetigkeitsart_id = db.Column(db.Integer, db.ForeignKey('el_taetigkeitsart.id'), nullable=False)
    taetigkeitsart_version_id = db.Column(db.Integer, db.ForeignKey('el_taetigkeitsart_version.id'), nullable=True)
    bereich_id = db.Column(db.Integer, db.ForeignKey('fin_bereich.id'), nullable=True)
    erfassungsart = db.Column(db.String(14), nullable=False)    # dokumentiert | rekonstruiert | geschaetzt
    umfang_belegt = db.Column(db.Boolean, nullable=False, default=False)    # 16.1.3: Nachweis belegt die Stunden
    quelle = db.Column(db.String(500), nullable=True)
    methode = db.Column(db.String(500), nullable=True)
    schaetzgrundlage = db.Column(db.String(500), nullable=True)
    herkunft = db.Column(db.String(8), nullable=False)          # eigen | ki | dritter
    ki_werkzeug = db.Column(db.String(80), nullable=True)
    ki_art = db.Column(db.String(14), nullable=True)            # entwurf | code | auswertung | pruefung | uebersetzung
    beitragsart = db.Column(db.String(14), nullable=True)       # unentgeltlich | beauftragt | kooperation
    buchung_id = db.Column(db.Integer, db.ForeignKey('buchung.id'), nullable=True)   # nur Verweis (beauftragt)
    aufteilung = db.Column(db.Text, nullable=True)              # Entwurf: JSON {jahr: minuten} (von Hand, 4.3)
    teil_von_id = db.Column(db.Integer, db.ForeignKey('el_eintrag.id'), nullable=True, index=True)
    teil_nr = db.Column(db.Integer, nullable=True)
    teil_anzahl = db.Column(db.Integer, nullable=True)
    gesamt_von = db.Column(db.Date, nullable=True)
    gesamt_bis = db.Column(db.Date, nullable=True)
    gesamt_minuten = db.Column(db.Integer, nullable=True)
    bezug_id = db.Column(db.Integer, db.ForeignKey('el_eintrag.id'), nullable=True, index=True)     # Storno von
    ersetzt_id = db.Column(db.Integer, db.ForeignKey('el_eintrag.id'), nullable=True, index=True)   # Berichtigung von
    korrektur_grund = db.Column(db.String(300), nullable=True)
    begruendungen = db.Column(db.Text, nullable=True)           # JSON [{pruefung, bezug, text}] (4.4, Rueckfragen)
    erfasst_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    erfasst_von = db.Column(db.String(80), nullable=True)
    pruefsumme = db.Column(db.String(64), nullable=True)
    festgeschrieben_am = db.Column(db.DateTime(timezone=True), nullable=True)
    festgeschrieben_von = db.Column(db.String(80), nullable=True)


class ElNachweis(db.Model):
    """Nachweis zu einem Eintrag: Datei (unveraendert unter instance/eigenleistung/<rt>/<jahr>/<sha256>.<endung>,
    schreibgeschuetzt) oder Verweis. Zu festen Eintraegen nur nachreichen (nachgereicht=True), nie aendern/entfernen
    (Trigger). stufe = Anfangsstufe (16.4); Aenderungen nur als ElStufeVorgang."""
    __tablename__ = 'el_nachweis'
    id = db.Column(db.Integer, primary_key=True)
    eintrag_id = db.Column(db.Integer, db.ForeignKey('el_eintrag.id'), nullable=False, index=True)
    art = db.Column(db.String(8), nullable=False)               # datei | verweis
    original_name = db.Column(db.String(255), nullable=True)
    mime = db.Column(db.String(40), nullable=True)
    groesse = db.Column(db.Integer, nullable=True)
    sha256 = db.Column(db.String(64), nullable=True, index=True)
    pfad = db.Column(db.String(255), nullable=True)
    verweis = db.Column(db.String(500), nullable=True)
    beschreibung = db.Column(db.String(300), nullable=True)
    aus_der_zeit = db.Column(db.Boolean, nullable=False, default=False)   # zeitgenoessisch (4.2, 16.1.3)
    stufe = db.Column(db.String(12), nullable=False, default='intern')    # oeffentlich | intern | vertraulich
    nachgereicht = db.Column(db.Boolean, nullable=False, default=False)
    hochgeladen_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    hochgeladen_von = db.Column(db.String(80), nullable=True)


class ElStufeVorgang(db.Model):
    """Aenderung der Vertraulichkeitsstufe eines Nachweises als datierter Vorgang mit Grund (16.4). Nie aendern."""
    __tablename__ = 'el_stufe_vorgang'
    id = db.Column(db.Integer, primary_key=True)
    nachweis_id = db.Column(db.Integer, db.ForeignKey('el_nachweis.id'), nullable=False, index=True)
    stufe = db.Column(db.String(12), nullable=False)
    grund = db.Column(db.String(300), nullable=False)
    am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)


# --- Eigenleistung Stufe EL1b (06.12.2026): Stundensaetze + Bewertungsversionen (Spezifikation 7 + 16.3). Der Eintrag
# enthaelt keinen Wert; bewertet wird nur in Bewertungsversionen BW-n (eigene Kette, Trigger). Beide Tabellen werden nie
# geaendert oder geloescht -- nur neue Zeilen.

class ElStundensatz(db.Model):
    """Satzversion: gueltig ab, Cent je Stunde, Begruendung. Optional je Taetigkeitsart (technisch vorgesehen, 7);
    ohne Taetigkeitsart = einheitlicher Satz. Wird nie geaendert -- eine Aenderung ist eine neue Version und wirkt erst
    mit einer neuen Bewertungsversion (16.3)."""
    __tablename__ = 'el_stundensatz'
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    taetigkeitsart_id = db.Column(db.Integer, db.ForeignKey('el_taetigkeitsart.id'), nullable=True)
    gueltig_ab = db.Column(db.Date, nullable=False)
    cent_pro_stunde = db.Column(db.Integer, nullable=False)
    begruendung = db.Column(db.String(500), nullable=False)
    angelegt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    angelegt_von = db.Column(db.String(80), nullable=True)


class ElBewertung(db.Model):
    """Bewertungsversion BW-n je Rechtstraeger (16.3): friert ein, welche Satzversionen gelten (saetze = JSON-Liste),
    mit Datum, Grund, wer; eigene Pruefsummen-Kette ueber nr. Der Wert eines Eintrags ist immer Eintrag x BW-n und wird
    aus festgeschriebenen Daten berechnet, nie gespeichert."""
    __tablename__ = 'el_bewertung'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'nr', name='uq_el_bewertung_nr'),)
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    nr = db.Column(db.Integer, nullable=False)
    saetze = db.Column(db.Text, nullable=False)
    grund = db.Column(db.String(500), nullable=False)
    angelegt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    angelegt_von = db.Column(db.String(80), nullable=True)
    pruefsumme = db.Column(db.String(64), nullable=False)


# --- Eigenleistung Stufe EL2a (06.12.2026): Entwicklungsergebnisse, Versionen, Schutzrechte (Spezifikation 6, 16.4,
# 16.5, 16.8; Umsetzungsplan EL2). Festgeschriebene Ergebnisse sind unveraenderbar; spaetere Aenderungen an Lizenz,
# Status, Fundstellen, Stufe sind datierte Vorgaenge. JEDES Ereignis (Festschreiben, Vorgang, Verknuepfung, Widerruf)
# bekommt ein Glied in der eigenen Ergebnis-Kette (el_ergebnis_kette) -- getrennt von Eintrags-, Bewertungs- und
# Buchungskette. Verknuepfungen Eintrag <-> Ergebnis: Tabellen hier, Logik mit Stufe EL2b.

class ElErgebnis(db.Model):
    """Ein Entwicklungsergebnis (6). Entwurf frei aenderbar; fest: Nummer ER-JJJJ-NNNN (lueckenlos je Rechtstraeger
    und Jahr des Ergebnis-Datums), unveraenderbar (Trigger), Kettenglied in el_ergebnis_kette. Lizenz, Stufe und die
    Schutzrecht-Angaben hier sind die ANFANGSWERTE; Aenderungen nur als ElErgebnisVorgang. Korrektur: Storno = Vorgang
    'storniert'; Berichtigung = neues Ergebnis mit ersetzt_id (das Storno entsteht in derselben Transaktion)."""
    __tablename__ = 'el_ergebnis'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_el_ergebnis_nr'),)
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    status = db.Column(db.String(8), nullable=False, default='entwurf')     # entwurf | fest
    jahr = db.Column(db.Integer, nullable=True)
    nr = db.Column(db.Integer, nullable=True)
    typ = db.Column(db.String(14), nullable=False)          # hardware | firmware | software | dokumentation | ...
    bezeichnung = db.Column(db.String(160), nullable=False)
    version = db.Column(db.String(60), nullable=True)
    datum = db.Column(db.Date, nullable=False)              # Freigabe-, Veroeffentlichungs- bzw. Anmeldedatum
    beschreibung = db.Column(db.String(500), nullable=True)
    vorgaenger_id = db.Column(db.Integer, db.ForeignKey('el_ergebnis.id'), nullable=True, index=True)
    ersetzt_id = db.Column(db.Integer, db.ForeignKey('el_ergebnis.id'), nullable=True, index=True)
    korrektur_grund = db.Column(db.String(300), nullable=True)
    lizenz = db.Column(db.String(40), nullable=False)       # SPDX-Kennung bzw. 'keine' | 'offen' | 'andere'
    lizenz_text = db.Column(db.String(200), nullable=True)  # nur bei 'andere'
    stufe = db.Column(db.String(12), nullable=False, default='intern')      # oeffentlich | intern | vertraulich
    sr_art = db.Column(db.String(16), nullable=True)        # patent | gebrauchsmuster | design | marke
    sr_amt = db.Column(db.String(8), nullable=True)         # dpma | epa | euipo | wipo | anderes
    sr_amt_text = db.Column(db.String(80), nullable=True)
    sr_status = db.Column(db.String(16), nullable=True)
    sr_aktenzeichen = db.Column(db.String(80), nullable=True)
    sr_anmeldedatum = db.Column(db.Date, nullable=True)
    sr_erteilungsdatum = db.Column(db.Date, nullable=True)
    sr_inhaber = db.Column(db.String(200), nullable=True)
    erfasst_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    erfasst_von = db.Column(db.String(80), nullable=True)
    festgeschrieben_am = db.Column(db.DateTime(timezone=True), nullable=True)
    festgeschrieben_von = db.Column(db.String(80), nullable=True)


class ElFundstelle(db.Model):
    """Fundstelle eines Ergebnisses: Git-Commit, Git-Tag, Release, DOI, Link, Datei (gespeichert, SHA-256) oder externe
    Datei (nur Name + SHA-256). Am festen Ergebnis nur nachtragen (nachgetragen = wahr, zusammen mit einem Vorgang
    'fundstelle_hinzu'), nie aendern/entfernen (Trigger); zurueckziehen = Vorgang 'fundstelle_zurueck'."""
    __tablename__ = 'el_fundstelle'
    id = db.Column(db.Integer, primary_key=True)
    ergebnis_id = db.Column(db.Integer, db.ForeignKey('el_ergebnis.id'), nullable=False, index=True)
    art = db.Column(db.String(14), nullable=False)          # commit | tag | release | doi | link | datei | datei_extern
    wert = db.Column(db.String(500), nullable=True)
    beschreibung = db.Column(db.String(300), nullable=True)
    original_name = db.Column(db.String(255), nullable=True)
    mime = db.Column(db.String(40), nullable=True)
    groesse = db.Column(db.Integer, nullable=True)
    sha256 = db.Column(db.String(64), nullable=True, index=True)
    pfad = db.Column(db.String(255), nullable=True)
    nachgetragen = db.Column(db.Boolean, nullable=False, default=False)
    angelegt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    angelegt_von = db.Column(db.String(80), nullable=True)


class ElErgebnisVorgang(db.Model):
    """Datierte Aenderung an einem festgeschriebenen Ergebnis (16.5): feld + neuer wert, gueltig ab, Grund. Nie
    aendern oder loeschen (Trigger); der Stand zu jedem Zeitpunkt ergibt sich aus Anfangswerten + Vorgaengen."""
    __tablename__ = 'el_ergebnis_vorgang'
    id = db.Column(db.Integer, primary_key=True)
    ergebnis_id = db.Column(db.Integer, db.ForeignKey('el_ergebnis.id'), nullable=False, index=True)
    feld = db.Column(db.String(20), nullable=False)
    wert = db.Column(db.String(200), nullable=True)
    wert_text = db.Column(db.String(200), nullable=True)    # Zusatz (Lizenz 'andere', Amt 'anderes')
    fundstelle_id = db.Column(db.Integer, db.ForeignKey('el_fundstelle.id'), nullable=True)
    gueltig_ab = db.Column(db.Date, nullable=False)
    grund = db.Column(db.String(300), nullable=False)
    am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)


class ElVerknuepfung(db.Model):
    """Eintrag <-> Ergebnis (6, viele-zu-viele). Nie aendern (Trigger); Widerruf als eigene Zeile. Eine Zeile je
    Jahresteil, immer gemeinsam angelegt/widerrufen. herkunft: erfassung (vorgemerkt, beim Festschreiben) |
    nachtraeglich | uebernahme (aus Berichtigung von Eintrag oder Ergebnis, uebernommen_von_id = fruehere Verknuepfung).
    Logik: omn/eigenleistung_verknuepfung.py (Stufe EL2b)."""
    __tablename__ = 'el_verknuepfung'
    id = db.Column(db.Integer, primary_key=True)
    eintrag_id = db.Column(db.Integer, db.ForeignKey('el_eintrag.id'), nullable=False, index=True)
    ergebnis_id = db.Column(db.Integer, db.ForeignKey('el_ergebnis.id'), nullable=False, index=True)
    nachtraeglich = db.Column(db.Boolean, nullable=False, default=False)
    herkunft = db.Column(db.String(14), nullable=False, default='nachtraeglich', server_default='nachtraeglich')
    uebernommen_von_id = db.Column(db.Integer, db.ForeignKey('el_verknuepfung.id'), nullable=True)
    grund = db.Column(db.String(300), nullable=True)
    am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)


class ElVerknuepfungWiderruf(db.Model):
    """Widerruf einer Verknuepfung mit Grund (statt einer nachtraeglich gesetzten Spalte „widerrufen am“). Nie aendern."""
    __tablename__ = 'el_verknuepfung_widerruf'
    id = db.Column(db.Integer, primary_key=True)
    verknuepfung_id = db.Column(db.Integer, db.ForeignKey('el_verknuepfung.id'), nullable=False, unique=True)
    grund = db.Column(db.String(300), nullable=False)
    am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)


class ElVormerkung(db.Model):
    """Entwurf -> Ergebnis vorgemerkt (Stufe EL2b). Frei aenderbar, solange der Eintrag Entwurf ist (Trigger lehnt
    Vormerkungen an festen Eintraegen ab); beim Festschreiben werden daraus Verknuepfungen, die Vormerkung entfaellt."""
    __tablename__ = 'el_vormerkung'
    __table_args__ = (db.UniqueConstraint('eintrag_id', 'ergebnis_id', name='uq_el_vormerkung'),)
    id = db.Column(db.Integer, primary_key=True)
    eintrag_id = db.Column(db.Integer, db.ForeignKey('el_eintrag.id'), nullable=False, index=True)
    ergebnis_id = db.Column(db.Integer, db.ForeignKey('el_ergebnis.id'), nullable=False, index=True)
    am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)


class ElErgebnisKette(db.Model):
    """Ergebnis-Kette: ein Glied je Ereignis (ergebnis = Festschreiben, vorgang, verknuepfung, widerruf), lueckenlos je
    Rechtstraeger, Pruefsumme ueber den Inhalt des Ereignisses + Vorgaenger. Nie aendern (Trigger). Grundlage fuer den
    externen Kettenanker in EL3."""
    __tablename__ = 'el_ergebnis_kette'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_el_ergebnis_kette'),)
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    kette_nr = db.Column(db.Integer, nullable=False)
    ereignis = db.Column(db.String(14), nullable=False)
    ergebnis_id = db.Column(db.Integer, db.ForeignKey('el_ergebnis.id'), nullable=True, index=True)
    vorgang_id = db.Column(db.Integer, db.ForeignKey('el_ergebnis_vorgang.id'), nullable=True)
    verknuepfung_id = db.Column(db.Integer, db.ForeignKey('el_verknuepfung.id'), nullable=True)
    widerruf_id = db.Column(db.Integer, db.ForeignKey('el_verknuepfung_widerruf.id'), nullable=True)
    am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    pruefsumme = db.Column(db.String(64), nullable=False)


# --- Eigenleistung Stufe EL3a (07.12.2026): Jahresstaende + externer Kettenanker (Spezifikation 8.2, 8.3, 15.1, 16.5;
# Umsetzungsplan EL3). Alle drei Tabellen werden nie geaendert oder geloescht (Trigger) -- nur neue Zeilen.

class ElJahresstand(db.Model):
    """Eingefrorener Jahresstand (Stand 1, 2, ... je Rechtstraeger + Jahr) oder Zwischenstand (eigene Nummern). Abgegrenzt ueber KETTENPOSITIONEN
    (Eintragskette bis Nr., Ergebnis-Kette bis Glied, BW-n, hoechste nachgereichte Nachweis-ID, hoechste
    Stufen-Vorgangs-ID), nicht ueber Uhrzeiten. schnappschuss = kanonisches JSON ({'daten', 'anzeige'}), daten ist aus
    den Vorgaengen bis zu diesen Positionen exakt rekonstruierbar. Eigene Kette ueber alle Staende (kette_nr)."""
    __tablename__ = 'el_jahresstand'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'jahr', 'art', 'nr', name='uq_el_jahresstand_nr'),
                      db.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_el_jahresstand_kette'))
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    jahr = db.Column(db.Integer, nullable=False)
    # 'jahresstand' (regulaer, ab 01.01. des Folgejahres, Stichtag 31.12.) oder 'zwischenstand' (im laufenden Jahr,
    # Stichtag = Tag des Einfrierens). Getrennte Nummerierung je Art; Zwischenstaende zaehlen nie als Jahresstand.
    art = db.Column(db.String(20), nullable=False, default='jahresstand')
    stichtag = db.Column(db.Date, nullable=False)
    nr = db.Column(db.Integer, nullable=False)
    kette_nr = db.Column(db.Integer, nullable=False)
    vorgaenger_id = db.Column(db.Integer, db.ForeignKey('el_jahresstand.id'), nullable=True)
    grund = db.Column(db.String(500), nullable=True)            # Pflicht bei Folgestaenden
    eintrag_kette_bis = db.Column(db.Integer, nullable=False)
    ergebnis_kette_bis = db.Column(db.Integer, nullable=False)
    bw_nr = db.Column(db.Integer, nullable=True)
    nachweis_bis = db.Column(db.Integer, nullable=False)        # hoechste nachgereichte Nachweis-ID
    stufe_bis = db.Column(db.Integer, nullable=False)           # hoechste Stufen-Vorgangs-ID
    schnappschuss = db.Column(db.Text, nullable=False)
    schnappschuss_sha = db.Column(db.String(64), nullable=False)
    veraenderung = db.Column(db.Text, nullable=True)            # JSON, Veraenderung zum Vorgaenger (ab Stand 2)
    pruefsumme = db.Column(db.String(64), nullable=False)
    angelegt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    angelegt_von = db.Column(db.String(80), nullable=True)


class ElAnker(db.Model):
    """Taeglicher externer Kettenanker der Eigenleistung (8.3, 15.1): Ende (Nr. + Pruefsumme) von Eintragskette,
    Ergebnis-Kette, BW-Kette und Kette der Jahresstaende, dazu Listen-Pruefsummen ueber nachgereichte Nachweise und
    Stufen-Vorgaenge (Auflage EL1a). Nie aendern (Trigger); der Versand steht in ElAnkerVersand."""
    __tablename__ = 'el_anker'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'datum', name='uq_el_anker'),)
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    datum = db.Column(db.Date, nullable=False)                  # Kalendertag Europe/Berlin
    eintrag_nr = db.Column(db.Integer, nullable=False)
    eintrag_pruefsumme = db.Column(db.String(64), nullable=True)
    ergebnis_nr = db.Column(db.Integer, nullable=False)
    ergebnis_pruefsumme = db.Column(db.String(64), nullable=True)
    bw_nr = db.Column(db.Integer, nullable=False)
    bw_pruefsumme = db.Column(db.String(64), nullable=True)
    stand_nr = db.Column(db.Integer, nullable=False)
    stand_pruefsumme = db.Column(db.String(64), nullable=True)
    nachweis_bis = db.Column(db.Integer, nullable=False)
    nachweis_anzahl = db.Column(db.Integer, nullable=False)
    nachweis_liste = db.Column(db.String(64), nullable=False)
    stufe_bis = db.Column(db.Integer, nullable=False)
    stufe_anzahl = db.Column(db.Integer, nullable=False)
    stufe_liste = db.Column(db.String(64), nullable=False)
    erstellt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    # Stufe EL3c1: Mappen-Wurzel = Wurzel des gesalzenen Hash-Baums ueber die ersten blatt_anzahl Blaetter (el_blatt)
    # nach Verfahren wurzel_verfahren (omn/mappen_baum.py). Bei Ankern von vor EL3c1 leer.
    blatt_anzahl = db.Column(db.Integer, nullable=True)
    wurzel = db.Column(db.String(64), nullable=True)
    wurzel_verfahren = db.Column(db.Integer, nullable=True)
    # Stufe EL4a (08.12.2026): Ende der Kette der Eigenleistungs-Veroeffentlichungen (leer, solange es keine gibt)
    veroeffentlichung_nr = db.Column(db.Integer, nullable=True)
    veroeffentlichung_pruefsumme = db.Column(db.String(64), nullable=True)


class ElAnkerVersand(db.Model):
    """Wann ein Eigenleistungs-Anker per Mail an Robby ging (eigene Zeile, damit el_anker unveraenderbar bleibt)."""
    __tablename__ = 'el_anker_versand'
    id = db.Column(db.Integer, primary_key=True)
    anker_id = db.Column(db.Integer, db.ForeignKey('el_anker.id'), nullable=False, index=True)
    versendet_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)


class ElMappe(db.Model):
    """Protokoll je Export (Stufe EL3b, art 'export') bzw. spaeter je Nachweismappe (EL3c): Auswahl, Inhaltsuebersicht
    mit Stufen damals/heute, Pruefsummen der Dateien, des Manifests und des Pakets, Zweck. Nie UPDATE/DELETE (Trigger,
    omn/eigenleistung_schutz.py). Das Paket selbst wird nicht gespeichert."""
    __tablename__ = 'el_mappe'
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    art = db.Column(db.String(10), nullable=False)                  # export | mappe
    umfang = db.Column(db.String(10), nullable=False)               # jahr | gesamt (export)
    jahr = db.Column(db.Integer, nullable=True)
    stand_id = db.Column(db.Integer, db.ForeignKey('el_jahresstand.id'), nullable=True)
    aktuell = db.Column(db.Boolean, nullable=False, default=False)  # enthaelt „aktueller Stand, nicht eingefroren“
    titel = db.Column(db.String(200), nullable=False)
    dateiname = db.Column(db.String(120), nullable=False)
    auswahl = db.Column(db.Text, nullable=False)                    # JSON: enthaltene Punkte der Uebersicht
    uebersicht = db.Column(db.Text, nullable=False)                 # JSON: jeder Punkt mit Stufe damals/heute, enthalten
    uebersicht_sha = db.Column(db.String(64), nullable=False)
    dateien = db.Column(db.Text, nullable=False)                    # JSON: {datei: sha256}
    manifest_sha = db.Column(db.String(64), nullable=False)         # SHA-256 von pruefsummen.sha256
    paket_sha = db.Column(db.String(64), nullable=False)            # SHA-256 der ZIP-Datei
    zweck = db.Column(db.String(500), nullable=True)
    summen = db.Column(db.String(20), nullable=True)      # 'gefiltert' | 'vollstaendig' (Export)
    vertraulich_anzahl = db.Column(db.Integer, nullable=False, default=0)
    vertraulich_bestaetigt = db.Column(db.Boolean, nullable=False, default=False)
    platzhalter_anzahl = db.Column(db.Integer, nullable=False, default=0)
    angelegt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    angelegt_von = db.Column(db.String(80), nullable=True)


class ElBlatt(db.Model):
    """Stufe EL3c1 (07.12.2026): ein Blatt der Mappen-Wurzel je unveraenderlichem Baustein (Eintrag, Rueckfrage-
    Begruendung, Nachweis, Stufen-Vorgang, Glied der Ergebnis-Kette, Fundstelle, Satzversion, Bewertungsversion,
    Jahresstand + interner Teil). position = lueckenlos je Rechtstraeger in Entstehungsreihenfolge; salz = geheimer
    Zufallswert (32 Byte hex); blatt = SHA-256 nach omn/mappen_baum.py. bezug_id = Zeile der Quelltabelle (nur intern,
    nie im Blattinhalt). Nie UPDATE/DELETE (Trigger el_blatt_schutz). Logik: omn/eigenleistung_blatt.py."""
    __tablename__ = 'el_blatt'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'position', name='uq_el_blatt_position'),
                      db.UniqueConstraint('rechtstraeger_id', 'art', 'bezug_id', name='uq_el_blatt_bezug'))
    id = db.Column(db.Integer, primary_key=True)
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False)
    art = db.Column(db.String(20), nullable=False)
    bezug_id = db.Column(db.Integer, nullable=False)
    schluessel = db.Column(db.String(80), nullable=False)
    verfahren = db.Column(db.Integer, nullable=False)
    salz = db.Column(db.String(64), nullable=False)
    blatt = db.Column(db.String(64), nullable=False)
    angelegt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)


# --- Stufe B4a/EL4a (08.12.2026; Umsetzungsplan Kontrollzentrum Buchhaltung/B4_EL4_Umsetzungsplan.md, freigegeben mit
# P1-P6): Veroeffentlichungsstaende fuer die Seite „Finanzen & Transparenz“. Finanzen und Eigenleistung in GETRENNTEN
# Tabellen (die Ebenen bleiben getrennt, Spezifikation EL 2). Alle vier Tabellen: nie UPDATE/DELETE (Trigger) -- ein
# Stand wird nur durch einen neuen ersetzt, ein Rueckzug ist ein eigener Vorgang. Logik: omn/veroeffentlichung.py.

class _VeroeffentlichungsStand:
    """Gemeinsame Spalten. oeffentlich = genau die Zahlen der Seite (gerundet); zusammensetzung = NUR INTERN, je
    oeffentlicher Zahl die exakten Beitraege der Bausteine (Grundlage der Rueckrechnungspruefung, P1/P4); pruefbericht
    = Ergebnis der Pruefung (NUR INTERN); optionen = Auswahl beim Freigeben; positionen = Kettenpositionen, aus denen
    der Stand exakt neu berechnet werden kann. pruefsumme = SHA-256 ueber alles (auch die SHA-256 der Dateien) und die
    Pruefsumme des Vorgaengers (interne Integritaet, P4)."""
    id = db.Column(db.Integer, primary_key=True)
    jahr = db.Column(db.Integer, nullable=False)
    nr = db.Column(db.Integer, nullable=False)                   # je Rechtstraeger + Jahr fortlaufend
    kette_nr = db.Column(db.Integer, nullable=False)             # je Rechtstraeger ueber alle Jahre
    art = db.Column(db.String(12), nullable=False)               # vorlaeufig | endgueltig
    stichtag = db.Column(db.Date, nullable=False)
    positionen = db.Column(db.Text, nullable=False)
    oeffentlich = db.Column(db.Text, nullable=False)
    zusammensetzung = db.Column(db.Text, nullable=False)
    pruefbericht = db.Column(db.Text, nullable=False)
    optionen = db.Column(db.Text, nullable=False)
    hinweis = db.Column(db.Text, nullable=True)                  # JSON {sprache: text}, optional
    pruefsumme = db.Column(db.String(64), nullable=False)
    freigegeben_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    freigegeben_von = db.Column(db.String(80), nullable=True)


class FinVeroeffentlichung(_VeroeffentlichungsStand, db.Model):
    __tablename__ = 'fin_veroeffentlichung'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_fin_veroeffentlichung_nr'),
                      db.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_fin_veroeffentlichung_kette'))
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    vorgaenger_id = db.Column(db.Integer, db.ForeignKey('fin_veroeffentlichung.id'), nullable=True)
    jahresabschluss_id = db.Column(db.Integer, db.ForeignKey('fin_jahresabschluss.id'), nullable=True)


class ElVeroeffentlichung(_VeroeffentlichungsStand, db.Model):
    __tablename__ = 'el_veroeffentlichung'
    __table_args__ = (db.UniqueConstraint('rechtstraeger_id', 'jahr', 'nr', name='uq_el_veroeffentlichung_nr'),
                      db.UniqueConstraint('rechtstraeger_id', 'kette_nr', name='uq_el_veroeffentlichung_kette'))
    rechtstraeger_id = db.Column(db.Integer, db.ForeignKey('rechtstraeger.id'), nullable=False, index=True)
    vorgaenger_id = db.Column(db.Integer, db.ForeignKey('el_veroeffentlichung.id'), nullable=True)
    jahresstand_id = db.Column(db.Integer, db.ForeignKey('el_jahresstand.id'), nullable=False)


class VeroeffentlichungDatei(db.Model):
    """Eine veroeffentlichte Datei (JSON je Stand, PDF je Sprache), beim Freigeben EINMAL erzeugt und gespeichert --
    ausgeliefert werden genau diese Bytes; sha256 = die oeffentliche, nachrechenbare Pruefsumme (P4)."""
    __tablename__ = 'veroeffentlichung_datei'
    __table_args__ = (db.UniqueConstraint('bereich', 'stand_id', 'art', 'sprache', name='uq_veroeffentlichung_datei'),)
    id = db.Column(db.Integer, primary_key=True)
    bereich = db.Column(db.String(4), nullable=False)            # fin | el
    stand_id = db.Column(db.Integer, nullable=False, index=True)
    art = db.Column(db.String(8), nullable=False)                # json | pdf
    sprache = db.Column(db.String(2), nullable=False)            # de/en/nl/fr/es; '--' bei sprachneutralen Dateien
    name = db.Column(db.String(120), nullable=False)
    inhalt = db.Column(db.LargeBinary, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    angelegt_am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)


class VeroeffentlichungRueckzug(db.Model):
    """Rueckzug eines Stands (P3): protokollierter Vorgang mit Grund. Der Stand selbst bleibt unveraendert gespeichert
    und verankert; oeffentlich wird er (ab B4b) nicht mehr ausgeliefert -- weder HTML noch Adresse, PDF oder JSON."""
    __tablename__ = 'veroeffentlichung_rueckzug'
    __table_args__ = (db.UniqueConstraint('bereich', 'stand_id', name='uq_veroeffentlichung_rueckzug'),)
    id = db.Column(db.Integer, primary_key=True)
    bereich = db.Column(db.String(4), nullable=False)
    stand_id = db.Column(db.Integer, nullable=False, index=True)
    anlass = db.Column(db.String(20), nullable=False)            # vertraulichkeit | datenschutz | fehler
    grund = db.Column(db.String(500), nullable=False)
    am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)


class VeroeffentlichungWiederfreigabe(db.Model):
    """Ausdrueckliche Wiederfreigabe eines automatisch gesperrten Stands (P9, Stufe EL4b). Die Sperre selbst ist nicht
    gespeichert, sondern ergibt sich aus der unveraenderlichen Ergebnis-Kette: jede Stufenaenderung weg von „oeffentlich“
    nach Position ergebnis_kette sperrt -- ein erneuter Stufenwechsel hebt sie deshalb nie auf. Eine Wiederfreigabe
    gilt nur fuer Aenderungen bis zu ihrer Position. Nie aendern oder loeschen (Trigger)."""
    __tablename__ = 'veroeffentlichung_wiederfreigabe'
    id = db.Column(db.Integer, primary_key=True)
    bereich = db.Column(db.String(4), nullable=False)
    stand_id = db.Column(db.Integer, nullable=False, index=True)
    ergebnis_kette = db.Column(db.Integer, nullable=False)
    grund = db.Column(db.String(500), nullable=False)
    am = db.Column(db.DateTime(timezone=True), nullable=False, default=_sz_jetzt)
    von = db.Column(db.String(80), nullable=True)
