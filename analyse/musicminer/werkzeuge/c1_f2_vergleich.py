"""C1 / F2: veröffentlichte Vorhersage gegen die wahre Zuordnung (FREMDDATEN_BUFFI.md, 6a + 6b).

    venv/Scripts/python.exe -m werkzeuge.c1_f2_vergleich

Liest ergebnisse/c1/f2_vorhersage.json (unverändert, Commit f3c7cda) und die wahre Zuordnung
(unten, Quelle: Zusatzmaterial Buffi et al. 2025, Abb. S3, S4, S6, S7, von den Autoren am
03.12.2026 mitgeteilt). Schreibt ergebnisse/c1/f2_vergleich.json.
MESSWERTE VON BUFFI ET AL. (doi 10.17632/srkxbkh6sp.1, CC BY 4.0), nicht von OpenMycoNet.
"""
import json

import numpy as np

from mm import buffi as B
from werkzeuge.c1_f1 import LAEUFE, MERKMALE, SEEDS, ZIEL

# Kanäle nach erster Elektrode (1 = „Differenziale 1 - 2“ usw.)
WAHR = {
    'calcimycin': {'stoff': [1, 5, 7, 13], 'loesungsmittel': [3, 9, 11, 15]},
    'cycloheximide': {'stoff': [1, 5, 13, 15], 'loesungsmittel': [3, 7, 9, 11]},
    'sodiumazide': {'stoff': [3, 9, 11, 15], 'loesungsmittel': [1, 5, 7, 13]},
    'voriconazole': {'stoff': [1, 9, 11, 15], 'loesungsmittel': [3, 5, 7, 13]},
}
QUELLE = ('Zusatzmaterial Buffi et al. 2025 (iScience 28, 113484), Abb. S3, S4, S6, S7; '
          'Zuordnung, Kanalnummerierung und Einheit (V) von den Autoren am 03.12.2026 bestätigt')


def aufteilung(v):
    return frozenset([frozenset(v['stoff']), frozenset(v['loesungsmittel'])])


def bewerten(vorh, wahr):
    return {'aufteilung_richtig': aufteilung(vorh) == aufteilung(wahr),
            'mit_seite_richtig': set(vorh['stoff']) == set(wahr['stoff'])}


def kos(a, b):
    return float(a @ b / max(np.linalg.norm(a) * np.linalg.norm(b), 1e-12))


def leerkanal_bericht(name):
    """Nur berichtet: Ist der Leerkanal mit Stoff in Δ den Pilzkanälen mit Stoff ähnlicher als denen
    mit Lösungsmittel? (Merkmalsänderung und ESOM je Seed)"""
    w = WAHR[name]
    leer_stoff = next(c for c in w['stoff'] if c in B.LEER)
    pilz_stoff = [c for c in w['stoff'] if c in B.PILZ]
    pilz_loes = [c for c in w['loesungsmittel'] if c in B.PILZ]
    z = np.load(MERKMALE / f'{name}_f2.npz')
    x, kanal, nach = z['x'], z['kanal'], z['nach']
    d = {c: np.median(x[(kanal == c) & nach], axis=0) - np.median(x[(kanal == c) & ~nach], axis=0)
         for c in B.PILZ + B.LEER}
    m = {'mit_stoff': float(np.mean([kos(d[leer_stoff], d[c]) for c in pilz_stoff])),
         'mit_loesungsmittel': float(np.mean([kos(d[leer_stoff], d[c]) for c in pilz_loes]))}
    esom = []
    for s in SEEDS:
        komp = np.load(LAEUFE / f'F2_{name}_s{s}.npz')['komp']
        n = komp.max() + 1
        de = {}
        for c in B.PILZ + B.LEER:
            v = np.bincount(komp[(kanal == c) & ~nach], minlength=n) / max(1, np.sum((kanal == c) & ~nach))
            ww = np.bincount(komp[(kanal == c) & nach], minlength=n) / max(1, np.sum((kanal == c) & nach))
            de[c] = ww - v
        esom.append(np.mean([kos(de[leer_stoff], de[c]) for c in pilz_stoff])
                    - np.mean([kos(de[leer_stoff], de[c]) for c in pilz_loes]))
    return {'leerkanal_mit_stoff': leer_stoff,
            'merkmalsaenderung_kosinus': m,
            'merkmalsaenderung_naeher_an_stoff': m['mit_stoff'] > m['mit_loesungsmittel'],
            'esom_differenz_median': float(np.median(esom)),
            'esom_seeds_naeher_an_stoff': int(sum(e > 0 for e in esom))}


