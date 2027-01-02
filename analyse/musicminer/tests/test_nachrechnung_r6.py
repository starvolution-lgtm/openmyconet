"""Entscheidungsregel 7g (NACHRECHNUNG_PYDBT.md): geprüft vor dem ersten R6-Lauf."""
from werkzeuge.nachrechnung_r6 import urteil_7g

# Die 11 in A4 stabilen Kandidaten; bekannt = V2 (Sättigungen und Reaktion)
STABIL = [('P', 3), ('P', 10), ('P', 13), ('P', 16), ('PL', 1), ('PL', 2), ('PL', 13), ('PL', 28), ('PL', 37),
          ('PL', 46), ('PL', 52)]
BEKANNT = {('P', 16), ('PL', 13), ('PL', 52)}


def fall(a_fehlt=(), bp_fehlt=(), bk_fehlt=()):
    return urteil_7g([{'satz': s, 'id': i, 'bekannt': (s, i) in BEKANNT,
                       'A_pydbt': 7 if (s, i) in a_fehlt else 8, 'B_pydbt': 7 if (s, i) in bp_fehlt else 8,
                       'B_karte': 7 if (s, i) in bk_fehlt else 8} for s, i in STABIL])


SPIKES = [('P', 3), ('P', 10), ('PL', 28), ('PL', 37), ('PL', 46), ('PL', 1)]


def test_weitgehend_mit_acht_von_elf():
    u = fall(a_fehlt=SPIKES[:3])
    assert (u['A_pydbt_reproduziert'], u['teil_a'], u['teil_b_bestaetigt']) == (8, 'erfüllt', True)
    assert u['lernrate_erklaert_abweichung'] == 'weitgehend' and not u['unter_vorbehalt']


def test_teil_a_grenzen():
    assert fall(a_fehlt=SPIKES[:4])['teil_a'] == 'teilweise erfüllt'          # 7
    assert fall(a_fehlt=SPIKES[:5])['teil_a'] == 'teilweise erfüllt'          # 6
    u = fall(a_fehlt=SPIKES[:6])                                              # 5
    assert u['teil_a'] == 'nicht erfüllt' and u['lernrate_erklaert_abweichung'] == 'nicht'


def test_fehlende_reaktion_in_a_nur_teilweise():
    u = fall(a_fehlt=[('PL', 13)])
    assert u['A_pydbt_reproduziert'] == 10 and u['lernrate_erklaert_abweichung'] == 'teilweise'


def test_teil_b_hoechstens_einer_weniger():
    assert fall(bp_fehlt=SPIKES[:1])['teil_b_bestaetigt']
    u = fall(bp_fehlt=SPIKES[:2])
    assert not u['teil_b_bestaetigt'] and u['lernrate_erklaert_abweichung'] == 'teilweise'
    assert fall(bp_fehlt=SPIKES[:3], bk_fehlt=SPIKES[3:5])['teil_b_bestaetigt']


def test_teil_b_bekannte_struktur():
    u = fall(bp_fehlt=[('PL', 13)])
    assert u['B_bekannte_nur_bei_karte'] == ['PL K13'] and not u['teil_b_bestaetigt']
    assert fall(bp_fehlt=[('PL', 13)], bk_fehlt=[('PL', 13)])['teil_b_bestaetigt']


def test_vorbehalt():
    assert fall(a_fehlt=[('P', 13)])['gegenprobe_nicht_reproduziert'] == ['P K13']
    assert fall(a_fehlt=[('P', 13)])['unter_vorbehalt']
    u = fall(bk_fehlt=SPIKES[:4])
    assert u['massstab_b_instabil'] and u['unter_vorbehalt']
