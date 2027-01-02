"""Nachrechnung mit pydbt, R6 Teil B: unsere Karte auf den neuen Seeds (NACHRECHNUNG_PYDBT.md, 7g).

Läuft im Analyse-venv, ohne pydbt: `karte-v1` genau wie in A4 (40 × 60 Torus, 40 Epochen,
σ-Ende 0,75), Seeds 20–29, Sätze P und PL. Vorab wird Seed 0 neu gerechnet und mit der in A4
gespeicherten Gruppeneinteilung verglichen; weicht er ab, wird abgebrochen.

    venv/Scripts/python.exe -m werkzeuge.nachrechnung_r6_karte

Schreibt ergebnisse/nachrechnung/laeufe/R6K_{satz}_s{seed}.npz (nur lokal).
SIMULATION: Simulationsdaten, keine Messwerte.
"""
import os

for _v in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ.setdefault(_v, '2')

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from mm.karte import VERSION, BatchSOM
from werkzeuge.nachrechnung_auswerten import LAEUFE, SAETZE, WURZEL

GROESSE = (40, 60)
EPOCHEN = 40
SIGMA_ENDE = 0.75
SEEDS_B = range(20, 30)


def rechnen(satz, seed):
    x = np.load(WURZEL / 'ergebnisse' / 'a3' / f'merkmale_{satz}.npz')['x']
    k = BatchSOM(*GROESSE, toroidal=True, seed=seed).trainieren(x, epochen=EPOCHEN, sigma_ende=SIGMA_ENDE)
    return k, k.bmu(x)


def kontrolle(satz):
    """Seed 0 muss genau die in A4 gespeicherte Einteilung der Fenster ergeben."""
    k, bmu = rechnen(satz, 0)
    gruppe, _ = k.gruppen(bmu)
    a4 = np.load(WURZEL / 'ergebnisse' / 'a4' / 'laeufe_basis.npz')[f'{satz}_torus_0.75_seed0']
    return satz, bool(np.array_equal(gruppe[bmu], a4))


def job(auftrag):
    satz, seed = auftrag
    datei = LAEUFE / f'R6K_{satz}_s{seed}.npz'
    if datei.exists():
        return f'{datei.stem}: schon vorhanden'
    t0 = time.time()
    k, bmu = rechnen(satz, seed)
    meta = {'schritt': 'R6K', 'satz': satz, 'seed': seed, 'karte': VERSION, 'epochen': EPOCHEN,
            'sigma_ende': SIGMA_ENDE, 'sekunden': round(time.time() - t0, 1),
            'fertig': time.strftime('%Y-%m-%d %H:%M:%S')}
    tmp = LAEUFE / f'{datei.stem}.tmp.npz'
    np.savez_compressed(tmp, w=k.w, bmu=bmu.astype(np.int32), meta=json.dumps(meta))
    os.replace(tmp, datei)
    return f"{datei.stem}: fertig in {meta['sekunden']} s"


def main():
    LAEUFE.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(4) as ex:
        for satz, gleich in ex.map(kontrolle, SAETZE):
            print(f'Kontrolle {satz} Seed 0 wie A4: {gleich}', flush=True)
            if not gleich:
                sys.exit('karte-v1 ergibt nicht mehr die A4-Karte. Ursache zuerst klären.')
        if '--nur-kontrolle' in sys.argv:
            return
        for zeile in ex.map(job, [(satz, s) for satz in SAETZE for s in SEEDS_B]):
            print(zeile, flush=True)


if __name__ == '__main__':
    main()
