"""A competitor's price file, read whatever its shape.

The owner drops whatever list he has: a chain's own export, a delivery app's, a sheet staff typed on
a shelf check, a printed price list. XLSX, XLS, CSV or PDF, the columns in any order, the headers in Arabic or English or none.

A PDF is read as its lines of text. A line that splits into columns under a header of known names is
read as a sheet's row; any other line holding a price is cut into its barcode (8 to 14 digits), its
price (the last number on it) and its product (the rest), and the screen asks about those columns,
read from their cells.
Each column is read for what it is: its header first, then what is written in it, and the screen
asks only about a column it is not sure of (review/prices.py).

    product the competitor's name for the product needed
    price what the shopper pays, VAT in, in pounds needed
    size the pack size as printed: «1 لتر», «6 × 200 مل»
    barcode the pack's barcode: a link at once to our item that carries it
    date the day the price was seen, else the day the file says
    competitor the chain, when one file holds several

A file is read whole before anything is saved: one row whose price cannot be read, and nothing of
the file is saved, the rows named, so the owner corrects the file and drops it again. A row with no
product and no price is a blank or a heading inside the list, and is passed over.
"""
import csv
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from odoo.tools.translate import LazyTranslate

from .market import pack_size, words

# What is wrong with a file is said in the reader's language: each reason is kept untranslated here,
# with its values, and the wizard translates it as it shows it (review/prices.py). A plain English
# reason read.
_lt = LazyTranslate(__name__)
# The first pdfminer.six with every known fix for loading CMaps a PDF names (deploy/Dockerfile).
PDFMINER_SAFE_FROM = '20251230'

ROLES = ('product', 'price', 'was', 'size', 'barcode', 'date', 'competitor', 'ignore')
NEEDED = ('product', 'price')
# How many rows a header may sit under (a title, a date, an empty line above it).
HEADER_WITHIN = 10
# How many rows a column is read on to tell what it holds.
SAMPLE = 60
# A price above this is a typo: a barcode in the price column, a missing point.
MAX_PRICE = Decimal('100000')

_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫،', '01234567890123456789.,')
_LETTERS = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ة': 'ه', 'ى': 'ي'})

# Every header a column has been seen under, spelt once: lower case, one alef, ه for ة.
HEADERS = {
    'product': ('product', 'product name', 'name', 'item', 'item name', 'item description', 'description',
                'article', 'الصنف', 'اسم الصنف', 'المنتج', 'اسم المنتج', 'البيان', 'الوصف', 'الاسم', 'الماده'),
    'price': ('price', 'selling price', 'sale price', 'sales price', 'current price', 'retail price', 'offer price',
              'price egp', 'السعر', 'سعر البيع', 'السعر الحالي', 'سعر', 'سعر العرض', 'السعر بعد الخصم'),
    'size': ('size', 'pack', 'pack size', 'weight', 'volume', 'unit', 'uom', 'الحجم', 'العبوه', 'الوزن', 'التعبئه',
             'الوحده'),
    'barcode': ('barcode', 'bar code', 'ean', 'ean13', 'upc', 'gtin', 'الباركود', 'باركود', 'الكود الدولي'),
    'date': ('date', 'day', 'observed', 'observed on', 'seen on', 'التاريخ', 'اليوم', 'تاريخ'),
    'competitor': ('competitor', 'store', 'chain', 'shop', 'retailer', 'المنافس', 'المحل', 'السلسله', 'الماركت'),
}
# Headers of a second price: the one before an offer, kept beside the price paid, never read as a
# price of its own.
OTHER_PRICES = ('old price', 'was', 'regular price', 'original price', 'before', 'before the discount', 'list price',
                'السعر القديم', 'قبل الخصم', 'السعر قبل الخصم', 'السعر الاصلي')
_BY_HEADER = {spelling: role for role, spellings in HEADERS.items() for spelling in spellings}

_DAY_FORMATS = ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%Y/%m/%d', '%m/%d/%Y')


class FileError(ValueError):
    """What is wrong with the file, said for the owner."""


