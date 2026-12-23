#!/usr/bin/env python3
"""Proves each check in checks.py fails when it should.

A check that cannot fail is worse than no check: it reports a clean run forever. Each
case below plants the exact fault the check exists to catch and asserts it is reported.

    python tools/test_checks.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks  # noqa: E402

MANIFEST = "{'name': 'Fixture', 'version': '19.0.1.0.0', 'depends': ['base']}\n"

# name -> (files to write, the check it must trip, a fragment of the expected message)
CASES = {
    'eval of a string': (
        {'models/m.py': 'def f(x):\n    return eval(x)\n'},
        'check_no_unsafe_execution', 'runs a string as code',
    ),
    'os.system': (
        {'models/m.py': 'import os\nos.system("ls")\n'},
        'check_no_unsafe_execution', 'goes through a shell',
    ),
    'subprocess with shell=True': (
        {'models/m.py': 'import subprocess\nsubprocess.run(["ls"], shell=True)\n'},
        'check_no_unsafe_execution', 'hands the command to a shell',
    ),
    'subprocess given a string': (
        {'models/m.py': 'import subprocess\nsubprocess.run("ls -l")\n'},
        'check_no_unsafe_execution', 'as a literal list',
    ),
    'double hyphen in an XML comment': (
        {'views/v.xml': '<odoo>\n<!-- a -- b -->\n<data/>\n</odoo>\n'},
        'check_xml_is_parseable', 'XML does not parse',
    ),
    'broken python': (
        {'models/m.py': 'def f(:\n    pass\n'},
        'check_python_is_parseable', 'Python does not parse',
    ),
    'legacy _sql_constraints': (
        {'models/m.py': "class A:\n    _sql_constraints = [('u', 'unique(x)', 'no')]\n"},
        'check_no_legacy_sql_constraints', 'ignored in Odoo 19',
    ),
    'tests imported from __init__': (
        {'__init__.py': 'from . import models\nfrom . import tests\n'},
        'check_tests_are_not_imported', 'Odoo discovers it',
    ),
    'python-only method in a view domain': (
        {'views/v.xml':
            '<odoo><record id="a" model="ir.ui.view"><field name="arch" type="xml">'
            '<search><filter name="f" domain="[(\'d\', \'&gt;=\', '
            '(context_today().replace(day=1)))]"/></search>'
            '</field></record></odoo>\n'},
        'check_view_domains_avoid_python_only_methods', 'py.js has no such method',
    ),
    'xpath keyed on translated text': (
        {'views/v.xml':
            '<odoo><template id="t" inherit_id="website.contactus">'
            '<xpath expr="//h5[text()=\'My Company\']/parent::div" position="replace">'
            '<div/></xpath></template></odoo>\n'},
        'check_view_xpaths_avoid_translated_text', 'matches on text()',
    ),
    'local named cursor beside a translated message': (
        {'models/m.py':
            'def f(self):\n'
            '    cursor = self.date_from\n'
            '    raise UserError(_("no"))\n'},
        'check_no_shadowing_of_the_translation_cursor', 'mistake it for a cursor',
    ),
    'pot with no code references': (
        {'i18n/fixture.pot': 'msgid ""\nmsgstr ""\n\n#: model:ir.model,name:x\nmsgid "A"\nmsgstr ""\n'},
        'check_pot_files_carry_code_references', 'every runtime message is missing',
    ),
    'manifest without a version': (
        {'__manifest__.py': "{'name': 'Fixture', 'depends': ['base']}\n"},
        'check_manifests_parse_and_declare_a_version', 'declares no version',
    ),
    'migration above the manifest version': (
        {'migrations/19.0.9.0.0/post-x.py': 'def migrate(cr, version):\n    pass\n'},
        'check_migration_scripts_are_reachable', 'will never run',
    ),
    'test file its package never imports': (
        {'tests/__init__.py': 'from . import test_listed\n',
         'tests/test_listed.py': '', 'tests/test_forgotten.py': ''},
        'check_every_test_file_is_imported', 'test_forgotten is not imported',
    ),
    'module missing from the CI list': (
        {'/.github/workflows/ci.yml': 'env:\n  MODULES: "some_other_module"\n'},
        'check_every_module_is_tested_in_ci', 'fixture_module is not in MODULES',
    ),
}


def run_case(files: dict[str, str]) -> list[str]:
    """Build a throwaway addons tree containing the fault and run every check over it."""
    root = tempfile.mkdtemp(prefix='ghcheck-')
    try:
        module = os.path.join(root, 'addons', 'fixture_module')
        os.makedirs(module)
        with open(os.path.join(module, '__manifest__.py'), 'w', encoding='utf-8') as handle:
            handle.write(MANIFEST)
        for name, content in files.items():
            # A leading / places the file at the top of the tree rather than in the module.
            base = root if name.startswith('/') else module
            path = os.path.join(base, *name.strip('/').split('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(content)

        checks.failures = []
        checks.ADDONS = os.path.join(root, 'addons')
        checks.ROOT = root
        for check in checks.CHECKS:
            try:
                check()
            except Exception as error:                      # noqa: BLE001
                checks.failures.append(f"{check.__name__} raised {error!r}")
        return list(checks.failures)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    bad = 0
    for name, (files, _check, fragment) in CASES.items():
        reported = run_case(files)
        if any(fragment in line for line in reported):
            print(f"  ok   caught: {name}")
        else:
            bad += 1
            print(f"  FAIL not caught: {name}")
            print(f"       expected a message containing {fragment!r}")
            for line in reported:
                print(f"       got: {line}")

    print()
    if bad:
        print(f"{bad} check(s) do not catch what they are for.")
        return 1
    print(f"all {len(CASES)} checks catch their fault.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
