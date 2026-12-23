#!/usr/bin/env python3
"""Check that each committed .pot still matches the code it was exported from.

    python tools/compare_pot.py <freshly exported .pot dir> [addons dir]

Odoo merges a .po against the .pot and DROPS any msgid the .pot does not carry, without a word
in the log. A .pot that has fallen behind the code therefore does not produce an untranslated
string -- it throws an existing translation away, and the symptom that reaches a person is one
English label in an otherwise Arabic screen. It has happened three times by accident (251, 61
and 106 terms) and once by neglect: ar_hr.pot sat 18 terms short after a commit changed code
without re-exporting, and nothing caught it for weeks.

Compared on msgids, deliberately, and not byte for byte. Two correct exports of the same code
differ in three places that mean nothing:

  * POT-Creation-Date and PO-Revision-Date, stamped at export time;
  * Project-Id-Version, which carries the Odoo build ("19.0-20260810" on the server, "19.0"
    from a source checkout);
  * the "#:" occurrence lines, which record the path the export ran against.

The set of msgids is what a stale .pot actually costs, so that is what is compared.

Exits non-zero if any .pot is out of step. Run it against the export of a database the modules
were installed into, with the same addons_path -- see .github/workflows/ci.yml.
"""

from __future__ import annotations

import glob
import os
import sys

import polib

SAMPLE = 20


def terms(path: str) -> set[str]:
    return {entry.msgid for entry in polib.pofile(path) if entry.msgid}


def main(fresh_dir: str, addons_dir: str) -> int:
    fresh_files = sorted(glob.glob(os.path.join(fresh_dir, '*.pot')))
    if not fresh_files:
        print(f'::error::no .pot was exported into {fresh_dir} -- the export step did nothing')
        return 1

    failed = []
    for fresh_path in fresh_files:
        module = os.path.basename(fresh_path)[:-len('.pot')]
        committed_path = os.path.join(addons_dir, module, 'i18n', f'{module}.pot')

        if not os.path.exists(committed_path):
            print(f'::notice::{module} ships no .pot file, nothing to compare')
            continue

        # Before comparing anything: an export with no code reference at all is not a stale
        # .pot, it is a broken addons_path, and saying so saves the next person the afternoon
        # this cost the first time.
        with open(fresh_path, encoding='utf-8') as handle:
            if '#: code:' not in handle.read():
                failed.append(module)
                print(f'::error::{module}: the fresh export carries no "#: code:" reference at '
                      'all, so every runtime message was dropped. That is an addons_path '
                      'ordering problem -- the folder holding the modules must come before any '
                      'parent of it -- and not a missing translation.')
                continue

        fresh, committed = terms(fresh_path), terms(committed_path)
        missing, stale = sorted(fresh - committed), sorted(committed - fresh)

        if not missing and not stale:
            print(f'{module}: {len(fresh)} terms, in step with the code')
            continue

        failed.append(module)
        print(f'::error::{module}.pot is out of step with the code: {len(missing)} term(s) the '
              f'code has and the .pot does not, {len(stale)} the .pot still carries. Re-export '
              'it, rebuild ar.po FROM it, and commit both -- see docs/reference/11-translation.md')
        for msgid in missing[:SAMPLE]:
            print(f'    + in the code, not in the .pot: {msgid[:100]!r}')
        for msgid in stale[:SAMPLE]:
            print(f'    - in the .pot, not in the code: {msgid[:100]!r}')
        if len(missing) > SAMPLE or len(stale) > SAMPLE:
            print('    ... truncated')

    return 1 if failed else 0


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 'addons'))
