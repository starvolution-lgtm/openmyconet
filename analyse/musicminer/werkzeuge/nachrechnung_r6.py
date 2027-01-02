"""Nachrechnung mit pydbt, R6: Auswertung nach Abschnitt 7g (NACHRECHNUNG_PYDBT.md).

Läuft im Analyse-venv (braucht pydbt NICHT). Wie R5: Gewichte und Gewinnerneuronen aus
ergebnisse/nachrechnung/laeufe/ in unsere Kartenklasse, Gruppen nach Regel v2, Wiederfinden mit
Jaccard ≥ 0,5 gegen die A4-Seed-0-Karte. Teil A: pydbt Seeds 0–9. Teil B: pydbt und `karte-v1`
Seeds 20–29. Danach die vorab festgelegte Entscheidung (`urteil_7g`). Fehlt ein Lauf, bricht das
Skript ab: kein Urteil aus unvollständigen Läufen.

    venv/Scripts/python.exe -m werkzeuge.nachrechnung_r6

Schreibt ergebnisse/nachrechnung/r6.json.
SIMULATION: Simulationsdaten, keine Messwerte.
"""
import json
import sys

import numpy as np

from mm.karte import BatchSOM
from werkzeuge.nachrechnung_auswerten import BEKANNT, LAEUFE, SAETZE, WURZEL, bester_treffer, einstufen, jaccard
from werkzeuge.nachrechnung_r5 import GEGENPROBE, partner

ZIEL = LAEUFE.parent / 'r6.json'
COMMIT = 'e6a483eeffdaf06e849a0f04664e129833b277d9'
# Name → (Dateivorsatz, Seeds). R5 nur für den Vergleich je Seed (nur berichtet).
REIHEN = {'A_pydbt': ('R6', range(10)), 'B_pydbt': ('R6', range(20, 30)), 'B_karte': ('R6K', range(20, 30)),
          'R5': ('R5', range(10))}


def urteil_7g(stabil):
    """Entscheidung aus 7g. `stabil`: je in A4 stabilem Kandidaten ein dict mit satz, id, bekannt und
    den Trefferzahlen A_pydbt, B_pydbt, B_karte (von 10)."""
    def rep(reihe):
        return [z for z in stabil if z[reihe] >= 8]

    n_a, n_bp, n_bk = len(rep('A_pydbt')), len(rep('B_pydbt')), len(rep('B_karte'))
    v2_a = all(z['A_pydbt'] >= 8 for z in stabil if z['bekannt'])
    teil_a = 'erfüllt' if v2_a and n_a >= 8 else 'teilweise erfüllt' if n_a >= 6 else 'nicht erfüllt'
    fehlende_bekannte = [f"{z['satz']} K{z['id']}" for z in stabil
                         if z['bekannt'] and z['B_karte'] >= 8 and z['B_pydbt'] < 8]
    teil_b = n_bp >= n_bk - 1 and not fehlende_bekannte
    if teil_a == 'nicht erfüllt':
        gesamt = 'nicht'
    elif teil_a == 'erfüllt' and teil_b:
        gesamt = 'weitgehend'
    else:
        gesamt = 'teilweise'
    gegen = [f"{z['satz']} K{z['id']}" for z in stabil if z['id'] in GEGENPROBE[z['satz']] and z['A_pydbt'] < 8]
    return {'stabile_a4_kandidaten': len(stabil), 'A_pydbt_reproduziert': n_a, 'A_v2_reproduziert': v2_a,
            'teil_a': teil_a, 'B_pydbt_reproduziert': n_bp, 'B_karte_reproduziert': n_bk,
            'B_bekannte_nur_bei_karte': fehlende_bekannte, 'teil_b_bestaetigt': teil_b,
            'lernrate_erklaert_abweichung': gesamt, 'gegenprobe_nicht_reproduziert': gegen,
            'massstab_b_instabil': n_bk < 8, 'unter_vorbehalt': bool(gegen) or n_bk < 8}


def lauf(vorsatz, satz, seed, x):
    z = np.load(LAEUFE / f'{vorsatz}_{satz}_s{seed}.npz')
    meta = json.loads(str(z['meta']))
    k = BatchSOM(40, 60, toroidal=True, seed=seed)
    k.w = z['w']
    bmu = z['bmu'].astype(int)
    gruppe, art = k.gruppen(bmu)
    return {'meta': meta, 'komp': gruppe[bmu], 'qe': float(k.quantisierungsfehler(x, bmu).mean()),
            'te': float(k.topologiefehler(x)), 'n_gruppen': sum(a == 'gruppe' for a in art.values()),
            'n_inseln': sum(a == 'insel' for a in art.values())}


def neue_komponenten(laeufe, kandidaten, a4_mengen, groesste_a4):
    """Komponenten des ersten Seeds in ≥ 5 Läufen, die keinem A4-Kandidaten entsprechen (wie R5)."""
    neu = []
    k0 = laeufe[0]['komp']
    ids, anz = np.unique(k0, return_counts=True)
    for i in ids[ids != ids[anz.argmax()]]:
        menge = set(np.where(k0 == i)[0].tolist())
        n = sum(bester_treffer(menge, lf['komp'])[0] >= 0.5 for lf in laeufe)
        if n < 5:
            continue
        j_kand = max(jaccard(menge, a4_mengen[kd['id']]) for kd in kandidaten)
        if j_kand < 0.5:
            j_alle = max(jaccard(menge, m) for i2, m in a4_mengen.items() if i2 != groesste_a4)
            neu.append({'fenster': len(menge), 'wiedergefunden': int(n),
                        'jaccard_bester_a4_kandidat': round(j_kand, 3),
                        'jaccard_beste_a4_komponente': round(j_alle, 3)})
    return neu


