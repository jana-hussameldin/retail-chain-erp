"""Odoo's Sass compiler reads min and max as its own functions, and one with two units in it
(min(380px, 86vw)) stops the whole web client's stylesheet from compiling: every screen falls back
to the old style with a red banner. It happened three times, each time unseen until a screen was opened -- so every stylesheet of ours is
read here, and a mixed-unit min or max fails the build instead."""
import re
from pathlib import Path

from odoo.tests import TransactionCase, tagged

ADDONS = Path(__file__).resolve().parents[2]
CALL = re.compile(r'(?<![\w-])(min|max)\(([^()]*)\)')
UNIT = re.compile(r'\d(px|vw|vh|vmin|vmax|%|rem|em|ch)\b|\d%')


@tagged('post_install', '-at_install')
class TestSassUnits(TransactionCase):

    def test_no_min_or_max_mixes_units(self):
        found = []
        for path in sorted(ADDONS.glob('*/static/src/**/*.scss')):
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                code = line.split('//', 1)[0]
                for call in CALL.finditer(code):
                    units = {match.group(1) or '%' for match in UNIT.finditer(call.group(2))}
                    if len(units) > 1:
                        found.append("%s:%s %s" % (path.relative_to(ADDONS), number, call.group(0)))
        self.assertFalse(found, "Sass cannot compile these; write a width and a max-width instead")
