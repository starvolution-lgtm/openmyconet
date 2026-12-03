"""Verwaltung der Bewerbungen und der Foerderer-/Kooperations-Eintraege."""
from flask import render_template, request, session

from omn import kollaboration, sporist
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.extensions import db
from omn.foerderer import steuer_angaben
from omn.models import Bewerbung, Foerderer, Knoten, SporistZahlung
from omn.roles import hyphist_setzen, nutzer_finden_oder_anlegen, sporist_setzen
from omn.zeit import utcnow

BEWERBUNG_STATUS = ['neu', 'in_pruefung', 'angenommen', 'abgelehnt', 'warteliste']


@admin_bp.route('/admin/bewerbungen', methods=['GET', 'POST'])
@role_required('superadmin')
def bewerbungen_admin():
    nachricht = None
    fehler = None
    if request.method == 'POST':
        bewerbung_id = request.form.get('bewerbung_id', type=int)
        bewerbung = Bewerbung.query.get(bewerbung_id) if bewerbung_id else None
        if not bewerbung:
            fehler = 'Bewerbung nicht gefunden.'
        elif request.form.get('action') == 'delete':
            nachricht = f'Bewerbung #{bewerbung.id} ({bewerbung.name or bewerbung.email}) gelöscht.'
            db.session.delete(bewerbung)
            db.session.commit()
            protokollieren('bewerbung_geloescht', f'Bewerbung #{bewerbung_id}')
        else:
            neuer_status = request.form.get('status', '').strip()
            if neuer_status not in BEWERBUNG_STATUS:
                fehler = 'Ungültiger Status.'
            else:
                if bewerbung.status != neuer_status:
                    bewerbung.status_geaendert_am = utcnow()  # Beginn der Loeschfrist bei Absage
                bewerbung.status = neuer_status
                db.session.commit()
                protokollieren('bewerbung_status', f'Bewerbung #{bewerbung.id}: {neuer_status}')
                nachricht = f'Status von Bewerbung #{bewerbung.id} auf "{neuer_status}" gesetzt.'

    bewerbungen_liste = Bewerbung.query.order_by(Bewerbung.erstellt_am.desc()).all()
    knoten_liste = Knoten.query.filter_by(aktiv=True).all()
    return render_template('bewerbungen_admin.html',
        bewerbungen_liste=bewerbungen_liste,
        knoten_liste=knoten_liste,
        status_optionen=BEWERBUNG_STATUS,
        nachricht=nachricht,
        fehler=fehler
    )


# --- Förderer/Kooperationen ---

