"""Competitor prices from a sheet: a shelf survey typed by staff, or any list in the same columns.

The one source that works today, and the fallback for a site whose terms forbid reading it. A CSV
or an XLSX (first sheet), one price a row, with these headers in English or Arabic:

    competitor المنافس the competitor's code or name as config.ini has it required
    product الصنف the product's name as the competitor shows it required
    size الحجم the pack size as printed: «1 لتر», «800 جم», «6 × 200 مل» optional
    price السعر what the shopper pays, VAT in, in pounds required
    was قبل الخصم the price before the competitor's discount, if on offer optional
    barcode الباركود the pack's barcode, when it can be read off the shelf optional
    date التاريخ the day it was seen, or 17/10/2026 optional, else today
    source المصدر staff (a shelf check, جولة) or file (any other list, ملف) optional, else staff

Every row is checked. One bad row and nothing of the file is written: the errors name each line,
the file is set aside, and a corrected copy is dropped in again. A price is matched to our items in
Odoo, by its barcode at once, by name and size only once the administrator approves it.
"""
from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .base import Offer, gtin, key_of

HEADERS = {
    'competitor': ('competitor', 'المنافس'),
    'product': ('product', 'product name', 'name', 'الصنف', 'اسم الصنف'),
    'size': ('size', 'الحجم', 'العبوة'),
    'price': ('price', 'السعر'),
    'was': ('was', 'before discount', 'regular price', 'قبل الخصم', 'السعر قبل الخصم'),
    'barcode': ('barcode', 'الباركود'),
    'date': ('date', 'التاريخ'),
    'source': ('source', 'المصدر'),
}
# What the screen says a sheet's price is: our staff saw it on the shelf, or it came from a list.
SOURCES = {'staff': 'staff', 'shelf': 'staff', 'جولة': 'staff', 'موظف': 'staff', 'رف': 'staff',
           'file': 'file', 'list': 'file', 'ملف': 'file', 'قائمة': 'file'}
REQUIRED = ('competitor', 'product', 'price')
_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫', '01234567890123456789.')
# A shelf price above this is a typo (a barcode typed in the price column, a missing point).
MAX_PRICE = Decimal('100000')


def _rows(path: Path):
    """The sheet's rows as lists of cells, the header first."""
    if path.suffix.lower() in ('.xlsx', '.xlsm'):
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            return [list(row) for row in book.worksheets[0].iter_rows(values_only=True)]
        finally:
            book.close()
    raw = path.read_bytes()
    # Excel saves «CSV UTF-8» with a byte-order mark, and plain «CSV» on an Arabic Windows in cp1256.
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp1256')
    return list(csv.reader(text.splitlines()))


def _text(cell) -> str:
    if cell is None:
        return ''
    if isinstance(cell, float) and cell.is_integer():
        cell = int(cell)
    return str(cell).strip()


def _price(cell) -> Decimal:
    text = _text(cell).translate(_DIGITS).replace(',', '')
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(f'price {text!r} is not a number') from None
    if value <= 0 or value > MAX_PRICE:
        raise ValueError(f'price {text} is not a shelf price')
    if value != value.quantize(Decimal('0.01')):
        raise ValueError(f'price {text} has more than two decimals')
    return value


def _day(cell, today: date) -> date:
    if cell in (None, ''):
        return today
    if isinstance(cell, datetime):
        day = cell.date()
    elif isinstance(cell, date):
        day = cell
    else:
        text = _text(cell).translate(_DIGITS)
        for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
            try:
                day = datetime.strptime(text, fmt).date()
                break
            except ValueError:
                continue
        else:
            raise ValueError(f'date {text!r} is not 2026-10-17 or 17/10/2026')
    if day > today:
        raise ValueError(f'date {day} is after today')
    return day


def read(path, competitors: dict[str, str], today: date) -> tuple[list[Offer], list[str]]:
    """(offers, errors) of one sheet; with any error, no offers.

    `competitors` maps every spelling config.ini allows (code, name, Arabic name), lowercased, to
    the competitor's code.
    """
    path = Path(path)
    try:
        rows = _rows(path)
    except Exception as exc:  # noqa: BLE001 -- an unreadable file is reported, not raised
        return [], [f'{path.name}: cannot be read: {type(exc).__name__}: {exc}']
    if not rows:
        return [], [f'{path.name}: empty']
    header = [_text(h).lower() for h in rows[0]]
    at = {}
    for field, names in HEADERS.items():
        found = [i for i, h in enumerate(header) if h in names]
        if found:
            at[field] = found[0]
    missing = [f for f in REQUIRED if f not in at]
    if missing:
        return [], [f'{path.name}: no column for {", ".join(missing)} (headers: {", ".join(header)})']

    offers, errors, seen = [], [], {}
    for line, row in enumerate(rows[1:], start=2):
        cell = {f: (row[i] if i < len(row) else None) for f, i in at.items()}
        if not any(_text(v) for v in cell.values()):
            continue
        try:
            who = _text(cell['competitor'])
            competitor = competitors.get(who.lower())
            if not competitor:
                raise ValueError(f'competitor {who!r} is not in config.ini')
            name = _text(cell['product'])
            if not name:
                raise ValueError('product is empty')
            size = _text(cell.get('size')) or None
            barcode = gtin(cell.get('barcode'))
            day = _day(cell.get('date'), today)
            key = barcode or key_of(name, size)
            if (competitor, key, day) in seen:
                raise ValueError(f'the same product of {competitor} on {day} is on line {seen[competitor, key, day]} '
                                 'already')
            seen[competitor, key, day] = line
            said = _text(cell.get('source')).lower()
            if said and said not in SOURCES:
                raise ValueError(f'source {said!r} is not staff or file')
            price = _price(cell['price'])
            was = _price(cell['was']) if _text(cell.get('was')) else None
            if was is not None and was <= price:
                raise ValueError(f'the price before the discount ({was}) is not above the price ({price})')
            offers.append(Offer(competitor, key, name, price, day, size, barcode,
                                source=SOURCES.get(said, 'staff'), regular_price=was))
        except ValueError as exc:
            errors.append(f'{path.name} line {line}: {exc}')
    if errors:
        return [], errors
    return offers, []
