"""The Word copy of a report: the same sheet the
PDF lays out, on the same letterhead -- logo, company, department line, print date and page X of
Y in the header, the confidentiality line in the footer, the title, the filters, the cards, the
table grouped by branch with its subtotals and total, the notes and the signature boxes -- as a
document HR can still edit before it is signed. Letters go the same way from their HTML.

Written as plain WordprocessingML with the standard library: python-docx is not in the server's
image, and a report that needs a package the server does not have fails on the day it is asked
for, not when it is deployed.
"""
import base64
import io
import re
import zipfile
from datetime import date, datetime
from xml.sax.saxutils import escape

from lxml import etree, html as lxml_html

DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

NAVY = '394152'
MUTED = '6B7385'
BRANCH_FILL = 'EEF2F8'
SUBTOTAL_FILL = 'F2F2F2'
TOTAL_FILL = 'DDE3EC'
TONE_FILL = {'bad': 'F8D7D3', 'warn': 'FCEBD0', 'good': 'E2F0D9'}
TONE_INK = {'bad': 'B3261E', 'warn': '9A6A00', 'good': '1E7B45'}
# A4 in twentieths of a point, and the margins the PDF paper format uses (about 1.5 cm).
A4 = (11906, 16838)
MARGIN = 850
# More columns than this do not fit across a portrait page legibly.
PORTRAIT_COLUMNS = 8
EMU_PER_CM = 360000
ARABIC = re.compile('[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]')

W_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')


def _text(value):
    # Characters XML 1.0 refuses (a control character pasted into a name) would make Word call
    # the whole file corrupt.
    return escape(re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(value)))


