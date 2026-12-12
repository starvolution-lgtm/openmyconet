"""Admin: Veroeffentlichung „Finanzen & Transparenz“ -- Stufen B4a/EL4a (08.12.2026) und B4b/EL4b (12.12.2026).
Logik: omn/veroeffentlichung.py (+ _fin / _el / _hinweis / _dateien), oeffentliche Seite: omn/transparenz_seite.py.

Zwei getrennte Freigaben (Antwort 1): Finanzen unter /admin/buchhaltung/veroeffentlichung, Eigenleistung unter
/admin/eigenleistung/veroeffentlichung. Nur Superadmin. Die Vorschau ist GET und aendert nichts; die Auswahl dort kann
nur STRENGER machen (zusaetzlich zusammenfassen/ausblenden, P1). Freigeben und Zurueckziehen nur per POST mit CSRF und
Audit-Log; ein Stand entsteht nur vollstaendig mit allen Dateien (P5). Mit oeffentlichem Hinweis kommt die Vorschau per
POST (der Text gehoert nicht in Adressen und Logdateien) und aendert ebenfalls nichts. „Ansehen“ zeigt Seite und Dateien
aus demselben Entwurf, der freigegeben wuerde."""
import json

from flask import abort, flash, g, make_response, redirect, render_template, request, url_for

from omn import buchhaltung as B
from omn import eigenleistung_jahresstand as JS
from omn import transparenz as TR
from omn import veroeffentlichung as V
from omn import veroeffentlichung_el as VE
from omn import veroeffentlichung_fin as VF
from omn import veroeffentlichung_hinweis as HW
from omn.admin.audit import protokollieren
from omn.admin.buchhaltung import _rt as _fin_rt
from omn.admin.buchhaltung import _seite as _fin_seite
from omn.admin.core import admin_bp, role_required
from omn.admin.eigenleistung import _rt as _el_rt
from omn.admin.eigenleistung import _seite as _el_seite
from omn.admin.eigenleistung import _von
from omn.extensions import db
from omn.models import ElJahresstand
from omn.transparenz_seite import datei_antwort


def _zahl(roh):
    roh = (roh or '').strip()
    return int(roh) if roh.isdigit() else None


def _staende_liste(bereich, rt):
    erg = []
    for s in reversed(V.staende(bereich, rt)):
        erg.append({'s': s, 'rueckzug': V.rueckzug_von(bereich, s), 'oeffentlich': json.loads(s.oeffentlich),
                    'bericht': json.loads(s.pruefbericht), 'dateien': V.dateien_von(bereich, s),
                    'sperre': VE.sperre_von(s) if bereich == 'el' else None,
                    'wiederfreigaben': VE.wiederfreigaben(s) if bereich == 'el' else []})
    return erg


def _hinweis_lesen(rt):
    """Eingaben {sprache: text}; mit „uebersetzen“ ersetzt durch geprueften deutschen Text + Vorschlaege."""
    if request.method != 'POST':
        return {}
    eingabe = {s: (request.form.get(f'hinweis_{s}') or '')[:2000] for s in V.SPRACHEN}
    if request.form.get('uebersetzen') == '1':
        try:
            eingabe = HW.uebersetzen(rt, eingabe['de'])
            flash('Übersetzungen eingetragen – bitte jede Fassung prüfen.', 'info')
        except V.VeroeffentlichungFehler as f:
            flash(str(f), 'error')
    return eingabe


def _gemeinsam(bereich, rt, entwurf, felder, hinweis):
    """Vorlagen-Angaben, die beide Bereiche brauchen."""
    art = 'buchhaltung' if bereich == 'fin' else 'eigenleistung'
    return {'V': V, 'HW': HW, 'TR': TR, 'e': entwurf, 'staende': _staende_liste(bereich, rt), 'anlaesse': V.ANLASS,
            'status_text': V.STATUS_TEXT, 'grund_text': V.GRUND_TEXT, 'optionen_felder': felder,
            'hinweis_eingabe': hinweis, 'sichtbar': TR.eingeschaltet(),
            'ziel_vorschau': url_for(f'admin.{art}_veroeffentlichung'),
            'ziel_ansehen': url_for(f'admin.{art}_veroeffentlichung_ansehen'),
            'ziel_freigeben': url_for(f'admin.{art}_veroeffentlichung_freigeben')}


