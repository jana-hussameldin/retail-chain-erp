#!/usr/bin/env python3
"""Static checks for the traps in this codebase that fail silently.

Every check here corresponds to something that actually went wrong on this project and
gave no error at the time. Odoo reported success, the tests passed, and the damage only
showed up later -- which is why these are checked before anything runs rather than being
left to the test suite.

    python tools/checks.py

Exits non-zero if anything fails. See docs/reference/12-odoo19-traps.md for the full list.
"""

from __future__ import annotations

import ast
import glob
import os
import re
import sys
import xml.etree.ElementTree as ET  # nosec B405 # the repository's own files only

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Overridable so the checks can be pointed at fixtures and proved to fail when they should.
ADDONS = os.path.join(ROOT, 'addons')

failures: list[str] = []
checks_run = 0


def fail(path: str, line: int | None, message: str) -> None:
    where = f"{os.path.relpath(path, ROOT)}:{line}" if line else os.path.relpath(path, ROOT)
    failures.append(f"{where}: {message}")


def module_files(*patterns: str) -> list[str]:
    found = []
    for pattern in patterns:
        found += glob.glob(os.path.join(ADDONS, pattern), recursive=True)
    return sorted(found)


def read(path: str) -> str:
    with open(path, encoding='utf-8') as handle:
        return handle.read()


# ---------------------------------------------------------------------------
def check_xml_is_parseable() -> None:
    """A double hyphen inside an XML comment breaks the whole module load.

    <!-- ... -- ... --> is not valid XML. Odoo fails with XMLSyntaxError naming the file
    but not the reason, and it takes the entire module down. Happened twice.
    """
    for path in module_files('**/*.xml'):
        try:
            ET.parse(path)  # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse -- the repository's own files # nosec B314
        except ET.ParseError as error:
            hint = ''
            if '--' in read(path):
                hint = " (check for '--' inside an XML comment)"
            fail(path, error.position[0], f"XML does not parse: {error.msg}{hint}")


def check_python_is_parseable() -> None:
    for path in module_files('**/*.py'):
        try:
            ast.parse(read(path))
        except SyntaxError as error:
            fail(path, error.lineno, f"Python does not parse: {error.msg}")


def check_extensions_with_several_parents_name_their_model() -> None:
    """_inherit = ['hr.applicant', 'some.mixin'] without _name makes a NEW model.

    Odoo takes _inherit as the model's name only when it is a single string. With a list and no
    _name, the class name becomes the model (HrApplicantInterviews -> hr.applicant.interviews):
    the fields meant for hr.applicant go to a table of their own and the upgrade fails on its
    relations. Extending a model with a mixin needs _name set to that model.
    """
    for path in module_files('**/*.py'):
        for node in ast.walk(ast.parse(read(path))):
            if not isinstance(node, ast.ClassDef):
                continue
            assigned = {target.id: statement.value for statement in node.body
                        if isinstance(statement, ast.Assign)
                        for target in statement.targets if isinstance(target, ast.Name)}
            parents = assigned.get('_inherit')
            if isinstance(parents, ast.List) and len(parents.elts) > 1 and '_name' not in assigned:
                fail(path, node.lineno, f"{node.name} inherits several models without _name; "
                                        "set _name to the model it extends")


def check_no_legacy_sql_constraints() -> None:
    """_sql_constraints = [...] is silently ignored in Odoo 19.

    No index is created, nothing warns, and every duplicate is accepted. Use
    models.Constraint(...) as a class attribute instead.
    """
    pattern = re.compile(r'^\s*_sql_constraints\s*=', re.MULTILINE)
    for path in module_files('**/*.py'):
        content = read(path)
        for match in pattern.finditer(content):
            line = content[:match.start()].count('\n') + 1
            fail(path, line, "_sql_constraints is ignored in Odoo 19 -- use models.Constraint()")