class Document:
    """A small builder: paragraphs and tables in, a .docx out."""

    def __init__(self, rtl=False, landscape=False):
        self.rtl = rtl
        self.landscape = landscape
        self.body = []
        self.header = []
        self.footer = []
        self.logo = None

    # ------------------------------------------------------------------ runs and paragraphs

    def run(self, text, bold=False, size=None, color=None, field=None):
        """One run. `field` (PAGE, NUMPAGES) writes a live field instead of text."""
        props = []
        if bold:
            props += ['<w:b/>', '<w:bCs/>']
        if color:
            props.append('<w:color w:val="%s"/>' % color)
        if size:
            props += ['<w:sz w:val="%d"/>' % (size * 2), '<w:szCs w:val="%d"/>' % (size * 2)]
        if self.rtl and not field and ARABIC.search(str(text or '')):
            props.append('<w:rtl/>')
        rpr = '<w:rPr>%s</w:rPr>' % ''.join(props) if props else ''
        if field:
            return ('<w:r>%s<w:fldChar w:fldCharType="begin"/></w:r>'
                    '<w:r>%s<w:instrText xml:space="preserve"> %s </w:instrText></w:r>'
                    '<w:r>%s<w:fldChar w:fldCharType="separate"/></w:r>'
                    '<w:r>%s<w:t>1</w:t></w:r>'
                    '<w:r>%s<w:fldChar w:fldCharType="end"/></w:r>') % (
                        rpr, rpr, field, rpr, rpr, rpr)
        lines = str(text if text is not None else '').split('\n')
        parts = []
        for index, line in enumerate(lines):
            if index:
                parts.append('<w:br/>')
            parts.append('<w:t xml:space="preserve">%s</w:t>' % _text(line))
        return '<w:r>%s%s</w:r>' % (rpr, ''.join(parts))

    def para(self, runs, align=None, fill=None, before=0, after=60, keep=False, border=None,
             ltr=False):
        """A paragraph of `runs` (strings from run, or plain text). `align` is start, center
        or end: start and end follow the page's direction, as the PDF's do."""
        if isinstance(runs, str) and not runs.startswith('<w:r>'):
            runs = self.run(runs)
        props = []
        if keep:
            props.append('<w:keepNext/>')
        if border:
            props.append('<w:pBdr><w:%s w:val="single" w:sz="12" w:space="2" w:color="000000"/>'
                         '</w:pBdr>' % border)
        if fill:
            props.append('<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % fill)
        # Schema order matters to Word: bidi before spacing before jc.
        if self.rtl and not ltr:
            props.append('<w:bidi/>')
        props.append('<w:spacing w:before="%d" w:after="%d"/>' % (before, after))
        if align:
            # Word reads left and right logically in a right-to-left paragraph, which is what
            # the PDF's start and end mean; "start"/"end" themselves older Word refuses. A
            # left-to-right line on a right-to-left page takes them the other way round.
            sides = {'start': 'right', 'end': 'left'} if self.rtl and ltr else \
                {'start': 'left', 'end': 'right'}
            props.append('<w:jc w:val="%s"/>' % sides.get(align, align))
        return '<w:p><w:pPr>%s</w:pPr>%s</w:p>' % (''.join(props), ''.join(
            runs if isinstance(runs, (list, tuple)) else [runs]))

    def add(self, *blocks):
        self.body.extend(blocks)

    # ------------------------------------------------------------------ tables

    def table(self, rows, widths=None, header_rows=0, borders=True, layout_fixed=False):
        """`rows`: lists of cells, a cell being a dict {paras, fill, span, align}. The first
        `header_rows` repeat at the top of every page."""
        count = max((sum(cell.get('span', 1) for cell in row) for row in rows), default=1)
        widths = widths or [1] * count
        usable = (A4[1] if self.landscape else A4[0]) - 2 * MARGIN
        twips = [int(usable * w / sum(widths)) for w in widths]
        line = '<w:%s w:val="single" w:sz="4" w:space="0" w:color="9AA3B2"/>'
        border_xml = ('<w:tblBorders>%s</w:tblBorders>' % ''.join(
            line % side for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'))
            if borders else '<w:tblBorders>%s</w:tblBorders>' % ''.join(
                '<w:%s w:val="nil"/>' % side
                for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV')))
        out = ['<w:tbl><w:tblPr>',
               '<w:bidiVisual/>' if self.rtl else '',
               '<w:tblW w:w="5000" w:type="pct"/>', border_xml,
               '<w:tblLayout w:type="fixed"/>' if layout_fixed else '',
               '<w:tblCellMar><w:left w:w="70" w:type="dxa"/><w:right w:w="70" w:type="dxa"/>'
               '</w:tblCellMar></w:tblPr><w:tblGrid>',
               ''.join('<w:gridCol w:w="%d"/>' % w for w in twips), '</w:tblGrid>']
        for index, row in enumerate(rows):
            trpr = '<w:trPr><w:cantSplit/>%s</w:trPr>' % (
                '<w:tblHeader/>' if index < header_rows else '')
            cells = []
            col = 0
            for cell in row:
                span = cell.get('span', 1)
                width = sum(twips[col:col + span])
                col += span
                tcpr = '<w:tcW w:w="%d" w:type="dxa"/>' % width
                if span > 1:
                    tcpr += '<w:gridSpan w:val="%d"/>' % span
                if cell.get('fill'):
                    tcpr += '<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % cell['fill']
                tcpr += '<w:vAlign w:val="center"/>'
                paras = cell.get('paras') or [self.para('', after=0)]
                cells.append('<w:tc><w:tcPr>%s</w:tcPr>%s</w:tc>' % (tcpr, ''.join(paras)))
            out.append('<w:tr>%s%s</w:tr>' % (trpr, ''.join(cells)))
        out.append('</w:tbl>')
        return ''.join(out)

    def cell(self, text, bold=False, color=None, fill=None, align=None, span=1, size=None):
        return {'paras': [self.para(self.run(text, bold=bold, color=color, size=size),
                                    align=align, after=0)],
                'fill': fill, 'span': span}

    # ------------------------------------------------------------------ the logo

    def set_logo(self, image_base64, height_cm=1.5):
        """The company logo for the header, as PNG; a logo that cannot be read is left out
        rather than failing the report."""
        try:
            from PIL import Image
            raw = base64.b64decode(image_base64)
            image = Image.open(io.BytesIO(raw))
            png = io.BytesIO()
            image.save(png, format='PNG')
            width, height = image.size
        except Exception:  # noqa: BLE001 -- any unreadable logo is simply not printed
            return
        if not width or not height:
            return
        cy = int(height_cm * EMU_PER_CM)
        cx = min(int(cy * width / height), int(5 * EMU_PER_CM))
        cy = int(cx * height / width)
        self.logo = (png.getvalue(), cx, cy)

    def logo_run(self):
        if not self.logo:
            return ''
        _data, cx, cy = self.logo
        return (
            '<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            '<wp:extent cx="%(cx)d" cy="%(cy)d"/><wp:docPr id="1" name="Logo"/>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            '<pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="logo.png"/><pic:cNvPicPr/></pic:nvPicPr>'
            '<pic:blipFill><a:blip r:embed="rIdLogo"/><a:stretch><a:fillRect/></a:stretch>'
            '</pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%(cx)d" cy="%(cy)d"/>'
            '</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
            '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>') % {'cx': cx, 'cy': cy}

    # ------------------------------------------------------------------ the package

    def save(self):
        width, height = (A4[1], A4[0]) if self.landscape else A4
        if not self.body or self.body[-1].startswith('<w:tbl>'):
            # Word wants the body to end on a paragraph, not straight after a table.
            self.body.append(self.para('', after=0))
        section = (
            '<w:sectPr><w:headerReference w:type="default" r:id="rIdHeader"/>'
            '<w:footerReference w:type="default" r:id="rIdFooter"/>'
            '<w:pgSz w:w="%d" w:h="%d"%s/>'
            '<w:pgMar w:top="%d" w:right="%d" w:bottom="%d" w:left="%d" w:header="400" '
            'w:footer="400" w:gutter="0"/>%s</w:sectPr>') % (
                width, height, ' w:orient="landscape"' if self.landscape else '',
                MARGIN + 900, MARGIN, MARGIN, MARGIN, '<w:bidi/>' if self.rtl else '')
        document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<w:document %s><w:body>%s%s</w:body></w:document>') % (
                        W_NS, ''.join(self.body), section)
        header = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr %s>%s</w:hdr>'
                  % (W_NS, ''.join(self.header) or self.para('')))
        footer = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:ftr %s>%s</w:ftr>'
                  % (W_NS, ''.join(self.footer) or self.para('')))
        lang = 'w:bidi="ar-EG" ' if self.rtl else ''
        styles = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:docDefaults><w:rPrDefault><w:rPr>'
            '<w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial" w:eastAsia="Arial"/>'
            '<w:sz w:val="20"/><w:szCs w:val="20"/><w:lang w:val="en-US" %s/>'
            '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="60" w:line="264" '
            'w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
            '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
            '</w:style><w:style w:type="table" w:default="1" w:styleId="TableNormal">'
            '<w:name w:val="Normal Table"/><w:tblPr><w:tblCellMar><w:left w:w="108" w:type="dxa"/>'
            '<w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style></w:styles>'
        ) % lang
        rels = [
            ('rIdStyles', 'styles', 'styles.xml'),
            ('rIdHeader', 'header', 'header1.xml'),
            ('rIdFooter', 'footer', 'footer1.xml'),
        ]
        header_rels = []
        if self.logo:
            header_rels.append(('rIdLogo', 'image', 'media/logo.png'))
        base = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/'

        def relationships(items):
            return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '%s</Relationships>') % ''.join(
                        '<Relationship Id="%s" Type="%s%s" Target="%s"/>' % (rid, base, kind, target)
                        for rid, kind, target in items)

        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
            '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
            '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
            '</Types>')
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as package:
            package.writestr('[Content_Types].xml', content_types)
            package.writestr('_rels/.rels', relationships(
                [('rId1', 'officeDocument', 'word/document.xml')]))
            package.writestr('word/document.xml', document)
            package.writestr('word/styles.xml', styles)
            package.writestr('word/header1.xml', header)
            package.writestr('word/footer1.xml', footer)
            package.writestr('word/_rels/document.xml.rels', relationships(rels))
            package.writestr('word/_rels/header1.xml.rels', relationships(header_rels))
            if self.logo:
                package.writestr('word/media/logo.png', self.logo[0])
        return out.getvalue()


