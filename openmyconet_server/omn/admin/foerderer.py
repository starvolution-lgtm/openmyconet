"""Verwaltung der Bewerbungen und der Foerderer-/Kooperations-Eintraege."""
from flask import render_template, request

from omn import kollaboration, sporist
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.extensions import db
from omn.foerderer import steuer_angaben
from omn.models import Bewerbung, Foerderer, Knoten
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
        elif request.form.get('action') == 'annehmen' and eintrag.typ == 'foerderer'                 and eintrag.status == 'eingereicht':
            # Neuer Sporist-Ablauf (27.11.2026): Annahme -> Mail mit Link zur Zahlungsseite
            sporist.annehmen(eintrag)
            protokollieren('sporist_angenommen', f'#{eintrag.id} {eintrag.firma}')
            nachricht = f'"{eintrag.firma}" angenommen. Die Mail mit dem Link zur Zahlungsseite ist verschickt.'
        elif request.form.get('action') == 'ueberweisung' and eintrag.typ == 'foerderer'                 and eintrag.status in ('angenommen', 'active', 'abgelaufen'):
            betrag = request.form.get('betrag', type=float)
            if not betrag or betrag < sporist.MIN_BETRAG:
                fehler = f'Bitte den eingegangenen Betrag angeben (mindestens {sporist.MIN_BETRAG} €).'
            else:
                zahlung = sporist.zahlung_verbuchen(eintrag, betrag, 'ueberweisung')
                protokollieren('sporist_ueberweisung', f'#{eintrag.id} {eintrag.firma} {betrag:.2f} '
                               f'{zahlung.rechnung_nr}')
                nachricht = (f'Überweisung über {betrag:.2f} € verbucht: "{eintrag.firma}" ist veröffentlicht '
                             f'bis {zahlung.zeitraum_bis.strftime("%d.%m.%Y")}, Rechnung {zahlung.rechnung_nr} '
                             f'an {eintrag.email} geschickt.')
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

    liste = Foerderer.query.order_by(
        db.case((Foerderer.status.in_(['eingereicht', 'pending', 'zahlung_eingegangen']), 0),
                (Foerderer.status == 'angenommen', 1), else_=2),
        Foerderer.erstellt_am.desc()
    ).all()
    from omn.models import SporistZahlung
    zahlungen = {}
    for z in SporistZahlung.query.order_by(SporistZahlung.bezahlt_am.desc()).all():
        zahlungen.setdefault(z.foerderer_id, []).append(z)
    return render_template('foerderer_admin.html', liste=liste, nachricht=nachricht, fehler=fehler,
                           zahlungen=zahlungen, min_betrag=sporist.MIN_BETRAG,
                           steuer_fehlt=not steuer_angaben())
