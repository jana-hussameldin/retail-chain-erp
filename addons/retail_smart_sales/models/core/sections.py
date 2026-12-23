"""What a page is made of, as the client draws it: a card (`_kpi`), a table, a heat table
(`_matrix`), bars and notes, and the drill a figure opens (`_drill`), with the rounding and the
formatting of the figures in them."""
from datetime import date


def _num(value, places=2):
    if value is None:
        return None
    # + 0.0 turns a rounded -0.0 into 0.0, which would otherwise print as "-0.00".
    return round(float(value), places) + 0.0


def _quantity(value):
    """A quantity as text: up to three decimals and none that are zeros, so -1,742 never reads as
    money's -1,742.00. Kept left to right so the minus stays in front in Arabic."""
    if value is None:
        return None
    text = f"{round(float(value), 3) + 0.0:,.3f}".rstrip('0').rstrip('.')
    return '\u200e' + text


def _pct(new, old):
    if not old:
        return None
    return round((float(new or 0) - float(old)) / abs(float(old)) * 100, 1)


def _share(part, whole):
    return round(float(part or 0) / float(whole) * 100, 2) if whole else None


def _comma(env):
    """The comma that joins a list in the reader's language: «، » in Arabic. Not a term to translate:
    Odoo's export never writes one with no letter in it, and a .po entry the .pot lacks is dropped."""
    return "، " if (env.lang or '').startswith('ar') else ", "


def _column(key, label, kind):
    # Odoo's term export reads any "(" after a _ call as another _ call, so a bare ('net', _("Net"),
    # 'money') next to one would put 'net' in the .pot as a phrase to translate.
    return key, label, kind


def _iso(text):
    # U+2066..U+2069: a figure inside an Arabic sentence keeps its sign and its % where they belong.
    return f'\u2066{text}\u2069'


def _fmt_pct(value, signed=False):
    if value is None:
        return '—'
    return _iso(f"{'+' if signed and value > 0 else ''}{value:,.1f}%")


def _fmt_money(value):
    return '—' if value is None else _iso(f'{float(value):,.0f}')


def _drill(name, **params):
    return {'kind': name, 'params': {key: (value.isoformat() if isinstance(value, date) else value)
                                     for key, value in params.items()}}


def _kpi(key, label, value, kind='amount', delta=None, sub=None, drill=None, page=None, tone=None,
         delta_bad=False, hint=None):
    """One card. `delta` is a growth in percent (green up, red down; `delta_bad` turns it round
    for a figure that should fall). `page` opens another page instead of a drill. `hint` is how the
    figure is worked out, shown when the pointer rests on the card."""
    return {'key': key, 'label': label, 'value': value, 'kind': kind, 'delta': delta,
            'delta_bad': delta_bad, 'sub': sub, 'drill': drill, 'page': page, 'tone': tone, 'hint': hint}


def _table(key, title, columns, rows, sub=None, span=12, empty=None):
    """Rows carry their values by column key, plus 'drill' (the whole row), 'drills' {key: drill}
    for single cells, 'tone' ('good', 'bad', 'warn') and 'badges' {key: text} for an empty cell."""
    return {'key': key, 'kind': 'table', 'title': title, 'sub': sub, 'span': span,
            'columns': columns, 'rows': rows, 'empty': empty}


def _matrix(key, title, row_label, cols, rows, sub=None, span=12, value_kind='amount', extra=(), bands=None,
            excel_row_label=None):
    """A heat table: rows of 'cells' under `cols` ({'key', 'label'}), each cell with its drill in
    the row's 'cell_drills', and `extra` columns read from the row like a table's. With `bands`
    [low, high], a cell is green below low, amber up to high and red above, instead of shaded by
    its size; an empty cell (None) is left blank. With `excel_row_label`, Excel heads the rows'
    labels with it and writes each row's 'excel_label' (a figure) in place of its label."""
    matrix = {'key': key, 'kind': 'matrix', 'title': title, 'sub': sub, 'span': span,
              'row_label': row_label, 'cols': cols, 'rows': rows, 'value_kind': value_kind,
              'extra': list(extra), 'bands': list(bands) if bands else None}
    if excel_row_label:
        matrix['excel_row_label'] = excel_row_label
    return matrix


def _bars(key, title, rows, legend, sub=None, span=12, value_kind='amount'):
    """Paired bars: rows of {'label', 'now', 'prev', 'drill', 'projected'}."""
    return {'key': key, 'kind': 'bars', 'title': title, 'sub': sub, 'span': span, 'rows': rows,
            'legend': legend, 'value_kind': value_kind}


def _notes(key, title, items, sub=None, span=12):
    """Sentences: {'tone', 'area', 'text', 'impact', 'drill', 'page'}."""
    return {'key': key, 'kind': 'notes', 'title': title, 'sub': sub, 'span': span, 'items': items}


def _chart(key, kind, title, rows, sub=None, span=12, value_kind='amount', **extra):
    """A drawing of figures, each as clickable as a cell: rows of
    {'label', 'value', 'drill'}, the value a sum of what its drill lists unless the row says
    'not_sum' (a share, days left). A row may also carry 'series', a small line of values, with the
    'series_drill' they add up to. tests/test_acceptance.py takes every one of them apart.

    `kind`: 'curve' (a line against its 'normal', which is an average and opens nothing), 'hbars'
    (bars side by side, a 'rank' and a 'note' on each), 'treemap' (tiles sized by the value and
    shaded by 'shade'), 'league' (a card a branch with its 'rank', 'growth' and 'series'), 'rings'
    (a ring a row, its value out of 'max'), 'steps' (a waterfall, 'step' being 'total' or 'down')
    and 'split' (a whole cut in parts, a 'share' on each)."""
    return {'key': key, 'kind': kind, 'title': title, 'sub': sub, 'span': span, 'rows': rows,
            'value_kind': value_kind, **extra}