# ---------------------------------------------------------------------- figures as the PDF prints them

def _figure(value, kind, fmt_date, currency):
    """`value` as the PDF's report_cell prints it."""
    if value is None or value is False or value == '':
        return '-' if kind == 'number' else ''
    numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == 'money' and numeric:
        return currency(value)
    if kind == 'number' and numeric:
        if not value:
            return '-'
        rounded = round(value, 2)
        return '{:,}'.format(int(rounded)) if rounded == int(rounded) else '{:,.2f}'.format(
            rounded).rstrip('0').rstrip('.')
    if kind == 'amount' and numeric:
        return '{:,.0f}'.format(value)
    if kind == 'decimal' and numeric:
        return '{:,.2f}'.format(value)
    if kind in ('percent', 'delta') and numeric:
        sign = '+' if kind == 'delta' and value > 0 else ''
        return '%s%.1f%%' % (sign, value)
    if kind == 'date' and isinstance(value, (date, datetime)):
        return fmt_date(value)
    return str(value)


def _letterhead(doc, labels, department_line):
    """The header every page repeats, as the PDF's: logo, company and department line, print
    date and page X of Y; and the footer with the confidentiality line and who printed it."""
    page_runs = [doc.run('', size=8, field='PAGE'), doc.run('/', size=8),
                 doc.run('', size=8, field='NUMPAGES')]
    label = doc.run(labels['page'], size=8)
    page_runs = page_runs + [doc.run(' ', size=8), label] if doc.rtl else \
        [label, doc.run(' ', size=8)] + page_runs
    rows = [[
        {'paras': [doc.para(doc.logo_run() or doc.run(''), align='start', after=0)]},
        {'paras': [doc.para(doc.run(labels['company'], bold=True, size=13), align='center',
                            after=0),
                   doc.para(doc.run(department_line or '', color=MUTED), align='center',
                            after=0)]},
        {'paras': [doc.para(doc.run(labels['printed_on'], size=8), align='end', after=0),
                   # A left-to-right line: in a right-to-left one the two page fields are
                   # separate runs, and "1/2" came out "2/1".
                   doc.para(page_runs, align='end', after=0, ltr=True)]},
    ]]
    doc.header.append(doc.table(rows, widths=[26, 48, 26], borders=False))
    doc.header.append(doc.para('', border='bottom', after=0))
    doc.footer.append(doc.para(doc.run(labels['footer'], size=8, color=MUTED), align='center',
                               border='top', after=0))


