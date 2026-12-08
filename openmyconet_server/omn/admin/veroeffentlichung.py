"""Admin: Veroeffentlichung „Finanzen & Transparenz“ -- Stufe B4a/EL4a (08.12.2026; Umsetzungsplan B4/EL4 mit P1-P6).
Logik: omn/veroeffentlichung.py (+ _fin / _el).

Zwei getrennte Freigaben (Antwort 1): Finanzen unter /admin/buchhaltung/veroeffentlichung, Eigenleistung unter
/admin/eigenleistung/veroeffentlichung. Nur Superadmin. Die Vorschau ist GET und aendert nichts; die Auswahl dort kann
nur STRENGER machen (zusaetzlich zusammenfassen/ausblenden, P1). Freigeben und Zurueckziehen nur per POST mit CSRF und
Audit-Log. Bis Stufe B4b/EL4b lehnt das Freigeben ab: ein Stand entsteht nur vollstaendig mit allen Dateien (P5)."""
import json

from flask import abort, flash, redirect, request, url_for

from omn import buchhaltung as B
from omn import eigenleistung_jahresstand as JS
from omn import veroeffentlichung as V
from omn import veroeffentlichung_el as VE
from omn import veroeffentlichung_fin as VF
from omn.admin.audit import protokollieren
from omn.admin.buchhaltung import _rt as _fin_rt
from omn.admin.buchhaltung import _seite as _fin_seite
from omn.admin.core import admin_bp, role_required
from omn.admin.eigenleistung import _rt as _el_rt
from omn.admin.eigenleistung import _seite as _el_seite
from omn.admin.eigenleistung import _von
from omn.extensions import db
from omn.models import ElJahresstand


def _zahl(roh):
    roh = (roh or '').strip()
    return int(roh) if roh.isdigit() else None


def _staende_liste(bereich, rt):
    erg = []
    for s in reversed(V.staende(bereich, rt)):
        erg.append({'s': s, 'rueckzug': V.rueckzug_von(bereich, s), 'oeffentlich': json.loads(s.oeffentlich),
                    'bericht': json.loads(s.pruefbericht), 'dateien': V.dateien_von(bereich, s)})
    return erg


def _fin_optionen(q):
    return VF.optionen_lesen({'eigene_frei': q.get('eigene_frei') == '1', 'weitere_e': q.getlist('weitere_e'),
                              'weitere_a': q.getlist('weitere_a'), 'aus': q.getlist('aus')})


def _el_optionen(q):
    return VE.optionen_lesen({'zeige_stunden': q.get('zeige_stunden') == '1', 'zeige_wert': q.get('zeige_wert') == '1',
                              'aus': q.getlist('aus')})


# --------------------------------------------------------------------------------------------------------------
# Finanzen
# --------------------------------------------------------------------------------------------------------------

def _fin_jahr(rt, roh):
    jahr = _zahl(roh) or B.heute().year
    if not (2000 <= jahr <= B.heute().year):
        abort(404)
    return jahr


@admin_bp.route('/admin/buchhaltung/veroeffentlichung')
@role_required('superadmin')
def buchhaltung_veroeffentlichung():
    rt = _fin_rt()
    jahr = _fin_jahr(rt, request.args.get('jahr'))
    optionen = _fin_optionen(request.args)
    entwurf = VF.vorschau(rt, jahr, optionen)
    db.session.rollback()
    return _fin_seite('veroeffentlichung_fin.html', rt=rt, V=V, VF=VF, jahr=jahr, e=entwurf, o=optionen,
                      staende=_staende_liste('fin', rt), anlaesse=V.ANLASS, status_text=V.STATUS_TEXT,
                      grund_text=V.GRUND_TEXT)


@admin_bp.route('/admin/buchhaltung/veroeffentlichung/freigeben', methods=['POST'])
@role_required('superadmin')
def buchhaltung_veroeffentlichung_freigeben():
    rt = _fin_rt()
    f = request.form
    jahr = _fin_jahr(rt, f.get('jahr'))
    optionen = _fin_optionen(f)
    try:
        B._sperren(rt)
        entwurf = VF.vorschau(rt, jahr, optionen)
        stand = V.freigeben('fin', rt, entwurf, f.get('vorschau_sha'), f.get('bestaetigt') == '1', _von(), B.jetzt())
    except V.VeroeffentlichungFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(url_for('admin.buchhaltung_veroeffentlichung', jahr=jahr, **_fin_args(optionen)))
    db.session.commit()
    protokollieren('veroeffentlichung_freigegeben',
                   f'Finanzen {stand.jahr} Stand {stand.nr} ({stand.art}) – Prüfsumme {stand.pruefsumme[:12]}')
    flash(f'Finanzen {stand.jahr}, Stand {stand.nr} freigegeben.', 'info')
    return redirect(url_for('admin.buchhaltung_veroeffentlichung', jahr=jahr))