def _felder(**werte):
    """Auswahl als versteckte Formularfelder [(name, wert)]."""
    erg = []
    for name, w in werte.items():
        if isinstance(w, list):
            erg += [(name, x) for x in w]
        elif w is True:
            erg.append((name, '1'))
        elif w:
            erg.append((name, w))
    return erg


def _ansehen(entwurf, was):
    """Seite, PDF oder JSON genau so, wie sie oeffentlich wuerden -- aus den Dateien des Entwurfs."""
    dateien = {(a, s): (n, i) for a, s, n, i in entwurf['dateien'] or []}
    if not dateien:
        abort(409)
    art, _, sprache = (was or '').partition('-')
    if art == 'json':
        antwort = datei_antwort('json', *dateien['json', '--'])
    elif art == 'pdf' and ('pdf', sprache) in dateien:
        antwort = datei_antwort('pdf', *dateien['pdf', sprache])
    elif art == 'seite' and sprache in V.SPRACHEN:
        g.lang = sprache
        a = TR.ansicht(json.loads(dateien['json', '--'][1]), sprache)
        a.update(adresse='', ersetzt_durch=None, dateien=[
            {'art': x, 'sprache': s, 'sha256': V.sha(dateien[x, s][1]), 'url': ''}
            for x, s in [('pdf', sprache), ('json', '--'), *(('pdf', s) for s in V.SPRACHEN if s != sprache)]])
        antwort = make_response(render_template('site/finanzen.html', current_page='finanzen', s=None, einzeln=a,
                                                vorschau=True))
    else:
        abort(404)
    antwort.headers['Cache-Control'] = 'no-store'
    antwort.headers['X-Robots-Tag'] = 'noindex, noarchive'
    return antwort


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


def _fin_seite_zeigen(rt, jahr, quelle, hinweis, status=200):
    optionen = _fin_optionen(quelle)
    entwurf = VF.vorschau(rt, jahr, optionen, hinweis=hinweis)
    db.session.rollback()
    felder = _felder(jahr=str(jahr), eigene_frei=optionen['eigene_frei'], weitere_e=optionen['weitere_e'],
                     weitere_a=optionen['weitere_a'], aus=optionen['aus'])
    return _fin_seite('veroeffentlichung_fin.html', rt=rt, VF=VF, jahr=jahr, o=optionen,
                      **_gemeinsam('fin', rt, entwurf, felder, hinweis)), status


@admin_bp.route('/admin/buchhaltung/veroeffentlichung', methods=['GET', 'POST'])
@role_required('superadmin')
def buchhaltung_veroeffentlichung():
    rt = _fin_rt()
    quelle = request.form if request.method == 'POST' else request.args
    return _fin_seite_zeigen(rt, _fin_jahr(rt, quelle.get('jahr')), quelle, _hinweis_lesen(rt))


@admin_bp.route('/admin/buchhaltung/veroeffentlichung/ansehen', methods=['POST'])
@role_required('superadmin')
def buchhaltung_veroeffentlichung_ansehen():
    rt = _fin_rt()
    entwurf = VF.vorschau(rt, _fin_jahr(rt, request.form.get('jahr')), _fin_optionen(request.form),
                          hinweis=_hinweis_lesen(rt))
    db.session.rollback()
    return _ansehen(entwurf, request.form.get('was'))


@admin_bp.route('/admin/buchhaltung/veroeffentlichung/freigeben', methods=['POST'])
@role_required('superadmin')
def buchhaltung_veroeffentlichung_freigeben():
    rt = _fin_rt()
    f = request.form
    jahr = _fin_jahr(rt, f.get('jahr'))
    hinweis = _hinweis_lesen(rt)
    try:
        B._sperren(rt)
        jetzt = B.jetzt()
        entwurf = VF.vorschau(rt, jahr, _fin_optionen(f), jetzt=jetzt, hinweis=hinweis)
        stand = V.freigeben('fin', rt, entwurf, f.get('vorschau_sha'), f.get('bestaetigt') == '1', _von(), jetzt)
    except V.VeroeffentlichungFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return _fin_seite_zeigen(rt, jahr, f, hinweis, 400)
    db.session.commit()
    protokollieren('veroeffentlichung_freigegeben',
                   f'Finanzen {stand.jahr} Stand {stand.nr} ({stand.art}) – Prüfsumme {stand.pruefsumme[:12]}')
    flash(f'Finanzen {stand.jahr}, Stand {stand.nr} freigegeben.', 'info')
    return redirect(url_for('admin.buchhaltung_veroeffentlichung', jahr=jahr))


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


