"""Smart Sales on paper: any page of «المبيعات الذكية» as a sheet of the shared layout, in PDF or
Excel, the owner's report sent to every administrator's chat each day at noon, and the weekly report
sent each Saturday morning.

The figures are the screen's own: the wizard asks retail.smart.sales for the page and lays out
one of its sections. Nothing is computed twice, so the paper can never disagree with the screen.

Administrator only, like the screens: the access line, the menus and the page
call itself all say base.group_system. One exception: the Excel of a page, which marketing
takes of the three pages it opens; get_page decides which, and strips them as on screen.
"""
import base64
import io
import logging
import re
from datetime import date, datetime, time, timedelta

import xlsxwriter
from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.retail_smart_sales.models.core.model import FULL, PAGE_SCOPE
from odoo.addons.retail_smart_sales.models.core.sections import _kpi

_logger = logging.getLogger(__name__)

# Sent once a day from noon Cairo; the cron runs every quarter of an hour, so a failed run is tried
# again within the afternoon.
SEND_FROM = (12, 0)
SEND_UNTIL_HOUR = 18
# The day the noon send is done with: every administrator has the report, or was told it is late.
SENT_PARAM = 'retail_reports.sales_daily_sent_on'
# Who has had the day's report so far, "<day>:<user id>,<user id>": an administrator whose send
# failed is tried again alone, and is not counted as sent because somebody else got it.
TOLD_PARAM = 'retail_reports.sales_daily_told'
# The cron, every quarter of an hour, made once per database. noupdate protects a record only while
# it exists: without the mark, a cron an administrator deleted to stop the report would be made
# again by the next upgrade (docs/reference/12-odoo19-traps.md).
NOON_CRON = 'retail_reports.cron_sales_daily'
NOON_CRON_MADE = 'retail_reports.sales_daily_cron_made'
# The weekly report: the last full week, Saturday to Friday, sent from Saturday WEEK_SEND_FROM
# Cairo, once, as soon as the backup holds that Friday whole -- a backup brought in late sends it
# late, any day before the next week is due. Its params hold the Friday the week ends on, as the
# noon send's hold the day; its cron is made once per database as the noon one is.
WEEK_SEND_FROM = (10, 0)
WEEK_SENT_PARAM = 'retail_reports.sales_weekly_sent_on'
WEEK_TOLD_PARAM = 'retail_reports.sales_weekly_told'
WEEK_CRON = 'retail_reports.cron_sales_weekly'
WEEK_CRON_MADE = 'retail_reports.sales_weekly_cron_made'
# xml id: (the mark that it was made, its name, its code, minutes between runs)
CRONS = {
    NOON_CRON: (NOON_CRON_MADE, "Smart Sales: yesterday's report to the administrators at noon",
                'model._cron_retail_sales_daily()', 15),
    WEEK_CRON: (WEEK_CRON_MADE, "Smart Sales: the weekly report to the administrators on Saturday",
                'model._cron_retail_sales_weekly()', 30),
}

# What each report prints: the Smart Sales page and the one section of it that makes the table.
# report_kind: (the Smart Sales page, its part, the part's section). Since the pages were merged a
# report reads its part alone (get_page's `part`): the paper keeps the cards, the notes and the rows
# it printed when the part was a page of its own.
SALES_REPORTS = {
    'owner': ('owner', 'owner', 'branches'),
    'summary': ('owner', 'summary', 'growth'),
    'best': ('best', 'best', 'best_items'),
    'scorecard': ('owner', 'scorecard', 'scorecard'),
    'departments': ('departments', 'departments', 'departments'),
    'quantities': ('departments', 'quantities', 'units'),
    'dept_units': ('departments', 'quantities', 'dept_units'),
    'demand': ('items', 'items', 'by_demand'),
    'items': ('items', 'items', 'by_value'),
    'movers_up': ('items', 'movers', 'up'),
    'movers_down': ('items', 'movers', 'down'),
    'offers': ('discounts', 'offers', 'offers'),
    'offers_ended': ('discounts', 'offers', 'offers_ended'),
    'own': ('own', 'own', 'products'),
    'returns': ('returns', 'returns', 'cashiers'),
    'discounts': ('discounts', 'discounts', 'cashiers'),
    'negatives': ('negatives', 'negatives', 'top'),
    'stagnant': ('stagnant', 'stagnant', 'stagnant'),
    'reorder': ('reorder', 'reorder', 'reorder'),
    'odd': ('odd', 'odd', 'odd'),
    'receipts': ('receipts', 'receipts', 'receipts'),
    'suppliers': ('suppliers', 'suppliers', 'suppliers'),
    'profit': ('profit', 'profit', 'branches'),
    'forecast': ('forecast', 'forecast', 'branches'),
    'match': ('match', 'match', 'days'),
    # What the price collector pulled from each competitor, night by night.
    'market_nights': ('market', 'market', 'nights'),
    # Read from several parts by _weekly_sheet; the owner's part says which days it reads.
    'weekly': ('owner', 'owner', 'branches'),
}
# The screen's column kinds as the shared layout prints them.
KIND = {'amount': 'amount', 'int': 'amount', 'signed_amount': 'amount', 'money': 'decimal',
        'signed_money': 'decimal', 'num': 'decimal', 'pct': 'percent', 'delta': 'delta'}
# A card's figure as Excel writes it: the shared sheet's number formats.
CARD_NUMBER = {'amount': 'amount', 'int': 'amount', 'signed_amount': 'amount', 'money': 'decimal', 'num': 'decimal',
               'pct': 'percent', 'delta': 'delta'}
# The shared layout's kind as the screen names it, where the two differ (KIND the other way).
SCREEN_KIND = {'percent': 'pct', 'decimal': 'num'}
LTR_MARKS = str.maketrans({'\u2066': '\u200e', '\u2069': '\u200e'})
# What a click opens belongs to the screen. On paper a sub keeps the clauses that say what the
# figures are and loses "click a cell for its items" or "the card opens them all"; the Arabic of
# those clauses says اضغط or افتح.
SCREEN_ONLY = re.compile(r'\bclick\b|\bopens?\b|اضغط|افتح|بيفتح|يفتح', re.IGNORECASE)
CLAUSES = re.compile(r'\s*[;؛]\s*')


def sales_file_name(env, title, start, end, branch=None):
    """«<report> <from> to <to>», with the branch when one is chosen, safe for a Windows file name:
    none of \\ / : * ? " < > | nor a control character, and no trailing dot or space."""
    _ = env._

    def clean(text):
        # The figures' bidi isolates and marks are for a page, not a file's name.
        text = re.sub('[\u2066-\u2069\u200e\u200f]', '', str(text or ''))
        text = re.sub(r'[\\/:*?"<>|\x00-\x1f]', ' ', text)
        return re.sub(r'\s+', ' ', text).strip(' .')

    # Each part on its own first: a title ending in a forbidden sign left a space before the comma.
    title, branch = clean(title), clean(branch)
    if branch:
        name = _("%(report)s, %(branch)s, %(start)s to %(end)s", report=title, branch=branch, start=start or '',
                 end=end or '')
    elif not (start or end):
        # A drill with no period, an invoice: no dangling «to» after its name.
        name = title
    else:
        name = _("%(report)s %(start)s to %(end)s", report=title, start=start or '', end=end or '')
    name = clean(name)
    return name[:150] or 'report'


# A moment the pages send as 21:30, which the screen reads on the 12-hour clock: the paper and the
# sheet read it the same way, day first as the pages' own times are
# (retail.smart.sales._egyptian_time).
ISO_MOMENT = re.compile(r'\b(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})\b')