def _fin_args(o):
    return {'eigene_frei': '1' if o['eigene_frei'] else '', 'weitere_e': o['weitere_e'], 'weitere_a': o['weitere_a'],
            'aus': o['aus']}


# --------------------------------------------------------------------------------------------------------------
# Eigenleistung
# --------------------------------------------------------------------------------------------------------------

def _js(rt, roh):
    js_id = _zahl(roh)
    if js_id is None:
        return None
    js = db.session.get(ElJahresstand, js_id)
    if js is None or js.rechtstraeger_id != rt.id:
        abort(404)
    return js


@admin_bp.route('/admin/eigenleistung/veroeffentlichung')
@role_required('superadmin')
def eigenleistung_veroeffentlichung():
    rt = _el_rt()
    alle = JS.staende(rt)
    js = _js(rt, request.args.get('js')) or (alle[-1] if alle else None)
    optionen = _el_optionen(request.args)
    entwurf = VE.vorschau(rt, js, optionen) if js is not None else None
    db.session.rollback()
    return _el_seite('veroeffentlichung_el.html', rt, V=V, VE=VE, JS=JS, js=js, alle=list(reversed(alle)), e=entwurf,
                     o=optionen, staende=_staende_liste('el', rt), anlaesse=V.ANLASS, status_text=V.STATUS_TEXT,
                     grund_text=V.GRUND_TEXT, wert_erlaubt=VE.wert_erlaubt(), hinweise=VE.rueckzug_hinweise(rt))


@admin_bp.route('/admin/eigenleistung/veroeffentlichung/freigeben', methods=['POST'])
@role_required('superadmin')
def eigenleistung_veroeffentlichung_freigeben():
    rt = _el_rt()
    f = request.form
    js = _js(rt, f.get('js'))
    if js is None:
        abort(404)
    optionen = _el_optionen(f)
    try:
        B._sperren(rt)
        entwurf = VE.vorschau(rt, js, optionen)
        stand = V.freigeben('el', rt, entwurf, f.get('vorschau_sha'), f.get('bestaetigt') == '1', _von(), B.jetzt())
    except V.VeroeffentlichungFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(url_for('admin.eigenleistung_veroeffentlichung', js=js.id,
                                zeige_stunden='1' if optionen['zeige_stunden'] else '',
                                zeige_wert='1' if optionen['zeige_wert'] else '', aus=optionen['aus']))
    db.session.commit()
    protokollieren('veroeffentlichung_freigegeben',
                   f'Eigenleistung {stand.jahr} Stand {stand.nr} ({stand.art}, aus {JS.kurz_text(js)}) – Prüfsumme '
                   f'{stand.pruefsumme[:12]}')
    flash(f'Eigenleistung {stand.jahr}, Stand {stand.nr} freigegeben.', 'info')
    return redirect(url_for('admin.eigenleistung_veroeffentlichung', js=js.id))


# --------------------------------------------------------------------------------------------------------------
# Rueckzug (P3) -- beide Bereiche
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/veroeffentlichung/<bereich>/<int:stand_id>/zurueckziehen', methods=['POST'])
@role_required('superadmin')
def veroeffentlichung_zurueckziehen(bereich, stand_id):
    if bereich not in V.MODELL:
        abort(404)
    rt = _fin_rt() if bereich == 'fin' else _el_rt()
    stand = db.session.get(V.MODELL[bereich], stand_id)
    if stand is None or stand.rechtstraeger_id != rt.id:
        abort(404)
    ziel = (url_for('admin.buchhaltung_veroeffentlichung', jahr=stand.jahr) if bereich == 'fin'
            else url_for('admin.eigenleistung_veroeffentlichung'))
    try:
        r = V.rueckziehen(bereich, stand, request.form.get('anlass'), request.form.get('grund'), _von(), B.jetzt())
    except V.VeroeffentlichungFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(ziel)
    db.session.commit()
    protokollieren('veroeffentlichung_zurueckgezogen',
                   f'{V.BEREICH_TEXT[bereich]} {stand.jahr} Stand {stand.nr} – {dict(V.ANLASS)[r.anlass]}: {r.grund}')
    flash(f'{V.BEREICH_TEXT[bereich]} {stand.jahr}, Stand {stand.nr} zurückgezogen.', 'info')
    return redirect(ziel)