def _el_seite_zeigen(rt, js, quelle, hinweis, status=200):
    optionen = _el_optionen(quelle)
    entwurf = VE.vorschau(rt, js, optionen, hinweis=hinweis) if js is not None else None
    db.session.rollback()
    felder = _felder(js=str(js.id) if js is not None else '', zeige_stunden=optionen['zeige_stunden'],
                     zeige_wert=optionen['zeige_wert'], aus=optionen['aus'])
    return _el_seite('veroeffentlichung_el.html', rt, VE=VE, JS=JS, js=js, alle=list(reversed(JS.staende(rt))),
                     o=optionen, wert_erlaubt=VE.wert_erlaubt(), hinweise=VE.rueckzug_hinweise(rt),
                     **_gemeinsam('el', rt, entwurf, felder, hinweis)), status


@admin_bp.route('/admin/eigenleistung/veroeffentlichung', methods=['GET', 'POST'])
@role_required('superadmin')
def eigenleistung_veroeffentlichung():
    rt = _el_rt()
    quelle = request.form if request.method == 'POST' else request.args
    alle = JS.staende(rt)
    js = _js(rt, quelle.get('js')) or (alle[-1] if alle else None)
    return _el_seite_zeigen(rt, js, quelle, _hinweis_lesen(rt))


@admin_bp.route('/admin/eigenleistung/veroeffentlichung/ansehen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_veroeffentlichung_ansehen():
    rt = _el_rt()
    js = _js(rt, request.form.get('js')) or abort(404)
    entwurf = VE.vorschau(rt, js, _el_optionen(request.form), hinweis=_hinweis_lesen(rt))
    db.session.rollback()
    return _ansehen(entwurf, request.form.get('was'))


@admin_bp.route('/admin/eigenleistung/veroeffentlichung/freigeben', methods=['POST'])
@role_required('superadmin')
def eigenleistung_veroeffentlichung_freigeben():
    rt = _el_rt()
    f = request.form
    js = _js(rt, f.get('js')) or abort(404)
    hinweis = _hinweis_lesen(rt)
    try:
        B._sperren(rt)
        jetzt = B.jetzt()
        entwurf = VE.vorschau(rt, js, _el_optionen(f), jetzt=jetzt, hinweis=hinweis)
        stand = V.freigeben('el', rt, entwurf, f.get('vorschau_sha'), f.get('bestaetigt') == '1', _von(), jetzt)
    except V.VeroeffentlichungFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return _el_seite_zeigen(rt, js, f, hinweis, 400)
    db.session.commit()
    protokollieren('veroeffentlichung_freigegeben',
                   f'Eigenleistung {stand.jahr} Stand {stand.nr} ({stand.art}, aus {JS.kurz_text(js)}) – Prüfsumme '
                   f'{stand.pruefsumme[:12]}')
    flash(f'Eigenleistung {stand.jahr}, Stand {stand.nr} freigegeben.', 'info')
    return redirect(url_for('admin.eigenleistung_veroeffentlichung', js=js.id))


@admin_bp.route('/admin/eigenleistung/veroeffentlichung/<int:stand_id>/wiederfreigeben', methods=['POST'])
@role_required('superadmin')
def veroeffentlichung_wiederfreigeben(stand_id):
    """P9: hebt die automatische Sperre eines Stands ausdruecklich auf -- nur Eigenleistung kennt sie."""
    rt = _el_rt()
    stand = db.session.get(V.MODELL['el'], stand_id)
    if stand is None or stand.rechtstraeger_id != rt.id:
        abort(404)
    try:
        B._sperren(rt)
        w = VE.wiederfreigeben(rt, stand, request.form.get('grund'), _von(), B.jetzt())
    except V.VeroeffentlichungFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(url_for('admin.eigenleistung_veroeffentlichung'))
    db.session.commit()
    protokollieren('veroeffentlichung_wieder_freigegeben', f'Eigenleistung {stand.jahr} Stand {stand.nr}: {w.grund}')
    flash(f'Eigenleistung {stand.jahr}, Stand {stand.nr} wieder freigegeben.', 'info')
    return redirect(url_for('admin.eigenleistung_veroeffentlichung'))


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
