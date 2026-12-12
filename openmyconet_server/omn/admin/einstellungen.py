"""Admin: Einstellungen (/admin/einstellungen), seit 03.12.2026 (Stufe A, Spezifikation im Kontrollzentrum
03_Website_Backend/Buchhaltung). Nur Superadmin. Jede Aenderung einzeln im Audit-Log mit altem und neuem Wert;
Einschalten von „Zahlungen + Rechnungen freigegeben“ und (seit B4a) „Wert der Eigenleistung veröffentlichen“ nur
mit Grundlage (Pflichtfeld, E.GRUNDLAGE)."""
import os
import tempfile
from datetime import date
from types import SimpleNamespace

from flask import flash, redirect, render_template, request, send_file, session, url_for

from omn import einstellungen as E
from omn import sporist
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.extensions import db


def _gruppen():
    return [(titel, [(s, d) for s, d in E.EINSTELLUNGEN.items() if d.gruppe == g]) for g, titel in E.GRUPPEN]


@admin_bp.route('/admin/einstellungen', methods=['GET', 'POST'])
@role_required('superadmin')
def einstellungen_admin():
    if request.method == 'POST':
        neu, fehler = {}, []
        grundlagen = set(E.GRUNDLAGE.values())
        for schluessel in E.EINSTELLUNGEN:
            if schluessel in grundlagen:
                continue
            try:
                neu[schluessel] = E.eingabe_lesen(schluessel, request.form.get(schluessel))
            except ValueError as f:
                fehler.append(str(f))
        if not fehler and neu['sporist_beitrag_min'] > neu['sporist_beitrag_max']:
            fehler.append('Jahresbeitrag: „mindestens“ darf nicht größer sein als „höchstens“.')
        if not fehler and neu['rechnung_hinweis_art'] == 'eigen' and not neu['rechnung_hinweis_text']:
            fehler.append('Bei „eigener Text“ bitte den Hinweistext eintragen.')
        einschalten = {}
        for schalter, feld in E.GRUNDLAGE.items():
            if neu.get(schalter) and not E.wert(schalter):
                einschalten[schalter] = (request.form.get(feld) or '').strip()[:300]
                if not fehler and len(einschalten[schalter]) < 10:
                    fehler.append(f'Zum Einschalten von „{E.EINSTELLUNGEN[schalter].titel}“ bitte die Grundlage '
                                  'angeben (z. B. „Auskunft … vom …“).')
        if 'transparenz_sichtbar' in einschalten and not fehler:
            from omn import transparenz
            if not transparenz.gueltige_staende():
                fehler.append('„Finanzen & Transparenz“ lässt sich erst einschalten, wenn mindestens ein gültiger '
                              'Veröffentlichungsstand da ist.')
        if fehler:
            for f in fehler:
                flash(f, 'error')
            return _seite(request.form), 400
        von = session.get('admin_username', '')
        geaendert = []
        for schluessel, w in neu.items():
            if w != E.wert(schluessel):
                alt = E.setzen(schluessel, w, von)
                geaendert.append((schluessel, alt, w))
        for schalter, grundlage in einschalten.items():
            E.setzen(E.GRUNDLAGE[schalter], grundlage, von)
        db.session.commit()
        for schluessel, alt, w in geaendert:
            ziel = f'{schluessel}: {E.anzeige(schluessel, alt)} → {E.anzeige(schluessel, w)}'
            if schluessel in einschalten:
                ziel += f' (Grundlage: {einschalten[schluessel]})'
            protokollieren('einstellung_geaendert', ziel)
        flash(f'{len(geaendert)} Einstellung(en) gespeichert.' if geaendert else 'Keine Änderung.', 'info')
        return redirect(url_for('admin.einstellungen_admin'))
    return _seite(None)


def _seite(form):
    from omn.foerderer import steuer_angaben
    jahr = sporist.heute_berlin().year
    return render_template('einstellungen_admin.html', gruppen=_gruppen(), E=E, form=form, jahr=jahr,
                           plaetze=sporist.plaetze_stand(jahr), steuer=steuer_angaben())


@admin_bp.route('/admin/einstellungen/probe-rechnung')
@role_required('superadmin')
def probe_rechnung():
    """Probe-PDF mit dem aktuell eingestellten Hinweis (aendert nichts, keine Rechnungsnummer)."""
    from omn.foerderer import _rechnung_pdf_erzeugen
    beispiel = SimpleNamespace(firma='Beispiel GmbH', ansprechpartner='Erika Muster', land='DE',
                               rechnungsanschrift='Musterstraße 1\n12345 Musterstadt', email='rechnung@example.com',
                               website='', bezahlt_am=None)
    fd, pfad = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    heute = date.today().strftime('%d.%m.%Y')
    _rechnung_pdf_erzeugen(beispiel, 'PROBE', 100.0, '', pfad=pfad,
                           leistung=f'Sporist-Eintrag OpenMycoNet, {heute} (PROBE, keine echte Rechnung)',
                           bezahlt_text='PROBE - keine Rechnung.', schluss='Probe-Rechnung aus den Einstellungen.')
    return send_file(pfad, mimetype='application/pdf', download_name='Probe-Rechnung.pdf')