def read_rows(content, file_name):
    """The file's first sheet as lists of cells."""
    name = (file_name or '').lower()
    try:
        if name.endswith(('.xlsx', '.xlsm')):
            import openpyxl
            book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            try:
                return [list(row) for row in book.worksheets[0].iter_rows(values_only=True)]
            finally:
                book.close()
        if name.endswith('.xls'):
            import xlrd
            sheet = xlrd.open_workbook(file_contents=content).sheet_by_index(0)
            rows = []
            for r in range(sheet.nrows):
                row = []
                for c in range(sheet.ncols):
                    cell = sheet.cell(r, c)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        row.append(xlrd.xldate.xldate_as_datetime(cell.value, sheet.book.datemode))
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        # #N/A, #VALUE! come as their codes: 42 is not a price.
                        row.append(getattr(xlrd, 'error_text_from_code', {}).get(cell.value, '#ERROR'))
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        row.append(bool(cell.value))
                    else:
                        row.append(cell.value)
                rows.append(row)
            return rows
        if name.endswith('.pdf'):
            return _pdf_rows(content)
        if name.endswith(('.csv', '.txt')):
            # Excel saves «CSV UTF-8» with a byte-order mark, and plain «CSV» on an Arabic Windows in cp1256.
            try:
                text = content.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = content.decode('cp1256')
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t') if text.strip() else csv.excel
            return list(csv.reader(io.StringIO(text), dialect))
    except FileError:
        raise
    except Exception as error:  # noqa: BLE001 -- an unreadable file is said, not raised as a trace
        raise FileError(_lt("it does not open (%(error)s)", error=f"{type(error).__name__}: {error}")) from None
    raise FileError(_lt("it is not an xlsx, xls, csv or pdf file"))


def _pdf_lines(content):
    """The PDF's lines of text, page after page."""
    try:
        import pdfminer
        from pdfminer.high_level import extract_text
        from pdfminer.layout import LAParams
    except ImportError:
        # pdfminer.six is in deploy/Dockerfile; a server on an image built before it says so
        # rather than showing the owner a missing module.
        raise FileError(_lt("PDF lists cannot be read on this server yet: send it as Excel or CSV")) from None
    # Before 20251107 a crafted PDF could have pdfminer unpickle a file it named (CVE-2025-64512),
    # and 20251230 closed what that fix left open: an older one is not handed a file at all.
    if str(getattr(pdfminer, '__version__', '')) < PDFMINER_SAFE_FROM:
        raise FileError(_lt("PDF lists cannot be read on this server yet: send it as Excel or CSV"))
    text = extract_text(io.BytesIO(content), laparams=LAParams(line_margin=0.3, char_margin=3.0))
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise FileError(_lt("the PDF holds no text: it is a scanned picture, not a list"))
    return lines


_CELLS = re.compile(r'\s{2,}|\t|\s*\|\s*')
_LINE_BARCODE = re.compile(r'(?<!\d)\d{8,14}(?!\d)')
_NOT_A_PRICE_LINE = re.compile(r'^\s*(page|صفحة|صفحه)\b|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}', re.IGNORECASE)
# A price grouped in thousands («1,250.00», «1,250») first: read by the plain form alone it fell
# apart into 1 and 250.00, and the last of them, 250, was taken as the price -- a carton of oil at a
# fifth of its price, and «we are dearer» by a thousand pounds. price_of reads both forms as they
# are written.
_LINE_NUMBER = re.compile(r'(?<![\d.,])\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?(?![\d])'
                          r'|(?<![\d.])\d+(?:[.,]\d{1,2})?(?![\d])')


def _pdf_rows(content):
    """A PDF's lines as rows: the columns under a header of known names, else barcode, price and product
    cut out of each line that holds a price."""
    lines = [line.translate(_DIGITS) for line in _pdf_lines(content)]
    cut = [[cell for cell in _CELLS.split(line) if cell.strip()] for line in lines]
    for i, row in enumerate(cut[:HEADER_WITHIN]):
        if sum(1 for cell in row if _header(cell) in _BY_HEADER) >= 2:
            width = len(row)
            return cut[:i + 1] + [r for r in cut[i + 1:] if len(r) == width]
    rows = []
    for line in lines:
        # A page number or a date in a heading is no price.
        if _NOT_A_PRICE_LINE.search(line):
            continue
        barcode = _LINE_BARCODE.search(line)
        rest = (line[:barcode.start()] + ' ' + line[barcode.end():]) if barcode else line
        numbers = list(_LINE_NUMBER.finditer(rest))
        if not numbers:
            continue
        price = numbers[-1]
        name = ' '.join((rest[:price.start()] + ' ' + rest[price.end():]).replace('ج.م', ' ').split()).strip(' -:|')
        if len(words(name)) < 1:
            continue
        # As written: price_of tells a decimal comma from a thousands one.
        rows.append([name, price.group(0), barcode.group(0) if barcode else ''])
    return rows