def _egyptian_moment(match):
    year, month, day, hour, minute = (int(part) for part in match.groups())
    return '%02d/%02d/%d %d:%02d %s' % (day, month, year, hour % 12 or 12, minute,
                                        'ص' if hour < 12 else 'م')


def _plain(text):
    """The screen keeps a figure's sign in place with the Unicode isolates U+2066 and U+2069. The
    PDF engine's WebKit predates them and draws boxes, so the paper puts a left-to-right mark on
    each side instead: an old bidi rule it does follow, which keeps "-813,667" and "+4.5%" from
    reading "813,667-" and "%4.5+" in an Arabic sentence. Excel shows the marks as nothing."""
    return ISO_MOMENT.sub(_egyptian_moment, str(text or '')).translate(LTR_MARKS)


def _paper_sub(text):
    text = _plain(text)
    separator = '؛ ' if '؛' in text else '; '
    return separator.join(clause for clause in CLAUSES.split(text)
                          if clause and not SCREEN_ONLY.search(clause))


# A drill's Excel reads at most this many rows: a list longer than that is a filter to choose.
DRILL_EXCEL_ROWS = 20000


# ------------------------------------------------------------------ Excel: a figure is a figure Every
# figure a Smart Sales workbook writes is a number, a date or a time Excel can add up, sort and
# filter, never a text mixing digits and words: a sign and a % are the cell's format, a unit a column
# of its own, a day a date. The sentences around the figures -- a card's line, a table's sub, Zaki's
# notes -- stay on the screen and the paper, which are read, not calculated on.
BIDI = re.compile('[\u2066-\u2069\u200e\u200f]')
ISO_DAY = re.compile(r'^(\d{4})-(\d{2})-(\d{2})$')
ISO_TIME = re.compile(r'^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?$')
EG_DAY = re.compile(r'^(\d{1,2})/(\d{1,2})/(\d{4})$')
EG_TIME = re.compile(r'^(\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}):(\d{2}) ([صم])$')
EG_HOUR = re.compile(r'^(\d{1,2}) ?([صم])$')
FIGURE = re.compile(r'^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$')
PERCENT = re.compile(r'^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)%$')
# What the screen writes for "nothing here".
PLACEHOLDERS = ('—', '–', '-')
# A code stays as typed: its leading zero and its thirteen digits are part of it, not a quantity.
REFERENCE = re.compile(r'code|barcode', re.IGNORECASE)


def _hour24(hour, mark):
    return int(hour) % 12 + (12 if mark == 'م' else 0)


def _excel_value(text):
    """What a text the screen wrote is to Excel: ('day' | 'moment' | 'hour', a date or time),
    ('figure' | 'percent', a number), or (None, the text) when it is words."""
    text = BIDI.sub('', str(text)).strip()
    try:
        if match := ISO_TIME.match(text):
            year, month, day, hour, minute = (int(part) for part in match.groups())
            return 'moment', datetime(year, month, day, hour, minute)
        if match := EG_TIME.match(text):
            day, month, year, hour, minute = (int(part) for part in match.groups()[:5])
            return 'moment', datetime(year, month, day, _hour24(hour, match.group(6)), minute)
        if match := ISO_DAY.match(text):
            year, month, day = (int(part) for part in match.groups())
            return 'day', date(year, month, day)
        if match := EG_DAY.match(text):
            day, month, year = (int(part) for part in match.groups())
            return 'day', date(year, month, day)
        if match := EG_HOUR.match(text):
            return 'hour', time(_hour24(match.group(1), match.group(2)))
    except ValueError:
        return None, text
    # «007» and a 16-digit number are references, not quantities: Excel would drop the zeros or
    # round the digits.
    if FIGURE.match(text) and not re.match(r'^[+-]?0\d', text) and len(re.sub(r'\D', '', text)) <= 15:
        number = float(text.replace(',', ''))
        return 'figure', int(number) if '.' not in text else number
    if match := PERCENT.match(text):
        return 'percent', float(match.group(1).replace(',', ''))
    return None, text