def check_tests_are_not_imported() -> None:
    """`from. import tests` drags odoo.tests into the running server.

    Odoo discovers the tests/ directory by itself. Importing it at load time pulls
    odoo.tests.common into the server process and prints an error. No other module does it.
    """
    pattern = re.compile(r'^\s*from\s+\.\s+import\s+.*\btests\b', re.MULTILINE)
    for path in module_files('*/__init__.py'):
        content = read(path)
        for match in pattern.finditer(content):
            line = content[:match.start()].count('\n') + 1
            fail(path, line, "do not import tests/ -- Odoo discovers it on its own")


def check_view_domains_avoid_python_only_methods() -> None:
    """View domains are evaluated in the browser by py.js, not by Python.

    PyDate defines strftime and nothing else, so context_today.replace(day=1) is valid
    Python, passes every server-side check, and then kills the page with
    "Function.prototype.apply was called on undefined". Use relativedelta instead.
    There is no way to catch this from the server: the server evaluates it successfully.
    """
    banned = ('.replace(', '.astimezone(', '.isoformat(', '.strptime(')
    domain_pattern = re.compile(r'(domain|filter_domain)\s*=\s*"([^"]*)"')
    for path in module_files('**/*.xml'):
        content = read(path)
        for match in domain_pattern.finditer(content):
            domain = match.group(2)
            for method in banned:
                if method in domain:
                    line = content[:match.start()].count('\n') + 1
                    fail(path, line,
                         f"view domain calls {method.strip('(.')}() -- py.js has no such "
                         f"method, the page dies in the browser with nothing in the log")


def check_view_xpaths_avoid_translated_text() -> None:
    """An xpath keyed on a node's text stops matching the moment that text is translated.

    View inheritance is applied to the parent view's arch in the current language. On the
    Arabic database `//h5[text='My Company']` matched nothing, the combined view failed to
    build, and /contactus answered 500 -- while CI's fresh English database passed, because
    there the text was still English. Found by the staging suite, which runs on a
    copy of the real database. Anchor on hasclass, @name or @id: none of them is translated.
    """
    expr_pattern = re.compile(r"""<xpath\s[^>]*?\bexpr\s*=\s*(["'])(.*?)\1""", re.S)
    for path in module_files('**/*.xml'):
        content = read(path)
        for match in expr_pattern.finditer(content):
            expr = match.group(2)
            if 'text()' in expr or 'string()' in expr:
                line = content[:match.start()].count('\n') + 1
                fail(path, line,
                     "view xpath matches on text() -- once that text is translated it matches "
                     "nothing and the page answers 500; anchor on hasclass() or an attribute")


