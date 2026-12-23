"""The row shapes both ends agree on, and the digest that proves they hold the same rows.

The reader (True5 on SQL Server) and the writer (retail_sales on PostgreSQL) each turn a row
into the same tuple, in the same column order, with every amount at the same scale. A day is only
written if the digest of what landed in PostgreSQL equals the digest of what was read from True5,
so a row lost, doubled, rounded or shifted to another day fails the transaction instead of
reaching a screen.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

# (column, decimal places) -- None for anything that is not an amount. The places copy True5's own
# types: numeric(15,5) for values, numeric(17,7) for unit price and cost.
INVOICE = (
    ('month', None), ('sth_id', None), ('doc_type', None), ('status', None), ('sto_id', None),
    ('ps_id', None), ('cashier_id', None), ('doc_no', None), ('sold_at', None),
    ('business_day', None), ('total_value', 5), ('net_value', 5), ('head_disc', 5),
    ('line_disc', 5), ('line_tax', 5), ('head_tax', 5),
)
LINE = (
    ('month', None), ('sth_id', None), ('line_no', None), ('business_day', None), ('sto_id', None),
    ('doc_type', None), ('item_id', None), ('unit_id', None), ('qty', 5), ('unit_factor', 5), ('price', 7),
    ('cost', 7), ('disc_value', 5), ('head_disc', 5), ('tax_value', 5), ('head_tax', 5),
    ('net_value', 5),
)
PAYMENT = (
    ('month', None), ('sth_id', None), ('line_no', None), ('business_day', None), ('sto_id', None),
    ('doc_type', None), ('pay_type', None), ('value', 5),
)
# The documents that move stock without a till, every type in STOCK_DOC_TYPES below: purchases,
# purchase returns, transfers out and in, and the adjustments (store to store, stock-in and
# stock-out notes, count and value settlements). No shift, so their day is the document's own date.
DOC = (
    ('month', None), ('sth_id', None), ('doc_type', None), ('status', None), ('sto_id', None),
    ('supp_id', None), ('doc_no', None), ('doc_at', None), ('doc_day', None), ('entered_at', None),
    ('user_id', None), ('total_value', 5), ('net_value', 5), ('ref_id', None),
)
DOC_LINE = (
    ('month', None), ('sth_id', None), ('line_no', None), ('doc_day', None), ('sto_id', None),
    ('doc_type', None), ('item_id', None), ('unit_id', None), ('qty', 5), ('unit_factor', 5),
    ('price', 7), ('cost', 7), ('net_value', 5), ('to_sto', None),
)
# The state now, not a movement: replaced whole on every run. Seven places on every amount, the
# widest True5 uses, so nothing is ever refused for its scale.
STOCK = (
    ('sto_id', None), ('item_id', None), ('balance', 7), ('avg_cost', 7), ('order_level', 7),
    ('low_level', 7), ('high_level', 7), ('last_pur_price', 7), ('last_pur_at', None),
    ('last_sale_price', 7), ('last_sale_at', None),
)
PRICE = (
    ('cip_id', None), ('item_id', None), ('unit_id', None), ('factor', 7), ('price_type', None),
    ('price', 7), ('min_price', 7), ('max_price', 7), ('price_date', None), ('sto_id', None),
    ('modified_at', None), ('modified_by', None), ('created_by', None),
)
# What True5 holds against each supplier, as it is now (COM_SUPPLIERS, one row per company and
# supplier), and the same figures per True5 branch (brh_suppliers; brh_id is branches.brh_id, which
# STORES.sto_brch_id points at). Copied as True5 keeps them, numeric(15,5), and never netted here: the
# debit and credit are totals posted to the account, and which side is the supplier's is read in Odoo.
SUPPLIER_BALANCE = (
    ('cp_id', None), ('com_id', None), ('supp_id', None), ('start_balance', 5), ('debit', 5),
    ('credit', 5), ('purchases', 5), ('purchase_returns', 5), ('paper_in', 5), ('paper_out', 5),
    ('credit_limit', 5), ('ac_id', None), ('aging_id', None),
)
SUPPLIER_BRANCH_BALANCE = (
    ('bp_id', None), ('com_id', None), ('supp_id', None), ('brh_id', None), ('start_balance', 5),
    ('debit', 5), ('credit', 5), ('purchases', 5), ('purchase_returns', 5), ('paper_in', 5),
    ('paper_out', 5),
)
SHIFT = (
    ('ps_id', None), ('safe_id', None), ('start_at', None), ('end_at', None), ('status', None),
    ('true5_total', 5), ('calc_cash', 5), ('actual_cash', 5), ('business_day', None),
)
ITEM_CODE = (
    ('ic_id', None), ('item_id', None), ('code', None), ('code_type', None),
    ('unit_id', None), ('unit_factor', 7),
)

# Positions the writer and the day grouping need, looked up once rather than by hand.
DAY_POS = {shape: [name for name, _ in shape].index('business_day') for shape in (INVOICE, LINE, PAYMENT)}
DAY_POS.update({shape: [name for name, _ in shape].index('doc_day') for shape in (DOC, DOC_LINE)})
STORE_POS = {shape: [name for name, _ in shape].index('sto_id') for shape in (INVOICE, LINE, PAYMENT, DOC, DOC_LINE)}

SALE, RETURN = 51, 17
SALES_DOC_TYPES = (SALE, RETURN)
PURCHASE, PURCHASE_RETURNS, TRANSFER_OUT, TRANSFER_IN = 2, (6, 16), 15, 22
# What leaves or enters a store other than through a till or a supplier: store to store (8), a
# stock-in note (9) and a stock-out note (10), a count settlement (19) and a value settlement (21).
# The stock-out notes and the count settlements are where waste and shrinkage are written, if at all.
TRANSFER_STORE, STOCK_IN, STOCK_OUT, COUNT_SETTLEMENT, VALUE_SETTLEMENT = 8, 9, 10, 19, 21
STOCK_ADJUSTMENTS = (TRANSFER_STORE, STOCK_IN, STOCK_OUT, COUNT_SETTLEMENT, VALUE_SETTLEMENT)
STOCK_DOC_TYPES = (PURCHASE, *PURCHASE_RETURNS, TRANSFER_OUT, TRANSFER_IN, *STOCK_ADJUSTMENTS)

_QUANT = {places: Decimal(1).scaleb(-places) for places in (5, 7)}


def columns(shape):
    return [name for name, _ in shape]


def shaped(shape, values):
    """Bring a raw row to the agreed shape: text trimmed, every amount at its column's scale.

    An amount with more decimals than its column holds is refused, not rounded. PostgreSQL would
    round it on insert without a word, and a sum that is a fraction of a piastre off is exactly the
    error this whole pipeline exists to rule out.
    """
    out = []
    for (name, places), value in zip(shape, values, strict=True):
        if isinstance(value, str):
            value = value.strip()
        if places is not None and value is not None:
            exact = Decimal(value)
            value = exact.quantize(_QUANT[places])
            if value != exact:
                raise ValueError(f"{name}={exact} has more than {places} decimal places")
            if value.is_zero():
                # -0.00000 and 0.00000 are the same amount but different text, and the digest
                # compares text.
                value = value.copy_abs()
        out.append(value)
    return tuple(out)


def _text(value):
    if value is None:
        return '\\N'
    if isinstance(value, datetime):
        return value.isoformat(sep=' ', timespec='microseconds')
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def row_hash(tag, row):
    payload = tag + '\x1e' + '\x1f'.join(_text(v) for v in row)
    return int.from_bytes(hashlib.sha256(payload.encode('utf-8')).digest(), 'big')


@dataclass
class DayDigest:
    """Every row of one day in one store, folded into a value that ignores row order.

    The fold is a sum of SHA-256 values modulo 2**256, so the reader can stream rows in whatever
    order SQL Server returns them and the writer can read them back in whatever order PostgreSQL
    does. It is a change detector between two copies we control, not a defence against someone
    forging rows, and for that it is more than enough.
    """
    invoices: int = 0
    lines: int = 0
    payments: int = 0
    _acc: int = field(default=0, repr=False)

    def add(self, tag, row):
        self._acc = (self._acc + row_hash(tag, row)) % (1 << 256)
        if tag == 'invoice':
            self.invoices += 1
        elif tag == 'line':
            self.lines += 1
        else:
            self.payments += 1

    @property
    def digest(self):
        return f'{self._acc:064x}'

    def same_as(self, other):
        return (self.digest, self.invoices, self.lines, self.payments) == \
               (other.digest, other.invoices, other.lines, other.payments)


@dataclass
class DocDigest:
    """The same fold as DayDigest, over the stock documents of one day in one store."""
    docs: int = 0
    lines: int = 0
    _acc: int = field(default=0, repr=False)

    def add(self, tag, row):
        self._acc = (self._acc + row_hash(tag, row)) % (1 << 256)
        if tag == 'doc':
            self.docs += 1
        else:
            self.lines += 1

    @property
    def digest(self):
        return f'{self._acc:064x}'

    def key(self):
        return self.digest, self.docs, self.lines

    def same_as(self, other):
        return self.key() == other.key()
