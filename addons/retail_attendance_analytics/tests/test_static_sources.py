"""The page's own JavaScript, read as source: a raw line break inside a quoted
string made the branch report's CSV a single line in production -- the minifier turned it into
"" without a word -- and a syntax error under debug=assets that took the whole backend bundle down.
Neither the tests nor a plain `node --check` saw it, so the files are read here."""
import glob
import os

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged

# After one of these, a slash opens a regular expression rather than dividing.
REGEX_FOLLOWS = set('(,=:[!&|?{};+-*%<>~^')


def broken_string_lines(source):
    """The line numbers where a '...' or "..." literal runs into a line break.

    A small reader, not a parser: comments, template literals (which may span lines) and
    regular expressions are skipped so their quotes are not taken for strings.
    """
    found, line, i, size = [], 1, 0, len(source)
    previous = ''  # the last character that was not white space, outside any literal
    while i < size:
        char = source[i]
        if char == '\n':
            line += 1
            i += 1
            continue
        if source.startswith('//', i):
            i = source.find('\n', i)
            i = size if i < 0 else i
            continue
        if source.startswith('/*', i):
            end = source.find('*/', i + 2)
            end = size if end < 0 else end + 2
            line += source.count('\n', i, end)
            i = end
            continue
        if char in '\'"`' or (char == '/' and (not previous or previous in REGEX_FOLLOWS)):
            quote, start_line, i = char, line, i + 1
            in_class = False
            while i < size:
                current = source[i]
                if current == '\\':
                    if source[i + 1:i + 2] == '\n':
                        line += 1  # a line continuation, legal in a string
                    i += 2
                    continue
                if current == '\n':
                    line += 1
                    if quote != '`':
                        found.append(start_line)
                        break
                elif quote == '/' and current == '[':
                    in_class = True
                elif quote == '/' and current == ']':
                    in_class = False
                elif current == quote and not in_class:
                    break
                i += 1
            i += 1
            previous = quote
            continue
        if not char.isspace():
            previous = char
        i += 1
    return found


@tagged('post_install', '-at_install')
class TestStaticSources(TransactionCase):

    def test_the_reader_finds_a_line_break_inside_a_string(self):
        # The literal's own line comes first; what follows a broken string is noise.
        self.assertEqual(broken_string_lines('const a = "x";\nlines.join("\n");\n')[:1], [2])
        self.assertEqual(broken_string_lines("const q = (t) => `\"${t.replace(/\"/g, '\"\"')}\"`;\n"
                                             "const csv = lines.join(\"\\r\\n\");\n"
                                             "// it's a comment\n/* a 'b */ const c = `\nx`;\n"),
                         [])

    def test_no_string_literal_runs_over_a_line_break(self):
        root = os.path.join(get_module_path('retail_attendance_analytics'), 'static', 'src')
        paths = sorted(glob.glob(os.path.join(root, '**', '*.js'), recursive=True))
        self.assertTrue(paths)
        broken = {}
        for path in paths:
            with open(path, encoding='utf-8') as handle:
                lines = broken_string_lines(handle.read())
            if lines:
                broken[os.path.relpath(path, root)] = lines
        self.assertEqual(broken, {}, "a quoted string runs into a line break: write it as \\n")