def _signatures(doc, sheet, labels):
    signatures = sheet.get('signatures') or []
    if not signatures:
        return
    roles = [doc.cell(role, bold=True, align='center', fill='F4F5F7') for role in signatures]
    boxes = []
    for index, _role in enumerate(signatures):
        if index == 0 and sheet.get('prepared_by'):
            paras = [doc.para(doc.run(sheet['prepared_by']), align='center', after=0),
                     doc.para(doc.run(labels['printed_date'], color=MUTED, size=8),
                              align='center', after=0)]
        else:
            paras = [doc.para('', after=240),
                     doc.para(doc.run(labels['signature'], color=MUTED, size=8),
                              align='center', after=0)]
        boxes.append({'paras': paras})
    doc.add(doc.para('', after=120), doc.table([roles, boxes]))


def sheet_to_docx(sheet, labels, rtl=False, logo=None, fmt_date=str, currency=None):
    """The .docx bytes for `sheet` (retail.report.wizard._sheet_values).

    `labels` carries the words the sheet itself does not, already in the reader's language:
    company, printed_on, printed_date, page, footer, branch_total, total, signature."""
    currency = currency or '{:,.2f}'.format
    columns = sheet.get('columns') or []
    doc = Document(rtl=rtl, landscape=len(columns) > PORTRAIT_COLUMNS)
    if logo:
        doc.set_logo(logo)
    _letterhead(doc, labels, sheet.get('department_line'))

    doc.add(doc.para(doc.run(sheet.get('title') or '', bold=True, size=14, color='FFFFFF'),
                     align='center', fill=NAVY, after=60))
    filters = sheet.get('filters') or []
    if filters:
        runs = []
        for index, (label, value) in enumerate(filters):
            if index:
                runs.append(doc.run('  |  ', color=MUTED))
            runs += [doc.run('%s: ' % label, color=MUTED), doc.run(value, bold=True)]
        doc.add(doc.para(runs, align='center', after=160))

    cards = sheet.get('cards') or []
    if cards:
        for chunk in sheet.get('card_rows') or [cards]:
            label_row, value_row = [], []
            for card in chunk:
                value = card['value']
                if card.get('kind') == 'money' and isinstance(value, (int, float)):
                    value = currency(value)
                runs = [doc.run(value, bold=True, size=12,
                                color=TONE_INK.get(card.get('tone')))]
                if card.get('delta'):
                    runs.append(doc.run('  %s' % card['delta'], size=8,
                                        color=TONE_INK.get(card.get('delta_tone'), MUTED)))
                paras = [doc.para(runs, align='center', after=0)]
                if card.get('sub'):
                    paras.append(doc.para(doc.run(card['sub'], size=7, color=MUTED),
                                          align='center', after=0))
                label_row.append(doc.cell(card['label'], color=MUTED, align='center', size=8,
                                          fill='F7F8FA'))
                value_row.append({'paras': paras})
            doc.add(doc.table([label_row, value_row]), doc.para('', after=80))

    if sheet.get('caption'):
        doc.add(doc.para(doc.run(sheet['caption'], bold=True, size=11), keep=True, after=20))
        if sheet.get('caption_sub'):
            doc.add(doc.para(doc.run(sheet['caption_sub'], color=MUTED, size=8), keep=True))

    if columns:
        span = len(columns) + 1
        number_kinds = ('money', 'number', 'amount', 'decimal', 'percent', 'delta', 'date')
        widths = [4] + [18 if column['kind'] == 'text' else 10 for column in columns]
        head = [doc.cell('#', bold=True, color='FFFFFF', fill=NAVY, align='center', size=9)] + [
            doc.cell(column['label'], bold=True, color='FFFFFF', fill=NAVY, align='center', size=9)
            for column in columns]
        rows = [head]
        groups = [group for group in sheet.get('groups') or [] if group['rows']]
        if not groups:
            rows.append([doc.cell(sheet.get('empty') or '', color=MUTED, align='center',
                                  span=span)])

        def summary(values, label, fill):
            # The label runs across the columns before the first figure: in the narrow "#" or
            # code column alone it wrapped into a row four lines high.
            lead = next((index for index, column in enumerate(columns)
                         if column['key'] in values), len(columns))
            cells = [doc.cell(label, bold=True, fill=fill, span=lead + 1)]
            for column in columns[lead:]:
                text = _figure(values[column['key']], column['kind'], fmt_date, currency) \
                    if column['key'] in values else ''
                cells.append(doc.cell(text, bold=True, fill=fill, align='center'
                                      if column['kind'] in number_kinds else None))
            return cells

        for group in groups:
            if group.get('name'):
                rows.append([doc.cell(group['name'], bold=True, color=NAVY, fill=BRANCH_FILL,
                                      span=span)])
            for seq, row in enumerate(group['rows'], start=1):
                tone = row.get('_tone')
                fill = TONE_FILL.get(tone) if tone in TONE_FILL else (
                    'FAFAFB' if seq % 2 == 0 else None)
                cells = [doc.cell(seq, align='center', color=MUTED, fill=fill, size=9)]
                for column in columns:
                    value = row.get(column['key'])
                    bad = column['kind'] == 'delta' and isinstance(value, (int, float)) \
                        and value < 0
                    cells.append(doc.cell(
                        _figure(value, column['kind'], fmt_date, currency), fill=fill, size=9,
                        color=TONE_INK['bad'] if bad else None,
                        align='center' if column['kind'] in number_kinds else None))
                rows.append(cells)
            if group.get('subtotal'):
                rows.append(summary(group['subtotal'], ("%s %s" % (
                    labels['branch_total'], group.get('name') or '')).strip(), SUBTOTAL_FILL))
        if groups and sheet.get('totals'):
            rows.append(summary(sheet['totals'], labels['total'], TOTAL_FILL))
        doc.add(doc.table(rows, widths=widths, header_rows=1))

    notes = sheet.get('notes') or []
    if notes:
        doc.add(doc.para('', after=60))
        for line in notes:
            doc.add(doc.para(doc.run(line, color=MUTED, size=8), after=20))
    _signatures(doc, sheet, labels)
    return doc.save()


