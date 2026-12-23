"""The Excel copy of a report: the same sheet the PDF lays out, so the two can
never give different figures, as a workbook HR can sort, filter and total.

One worksheet: the letterhead lines, the filters, the summary figures, then a table with the
branch as its first column -- each branch's people one under the other, a heading row before them
and their subtotal after -- and the grand total at the foot. The notes follow; the signatures stay
on the PDF, which is the copy that is signed.
"""
import base64
import io
from datetime import date, datetime, time

import xlsxwriter

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

NAVY = '#394152'
MUTED = '#6B7385'
# Excel refuses these in a worksheet name, and a name over 31 characters.
SHEET_NAME_FORBIDDEN = str.maketrans({c: ' ' for c in '[]:*?/\\'})


def _width(column):
    if column['key'] == 'name':
        return 30
    return {'text': 22, 'money': 16, 'number': 12, 'date': 13}.get(column['kind'], 13)


def sheet_to_xlsx(sheet, labels, rtl=False):
    """The workbook's bytes for `sheet` (retail.report.wizard._sheet_values).

    `labels` carries the words the sheet itself does not: company, branch, branch_total, total,
    printed (already translated by the caller, which knows the reader's language)."""
    output = io.BytesIO()
    # Text stays text: by default xlsxwriter turns a string starting with "=" into a live formula
    # and an address into a link, and names on a sheet come from people and from True5.
    book = xlsxwriter.Workbook(output, {'in_memory': True, 'strings_to_formulas': False,
                                        'strings_to_urls': False})

    def fmt(**values):
        return book.add_format({'font_name': 'Arial', 'font_size': 10, 'valign': 'vcenter',
                                **values})

    company = fmt(bold=True, font_size=16, font_color=NAVY)
    plain = fmt(font_color=MUTED)
    title = fmt(bold=True, font_size=14, font_color='#FFFFFF', bg_color=NAVY, align='center')
    card_label = fmt(font_color=MUTED, align='center', top=1, left=1, right=1)
    card_value = fmt(bold=True, font_size=12, align='center', bottom=1, left=1, right=1)
    card_money = fmt(bold=True, font_size=12, align='center', bottom=1, left=1, right=1,
                     num_format='#,##0.00')
    head = fmt(bold=True, bg_color='#D9E1F2', border=1, text_wrap=True, align='center')
    branch_head = fmt(bold=True, font_color=NAVY, bg_color='#EEF2F8', border=1)
    cell = {
        'text': fmt(border=1),
        'number': fmt(border=1, num_format='#,##0.##'),
        'money': fmt(border=1, num_format='#,##0.00'),
        'date': fmt(border=1, num_format='yyyy-mm-dd', align='center'),
        # The kinds the Smart Sales sheets and the percentage columns use; without them any
        # such column refused the whole workbook with a KeyError.
        'amount': fmt(border=1, num_format='#,##0'),
        'decimal': fmt(border=1, num_format='#,##0.00'),
        'percent': fmt(border=1, num_format='0.0"%"'),
        'delta': fmt(border=1, num_format='+0.0"%";-0.0"%";0"%"'),
    }
    subtotal = {kind: fmt(bold=True, bg_color='#F2F2F2', border=1,
                          num_format=cell_format.num_format or '@')
                for kind, cell_format in cell.items()}
    total = {kind: fmt(bold=True, bg_color='#DDE3EC', border=1, top=2,
                       num_format=cell_format.num_format or '@')
             for kind, cell_format in cell.items()}
    note = fmt(font_color=MUTED, text_wrap=True, valign='top')

    name = (sheet.get('title') or 'Report').translate(SHEET_NAME_FORBIDDEN).strip()[:31]
    ws = book.add_worksheet(name or 'Report')
    if rtl:
        ws.right_to_left()

    columns = [{'key': '_branch', 'label': labels['branch'], 'kind': 'text'},
               {'key': '_seq', 'label': '#', 'kind': 'number'}] + list(sheet['columns'])
    last = len(columns) - 1
    for index, column in enumerate(columns):
        ws.set_column(index, index, 6 if column['key'] == '_seq' else _width(column))

    def write(row, col, value, kind, formats):
        if value is None or value is False or value == '':
            ws.write_blank(row, col, None, formats[kind])
        elif kind in ('number', 'money', 'amount', 'decimal', 'percent', 'delta') \
                and isinstance(value, (int, float)) and not isinstance(value, bool):
            ws.write_number(row, col, value, formats[kind])
        elif kind == 'date' and isinstance(value, date):
            moment = value if isinstance(value, datetime) else datetime.combine(value, time())
            ws.write_datetime(row, col, moment, formats[kind])
        else:
            ws.write_string(row, col, str(value), formats['text'])

    r = 0
    ws.merge_range(r, 0, r, last, labels['company'], company)
    r += 1
    if sheet.get('department_line'):
        ws.merge_range(r, 0, r, last, sheet['department_line'], plain)
        r += 1
    ws.set_row(r, 26)
    ws.merge_range(r, 0, r, last, sheet.get('title') or '', title)
    r += 1
    for label, value in sheet.get('filters') or []:
        ws.merge_range(r, 0, r, last, "%s: %s" % (label, value), plain)
        r += 1
    ws.merge_range(r, 0, r, last, labels['printed'], plain)
    r += 2

    cards = sheet.get('cards') or []
    if cards:
        # Not under the narrow # column: a figure there printed as ###.
        slots = [index for index, column in enumerate(columns) if column['key'] != '_seq']
        for index, card in zip(slots, cards):
            ws.write_string(r, index, str(card['label']), card_label)
            value = card['value']
            if card.get('kind') == 'money' and isinstance(value, (int, float)):
                ws.write_number(r + 1, index, value, card_money)
            else:
                ws.write_string(r + 1, index, str(value), card_value)
        r += 3

    header = r
    ws.set_row(r, 30)
    for index, column in enumerate(columns):
        ws.write_string(r, index, str(column['label']), head)
    r += 1

    groups = [group for group in sheet.get('groups') or [] if group['rows']]
    if not groups:
        ws.merge_range(r, 0, r, last, sheet.get('empty') or '', plain)
        r += 1
    for group in groups:
        ws.merge_range(r, 0, r, last, group['name'] or '', branch_head)
        r += 1
        for seq, row in enumerate(group['rows'], start=1):
            for index, column in enumerate(columns):
                value = group['name'] if column['key'] == '_branch' else \
                    seq if column['key'] == '_seq' else row.get(column['key'])
                write(r, index, value, column['kind'], cell)
            r += 1
        if group.get('subtotal'):
            for index, column in enumerate(columns):
                value = ("%s %s" % (labels['branch_total'], group['name'] or '')).strip() \
                    if index == 0 else group['subtotal'].get(column['key'])
                write(r, index, value, column['kind'] if index else 'text', subtotal)
            r += 1
    if groups and sheet.get('totals'):
        for index, column in enumerate(columns):
            value = labels['total'] if index == 0 else sheet['totals'].get(column['key'])
            write(r, index, value, column['kind'] if index else 'text', total)
        r += 1

    if groups:
        ws.autofilter(header, 0, r - 1, last)
    ws.freeze_panes(header + 1, 2)

    r += 1
    for line in sheet.get('notes') or []:
        ws.merge_range(r, 0, r, last, str(line), note)
        ws.set_row(r, 30)
        r += 1

    ws.set_landscape()
    ws.set_paper(9)
    ws.fit_to_pages(1, 0)
    ws.repeat_rows(header)
    book.close()
    return output.getvalue()


def xlsx_download(owner, sheet, filename):
    """The sheet as a workbook attached to `owner` (the wizard that printed it, which only its
    maker can read), and the action that hands it to the browser."""
    env = owner.env
    lang = env.lang or env.user.lang or ''
    content = sheet_to_xlsx(sheet, {
        'company': env.company.name,
        'branch': env._("Branch"),
        'branch_total': env._("Branch total"),
        'total': env._("Total"),
        'printed': env._("Printed %(date)s by %(name)s", date=sheet['printed_on'],
                         name=sheet['prepared_by']),
    }, rtl=lang.startswith('ar'))
    attachment = env['ir.attachment'].create({
        'name': filename, 'datas': base64.b64encode(content), 'mimetype': XLSX,
        'res_model': owner._name, 'res_id': owner.id})
    return {'type': 'ir.actions.act_url', 'target': 'self',
            'url': '/web/content/%s?download=true' % attachment.id}