def text(cell):
    if cell is None:
        return ''
    if isinstance(cell, float) and cell.is_integer():
        cell = int(cell)
    if isinstance(cell, datetime):
        return cell.date().isoformat()
    return str(cell).strip()


def _header(cell):
    spelt = re.sub(r'[\s_:.\-]+', ' ', text(cell).translate(_LETTERS).lower()).strip()
    return re.sub(r'\s*\(.*\)$', '', spelt)


def price_of(cell):
    """The price in a cell, or None when there is none; ValueError when there is one and it cannot be read."""
    if isinstance(cell, bool):
        raise ValueError(_lt("«%(cell)s» is not a price", cell=cell))
    if isinstance(cell, (int, float)):
        value = Decimal(str(cell))
    else:
        raw = re.sub(r'(?i)egp|le|l\.e|جنيه|ج\.م|ج$|\s', '', text(cell).translate(_DIGITS))
        if not raw:
            return None
        if raw.count(',') and raw.count('.'):
            raw = raw.replace(',', '')
        elif raw.count(',') == 1 and len(raw.split(',')[1]) in (1, 2):
            raw = raw.replace(',', '.')
        else:
            raw = raw.replace(',', '')
        try:
            value = Decimal(raw)
        except InvalidOperation:
            raise ValueError(_lt("the price «%(cell)s» is not a number", cell=text(cell))) from None
    if not value.is_finite():
        raise ValueError(_lt("the price «%(cell)s» is not a number", cell=text(cell)))
    if value <= 0 or value > MAX_PRICE:
        raise ValueError(_lt("the price %(value)s is not a shelf price", value=value))
    return value.quantize(Decimal('0.01'))


def day_of(cell):
    """The day in a cell, or None."""
    if isinstance(cell, datetime):
        return cell.date()
    if isinstance(cell, date):
        return cell
    if isinstance(cell, (int, float)) and 30000 < cell < 60000:
        # A day Excel kept as its serial number.
        return date(1899, 12, 30) + timedelta(days=int(cell))
    raw = text(cell).translate(_DIGITS)
    for fmt in _DAY_FORMATS:
        try:
            return datetime.strptime(raw[:10], fmt).date()
        except ValueError:
            continue
    return None


def barcode_of(cell):
    """The barcode in a cell as 14 digits, or None."""
    raw = re.sub(r'\D', '', text(cell).translate(_DIGITS))
    return raw.zfill(14) if 8 <= len(raw) <= 14 else None


def _looks(values):
    """What a column's cells say it holds, and how sure that is: (role, sure)."""
    filled = [v for v in values if text(v)]
    if not filled:
        return 'ignore', True
    share = lambda test: sum(1 for v in filled if test(v)) / len(filled)  # noqa: E731
    if share(lambda v: barcode_of(v) and re.fullmatch(r'[\d\s]+', text(v).translate(_DIGITS))) > .8:
        return 'barcode', False
    if share(lambda v: day_of(v) is not None) > .8:
        return 'date', False

    def priced(v):
        try:
            return price_of(v) is not None
        except ValueError:
            return False
    if share(priced) > .8:
        return 'price', False
    if share(lambda v: pack_size(text(v)) is not None and len(words(text(v))) <= 1) > .6:
        return 'size', False
    if share(lambda v: len(words(text(v))) >= 2) > .6:
        return 'product', False
    return 'ignore', False