# ---------------------------------------------------------------------- letters, from their HTML

def html_to_blocks(doc, markup):
    """A letter's HTML (paragraphs, bold, line breaks, simple tables) as Word blocks: what the
    PDF prints from the same markup, so the two read the same."""
    if not markup or not str(markup).strip():
        return []
    root = lxml_html.fragment_fromstring(str(markup), create_parent='div')
    blocks = []

    def runs_of(node, bold=False):
        runs = []
        if node.text:
            runs.append(doc.run(re.sub(r'\s+', ' ', node.text), bold=bold))
        for child in node:
            if not isinstance(child.tag, str):
                pass
            elif child.tag == 'br':
                runs.append('<w:r><w:br/></w:r>')
            else:
                runs += runs_of(child, bold or child.tag in ('strong', 'b', 'th'))
            if child.tail:
                runs.append(doc.run(re.sub(r'\s+', ' ', child.tail), bold=bold))
        return runs

    def walk(node):
        loose = []

        def flush():
            if any(r for r in loose):
                blocks.append(doc.para(list(loose), after=120))
            loose.clear()

        if node.text and node.text.strip():
            loose.append(doc.run(re.sub(r'\s+', ' ', node.text.strip())))
        for child in node:
            if not isinstance(child.tag, str):
                continue
            if child.tag in ('p', 'h1', 'h2', 'h3', 'h4', 'li'):
                flush()
                bold = child.tag.startswith('h')
                blocks.append(doc.para(runs_of(child, bold=bold), after=120))
            elif child.tag == 'table':
                flush()
                rows = []
                for tr in child.iter('tr'):
                    rows.append([{'paras': [doc.para(runs_of(td, td.tag == 'th'), after=0)],
                                  'fill': TOTAL_FILL if 'rc-total' in (tr.get('class') or '')
                                  else None}
                                 for td in tr if isinstance(td.tag, str) and td.tag in ('td', 'th')])
                if rows:
                    blocks.append(doc.table(rows))
                    blocks.append(doc.para('', after=60))
            elif child.tag in ('div', 'section', 'ul', 'ol'):
                flush()
                walk(child)
            elif child.tag == 'br':
                loose.append('<w:r><w:br/></w:r>')
            else:
                loose.extend(runs_of(child, child.tag in ('strong', 'b')))
            if child.tail and child.tail.strip():
                loose.append(doc.run(re.sub(r'\s+', ' ', child.tail)))
        flush()

    walk(root)
    return blocks


