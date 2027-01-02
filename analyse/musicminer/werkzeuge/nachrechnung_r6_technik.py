"""Nachrechnung mit pydbt, R6-0 Technik-Check (NACHRECHNUNG_PYDBT.md, Abschnitt 7g).

Läuft in der pydbt-Umgebung, mit pydbt aus dem Arbeitsordner des neuen Zweigs:

    PYTHONPATH="<pydbt_next>;." MPLBACKEND=Agg <openmyconet_extern>/venv_pydbt/Scripts/python.exe \
        -m werkzeuge.nachrechnung_r6_technik <pydbt_next>

Prüft: geladener pydbt-Pfad + Commit, Determinismus mit der neuen Lernrate, Übergabe der
Gewinnerneuronen, Lernraten- und σ-Verlauf, V0 auf Chainlink 10 × 15 (Haltepunkt bei ARI < 0,9).
Schreibt ergebnisse/nachrechnung/r6_technik.json. Kein pydbt-Code wird hierher kopiert.
"""
import contextlib
import io
import json
import platform
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
from sklearn.metrics import adjusted_rand_score

from mm.karte import BatchSOM
from werkzeuge.nachrechnung_laeufe import SCHRITTE
from werkzeuge.nachrechnung_r5_technik import sigma_karte_v1

WURZEL = Path(__file__).resolve().parents[1]
ZIEL = WURZEL / 'ergebnisse' / 'nachrechnung' / 'r6_technik.json'
COMMIT = 'e6a483eeffdaf06e849a0f04664e129833b277d9'      # 7g: unverändert gegenüber R5
SEEDS = range(10)
EPOCHEN = 40


def main():
    klon = Path(sys.argv[1]).resolve()
    import pydbt
    from pydbt.data_io.cls_file_reader import read_cls_file
    from pydbt.data_io.lrn_file_reader import read_lrn_file
    from pydbt.umatrix import training as T

    geladen = Path(pydbt.__file__).resolve()
    if klon not in geladen.parents:
        sys.exit(f'Falsches pydbt geladen: {geladen} (erwartet unter {klon})')
    with contextlib.redirect_stdout(io.StringIO()) as puffer:
        T.init_native_lib()
    c_bib = 'Using C library' in puffer.getvalue()
    commit = subprocess.run(['git', '-C', str(klon), 'rev-parse', 'HEAD'],
                            capture_output=True, text=True, check=True).stdout.strip()
    if commit != COMMIT:
        sys.exit(f'Falscher pydbt-Commit: {commit} (7g verlangt {COMMIT})')

    r6 = SCHRITTE['R6']
    start, ende = r6['start_learn_rate'], r6['end_learn_rate']

    def lauf(x, seed):
        p = T.EsomTrainingParams.build(rows=10, cols=15, epochs=EPOCHEN, start_radius=6.5, end_radius=0.5,
                                       neighborhood_cooling=T.CoolingMethod[r6['neighborhood_cooling']],
                                       neighborhood_cutoff=T.NeighborhoodCutoff[r6['neighborhood_cutoff']],
                                       learning_rate_cooling=T.CoolingMethod[r6['learning_rate_cooling']],
                                       start_learn_rate=start, end_learn_rate=ende, seed=seed)
        with contextlib.redirect_stdout(io.StringIO()) as aus:
            _umx, bm, wts = T.esom_train(x, list(range(1, len(x) + 1)), p)
        bmu = np.array([(b.bm_row_coord - 1) * 15 + (b.bm_col_coord - 1) for b in bm.best_matches])
        raten = [float(r) for r in re.findall(r'rate=([0-9.]+)', aus.getvalue())]
        return np.asarray(wts.weights, dtype=np.float64), bmu, raten

    lrn = read_lrn_file(str(klon / 'tests' / 'test_data' / 'Chainlink.lrn'))
    cl = read_cls_file(str(klon / 'tests' / 'test_data' / 'Chainlink.cls'), encoding='latin-1')
    je_key = dict(zip(cl.keys, cl.cls, strict=True))
    x = np.asarray(lrn.data, dtype=np.float64)
    cls = np.array([je_key[k] for k in lrn.keys])

    # 1. Determinismus + Übergabe
    w1, b1, raten = lauf(x, 0)
    w2, b2, _ = lauf(x, 0)
    k = BatchSOM(10, 15, toroidal=True, seed=0)
    k.w = w1
    det = {'gewichte_gleich': bool(np.array_equal(w1, w2)), 'bmu_gleich': bool(np.array_equal(b1, b2)),
           'bmu_wie_pydbt': float(np.mean(k.bmu(x) == b1))}

    # 2. Lernraten- und σ-Verlauf: exakt über pydbts Funktionen, Lernrate zusätzlich gegen die Ausgabe
    soll = [0.5 * 0.05 ** (e / 39) for e in range(EPOCHEN)]
    ist = [T.cool_down_exponential(start, ende, EPOCHEN, e) for e in range(EPOCHEN)]
    rate = {'max_abweichung_exakt': float(np.max(np.abs(np.subtract(soll, ist)))), 'start_ende': [ist[0], ist[-1]],
            'max_abweichung_ausgabe_gerundet': float(np.max(np.abs(np.subtract(soll, raten))))
            if len(raten) == EPOCHEN else None}
    fremd = [T.gauss_kernel_stddev(T.cool_down_exponential_sigma(r6['start_radius'], r6['end_radius'], EPOCHEN, e))
             for e in range(EPOCHEN)]
    sigma = {'max_abweichung_exakt': float(np.max(np.abs(np.subtract(sigma_karte_v1(40, 60, EPOCHEN, 0.75), fremd)))),
             'sigma_start_ende': [fremd[0], fremd[-1]]}
    # Die Ausgabe ist auf 2 Stellen gerundet: Abweichung höchstens 0,005 zeigt, dass der Verlauf im Training ankommt
    verlauf_ok = (rate['max_abweichung_exakt'] < 1e-9 and sigma['max_abweichung_exakt'] < 1e-9
                  and rate['max_abweichung_ausgabe_gerundet'] is not None
                  and rate['max_abweichung_ausgabe_gerundet'] <= 0.005 + 1e-9)

    # 3. V0 Chainlink 10 x 15 (Haltepunkt bei ARI < 0,9)
    ari = []
    for s in SEEDS:
        w, b, _ = lauf(x, s)
        kk = BatchSOM(10, 15, toroidal=True, seed=s)
        kk.w = w
        g, _ = kk.gruppen(b)
        ari.append(float(adjusted_rand_score(cls, g[b])))
    v0_median = float(np.median(ari))

    technik_ok = bool(det['gewichte_gleich'] and det['bmu_gleich'] and det['bmu_wie_pydbt'] == 1.0 and verlauf_ok)
    erg = {'schritt': 'R6-0', 'regeln': 'NACHRECHNUNG_PYDBT.md, Abschnitt 7g', 'pydbt_commit': commit,
           'pydbt_geladen_aus': str(geladen.parent), 'c_bibliothek_geladen': c_bib,
           'python': platform.python_version(), 'numpy': np.__version__,
           'determinismus': det, 'lernrate': rate, 'sigma_verlauf': sigma, 'verlauf_ok': bool(verlauf_ok),
           'v0_chainlink_10x15': {'ari': ari, 'median': v0_median, 'halt': v0_median < 0.9},
           'technik_ok': technik_ok, 'r6_darf_laufen': bool(technik_ok and v0_median >= 0.9)}
    ZIEL.write_text(json.dumps(erg, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(erg, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