def check_no_shadowing_of_the_translation_cursor() -> None:
    """A local named `cursor`, `cr` or `uid` breaks translated error messages.

    _get_lang walks the stack looking for a variable with one of these names and treats
    whatever it finds as a database cursor. A local called `cursor` holding a date makes
    Environment.__new__ raise AssertionError from inside the translation machinery, and
    the traceback does not point at your code at all.
    """
    shadowed = {'cursor', 'cr', 'uid'}
    for path in module_files('**/*.py'):
        if os.sep + 'tests' + os.sep in path:
            continue
        tree = ast.parse(read(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            raises_translated = any(
                isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name)
                and inner.func.id == '_'
                for inner in ast.walk(node)
            )
            if not raises_translated:
                continue
            for inner in ast.walk(node):
                targets = []
                if isinstance(inner, ast.Assign):
                    targets = inner.targets
                elif isinstance(inner, (ast.For, ast.AsyncFor)):
                    targets = [inner.target]
                elif isinstance(inner, ast.withitem) and inner.optional_vars is not None:
                    targets = [inner.optional_vars]
                for target in targets:
                    if isinstance(target, ast.Name) and target.id in shadowed:
                        fail(path, getattr(inner, 'lineno', node.lineno),
                             f"local named '{target.id}' in {node.name}(), which raises a "
                             f"translated message -- _get_lang will mistake it for a cursor")


def check_pot_files_carry_code_references() -> None:
    """A .pot with no "#: code:" entry means every runtime message was dropped.

    Odoo names a module by matching a file's path against addons_path in order. With the
    parent listed before addons, every string in Python code was attributed to a
    module that does not exist and vanished from the .pot without a warning. Field labels
    and views kept working because those come from the database; only UserError messages
    -- the ones a person actually reads -- were lost.
    """
    for path in module_files('*/i18n/*.pot'):
        if '#: code:' not in read(path):
            fail(path, None,
                 "no '#: code:' reference -- every runtime message is missing from this "
                 ".pot, usually an addons_path ordering problem")


def check_po_occurrences_name_a_known_kind() -> None:
    """Every "#:" line in a .po or .pot starts with code:, model: or model_terms:.

    Odoo reads the kind from that prefix while loading a translation file, and a line without
    one ("#: addons/x/static/src/y.xml") is logged as an ERROR -- which fails the deploy's
    upgrade on staging. An entry written by hand was the cause once.
    """
    known = ('code:', 'model:', 'model_terms:', 'selection:', 'constraint:', 'sql_constraint:')
    for path in module_files('*/i18n/*.po') + module_files('*/i18n/*.pot'):
        for number, line in enumerate(read(path).splitlines(), 1):
            if line.startswith('#: ') and not line[3:].startswith(known):
                fail(path, number, f"occurrence of no known kind: {line[3:60]}")


def check_manifests_parse_and_declare_a_version() -> None:
    for path in module_files('*/__manifest__.py'):
        try:
            manifest = ast.literal_eval(read(path))
        except (ValueError, SyntaxError) as error:
            fail(path, None, f"manifest does not parse: {error}")
            continue
        if not isinstance(manifest, dict):
            fail(path, None, "manifest is not a dict")
            continue
        if not manifest.get('version'):
            fail(path, None, "manifest declares no version")


def check_migration_scripts_are_reachable() -> None:
    """A migration directory above the manifest version never runs.

    Odoo runs a script only when installed_version < script_version <= manifest_version.
    A script written under a version the manifest never reaches is skipped in silence.
    """
    for manifest_path in module_files('*/__manifest__.py'):
        module_dir = os.path.dirname(manifest_path)
        migrations = os.path.join(module_dir, 'migrations')
        if not os.path.isdir(migrations):
            continue
        try:
            version = ast.literal_eval(read(manifest_path)).get('version', '')
        except (ValueError, SyntaxError):
            continue
        parsed = [int(part) for part in version.split('.') if part.isdigit()]
        for entry in sorted(os.listdir(migrations)):
            script = [int(part) for part in entry.split('.') if part.isdigit()]
            if script and parsed and script > parsed:
                fail(manifest_path, None,
                     f"migrations/{entry} is above the manifest version {version} -- "
                     f"it will never run")


# --------------------------------------------------------------------------- (security): no string
# is ever run as code or as a shell command. Read from the syntax tree, not grepped, so a word in a
# comment or a message is not a hit and an aliased call is. Tests and the branch agent included: a
# test runs with the same rights as the server.
FORBIDDEN_CALLS = {
    'eval': "eval() runs a string as code; use odoo.tools.safe_eval or ast.literal_eval",
    'exec': "exec() runs a string as code",
    '__import__': "__import__() with a computed name; import the module by name",
    'os.system': "os.system() goes through a shell; use subprocess.run([...]) with a list",
    'os.popen': "os.popen() goes through a shell; use subprocess.run([...]) with a list",
    'pickle.load': "unpickling runs code from the data", 'pickle.loads': "unpickling runs code",
    'marshal.loads': "marshal can load code objects",
}
SHELL_PREFIXES = ('os.exec', 'os.spawn')


def _call_name(node: ast.Call) -> str:
    parts, target = [], node.func
    while isinstance(target, ast.Attribute):
        parts.append(target.attr)
        target = target.value
    if isinstance(target, ast.Name):
        parts.append(target.id)
    return '.'.join(reversed(parts))


def check_no_unsafe_execution() -> None:
    """Every subprocess call takes a list of arguments and never shell=True: a list cannot be
    reinterpreted by a shell, so a value with; or a backtick in it stays one argument."""
    paths = module_files('**/*.py') + sorted(
        glob.glob(os.path.join(ROOT, 'agents', 'attendance_agent', '**', '*.py'), recursive=True))
    for path in paths:
        try:
            tree = ast.parse(read(path))
        except SyntaxError:
            continue  # reported by check_python_is_parseable
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node)
            if name in FORBIDDEN_CALLS:
                fail(path, node.lineno, FORBIDDEN_CALLS[name])
            elif name.startswith(SHELL_PREFIXES):
                fail(path, node.lineno, f"{name}() replaces or spawns a process; use subprocess.run([...])")
            elif name.startswith('subprocess.'):
                for keyword in node.keywords:
                    if keyword.arg == 'shell' and not (
                            isinstance(keyword.value, ast.Constant) and keyword.value.value is False):
                        fail(path, node.lineno, f"{name}(shell=...) hands the command to a shell")
                if node.args and not isinstance(node.args[0], (ast.List, ast.Tuple)):
                    fail(path, node.lineno,
                         f"{name}() must be given its arguments as a literal list, not a string "
                         "or a variable that might be one")