@admin_bp.route('/admin/foerderer', methods=['GET', 'POST'])
@role_required('superadmin')
def foerderer_admin():
    nachricht = None
    fehler = None
    if request.method == 'POST':
        foerderer_id = request.form.get('foerderer_id', type=int)
        eintrag = Foerderer.query.get(foerderer_id) if foerderer_id else None
        if not eintrag:
            fehler = 'Eintrag nicht gefunden.'
        elif request.form.get('action') == 'delete':
            nachricht = f'Eintrag "{eintrag.firma}" gelöscht.'
            # CASCADE loescht nur die Anhang-Zeilen des Kollaborationsbereichs,
            # die Dateien selbst entfernen wir nach dem Commit (seit 25.10.2026).
            anhang_pfade = kollaboration.kontext_anhang_pfade(eintrag)
            db.session.delete(eintrag)
            db.session.commit()
            kollaboration.dateien_entfernen(anhang_pfade)
            protokollieren('foerderer_geloescht', f'#{foerderer_id} {eintrag.firma}')
        elif request.form.get('action') == 'activate' and eintrag.typ == 'kooperation':
            # Nur Kooperationen; Sporist-Eintraege werden nur ueber eine Zahlung aktiv (sporist.py).
            # Der alte Foerderer-Weg (pending/zahlung_eingegangen) ist seit 30.11.2026 entfernt.
            eintrag.status = 'active'
            eintrag.aktiviert_am = utcnow()
            eintrag.status_geaendert_am = utcnow()
            # Freigabe ist der Rollen-Upgrade-Zeitpunkt: bei Kooperation -> hyphist,
            # bei Foerderer -> sporist (deckt manuelle Aktivierung ohne PayPal-IPN
            # ab, z.B. Ueberweisung statt Online-Zahlung).
            nutzer = nutzer_finden_oder_anlegen(
                eintrag.ansprechpartner or eintrag.firma, eintrag.email, sprache='de',
            )
            (hyphist_setzen if eintrag.typ == 'kooperation' else sporist_setzen)(nutzer)
            # Eindeutige Zuordnung fuer den Kollaborationsbereich festhalten.
            if nutzer and eintrag.nutzer_id is None:
                eintrag.nutzer_id = nutzer.id
            db.session.commit()
            protokollieren('foerderer_freigegeben', f'#{eintrag.id} {eintrag.firma}')
            nachricht = f'"{eintrag.firma}" ist jetzt live auf der Fördererseite.'
        elif request.form.get('action') == 'annehmen' and eintrag.typ == 'foerderer' \
                and eintrag.status in ('eingereicht', 'vorgemerkt'):
            # Sporist-Ablauf (27.11.2026): Annahme -> Platz reservieren + Mail mit Link zur Zahlungsseite
            try:
                sporist.annehmen(eintrag)
            except sporist.PlatzFehler as f:
                fehler = f'„{eintrag.firma}“ nicht angenommen: {f}'
            else:
                protokollieren('sporist_angenommen', f'#{eintrag.id} {eintrag.firma}')
                nachricht = (f'"{eintrag.firma}" angenommen, Platz reserviert bis '
                             f'{(sporist.heute_berlin() + sporist.zahlungsfrist()).strftime("%d.%m.%Y")}. '
                             'Die Mail mit dem Link zur Zahlungsseite ist verschickt.')
        elif request.form.get('action') == 'vormerkung_loeschen' and eintrag.status == 'vorgemerkt':
            from omn.aufbewahrung import _logo_pfade
            pfade = _logo_pfade(eintrag.logo_datei)
            db.session.delete(eintrag)
            db.session.commit()
            kollaboration.dateien_entfernen(pfade)
            protokollieren('sporist_vormerkung_geloescht', f'#{foerderer_id} {eintrag.firma}')
            nachricht = f'Vormerkung "{eintrag.firma}" gelöscht (mit Logo).'
        elif request.form.get('action') == 'ueberweisung' and eintrag.typ == 'foerderer' \
                and eintrag.status in ('angenommen', 'active', 'abgelaufen'):
            from omn import zahlungseingang as Z
            from omn.buchhaltung import BuchungsFehler, betrag_lesen, datum_lesen
            try:
                cent = betrag_lesen(request.form.get('betrag'))
                datum = (datum_lesen(request.form.get('datum'), pflicht=False, was='Datum laut Kontoauszug')
                         or sporist.heute_berlin())
                e = Z.ueberweisung_erfassen(eintrag, cent, datum, session.get('admin_username') or 'admin')
            except (BuchungsFehler, Z.EingangFehler) as f:
                fehler = f'Überweisung nicht erfasst: {f}'
            else:
                b = Z.haupt_buchung(e)
                protokollieren('sporist_ueberweisung', f'#{eintrag.id} {eintrag.firma} {cent / 100:.2f} {e.zustand}')
                if b is not None and b.quelle == 'sporist_zahlung':
                    zahlung = db.session.get(SporistZahlung, int(b.quelle_ref))
                    nachricht = (f'Überweisung über {cent / 100:.2f} € verbucht: "{eintrag.firma}" ist veröffentlicht '
                                 f'bis {zahlung.zeitraum_bis.strftime("%d.%m.%Y")}. Rechnung '
                                 f'{zahlung.rechnung_nr or "(folgt)"} und Mail an {eintrag.email} – Stand unter '
                                 'Buchhaltung → Zahlungseingänge.')
                elif e.zustand == 'fehler':
                    fehler = f'Überweisung gespeichert, aber nicht verbucht: {e.letzter_fehler}'
                else:
                    fehler = (f'Überweisung über {cent / 100:.2f} € als ungeklärter Eingang gebucht: {e.grund} '
                              'Bitte unter Buchhaltung → Zahlungseingänge klären.')
        elif request.form.get('action') == 'anschrift' and eintrag.typ == 'foerderer':
            # Rechnungsanschrift nachtragen/korrigieren (02.12.2026); gilt fuer kuenftige Rechnungen.
            from omn.foerderer import _anschrift
            eintrag.rechnungsanschrift = _anschrift(request.form.get('rechnungsanschrift'))
            db.session.commit()
            protokollieren('sporist_anschrift', f'#{eintrag.id} {eintrag.firma}')
            nachricht = f'Rechnungsanschrift von "{eintrag.firma}" gespeichert.'
        elif request.form.get('action') == 'reject':
            eintrag.status = 'rejected'
            eintrag.status_geaendert_am = utcnow()
            db.session.commit()
            protokollieren('foerderer_abgelehnt', f'#{eintrag.id} {eintrag.firma}')
            nachricht = f'"{eintrag.firma}" wurde abgelehnt.'
            if eintrag.paypal_txn_id and not eintrag.rechnung_nr:
                nachricht += (f' Achtung: Die Zahlung ({eintrag.betrag:.2f} €, PayPal-Transaktion '
                              f'{eintrag.paypal_txn_id}) ist schon eingegangen — bitte in PayPal erstatten.')
        else:
            fehler = 'Ungültige Aktion.'

    return _ansicht(nachricht, fehler)


