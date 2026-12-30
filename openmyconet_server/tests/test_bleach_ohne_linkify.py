"""Bedingung der befristeten pip-audit-Ausnahme GHSA-g75f-g53v-794x (30.12.2026, .github/workflows/ci.yml):
die Luecke steckt nur in bleach.linkify -- unser Code darf nur bleach.clean benutzen."""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VERBOTEN = re.compile(r'linkif|Linker\b|from\s+bleach|import\s+bleach\s+as|bleach\.(?!clean\b)\w+', re.I)


def test_nur_bleach_clean():
    dateien = [*REPO.glob('*.py'), *(REPO / 'omn').rglob('*.py'), *(REPO / 'tools').rglob('*.py')]
    texte = {d: d.read_text(encoding='utf-8') for d in dateien}
    assert any('bleach.clean(' in t for t in texte.values()), 'bleach nicht mehr benutzt: Ausnahme + Test entfernen'
    treffer = [f'{d.relative_to(REPO)}: {m.group(0)}' for d, t in texte.items() if 'bleach' in t
               for m in VERBOTEN.finditer(t)]
    assert not treffer, treffer