def check_every_test_file_is_imported() -> None:
    """A tests/test_*.py that its tests/__init__.py does not import never runs.

    Odoo loads a module's tests through that package and nothing else, so the file sits there,
    reads as coverage, and is never executed. ar_attendance's test_link_state.py was found that
    way after it had been passing for nobody.
    """
    for init in module_files('*/tests/__init__.py'):
        imported = set(re.findall(r'^\s*from\s+\.\s+import\s+(\w+)', read(init), re.MULTILINE))
        for path in sorted(glob.glob(os.path.join(os.path.dirname(init), 'test_*.py'))):
            name = os.path.splitext(os.path.basename(path))[0]
            if name not in imported:
                fail(path, None, f"{name} is not imported in tests/__init__.py, so it never runs")


def check_every_module_is_tested_in_ci() -> None:
    """Every module under addons is installed and tested by CI.

    The workflow names the modules one by one, so a module left off the list is never installed
    on a fresh database and none of its tests run -- ar_recruitment sat outside it that way.
    """
    workflow = os.path.join(ROOT, '.github', 'workflows', 'ci.yml')
    if not os.path.exists(workflow):
        return
    match = re.search(r'^\s*MODULES:\s*"([^"]*)"', read(workflow), re.MULTILINE)
    if not match:
        fail(workflow, None, "no MODULES list found, so nothing says which modules CI tests")
        return
    listed = {name.strip() for name in match.group(1).split(',') if name.strip()}
    for manifest in module_files('*/__manifest__.py'):
        module = os.path.basename(os.path.dirname(manifest))
        if module not in listed:
            fail(workflow, None, f"{module} is not in MODULES, so CI never installs or tests it")


CHECKS = [
    check_xml_is_parseable,
    check_python_is_parseable,
    check_extensions_with_several_parents_name_their_model,
    check_no_legacy_sql_constraints,
    check_tests_are_not_imported,
    check_view_domains_avoid_python_only_methods,
    check_view_xpaths_avoid_translated_text,
    check_no_shadowing_of_the_translation_cursor,
    check_pot_files_carry_code_references,
    check_po_occurrences_name_a_known_kind,
    check_manifests_parse_and_declare_a_version,
    check_migration_scripts_are_reachable,
    check_no_unsafe_execution,
    check_every_test_file_is_imported,
    check_every_module_is_tested_in_ci,
]


def main(argv: list[str] | None = None) -> int:
    global checks_run, ADDONS, ROOT
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        ADDONS = os.path.abspath(argv[0])
        ROOT = os.path.dirname(ADDONS)
    for check in CHECKS:
        check()
        checks_run += 1
        print(f"  ok   {check.__name__}" if not failures else f"  ..   {check.__name__}")

    print()
    if failures:
        print(f"{len(failures)} problem(s):\n")
        for failure in failures:
            print(f"  {failure}")
        return 1
    print(f"{checks_run} checks passed.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