# Reiter der Verwaltung (Entwurf 6, 03.12.2026): (Schluessel, Titel, Filter)
ANSICHTEN = [
    ('anfragen', 'Anfragen', lambda f: f.status in ('eingereicht', 'pending', 'zahlung_eingegangen')),
    ('angenommen', 'Angenommen', lambda f: f.status == 'angenommen'),
    ('aktiv', 'Aktiv', lambda f: f.typ == 'foerderer' and f.status == 'active'),
    ('vorgemerkt', 'Vorgemerkt', lambda f: f.status == 'vorgemerkt'),
    ('abgelaufen', 'Abgelaufen / verfallen', lambda f: f.typ == 'foerderer'
     and f.status in ('abgelaufen', 'verfallen', 'rejected')),
    ('hyphists', 'Hyphists', lambda f: f.typ == 'kooperation' and f.status != 'pending'),
]
HANDLUNG = ('anfragen', 'vorgemerkt')   # Reiter mit Zaehler-Hervorhebung, aelteste zuerst


def _ansicht(nachricht, fehler):
    from omn import einstellungen as E
    from omn import laender
    from omn.models import SporistZahlung
    alle = Foerderer.query.order_by(Foerderer.erstellt_am.asc()).all()
    reiter = [(schluessel, titel, [f for f in alle if passt(f)]) for schluessel, titel, passt in ANSICHTEN]
    gewaehlt = request.args.get('ansicht')
    if gewaehlt not in {r[0] for r in reiter}:
        gewaehlt = next((r[0] for r in reiter if r[0] in HANDLUNG and r[2]), 'aktiv')
    liste = next(r[2] for r in reiter if r[0] == gewaehlt)
    if gewaehlt not in HANDLUNG:
        liste = list(reversed(liste))
    zahlungen = {}
    for z in SporistZahlung.query.order_by(SporistZahlung.bezahlt_am.desc()).all():
        zahlungen.setdefault(z.foerderer_id, []).append(z)
    jahr = sporist.heute_berlin().year
    unten, oben = sporist.beitrag_grenzen()
    return render_template(
        'foerderer_admin.html', liste=liste, reiter=reiter, gewaehlt=gewaehlt, handlung=HANDLUNG,
        nachricht=nachricht, fehler=fehler, zahlungen=zahlungen, min_betrag=unten, max_betrag=oben,
        jahr=jahr, heute_iso=sporist.heute_berlin().isoformat(), plaetze=sporist.plaetze_stand(jahr), umsatz=sporist.umsatz_stand(jahr),
        freigegeben=E.zahlungen_freigegeben(), annehmen={f.id: sporist.annehmen_moeglich(f) for f in liste},
        land_name=laender.name, frist_tage=sporist.zahlungsfrist().days,
        # Steuernummer-Hinweis nur noch, wenn Beitraege ueber 250 EUR erlaubt sind (Rechnung ueber Kleinbetrag)
        steuer_fehlt=oben > 250 and not steuer_angaben())