def letter_to_docx(title, filters, body_html, labels, department_line=None, rtl=True, logo=None,
                   signatures=None, prepared_by=None, extra=()):
    """A letter on the letterhead: its title, its reference line, the body from its HTML,
    `extra` blocks the caller builds (an amounts table), and the signature boxes."""
    doc = Document(rtl=rtl)
    if logo:
        doc.set_logo(logo)
    _letterhead(doc, labels, department_line)
    doc.add(doc.para(doc.run(title, bold=True, size=14, color='FFFFFF'), align='center',
                     fill=NAVY, after=60))
    if filters:
        runs = []
        for index, (label, value) in enumerate(filters):
            if index:
                runs.append(doc.run('  |  ', color=MUTED))
            runs += [doc.run('%s: ' % label, color=MUTED), doc.run(value, bold=True)]
        doc.add(doc.para(runs, align='center', after=240))
    doc.add(*html_to_blocks(doc, body_html))
    for block in extra:
        doc.add(block(doc) if callable(block) else block)
    _signatures(doc, {'signatures': signatures or [], 'prepared_by': prepared_by}, labels)
    return doc.save()


def docx_labels(env, printed_on, prepared_by, confidential=None):
    """The words the letterhead prints, in the reader's language."""
    lang = env['res.lang']._lang_get(env.lang or 'en_US')
    shown = printed_on.strftime(lang.date_format) if lang and printed_on else str(printed_on or '')
    return {
        'company': env.company.name,
        'printed_on': env._("Printed %(date)s", date=shown),
        'printed_date': shown,
        'page': env._("Page"),
        'footer': "%s - %s - %s %s" % (
            env.company.name, confidential or env._("Confidential: for internal use."),
            env._("Printed by"), prepared_by or env.user.name),
        'branch_total': env._("Branch total"),
        'total': env._("Total"),
        'signature': env._("Signature and date"),
    }


def date_formatter(env):
    lang = env['res.lang']._lang_get(env.lang or 'en_US')
    pattern = lang.date_format if lang else '%Y-%m-%d'
    return lambda value: value.strftime(pattern)


def money_formatter(currency):
    return lambda value: currency.format(value) if currency else '{:,.2f}'.format(value)


def docx_download(owner, content, filename):
    """`content` attached to `owner` (the wizard or letter it was printed from, which only its
    maker can read), and the action that hands it to the browser."""
    attachment = owner.env['ir.attachment'].create({
        'name': filename, 'datas': base64.b64encode(content), 'mimetype': DOCX,
        'res_model': owner._name, 'res_id': owner.id})
    return {'type': 'ir.actions.act_url', 'target': 'self',
            'url': '/web/content/%s?download=true' % attachment.id}


def sheet_docx_download(owner, sheet, filename):
    env = owner.env
    content = sheet_to_docx(
        sheet, docx_labels(env, sheet.get('printed_on'), sheet.get('prepared_by')),
        rtl=(env.lang or env.user.lang or '').startswith('ar'), logo=env.company.logo,
        fmt_date=date_formatter(env), currency=money_formatter(sheet.get('currency')))
    return docx_download(owner, content, filename)


def check_docx(content):
    """Every XML part of `content` parses: what a test asserts before trusting a file Word
    would otherwise refuse to open."""
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        for name in package.namelist():
            if name.endswith('.xml') or name.endswith('.rels'):
                etree.fromstring(package.read(name))
        return package.read('word/document.xml').decode()