class _Book:
    """The workbook of a Smart Sales page, drill or report: its sheets, its formats, and its tables
    written as the screen has them, every figure a number, a date or a time."""
    NUMBER_FORMATS = {'amount': '#,##0', 'decimal': '#,##0.00', 'percent': '0.0#"%"', 'delta': '+0.0"%";-0.0"%";0"%"'}
    # A text the screen wrote that is a figure (_excel_value): as it reads in Egypt, day first and
    # the 12-hour clock, and a reference number with no thousands' commas.
    VALUE_FORMATS = {'figure': 'General', 'day': 'dd/mm/yyyy', 'moment': 'dd/mm/yyyy h:mm AM/PM', 'hour': 'h AM/PM'}
    FILLS = {'good': '#E2F0D9', 'bad': '#F8D7D3', 'warn': '#FCEBD0', None: None}
    # An empty sum or count is 0 to calculate on; an empty change or share is no comparison at all,
    # and 0% there would read «no change»: it stays blank.
    ZERO_WHEN_EMPTY = ('amount', 'decimal')

    def __init__(self, out, rtl, unit_label='Unit'):
        # Text stays text: names come from True5 and from people (retail_report_xlsx.py).
        self.book = xlsxwriter.Workbook(out, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
        self.rtl = rtl
        self.unit_label = unit_label
        self.names = set()
        # {(sheet, column): width}: a column only ever widens. The facts on top and the table under
        # them share their first columns, and the table's narrower width used to win, so the last
        # sale's date and time printed as ########.
        self.widths = {}
        self.bold = self.book.add_format({'bold': True})
        self.big = self.book.add_format({'bold': True, 'font_size': 14})
        self.head = self.book.add_format({'bold': True, 'bg_color': '#394152', 'font_color': '#FFFFFF', 'border': 1,
                                          'text_wrap': True})
        # ص and م on an Arabic sheet, AM and PM on an English one.
        locale = '[$-ar-EG]' if rtl else ''
        kinds = {**self.NUMBER_FORMATS, 'text': None,
                 **{kind: (locale + fmt if kind in ('moment', 'hour') else fmt)
                    for kind, fmt in self.VALUE_FORMATS.items()}}
        self.formats = {(kind, tone): self.book.add_format({'border': 1, **({'num_format': fmt} if fmt else {}),
                                                            **({'bg_color': fill} if fill else {})})
                        for kind, fmt in kinds.items()
                        for tone, fill in self.FILLS.items()}

    def sheet(self, name):
        name = re.sub(r'[\[\]:*?/\\]', ' ', _plain(name) or '').strip()[:28].strip() or 'Sheet'
        unique, n = name, 2
        while unique.lower() in self.names:
            unique, n = f'{name} {n}', n + 1
        self.names.add(unique.lower())
        ws = self.book.add_worksheet(unique)
        if self.rtl:
            ws.right_to_left()
        return ws

    def widen(self, ws, first, last, width):
        """Columns first to last at least `width` wide, never narrower than they already are."""
        for col in range(first, last + 1):
            key = (ws.name, col)
            if width > self.widths.get(key, 0):
                self.widths[key] = width
                ws.set_column(col, col, width)

    def write(self, ws, row, col, value, kind='text', tone=None, reference=False):
        """One cell, a figure as a figure: a number under a figure's column, a text the screen
        wrote that is a number, a percentage, a day, a moment or an hour as Excel's own, and words
        as words. A word left in a figure's column (a badge: «new», «too little to measure») is no
        figure: the cell is empty, 0 for a sum."""
        tone = tone if tone in self.FILLS else None
        if isinstance(value, str) and value.strip() in PLACEHOLDERS:
            value = None
        numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
        if kind in self.NUMBER_FORMATS:
            if isinstance(value, str):
                found, parsed = _excel_value(value)
                if found in ('figure', 'percent'):
                    value, numeric = parsed, True
            if numeric:
                ws.write_number(row, col, value, self.formats[kind, tone])
            elif kind in self.ZERO_WHEN_EMPTY:
                ws.write_number(row, col, 0, self.formats[kind, tone])
            else:
                ws.write_blank(row, col, None, self.formats[kind, tone])
            return
        if numeric:
            ws.write_number(row, col, value, self.formats['figure', tone])
        elif isinstance(value, (date, datetime)):
            ws.write_datetime(row, col, value, self.formats['moment' if isinstance(value, datetime) else 'day', tone])
        elif value in (None, False, ''):
            ws.write_blank(row, col, None, self.formats['text', tone])
        else:
            text = _plain(value)
            found, parsed = (None, text) if reference else _excel_value(text)
            if found in ('day', 'moment', 'hour'):
                ws.write_datetime(row, col, parsed, self.formats[found, tone])
            elif found:
                ws.write_number(row, col, parsed, self.formats['percent' if found == 'percent' else 'figure', tone])
            else:
                ws.write_string(row, col, text, self.formats['text', tone])

    def facts(self, ws, row, facts):
        """Label and value, one a row from `row`: the days a sheet reads as dates, the branches, a
        drill's facts. A fact may name its kind third (KIND's). Returns the row after them."""
        for label, value, *kind in facts:
            ws.write_string(row, 0, _plain(label), self.bold)
            self.write(ws, row, 1, value, kind[0] if kind else 'text')
            row += 1
        self.widen(ws, 0, 0, 24)
        self.widen(ws, 1, 1, 20)
        return row

    def cards(self, ws, row, kpis, labels):
        """The page's cards under a header from `row`: each its figure and its change against the
        days compared, the change a percentage and never «+175.3%» as text. `labels` heads the three
        columns. Returns the row after them."""
        if not kpis:
            return row
        for col, label in enumerate(labels):
            ws.write_string(row, col, label, self.head)
        for kpi in kpis:
            row += 1
            ws.write_string(row, 0, _plain(kpi['label']), self.bold)
            value = kpi.get('value')
            self.write(ws, row, 1, value, CARD_NUMBER.get(kpi.get('kind')) or 'text')
            delta = kpi.get('delta')
            if isinstance(delta, (int, float)) and not isinstance(delta, bool):
                ws.write_number(row, 2, delta, self.formats['delta', None])
        return row + 1

    def grid(self, section, ws=None, top=0):
        """A table as a sheet to calculate on: every figure a number, an empty
        figure 0, a quantity's unit in a column of its own, a day a date, and a filter on the header
        row. On a sheet of its own, its title on the first row and its header on the fourth; with
        `ws`, under what that sheet already holds, its title on row `top`. Returns the row after it."""
        columns, rows = _grid(section, unit_label=self.unit_label)
        if ws is None:
            ws = self.sheet(section['title'])
            ws.write_string(0, 0, _plain(section['title']), self.big)
            head = 3
        else:
            ws.write_string(top, 0, _plain(section['title']), self.bold)
            head = top + 1
        for col, column in enumerate(columns):
            ws.write_string(head, col, _plain(column['label']), self.head)
            self.widen(ws, col, col, 26 if column['kind'] == 'text' else 14)
        for r, line in enumerate(rows, head + 1):
            for col, column in enumerate(columns):
                self.write(ws, r, col, line.get(column['key']), column['kind'], line.get('_tone'),
                           reference=bool(REFERENCE.search(column['key'])))
        if columns:
            ws.autofilter(head, 0, head + len(rows), len(columns) - 1)
            ws.freeze_panes(head + 1, 0)
        return head + len(rows) + 1

    def close(self):
        self.book.close()


def _card(kpi):
    """A card as the screen draws it: the figure, its growth (green up and red down, the other way
    round for a figure that should fall) and the line under it. 'number' is the figure itself, for
    Excel to write as a number in the 'number_kind' format."""
    value, delta = kpi['value'], kpi.get('delta')
    numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
    number = CARD_NUMBER.get(kpi['kind']) if numeric else None
    card = {'label': kpi['label'], 'value': _card_value(kpi), 'ltr': True, 'tone': kpi.get('tone'),
            'sub': _paper_sub(kpi.get('sub')) or None,
            'number': value if number else None, 'number_kind': number}
    if isinstance(delta, (int, float)):
        card['delta'] = f"{'+' if delta > 0 else ''}{delta:,.1f}%"
        card['delta_tone'] = 'ok' if (delta < 0 if kpi.get('delta_bad') else delta >= 0) else 'bad'
    return card


def _card_value(kpi):
    value, kind = kpi['value'], kpi['kind']
    if value is None:
        return '—'
    if kind == 'pct':
        return f'{value:,.2f}%'
    if kind == 'delta':
        return f"{'+' if value > 0 else ''}{value:,.1f}%"
    if kind == 'signed_amount':
        return f"{'+' if value > 0 else ''}{value:,.0f}"
    if kind in ('money', 'num'):
        return f'{value:,.2f}'
    if kind in ('amount', 'int'):
        return f'{value:,.0f}'
    return _plain(value)


def _grid(section, printed=False, unit_label=None):
    """A table or a matrix of the screen as the shared layout prints it: (columns, rows), each row
    a dict by column key with its colour under '_tone'. `printed` keeps a table to the columns it
    names under 'print', when it names any: paper and Word, not Excel. With `unit_label` (Excel) a
    quantity is a number and its unit a column of its own, named `unit_label`, where paper writes
    them together as «12.00 كجم»."""
    columns, rows = [], []
    # Excel (`unit_label`) writes figures only: a section's 'excel' puts a figure of the row in place
    # of a column written as words -- {key: [(row key, label or None for the column's own, kind)]},
    # 'split' a column a name of the row's [(name, figure)] -- and a badge, words standing in for a
    # missing figure, is left out.
    excel = (section.get('excel') or {}) if unit_label else {}
    if section['kind'] == 'matrix':
        relabel = unit_label and section.get('excel_row_label')
        columns = [{'key': '_label', 'label': relabel or section['row_label'], 'kind': 'text'}]
        cell_kind = KIND.get(section['value_kind'], 'text')
        columns += [{'key': f"_cell_{i}", 'label': col['label'], 'kind': cell_kind}
                    for i, col in enumerate(section['cols'])]
        columns += [{'key': key, 'label': label, 'kind': KIND.get(kind, 'text')}
                    for key, label, kind in section['extra']]
        for row in section['rows']:
            values = {'_label': row.get('excel_label', row['label']) if relabel else row['label'],
                      '_tone': row.get('tone'), **{key: row.get(key) for key, _l, _k in section['extra']}}
            values.update({f"_cell_{i}": value for i, value in enumerate(row['cells'])})
            rows.append(values)
    elif section['kind'] == 'table':
        keep = section.get('print') if printed else None
        shown = [c for c in section['columns'] if keep is None or c[0] in keep]
        columns = []
        for key, label, kind in shown:
            for twin, twin_label, twin_kind in excel.get(key, ()):
                if twin_kind == 'split':
                    names = dict.fromkeys(name for row in section['rows'] for name, _v in row.get(twin) or ())
                    columns += [{'key': f'{twin}\x1f{name}', 'label': f'{twin_label or label} - {name}',
                                 'kind': 'decimal'} for name in names]
                else:
                    columns.append({'key': twin, 'label': twin_label or label, 'kind': KIND.get(twin_kind, 'text')})
            if key in excel:
                continue
            if kind == 'qty' and unit_label:
                columns += [{'key': key, 'label': label, 'kind': 'decimal'},
                            {'key': key + '_unit', 'label': f'{label} - {unit_label}', 'kind': 'text'}]
            else:
                columns.append({'key': key, 'label': label, 'kind': KIND.get(kind, 'text')})
        for row in section['rows']:
            # The row's colour: a sub that says "red: nothing left" means the red rows.
            values = {'_tone': row.get('tone')}
            for key, _label, kind in shown:
                value = row.get(key)
                if key in excel:
                    for twin, _l, twin_kind in excel[key]:
                        if twin_kind == 'split':
                            values.update({f'{twin}\x1f{name}': figure for name, figure in row.get(twin) or ()})
                        else:
                            values[twin] = row.get(twin)
                    continue
                if value is None and (row.get('badges') or {}).get(key) and not unit_label:
                    value = row['badges'][key]
                elif kind == 'qty' and unit_label:
                    values[key + '_unit'] = _plain(row.get(key + '_unit') or '')
                    values[key] = value
                    continue
                elif kind == 'qty' and value is not None:
                    value = f"{value:,.2f} {row.get(key + '_unit') or ''}"
                text = KIND.get(kind, 'text') == 'text' or isinstance(value, str)
                values[key] = _plain(value) if text else value
            rows.append(values)
    return columns, rows


class RetailReportSales(models.TransientModel):
    _name = 'retail.report.sales'
    _inherit = 'retail.report.wizard'
    _description = "Smart Sales Report"
    _report_xmlid = 'retail_reports.action_report_sales'
    _report_title = "Smart Sales Report"

    # Sales are compared by calendar month, not the financial month the HR reports use, and up to
    # yesterday: today is still being sold. On the 1st that is the whole of last month.
    date_from = fields.Date(default=lambda self: self._yesterday().replace(day=1))
    date_to = fields.Date(default=lambda self: self._yesterday())
    report_kind = fields.Selection([
        ('owner', "Owner's report: sales by branch"),
        ('summary', "Executive summary"),
        ('best', "The best: products, departments, branches"),
        ('scorecard', "Branch scorecard"),
        ('departments', "Departments in every branch"),
        ('quantities', "Quantities by unit"),
        ('dept_units', "Quantities of each department"),
        ('demand', "Demand: the items most asked for"),
        ('items', "Best sellers by value"),
        ('movers_up', "Items selling more"),
        ('movers_down', "Items selling less"),
        ('offers', "Discounts running now"),
        ('offers_ended', "Discounts over: the price is back"),
        ('own', "Our products and today's price"),
        ('returns', "Returns by account"),
        ('discounts', "Discounts by cashier"),
        ('negatives', "Below zero"),
        ('stagnant', "Stagnant stock 30/60/90"),
        ('reorder', "Reorder: out within three days"),
        ('odd', "Odd values"),
        ('receipts', "Receipts and transfers"),
        ('suppliers', "Suppliers"),
        ('profit', "Margin by branch"),
        ('forecast', "Forecast and early warning"),
        ('match', "The match with True5"),
        ('market_nights', "Competitors: what was pulled each night"),
        ('weekly', "Weekly report to the owner"),
    ], string="Report", required=True, default='owner')
    # The stock pages, reorder and the forecast read their own days whatever is chosen
    # (PAGE_SCOPE): the form hides dates that would change nothing on them.
    reads_period = fields.Boolean(compute='_compute_reads_period')

    @api.depends('report_kind')
    def _compute_reads_period(self):
        for wizard in self:
            page = SALES_REPORTS[wizard.report_kind][0] if wizard.report_kind else None
            wizard.reads_period = PAGE_SCOPE.get(page, 'period') == 'period'

    @api.depends_context('uid')
    def _compute_branch_domain(self):
        # The branches a True5 store is linked to, as the screen's own list: any other department
        # has no sales to read, and is refused when printed (_stores_for).
        linked = self.env['retail.sales.store'].sudo().search([('department_id', '!=', False)]).department_id
        for record in self:
            record.branch_domain = [('id', 'in', linked.ids)]

    def _check_source(self):
        # The administrator and senior management, as the Smart Sales pages themselves. Sending to
        # every administrator stays the administrator's (action_send_*_now).
        if not any(self.env.user.has_group(group) for group in FULL):
            raise AccessError(self.env._(
                "Smart Sales is open to the administrator and the senior management only."))

    # ------------------------------------------------------------------ every branch, whatever is ticked

    def _across_companies(self):
        """This wizard over every company the administrator belongs to, the one he works in first.
        Each branch department belongs to its branch company: with the switcher narrowed to head
        office, the branch he printed from the screen (which shows every branch) could be neither
        saved on the form, nor shown on it, nor read back to print -- an empty pick reads as the
        whole chain."""
        return self.with_context(allowed_company_ids=(self.env.company | self.env.user.company_ids).ids)

    @api.model_create_multi
    def create(self, vals_list):
        return super(RetailReportSales, self._across_companies()).create(vals_list).with_env(self.env)

    def write(self, vals):
        return super(RetailReportSales, self._across_companies()).write(vals)

    def web_read(self, specification):
        return super(RetailReportSales, self._across_companies()).web_read(specification)

    def _sheet_values(self):
        return super(RetailReportSales, self._across_companies())._sheet_values()

    def _yesterday(self):
        """Yesterday by the Cairo clock, or the backup's last whole day when the backup is behind or
        still has a shift of yesterday open: the screen's month stops there too, and a day the
        mirror does not hold whole would be compared as a day without sales."""
        day = self._retail_now().date() - timedelta(days=1)
        try:
            ready = self.env['retail.smart.sales']._complete_through()
        except UserError:  # a mirror out of reach must not stop the form opening; printing says why
            ready = None
        return min(day, ready) if ready else day

    # ------------------------------------------------------------------ the month buttons

    def action_current_month(self):
        self.ensure_one()
        end = self._yesterday()
        self.write({'date_from': end.replace(day=1), 'date_to': end})
        return self._reopen()

    def action_previous_month(self):
        self.ensure_one()
        end = self._yesterday().replace(day=1) - timedelta(days=1)
        self.write({'date_from': end.replace(day=1), 'date_to': end})
        return self._reopen()

    # ------------------------------------------------------------------ the file's name

    def _retail_file_labels(self):
        """Each report's name on its file."""
        _ = self.env._
        return {
            'owner': _("Sales report"), 'summary': _("Executive summary"), 'best': _("The best"),
            'scorecard': _("Branch scorecard"), 'departments': _("Departments report"),
            'quantities': _("Quantities report"), 'dept_units': _("Department quantities report"),
            'demand': _("Demand report"), 'items': _("Best sellers report"), 'movers_up': _("Items selling more"),
            'movers_down': _("Items selling less"), 'offers': _("Discounts report"),
            'offers_ended': _("Discounts over report"), 'own': _("Our products report"),
            'returns': _("Returns report"), 'discounts': _("Cashiers' discounts report"),
            'negatives': _("Below zero report"), 'stagnant': _("Stagnant stock report"),
            'reorder': _("Reorder report"), 'odd': _("Odd values report"), 'receipts': _("Receipts report"),
            'suppliers': _("Suppliers report"), 'profit': _("Profit report"), 'forecast': _("Forecast report"),
            'match': _("True5 match report"),
            'market_nights': _("Competitor prices pulled report"), 'weekly': _("Weekly report"),
        }

    def _retail_file_name(self):
        """The report's own name, its days and the branch when one is chosen."""
        self.ensure_one()
        return sales_file_name(self.env, self._retail_file_labels().get(self.report_kind) or self.report_kind,
                               self.date_from, self.date_to,
                               self.department_ids.name if len(self.department_ids) == 1 else None)

    def _retail_file_stem(self, sheet):
        return self._retail_file_name()

    # ------------------------------------------------------------------ the sheet

    def _page(self):
        page, part, _section = SALES_REPORTS[self.report_kind]
        return self.env['retail.smart.sales'].get_page(page, {
            'period': 'custom', 'date_from': fields.Date.to_string(self.date_from),
            'date_to': fields.Date.to_string(self.date_to), 'branch_ids': self.department_ids.ids,
            # Every item below zero on paper, not the screen's forty.
            'every': self.report_kind == 'negatives',
        }, part=part)

    def _sheet(self):
        _ = self.env._
        self.ensure_one()
        if self.report_kind == 'weekly':
            return self._weekly_sheet()
        page = self._page()
        wanted = SALES_REPORTS[self.report_kind][2]
        section = next((s for s in page['sections'] if s['key'] == wanted), None)
        columns, rows = _grid(section, printed=True) if section else ([], [])
        title = dict(self._fields['report_kind']._description_selection(self.env))[self.report_kind]
        fresh = page.get('freshness') or {}
        notes = [_("Read from the True5 backup: last sale %(sale)s, %(open)s shifts still open.",
                   sale=fresh.get('last_sale') or '—', open=fresh.get('open_shifts') or 0)]
        # Zaki's notes in a box of their own on paper, the most urgent first; Excel, Word and the chat
        # keep them as lines under the table.
        advice = [_plain(item['text']) for s in page['sections'] if s['kind'] == 'notes' for item in s['items']]
        paper_notes = list(notes)
        notes += ['• ' + line for line in advice]
        kpis = list(page['kpis'])
        # The owner's report carries the best of the same days on its first page.
        if self.report_kind == 'owner':
            best = self.env['retail.smart.sales'].get_page('best', {
                'period': 'custom', 'date_from': fields.Date.to_string(self.date_from),
                'date_to': fields.Date.to_string(self.date_to), 'branch_ids': self.department_ids.ids,
            }, part='best')
            kpis += best['kpis']
        cards = [_card(kpi) for kpi in kpis]
        # The days the figures really read, which are the dates chosen only on a page that reads the
        # period: the stock pages read the newest backup, reorder the last complete days and the
        # forecast the month to the last whole day, whatever the form says (PAGE_SCOPE).
        if page.get('scope_note'):
            label = _("Period") if page.get('scope', 'period') == 'period' else _("Figures")
            when = (label, _plain(page['scope_note']))
        else:
            when = self._period_filter()
        return {
            'title': title, 'department_line': _("Smart Sales"),
            'filters': [when, *self._scope_filters()],
            'cards': cards, 'advice': advice, 'paper_notes': paper_notes,
            'caption': section and _plain(section['title']),
            'caption_sub': section and _paper_sub(section.get('sub')),
            'columns': columns,
            'groups': [{'name': '', 'rows': rows, 'subtotal': None}],
            # Who printed it, by name, and nobody's approval: a sales reading for management, not a
            # document anybody signs off. The tester found it went up with no name on it at all.
            'totals': None, 'notes': notes, 'signatures': [_("Prepared by")],
            'empty': _("Nothing in this selection."),
            # Excel's own (action_excel): the page's cards and section, every figure a number.
            'excel': {'when': self._excel_when(page), 'kpis': kpis, 'section': section},
        }

    # ------------------------------------------------------------------ the weekly report

    def _weekly_sheet(self):
        """The week on one sheet, every figure a page's own: the best and the
        weakest branch by growth on the days compared (owner page), the offer that brought the most
        extra sales and the one that sold no more (offers), what to look at first -- the cashiers' own
        discounts (discounts page), returns above each branch's normal (returns page) and a day's
        sales of the items that ran out (reorder page, on the newest stock) -- and every branch's
        returns rate against its normal."""
        _ = self.env._
        Sales = self.env['retail.smart.sales']
        filters = {'period': 'custom', 'date_from': fields.Date.to_string(self.date_from),
                   'date_to': fields.Date.to_string(self.date_to), 'branch_ids': self.department_ids.ids}
        # Each part alone, as its page was before the merge.
        pages = {part: Sales.get_page(page, filters, part=part) for page, part in (
            ('owner', 'owner'), ('discounts', 'offers'), ('discounts', 'discounts'), ('returns', 'returns'),
            ('reorder', 'reorder'))}

        def kpi(page, key):
            return next((k for k in pages[page]['kpis'] if k['key'] == key), {'value': None})

        def rows(page, key):
            return next((s['rows'] for s in pages[page]['sections'] if s['key'] == key), [])

        def money(value):
            return f"{value or 0:,.0f}"

        branches = rows('owner', 'branches')
        ranked = [r for r in branches if r.get('growth') is not None]
        best = max(ranked, key=lambda r: r['growth']) if ranked else None
        weakest = min(ranked, key=lambda r: r['growth']) if len(ranked) > 1 else None
        offers = [r for r in rows('offers', 'offers') + rows('offers', 'offers_ended') if r.get('offer')]
        brought = max((r for r in offers if (r.get('extra_value') or 0) > 0), key=lambda r: r['extra_value'],
                      default=None)
        flat = max((r for r in offers if r.get('tone') == 'bad'), key=lambda r: r['given'] or 0, default=None)
        discounts = kpi('discounts', 'cashier')['value'] or 0
        top_cashier = next(iter(rows('discounts', 'cashiers')), None)
        above = [r for r in rows('returns', 'branches') if r.get('above')]
        returns_over = sum(r['returns'] - r['normal'] / 100 * r['gross'] for r in above)
        out_lost = kpi('reorder', 'lost')['value'] or 0

        def branch_card(key, label, row):
            if not row:
                return _kpi(key, label, None, kind='text', sub=_("no branch to compare"))
            return _kpi(key, label, row['name'], kind='text', delta=row['growth'],
                        sub=_("net %(net)s EGP", net=money(row['net'])))

        cards = [
            kpi('owner', 'net'),
            branch_card('best', _("Best branch"), best),
            branch_card('weakest', _("Weakest branch"), weakest),
            _kpi('brought', _("The offer that brought the most"), brought['name'] if brought else None, kind='text',
                 tone='good' if brought else None,
                 sub=_("%(extra)s EGP sold more · %(given)s EGP of discount", extra=money(brought['extra_value']),
                       given=money(brought['given'])) if brought else _("no offer sold more")),
            _kpi('flat', _("An offer that sold no more"), flat['name'] if flat else None, kind='text',
                 tone='bad' if flat else None,
                 sub=_("%(given)s EGP of discount, no extra sales", given=money(flat['given'])) if flat
                 else _("every offer sold more")),
            _kpi('discounts', _("Cashiers' own discounts"), discounts, tone='bad' if discounts else None,
                 sub=_("most by %(cashier)s", cashier=top_cashier['name']) if top_cashier and discounts else None),
            _kpi('returns_over', _("Returns above normal"), returns_over, tone='bad' if above else None,
                 sub=_("%(count)s branches above their normal", count=len(above))),
            _kpi('out_lost', _("Out of stock: a day's sales of them"), out_lost, tone='bad' if out_lost else None,
                 sub=_("%(count)s items still asked for, on the newest stock", count=kpi('reorder', 'out')['value'] or 0)),
        ]
        # Never «money lost»: what to look at first, and its size.
        first = sorted([(discounts, _("cashiers' own discounts under the price of the day")),
                        (returns_over, _("returns above each branch's normal")),
                        (out_lost * 7, _("a week's sales of the items that ran out"))], key=lambda x: -x[0])
        notes = [_("To look at first: %(what)s, %(value)s EGP.", what=first[0][1], value=money(first[0][0]))
                 if first[0][0] else _("Nothing to look at in the cashiers' discounts, the returns or the items "
                                       "that ran out.")]
        for page in pages.values():
            for items in (s['items'] for s in page['sections'] if s['kind'] == 'notes'):
                notes += ['• ' + _plain(item['text']) for item in items]
        columns = [{'key': 'name', 'label': _("Branch"), 'kind': 'text'},
                   {'key': 'net', 'label': _("Net sales"), 'kind': 'amount'},
                   {'key': 'growth', 'label': _("vs the days compared"), 'kind': 'delta'},
                   {'key': 'returns_pct', 'label': _("Returns"), 'kind': 'percent'},
                   {'key': 'returns_normal', 'label': _("Its normal"), 'kind': 'percent'}]
        lines = [{'_tone': 'bad' if (r.get('tones') or {}).get('returns_pct') else None, 'name': _plain(r['name']),
                  'net': r['net'], 'growth': r.get('growth'), 'returns_pct': r.get('returns_pct'),
                  'returns_normal': r.get('returns_normal')} for r in branches]
        return {
            'title': _("Weekly report to the owner"), 'department_line': _("Smart Sales"),
            'filters': [(_("Week"), _plain(pages['owner']['scope_note'])), *self._scope_filters()],
            'cards': [_card(card) for card in cards],
            'caption': _("Returns rate against each branch's normal"),
            'caption_sub': _("red: above its own normal, the same days of the weeks before"),
            'columns': columns, 'groups': [{'name': '', 'rows': lines, 'subtotal': None}],
            'totals': None, 'notes': notes, 'signatures': [],
            'empty': _("Nothing in this selection."),
            # Excel's own (action_excel): the same cards and table, every figure a number.
            'excel': {
                'when': self._excel_when(pages['owner']), 'kpis': cards,
                'section': self._weekly_excel_section(columns, lines),
            },
        }

    def _weekly_excel_section(self, columns, lines):
        """The weekly report's table as a page's section, for Excel: the columns it prints, named as
        the screen names their kinds."""
        title = self.env._("Returns rate against each branch's normal")
        screen = [(column['key'], column['label'], SCREEN_KIND.get(column['kind'], column['kind']))
                  for column in columns]
        return {'kind': 'table', 'title': title, 'columns': screen,
                'rows': [dict(line, tone=line['_tone']) for line in lines]}

    # ------------------------------------------------------------------ the report in Excel

    def _retail_sales_xlsx(self):
        """The report as one sheet to calculate on: its days as
        dates, the branches, the cards as figures and their change as a percentage, then its table
        as the page's Excel writes it -- the same figures the paper prints, with no sentence holding a
        figure. HR's reports keep the shared layout (retail_report_xlsx)."""
        self.ensure_one()
        sheet = self._sheet_values()
        excel = sheet['excel']
        out = io.BytesIO()
        book = _Book(out, (self.env.lang or '').startswith('ar'), self.env._("Unit"))
        ws = book.sheet(sheet['title'])
        ws.write_string(0, 0, _plain(sheet['title']), book.big)
        row = book.facts(ws, 2, [*excel['when'], self._excel_branches(self.department_ids.ids)])
        row = book.cards(ws, row + 1, excel['kpis'], self._excel_labels())
        book.widen(ws, 0, 0, 34)
        book.widen(ws, 1, 2, 20)
        if excel.get('section'):
            book.grid(excel['section'], ws, row + 1)
        book.close()
        attachment = self.env['ir.attachment'].create({
            'name': f"{self._retail_file_name()}.xlsx", 'datas': base64.b64encode(out.getvalue()),
            'res_model': self._name, 'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })
        return {'type': 'ir.actions.act_url', 'url': f'/web/content/{attachment.id}?download=true', 'target': 'self'}

    def action_excel(self):
        self.ensure_one()
        self._check_source()
        return self._retail_sales_xlsx()

    def _retail_xlsx_download(self):
        # The form's «Excel» output prints the same workbook as its Excel button.
        return self._retail_sales_xlsx()

    # ------------------------------------------------------------------ any page in Excel

    def _excel_labels(self):
        _ = self.env._
        return [_("Figure"), _("Value"), _("Change against the days compared")]

    @api.model
    def _excel_when(self, data):
        """The days a page's figures read, as dates: its period and the days it is compared with on a
        page that reads the period, and the newest sale the backup holds on every page (the stock
        pages read that backup, whatever the period)."""
        _ = self.env._
        period, fresh = data.get('period') or {}, data.get('freshness') or {}
        facts = []
        if data.get('scope', 'period') == 'period' and period.get('start'):
            facts += [(_("From"), period['start']), (_("To"), period['end'])]
            if period.get('prev_start'):
                facts += [(_("Compared from"), period['prev_start']), (_("Compared to"), period['prev_end'])]
        if fresh.get('last_sale'):
            facts.append((_("Last sale in the backup"), fresh['last_sale']))
        return facts

    @api.model
    def _excel_branches(self, branch_ids):
        names = self.env['hr.department'].sudo().browse(branch_ids or []).mapped('name')
        return (self.env._("Branches"), ", ".join(names) or self.env._("All branches"))

    # ------------------------------------------------------------------ any page in Excel

    @api.model
    def action_excel_page(self, page, filters, title=None):
        """Every table of a Smart Sales page as the screen has it, in one workbook: the period and the cards on the first sheet, then one sheet a
        table, every figure a number. get_page's own figures, so the file never
        disagrees with the page it was taken from."""
        # get_page is the gate: the pages the user may open (marketing too), stripped as on screen.
        data = self.env['retail.smart.sales'].get_page(page, filters)
        out = io.BytesIO()
        book = _Book(out, (self.env.lang or '').startswith('ar'), self.env._("Unit"))
        title = title or page
        first = book.sheet(title)
        first.write_string(0, 0, _plain(title), book.big)
        row = book.facts(first, 2, [*self._excel_when(data), self._excel_branches((filters or {}).get('branch_ids'))])
        book.cards(first, row + 1, data['kpis'], self._excel_labels())
        book.widen(first, 0, 0, 34)
        book.widen(first, 1, 2, 20)
        for section in data['sections']:
            if section['kind'] in ('table', 'matrix'):
                book.grid(section)
        book.close()
        period = data.get('period') or {}
        chosen = self.env['hr.department'].sudo().browse(filters.get('branch_ids') or [])
        name = sales_file_name(self.env, title, period.get('start'), period.get('end'),
                               chosen.name if len(chosen) == 1 else None)
        return self._retail_page_xlsx(out, name, period.get('start'), period.get('end'))

    @api.model
    def action_excel_drill(self, kind, params, title=None):
        """A drill as the screen has it, every row of it and not only the page shown, in one workbook
: its days and its facts first, then its tables,
        every figure a number. The drill's own answer, so the file never
        disagrees with the screen."""
        _ = self.env._
        smart = self.env['retail.smart.sales']
        # drill is the gate: the drills the user may open, stripped as on screen.
        data = smart.drill(kind, params)
        rows = list(data.get('rows') or [])
        while data.get('page') and len(rows) < min(data.get('total') or 0, DRILL_EXCEL_ROWS):
            more = smart.drill(kind, params, len(rows))
            if not more.get('rows'):
                break
            rows += more['rows']
        title = title or data.get('title') or kind
        out = io.BytesIO()
        book = _Book(out, (self.env.lang or '').startswith('ar'), self.env._("Unit"))
        first = book.sheet(title)
        first.write_string(0, 0, _plain(title), book.big)
        start, end = (params or {}).get('start'), (params or {}).get('end')
        when = [(_("From"), start), (_("To"), end)] if start and end else []
        row = book.facts(first, 2, when)
        facts = data.get('facts') or []
        if facts:
            labels = self._excel_labels()[:2]
            for col, label in enumerate(labels):
                first.write_string(row + 1, col, label, book.head)
            # A fact written as words on screen gives Excel its figures instead ('excel').
            row = book.facts(first, row + 2, [
                (label, value, KIND.get(kind, 'text'))
                for fact in facts
                for label, value, kind in fact.get('excel') or [(fact['label'], fact.get('value'), fact.get('kind'))]])
        book.widen(first, 0, 0, 34)
        book.widen(first, 1, 2, 22)
        tables = [{**data, 'rows': rows}] + list(data.get('extra') or []) + ([data['family']] if data.get('family') else [])
        for table in tables:
            if table.get('columns'):
                book.grid({**table, 'kind': 'table'})
        book.close()
        return self._retail_page_xlsx(out, sales_file_name(self.env, title, start, end), start, end)

    @api.model
    def _retail_page_xlsx(self, out, name, start, end):
        values = {
            'name': name + '.xlsx',
            'datas': base64.b64encode(out.getvalue()),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        }
        # Marketing has no access to this wizard: its file is its own, attached to nothing, which
        # only the user who made it reads. So is a drill with no period (an invoice, a supplier's
        # balance): the wizard requires both dates.
        if start and end and any(self.env.user.has_group(group) for group in FULL):
            wizard = self.create({'date_from': start, 'date_to': end})
            values.update(res_model=self._name, res_id=wizard.id)
        attachment = self.env['ir.attachment'].create(values)
        return {'type': 'ir.actions.act_url', 'url': f'/web/content/{attachment.id}?download=true', 'target': 'self'}

    # ------------------------------------------------------------------ the noon send

    @api.model
    def _retail_sales_recipients(self):
        return self.env.ref('base.group_system').sudo().all_user_ids.filtered(
            lambda user: user.active and not user.share and user.id != SUPERUSER_ID)

    @api.model
    def _retail_sales_pdf(self, day):
        """Yesterday whole and the month up to yesterday, as one PDF, for the current user."""
        wizards = self.create([
            {'report_kind': 'owner', 'date_from': day, 'date_to': day},
            {'report_kind': 'owner', 'date_from': day.replace(day=1), 'date_to': day},
        ])
        pdf, _type = self.env['ir.actions.report']._render_qweb_pdf(self._report_xmlid,
                                                                    res_ids=wizards.ids)
        return pdf

    @api.model
    def _retail_as_recipient(self, user):
        """This model as `user` alone: his language, his time zone and his own companies, his main one
        first. Never the context of whoever pressed Send now -- the companies ticked in that
        administrator's switcher refuse anybody who is not in every one of them."""
        context = {'lang': user.lang or 'ar_001',
                   'allowed_company_ids': (user.company_id | user.company_ids).ids}
        if user.tz:
            context['tz'] = user.tz
        return self.with_user(user).with_context(context)

    @api.model
    def _retail_weekly_pdf(self, end):
        """The week ending on Friday `end`, as one PDF, for the current user."""
        wizard = self.create({'report_kind': 'weekly', 'date_from': end - timedelta(days=6), 'date_to': end})
        pdf, _type = self.env['ir.actions.report']._render_qweb_pdf(self._report_xmlid, res_ids=wizard.ids)
        return pdf

    @api.model
    def _retail_send_sales(self, day, users=None):
        """The PDF of `day` to each of `users` (every administrator by default) in their chat; returns
        the ones who got it."""
        return self._retail_send_pdf(users, lambda me: (
            me._retail_sales_pdf(day), me.env._("Sales %(day)s.pdf", day=day),
            me.env._("Sales of %(day)s and the month so far", day=day)))

    @api.model
    def _retail_send_weekly(self, end, users=None):
        """The weekly report of the week ending on Friday `end` to each of `users`."""
        start = end - timedelta(days=6)
        return self._retail_send_pdf(users, lambda me: (
            me._retail_weekly_pdf(end), me.env._("Week %(start)s - %(end)s.pdf", start=start, end=end),
            me.env._("The week from %(start)s to %(end)s", start=start, end=end)))

    @api.model
    def _retail_send_pdf(self, users, make):
        """`make(me)` -> (pdf, file name, title) as each of `users` (every administrator by default),
        sent to his chat; returns the ones who got it. Each one runs in a savepoint of his own: one
        administrator's failure is logged and the others still get theirs."""
        Channel = self.env['discuss.channel'].with_user(SUPERUSER_ID)
        action = self.env.ref('retail_smart_sales.action_smart_sales_owner', raise_if_not_found=False)
        told = self.env['res.users']
        for user in self._retail_sales_recipients() if users is None else users:
            try:
                with self.env.cr.savepoint():
                    me = self._retail_as_recipient(user)
                    pdf, name, title = make(me)
                    _ = me.env._
                    chat = Channel._get_or_create_chat([user.partner_id.id], pin=False)
                    attachment = self.env['ir.attachment'].sudo().create({
                        'name': name, 'datas': base64.b64encode(pdf),
                        'res_model': 'discuss.channel', 'res_id': chat.id, 'mimetype': 'application/pdf',
                    })
                    body = Markup('<p><b>%s</b></p>') % title
                    if action:
                        body += Markup('<p><a href="/odoo/action-%s">%s</a></p>') % (
                            action.id, _("Open Smart Sales"))
                    chat.message_post(body=body, attachment_ids=attachment.ids,
                                      author_id=self.env.ref('base.partner_root').id,
                                      message_type='comment', subtype_xmlid='mail.mt_comment')
                told |= user
            except Exception:  # noqa: BLE001 -- one administrator's failure must not stop the others
                _logger.exception("retail: the noon sales report failed for user %s", user.id)
        return told

    @api.model
    def _retail_now(self):
        return datetime.now(self.env['ar.daily.attendance']._local_timezone())

    @api.model
    def _retail_whole_through(self):
        """The mirror's last whole day, or None when it cannot be read (the cron waits and says so)."""
        try:
            return self.env['retail.smart.sales']._complete_through()
        except UserError as exc:
            _logger.warning("retail: the noon sales report waits for the mirror: %s", exc)
            return None

    @api.model
    def _retail_told_on(self, today, param=TOLD_PARAM):
        told = self.env['ir.config_parameter'].sudo().get_param(param) or ''
        on, _sep, ids = told.partition(':')
        return {int(uid) for uid in ids.split(',') if uid} if on == today else set()

    @api.model
    def _retail_sales_late(self, day, users, ready):
        """One line in the chat of each administrator who has not had `day`'s report when the window
        closes: without it, a report that never came looks like one not sent yet."""
        Channel = self.env['discuss.channel'].with_user(SUPERUSER_ID)
        for user in users:
            try:
                with self.env.cr.savepoint():
                    _ = self._retail_as_recipient(user).env._
                    if not ready:
                        why = _("the sales mirror could not be read")
                    elif ready < day:
                        why = _("the True5 backup is whole only up to %(day)s", day=ready)
                    else:
                        why = _("it could not be prepared; the server log says why")
                    chat = Channel._get_or_create_chat([user.partner_id.id], pin=False)
                    chat.message_post(
                        body=Markup('<p>%s</p>') % _(
                            "Yesterday's sales report, %(day)s, did not go out today: %(why)s. "
                            "Smart Sales still prints it.", day=day, why=why),
                        author_id=self.env.ref('base.partner_root').id,
                        message_type='comment', subtype_xmlid='mail.mt_comment')
            except Exception:  # noqa: BLE001 -- one administrator's failure must not stop the others
                _logger.exception("retail: the late sales report note failed for user %s", user.id)

    @api.model
    def _retail_make_noon_cron(self):
        """Called by the data file on every install and upgrade: makes each cron of CRONS the first
        time only. A database that already has one (installed before its mark) is marked and left
        alone."""
        Params = self.env['ir.config_parameter'].sudo()
        for xmlid, (mark, name, code, minutes) in CRONS.items():
            if Params.get_param(mark):
                continue
            if not self.env.ref(xmlid, raise_if_not_found=False):
                self.env['ir.cron'].sudo()._load_records([{'xml_id': xmlid, 'noupdate': True, 'values': {
                    'name': name, 'model_id': self.env['ir.model']._get_id(self._name), 'state': 'code',
                    'code': code, 'interval_number': minutes, 'interval_type': 'minutes', 'active': True,
                }}])
            Params.set_param(mark, '1')

    @api.model
    def _cron_retail_sales_daily(self):
        """Yesterday's sales, once a day from noon Cairo, as soon as the mirror has yesterday whole.
        An administrator whose send failed is tried again, alone, on the next run; whoever still has
        nothing when the window closes is told that the report is late, once."""
        now = self._retail_now()
        if (now.hour, now.minute) < SEND_FROM:
            return False
        Params = self.env['ir.config_parameter'].sudo()
        today = fields.Date.to_string(now.date())
        if Params.get_param(SENT_PARAM) == today:
            return False
        day = now.date() - timedelta(days=1)
        told_before = self._retail_told_on(today)
        waiting = self._retail_sales_recipients().filtered(lambda user: user.id not in told_before)
        if now.hour >= SEND_UNTIL_HOUR:
            if waiting:
                self._retail_sales_late(day, waiting, self._retail_whole_through())
            Params.set_param(SENT_PARAM, today)
            return False
        ready = self._retail_whole_through()
        # A backup that has not brought yesterday in yet, or with a shift of it still open, would
        # send a day half in; the next quarter of an hour tries again.
        if not ready or ready < day:
            _logger.info("retail: the noon sales report waits for %s (the mirror is whole up to %s)",
                         day, ready)
            return False
        told = self._retail_send_sales(day, waiting)
        if told:
            have = sorted(told_before | set(told.ids))
            Params.set_param(TOLD_PARAM, f"{today}:{','.join(map(str, have))}")
        # Done only once everybody has it: a failure, for one or for all, is tried again.
        if not waiting - told:
            Params.set_param(SENT_PARAM, today)
        return told

    @api.model
    def action_send_daily_now(self):
        """The send button: yesterday's report to every administrator now, whatever the hour, once the
        backup holds yesterday whole: the screen offers "yesterday's sales report", and a day still
        being sold would go out under that name half in. It does not count as the day's noon send.

        Returns {'sent', 'recipients'}. One administrator's failure is logged and the others still
        get theirs, so only the count tells the screen whether anybody did."""
        _ = self.env._
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_("Smart Sales is open to the administrator only."))
        day = self._retail_now().date() - timedelta(days=1)
        ready = self.env['retail.smart.sales']._complete_through()
        if not ready or ready < day:
            raise UserError(_("Yesterday, %(day)s, is not whole in the True5 backup yet: it is whole up to "
                              "%(ready)s. Send it after the next sync.", day=day, ready=ready or '—'))
        recipients = self.sudo()._retail_sales_recipients()
        told = self.sudo()._retail_send_sales(day, recipients)
        return {'sent': len(told), 'recipients': len(recipients)}


    # ------------------------------------------------------------------ the Saturday send

    @api.model
    def _retail_week_due(self, now, scheduled=True):
        """The Friday ending the last full week. `scheduled`: from Saturday WEEK_SEND_FROM only, so
        early on Saturday it is still the week before."""
        since = (now.weekday() - 4) % 7          # days since Friday; Friday itself is not over
        end = now.date() - timedelta(days=since or 7)
        if scheduled and since == 1 and (now.hour, now.minute) < WEEK_SEND_FROM:
            end -= timedelta(days=7)
        return end

    @api.model
    def _cron_retail_sales_weekly(self):
        """The last full week to every administrator, once, from Saturday WEEK_SEND_FROM, as soon as
        the mirror holds its Friday whole. An administrator whose send failed is tried again alone."""
        Params = self.env['ir.config_parameter'].sudo()
        end = self._retail_week_due(self._retail_now())
        week = fields.Date.to_string(end)
        if Params.get_param(WEEK_SENT_PARAM) == week:
            return False
        ready = self._retail_whole_through()
        if not ready or ready < end:
            _logger.info("retail: the weekly sales report waits for %s (the mirror is whole up to %s)",
                         end, ready)
            return False
        told_before = self._retail_told_on(week, WEEK_TOLD_PARAM)
        waiting = self._retail_sales_recipients().filtered(lambda user: user.id not in told_before)
        told = self._retail_send_weekly(end, waiting)
        if told:
            have = sorted(told_before | set(told.ids))
            Params.set_param(WEEK_TOLD_PARAM, f"{week}:{','.join(map(str, have))}")
        if not waiting - told:
            Params.set_param(WEEK_SENT_PARAM, week)
        return told

    @api.model
    def action_send_weekly_now(self):
        """The «send the week» button: the last full week to every administrator now, whatever the day,
        once the backup holds its Friday whole. It does not count as the Saturday send. Returns
        {'sent', 'recipients'}, as the noon send's button does."""
        _ = self.env._
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_("Smart Sales is open to the administrator only."))
        end = self._retail_week_due(self._retail_now(), scheduled=False)
        ready = self.env['retail.smart.sales']._complete_through()
        if not ready or ready < end:
            raise UserError(_("The week ending %(day)s is not whole in the True5 backup yet: it is whole up to "
                              "%(ready)s. Send it after the next sync.", day=end, ready=ready or '—'))
        recipients = self.sudo()._retail_sales_recipients()
        told = self.sudo()._retail_send_weekly(end, recipients)
        return {'sent': len(told), 'recipients': len(recipients)}


class ReportSales(models.AbstractModel):
    _name = 'report.retail_reports.report_sales'
    _inherit = 'retail.report.parser'
    _description = "Smart Sales Report Values"
    _wizard_model = 'retail.report.sales'


class RetailSmartSalesPrinting(models.AbstractModel):
    """The print and send buttons of the owner's dashboard open this app's wizard."""
    _inherit = 'retail.smart.sales'

    @api.model
    def _printing_options(self):
        if not any(self.env.user.has_group(group) for group in FULL):
            # Marketing takes its pages to Excel; printing and the noon send stay the administrator's.
            return {'model': 'retail.report.sales', 'excel_method': 'action_excel_page',
                    'excel_drill_method': 'action_excel_drill'}
        if not self.env.user.has_group('base.group_system'):
            # Senior management prints, without the buttons that send to every administrator.
            return {'action': 'retail_reports.action_sales_report', 'model': 'retail.report.sales',
                    'excel_method': 'action_excel_page', 'excel_drill_method': 'action_excel_drill'}
        return {'action': 'retail_reports.action_sales_report', 'model': 'retail.report.sales',
                'send_method': 'action_send_daily_now', 'week_method': 'action_send_weekly_now',
                'excel_method': 'action_excel_page', 'excel_drill_method': 'action_excel_drill'}