def detect(rows):
    """(header row, [column]) of a file's rows, the header row -1 for a file without one; each column {'index', 'header', 'sample', 'role', 'sure',
    'why'}. `why` says what it is unsure of, for the screen to ask."""
    rows = [list(r) for r in rows]
    at = None
    for i, row in enumerate(rows[:HEADER_WITHIN]):
        known = sum(1 for cell in row if _header(cell) in _BY_HEADER or _header(cell) in OTHER_PRICES)
        if known >= 2:
            at = i
            break
    if at is None:
        at = next((i for i, row in enumerate(rows[:HEADER_WITHIN]) if sum(1 for c in row if text(c)) >= 2), 0)
        # A first row holding a figure is no header: the file has none, every row is a price.
        if rows and any(isinstance(c, (int, float)) or re.fullmatch(r'[\d.,\s]+', text(c).translate(_DIGITS) or 'x')
                        for c in rows[at]):
            at -= 1
    header = rows[at] if rows and at >= 0 else []
    body = rows[at + 1:at + 1 + SAMPLE]
    width = max((len(r) for r in rows[max(at, 0):at + 1 + SAMPLE]), default=0)
    columns = []
    for index in range(width):
        name = text(header[index]) if index < len(header) else ''
        values = [r[index] for r in body if index < len(r)]
        sample = next((text(v) for v in values if text(v)), '')
        spelt = _header(name)
        if spelt in _BY_HEADER:
            role, sure, why = _BY_HEADER[spelt], True, ''
        elif spelt in OTHER_PRICES:
            role, sure, why = 'was', True, ''
        else:
            role, sure = _looks(values)
            why = '' if sure else 'read_from_cells'
        columns.append({'index': index, 'header': name, 'sample': sample, 'role': role, 'sure': sure, 'why': why})
    # No column read as the product: the one most often holding words is it, asked about.
    if columns and not any(c['role'] == 'product' for c in columns):
        texts = {c['index']: sum(1 for r in body if c['index'] < len(r) and words(text(r[c['index']])))
                 for c in columns if c['role'] == 'ignore'}
        if texts and max(texts.values()):
            best = max(texts, key=texts.get)
            columns[best].update(role='product', sure=False, why='read_from_cells')
    # Two columns read as one role: the one under a known header is it, the others are asked about.
    for role in ROLES[:-1]:
        same = [c for c in columns if c['role'] == role]
        if len(same) > 1:
            keep = next((c for c in same if c['sure']), same[0])
            for c in same:
                if c is not keep:
                    c.update(role='ignore', sure=False, why='twice')
    return at, columns


def offers(rows, header_at, roles, competitor=None, day=None, today=None):
    """(offers, errors, skipped) of a file read with `roles` {column index: role}.

    Each offer {'competitor', 'name', 'size', 'price', 'was', 'barcode', 'day', 'line'}: `was` the
    price before the competitor's discount, kept only above the price paid. `competitor` and `day`
    stand in where the file has no column for them. Errors name the file's own line numbers.
    """
    today = today or date.today()
    at = {role: index for index, role in roles.items() if role != 'ignore'}
    missing = [r for r in NEEDED if r not in at]
    if missing:
        raise FileError(_lt("no column for %(roles)s", roles=', '.join(missing)))
    found, errors, skipped = [], [], 0
    for line, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        cell = {role: (row[index] if index < len(row) else None) for role, index in at.items()}
        name = text(cell.get('product'))
        try:
            price = price_of(cell.get('price'))
        except ValueError as error:
            if name:
                errors.append((line, error.args[0] if error.args else str(error)))
            else:
                skipped += 1
            continue
        if not name or price is None:
            skipped += 1
            continue
        seen = day_of(cell['date']) if 'date' in at and text(cell.get('date')) else day
        if 'date' in at and text(cell.get('date')) and seen is None:
            errors.append((line, _lt("the date «%(cell)s» cannot be read", cell=text(cell['date']))))
            continue
        seen = seen or today
        if seen > today:
            errors.append((line, _lt("the date %(day)s is after today", day=seen)))
            continue
        who = text(cell.get('competitor')) if 'competitor' in at else ''
        if not (who or competitor):
            errors.append((line, _lt("no competitor")))
            continue
        try:
            was = price_of(cell.get('was')) if 'was' in at else None
        except ValueError:
            was = None
        found.append({'competitor': who or competitor, 'name': name, 'size': text(cell.get('size')) or None,
                      'price': price, 'was': was if was is not None and was > price else None,
                      'barcode': barcode_of(cell.get('barcode')) if 'barcode' in at else None,
                      'day': seen, 'line': line})
    return found, errors, skipped


def product_key(offer):
    """What stays the same for a competitor's product from one file to the next: its barcode, else its
    name and size spelling-proof."""
    if offer.get('barcode'):
        return 'b:' + offer['barcode']
    size = pack_size(offer.get('size') or '') or pack_size(offer['name'])
    return 'n:' + ' '.join(sorted(words(offer['name']))) + ('|' + size.label() if size else '')