def main():
    fehlt = [f'{v}_{satz}_s{s}' for v, seeds in REIHEN.values() for satz in SAETZE for s in seeds
             if not (LAEUFE / f'{v}_{satz}_s{s}.npz').exists()]
    if fehlt:
        sys.exit(f'{len(fehlt)} Läufe fehlen, kein Urteil: {fehlt}')
    a4 = json.loads((WURZEL / 'ergebnisse' / 'a4' / 'metriken.json').read_text(encoding='utf-8'))
    basis = np.load(WURZEL / 'ergebnisse' / 'a4' / 'laeufe_basis.npz')
    erg = {'simuliert': True, 'hinweis': 'SIMULATION (Sandbox-Szenarien sbx-gen-1.0), keine Messdaten',
           'regeln': 'NACHRECHNUNG_PYDBT.md, Abschnitt 7g', 'saetze': {}}
    alle = []
    for satz in SAETZE:
        x = np.load(WURZEL / 'ergebnisse' / 'a3' / f'merkmale_{satz}.npz')['x']
        g0 = basis[f'{satz}_torus_0.75_seed0']
        a4_mengen = {int(i): set(np.where(g0 == i)[0].tolist()) for i in np.unique(g0)}
        groesste_a4 = max(a4_mengen, key=lambda i: len(a4_mengen[i]))
        kandidaten = a4['saetze'][satz]['kandidaten']
        reihen = {name: [lauf(v, satz, s, x) for s in seeds] for name, (v, seeds) in REIHEN.items()}
        for lf in reihen['A_pydbt'] + reihen['B_pydbt']:
            if lf['meta']['pydbt_commit'] != COMMIT or 'pydbt_next' not in lf['meta']['pydbt_pfad']:
                sys.exit(f"Ungültiger Lauf (Pfad oder Commit): {lf['meta']}")
        zeilen = []
        for kd in kandidaten:
            kid = kd['id']
            menge = a4_mengen[kid]
            idx = np.fromiter(menge, int)
            treffer = {name: [bool(bester_treffer(menge, lf['komp'])[0] >= 0.5) for lf in laeufe]
                       for name, laeufe in reihen.items()}
            z = {'satz': satz, 'id': kid, 'bekannt': BEKANNT[satz].get(kid), 'fenster_a4': len(menge),
                 'a4_wiedergefunden_von_10': kd['wiedergefunden_von_10'],
                 'a4_stabil_8b1': kd['wiedergefunden_von_10'] >= 8,
                 **{name: sum(t) for name, t in treffer.items()},
                 'urteil_A': einstufen(sum(treffer['A_pydbt'])),
                 'je_seed_R5_R6': {'R5': treffer['R5'], 'R6': treffer['A_pydbt']}}
            for name in ('A_pydbt', 'B_pydbt', 'B_karte'):
                p, im_rest = partner(idx, kid, g0, reihen[name])
                z[f'partner_{name}'], z[f'im_rest_{name}'] = p, im_rest
            zeilen.append(z)
            alle.append(z)
            print(f"{satz:<2} K{kid:<3} {z['bekannt'] or '':<10} {'stabil' if z['a4_stabil_8b1'] else '':<7}"
                  f"A4 {z['a4_wiedergefunden_von_10']:>2}  R5 {z['R5']:>2}  R6-A {z['A_pydbt']:>2}  |  "
                  f"B pydbt {z['B_pydbt']:>2}  B karte {z['B_karte']:>2}  | A mit {z['partner_A_pydbt']} "
                  f"B mit {z['partner_B_pydbt']}")
        erg['saetze'][satz] = {'kandidaten': zeilen}
        for name, laeufe in reihen.items():
            s = {'qe_median': float(np.median([lf['qe'] for lf in laeufe])),
                 'te_median': float(np.median([lf['te'] for lf in laeufe])),
                 'gruppen_median': float(np.median([lf['n_gruppen'] for lf in laeufe])),
                 'inseln_median': float(np.median([lf['n_inseln'] for lf in laeufe])),
                 'minuten_median': float(np.median([lf['meta']['sekunden'] for lf in laeufe]) / 60)}
            if name != 'R5':
                s['neue_komponenten'] = neue_komponenten(laeufe, kandidaten, a4_mengen, groesste_a4)
            erg['saetze'][satz][name] = s
            print(f'{satz} {name}: {s}')
    stabil = [z for z in alle if z['a4_stabil_8b1']]
    erg['pydbt_commit'] = COMMIT
    erg['urteil'] = urteil_7g(stabil)
    ZIEL.write_text(json.dumps(erg, ensure_ascii=False, indent=1), encoding='utf-8')
    print('Urteil 7g:', json.dumps(erg['urteil'], ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
