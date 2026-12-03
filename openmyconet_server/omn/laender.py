"""Laenderauswahl fuer das Sporist-Formular (Sitz des Unternehmens), seit 03.12.2026.

Deutschland zuerst, dann die uebrigen EU-Staaten, dann einige Nachbarn, zuletzt „anderes Land“ (XX).
Namen in den fuenf Sprachen der Website.
"""
# Code: (de, en, nl, fr, es)
_NAMEN = {
    'DE': ('Deutschland', 'Germany', 'Duitsland', 'Allemagne', 'Alemania'),
    'BE': ('Belgien', 'Belgium', 'België', 'Belgique', 'Bélgica'),
    'BG': ('Bulgarien', 'Bulgaria', 'Bulgarije', 'Bulgarie', 'Bulgaria'),
    'DK': ('Dänemark', 'Denmark', 'Denemarken', 'Danemark', 'Dinamarca'),
    'EE': ('Estland', 'Estonia', 'Estland', 'Estonie', 'Estonia'),
    'FI': ('Finnland', 'Finland', 'Finland', 'Finlande', 'Finlandia'),
    'FR': ('Frankreich', 'France', 'Frankrijk', 'France', 'Francia'),
    'GR': ('Griechenland', 'Greece', 'Griekenland', 'Grèce', 'Grecia'),
    'IE': ('Irland', 'Ireland', 'Ierland', 'Irlande', 'Irlanda'),
    'IT': ('Italien', 'Italy', 'Italië', 'Italie', 'Italia'),
    'HR': ('Kroatien', 'Croatia', 'Kroatië', 'Croatie', 'Croacia'),
    'LV': ('Lettland', 'Latvia', 'Letland', 'Lettonie', 'Letonia'),
    'LT': ('Litauen', 'Lithuania', 'Litouwen', 'Lituanie', 'Lituania'),
    'LU': ('Luxemburg', 'Luxembourg', 'Luxemburg', 'Luxembourg', 'Luxemburgo'),
    'MT': ('Malta', 'Malta', 'Malta', 'Malte', 'Malta'),
    'NL': ('Niederlande', 'Netherlands', 'Nederland', 'Pays-Bas', 'Países Bajos'),
    'AT': ('Österreich', 'Austria', 'Oostenrijk', 'Autriche', 'Austria'),
    'PL': ('Polen', 'Poland', 'Polen', 'Pologne', 'Polonia'),
    'PT': ('Portugal', 'Portugal', 'Portugal', 'Portugal', 'Portugal'),
    'RO': ('Rumänien', 'Romania', 'Roemenië', 'Roumanie', 'Rumanía'),
    'SE': ('Schweden', 'Sweden', 'Zweden', 'Suède', 'Suecia'),
    'SK': ('Slowakei', 'Slovakia', 'Slowakije', 'Slovaquie', 'Eslovaquia'),
    'SI': ('Slowenien', 'Slovenia', 'Slovenië', 'Slovénie', 'Eslovenia'),
    'ES': ('Spanien', 'Spain', 'Spanje', 'Espagne', 'España'),
    'CZ': ('Tschechien', 'Czechia', 'Tsjechië', 'Tchéquie', 'Chequia'),
    'HU': ('Ungarn', 'Hungary', 'Hongarije', 'Hongrie', 'Hungría'),
    'CY': ('Zypern', 'Cyprus', 'Cyprus', 'Chypre', 'Chipre'),
    'CH': ('Schweiz', 'Switzerland', 'Zwitserland', 'Suisse', 'Suiza'),
    'LI': ('Liechtenstein', 'Liechtenstein', 'Liechtenstein', 'Liechtenstein', 'Liechtenstein'),
    'NO': ('Norwegen', 'Norway', 'Noorwegen', 'Norvège', 'Noruega'),
    'IS': ('Island', 'Iceland', 'IJsland', 'Islande', 'Islandia'),
    'GB': ('Vereinigtes Königreich', 'United Kingdom', 'Verenigd Koninkrijk', 'Royaume-Uni', 'Reino Unido'),
    'US': ('USA', 'United States', 'Verenigde Staten', 'États-Unis', 'Estados Unidos'),
    'CA': ('Kanada', 'Canada', 'Canada', 'Canada', 'Canadá'),
    'XX': ('anderes Land', 'other country', 'ander land', 'autre pays', 'otro país'),
}
_SPRACHEN = ('de', 'en', 'nl', 'fr', 'es')
EU = {'BE', 'BG', 'DK', 'EE', 'FI', 'FR', 'GR', 'IE', 'IT', 'HR', 'LV', 'LT', 'LU', 'MT', 'NL', 'AT', 'PL', 'PT',
      'RO', 'SE', 'SK', 'SI', 'ES', 'CZ', 'HU', 'CY'}
CODES = set(_NAMEN)


def name(code, sprache='de'):
    namen = _NAMEN.get(code)
    if not namen:
        return code or ''
    return namen[_SPRACHEN.index(sprache) if sprache in _SPRACHEN else 0]


def auswahl(sprache='de'):
    """[(gruppe, [(code, name), ...]), ...] -- Deutschland, EU (alphabetisch in der Sprache), Weitere."""
    def sortiert(codes):
        return sorted(((c, name(c, sprache)) for c in codes), key=lambda x: x[1])
    weitere = [c for c in _NAMEN if c not in EU and c not in ('DE', 'XX')]
    return [('de', [('DE', name('DE', sprache))]), ('eu', sortiert(EU)),
            ('weitere', [*sortiert(weitere), ('XX', name('XX', sprache))])]