def main():
    vorh = json.loads((ZIEL / 'f2_vorhersage.json').read_text(encoding='utf-8'))
    erg = {'hinweis': vorh['hinweis'], 'regeln': 'FREMDDATEN_BUFFI.md, Abschnitte 6a und 6b',
           'vorhersage': 'f2_vorhersage.json, unverändert seit Commit f3c7cda', 'quelle_wahrheit': QUELLE,
           'wahr': WAHR, 'dateien': {}}
    for name, e in vorh['dateien'].items():
        w = WAHR[name]
        zeile = {'zaehlt': e['zaehlt']}
        for vf in ('esom', 'merkmalsaenderung', 'lautstaerke'):
            r = bewerten(e[vf]['vorhersage'], w)
            if vf == 'esom':
                gleich = len(e['esom']['gleichauf_mit_mehrheit']) > 1
                r |= {'gleichstand': gleich, 'seeds_mit_vorhersage': e['esom']['seeds_mit_dieser_vorhersage'],
                      'seeds_aufteilung_richtig': sum(bewerten(s, w)['aufteilung_richtig'] for s in e['esom']['je_seed']),
                      'seeds_mit_seite_richtig': sum(bewerten(s, w)['mit_seite_richtig'] for s in e['esom']['je_seed'])}
                if gleich:  # Nachtrag 6b
                    r['aufteilung_richtig'] = r['mit_seite_richtig'] = False
                    r['gezaehlt_nach_6b'] = 'Gleichstand, zählt als nicht richtig'
            zeile[vf] = r
        zeile['nur_berichtet_leerkanal'] = leerkanal_bericht(name)
        erg['dateien'][name] = zeile
    gesamt = {}
    for vf in ('esom', 'merkmalsaenderung', 'lautstaerke'):
        a = sum(erg['dateien'][n][vf]['aufteilung_richtig'] for n in B.PRUEFDATEIEN)
        s = sum(erg['dateien'][n][vf]['mit_seite_richtig'] for n in B.PRUEFDATEIEN)
        gesamt[vf] = {'aufteilung_richtig_in': a, 'mit_seite_richtig_in': s, 'sagt_aufteilung_vorher': a >= 2,
                      'sagt_mit_seite_vorher': s >= 2}
    erg['gesamt'] = gesamt
    esom_ok = gesamt['esom']['sagt_aufteilung_vorher']
    andere = any(gesamt[v]['sagt_aufteilung_vorher'] for v in ('merkmalsaenderung', 'lautstaerke'))
    erg['urteil_f2'] = ('ESOM-spezifischer Mehrwert' if esom_ok and not andere else
                        'ESOM sagt vorher, ohne Mehrwert' if esom_ok else
                        'kein Verfahren sagt die Aufteilung vorher' if not andere else
                        'ESOM sagt nicht vorher, ein einfacheres Verfahren schon')
    (ZIEL / 'f2_vergleich.json').write_text(json.dumps(erg, ensure_ascii=False, indent=1), encoding='utf-8')
    for name, z in erg['dateien'].items():
        print(name, '(zählt)' if z['zaehlt'] else '(Vorlauf)',
              {vf: (z[vf]['aufteilung_richtig'], z[vf]['mit_seite_richtig']) for vf in ('esom', 'merkmalsaenderung', 'lautstaerke')},
              'ESOM-Seeds Aufteilung richtig', z['esom']['seeds_aufteilung_richtig'])
        print('   Leerkanal:', z['nur_berichtet_leerkanal'])
    print('Gesamt', gesamt, '| Urteil F2:', erg['urteil_f2'])


if __name__ == '__main__':
    main()
