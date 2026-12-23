#!/usr/bin/env python3
"""Proves compare_pot.py fails when a .pot has fallen behind the code.

Same reasoning as test_checks.py: a check that cannot fail reports a clean run forever, and this
one guards a fault whose whole character is that nothing else reports it. Each case builds a pair
of .pot files -- one standing for what the code exports today, one for what the commit carries --
and asserts the verdict.

    python tools/test_compare_pot.py
"""

from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import compare_pot  # noqa: E402

HEADER = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'


def pot(terms, with_code_reference=True):
    body = HEADER
    if with_code_reference:
        body += '#. module: fixture\n#: code:addons/fixture/models/m.py:0\nmsgid "A message"\nmsgstr ""\n\n'
    for term in terms:
        body += f'#. module: fixture\n#: model:ir.model.fields,field_description:fixture.f\nmsgid "{term}"\nmsgstr ""\n\n'
    return body


CASES = {
    'a term the code has and the .pot does not': (
        pot(['Kept', 'Added today']), pot(['Kept']), 1, 'out of step',
    ),
    'a term the .pot still carries and the code dropped': (
        pot(['Kept']), pot(['Kept', 'Removed last week']), 1, 'out of step',
    ),
    'an export with no code reference at all': (
        pot(['Kept'], with_code_reference=False), pot(['Kept']), 1, 'addons_path',
    ),
    'nothing exported, so the export step did nothing': (
        None, pot(['Kept']), 1, 'no .pot was exported',
    ),
    'a .pot that matches the code': (
        pot(['Kept', 'Also kept']), pot(['Kept', 'Also kept']), 0, 'in step with the code',
    ),
}


def run_case(fresh, committed):
    """Lay the two files out the way CI does and return (exit code, what it printed)."""
    root = tempfile.mkdtemp(prefix='ghpot-')
    try:
        fresh_dir = os.path.join(root, 'fresh')
        addons = os.path.join(root, 'addons')
        os.makedirs(os.path.join(addons, 'fixture', 'i18n'))
        os.makedirs(fresh_dir)
        if fresh is not None:
            io.open(os.path.join(fresh_dir, 'fixture.pot'), 'w', encoding='utf-8').write(fresh)
        io.open(os.path.join(addons, 'fixture', 'i18n', 'fixture.pot'),
                'w', encoding='utf-8').write(committed)

        printed = io.StringIO()
        stdout, sys.stdout = sys.stdout, printed
        try:
            code = compare_pot.main(fresh_dir, addons)
        finally:
            sys.stdout = stdout
        return code, printed.getvalue()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    bad = 0
    for name, (fresh, committed, expected_code, fragment) in CASES.items():
        code, output = run_case(fresh, committed)
        if code == expected_code and fragment in output:
            print(f"  ok   {name}")
            continue
        bad += 1
        print(f"  FAIL {name}")
        print(f"       expected exit {expected_code} and a message containing {fragment!r}")
        print(f"       got exit {code}: {output.strip()[:200]}")

    print()
    if bad:
        print(f"{bad} case(s) did not behave as they must.")
        return 1
    print(f"all {len(CASES)} cases behave as they must.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
