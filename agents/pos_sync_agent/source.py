"""Reading True5 on SQL Server. SELECT only -- nothing in this file writes to the source.

Three things about True5 that every query here is shaped around (docs/reference/27-true5-sales.md):

* Movements live in one table per month (STO_TRANS_HEADER_26_09 ...), and STH_ID restarts every
  month, so the month travels with every row and every join is on the month and the id together.
* BRCH_ID is where a row was typed during replication, not the branch. The branch is the store.
* Names are varchar in an Arabic code page. They are cast to nvarchar on the server, where the
  column's collation is known, so they reach Python as text rather than as guessed bytes.
"""
from __future__ import annotations

import re

from model import (DOC, DOC_LINE, INVOICE, ITEM_CODE, LINE, PAYMENT, PRICE, SALES_DOC_TYPES,
                   SHIFT, STOCK, STOCK_DOC_TYPES, SUPPLIER_BALANCE, SUPPLIER_BRANCH_BALANCE,
                   shaped)

FETCH = 5000

_MONTH_TABLE = re.compile(r'^STO_TRANS_HEADER_(\d\d_\d\d)$')
_DOC_TYPES = ', '.join(str(t) for t in SALES_DOC_TYPES)
_STOCK_TYPES = ', '.join(str(t) for t in STOCK_DOC_TYPES)

_INVOICE_SQL = """
SELECT '{m}', h.STH_ID, h.SSTT_ID, h.STH_STATUS, h.STO_ID, h.PS_ID, h.CREATE_USER_ID,
       CAST(h.STH_DOC_NO AS nvarchar(30)), h.STH_DOC_DATE, CAST(ps.PS_START_DATE AS date),
       h.STH_TOT_VALUE, h.STH_NET_VALUE, h.STH_HEAD_DISC_VALUE, h.STH_TOT_LINE_DISC_VALUE,
       h.STH_TOT_LINE_TAX_VALUE, h.STH_HEAD_TAX_VALUE
FROM STO_TRANS_HEADER_{m} h
JOIN POS_SHIFTS ps ON ps.PS_ID = h.PS_ID
WHERE h.SSTT_ID IN ({types}) {days}
"""

_LINE_SQL = """
SELECT '{m}', l.STH_ID, l.STL_LINE_NO, CAST(ps.PS_START_DATE AS date), h.STO_ID, h.SSTT_ID,
       l.ITEM_ID, l.UNIT_ID, l.STL_QTY, l.STL_UNIT_FACTOR, l.STL_ITEM_PRICE, l.STL_ITEM_COST,
       l.STL_ITEM_DISC_VALUE, l.STL_HEAD_ITEM_DISC, l.STL_ITEM_TAX_VALUE, l.STL_HEAD_ITEM_TAX,
       l.STL_ITEM_NET_VALUE
FROM STO_TRANS_LINES_{m} l
JOIN STO_TRANS_HEADER_{m} h ON h.STH_ID = l.STH_ID
JOIN POS_SHIFTS ps ON ps.PS_ID = h.PS_ID
WHERE h.SSTT_ID IN ({types}) {days}
"""

_PAYMENT_SQL = """
SELECT '{m}', p.STH_ID, p.STP_LINE_NO, CAST(ps.PS_START_DATE AS date), h.STO_ID, h.SSTT_ID,
       p.STP_TYPE, p.STP_VALUE
FROM STO_TRANS_POS_{m} p
JOIN STO_TRANS_HEADER_{m} h ON h.STH_ID = p.STH_ID
JOIN POS_SHIFTS ps ON ps.PS_ID = h.PS_ID
WHERE h.SSTT_ID IN ({types}) {days}
"""

# STH_TOT_VALUE and STH_NET_VALUE as typed; CREATE_DATE is when it was entered, which is how late a
# receipt was recorded. STL_TO_STO is the receiving store on a transfer line.
_DOC_SQL = """
SELECT '{m}', h.STH_ID, h.SSTT_ID, h.STH_STATUS, h.STO_ID, h.SUPP_ID,
       CAST(h.STH_DOC_NO AS nvarchar(30)), h.STH_DOC_DATE, CAST(h.STH_DOC_DATE AS date), h.CREATE_DATE,
       h.CREATE_USER_ID, h.STH_TOT_VALUE, h.STH_NET_VALUE, h.STH_ID_REF
FROM STO_TRANS_HEADER_{m} h
WHERE h.SSTT_ID IN ({types}) {days}
"""

_DOC_LINE_SQL = """
SELECT '{m}', l.STH_ID, l.STL_LINE_NO, CAST(h.STH_DOC_DATE AS date), h.STO_ID, h.SSTT_ID,
       l.ITEM_ID, l.UNIT_ID, l.STL_QTY, l.STL_UNIT_FACTOR, l.STL_ITEM_PRICE, l.STL_ITEM_COST,
       l.STL_ITEM_NET_VALUE, l.STL_TO_STO
FROM STO_TRANS_LINES_{m} l
JOIN STO_TRANS_HEADER_{m} h ON h.STH_ID = l.STH_ID
WHERE h.SSTT_ID IN ({types}) {days}
"""

_STOCK_SQL = """
SELECT STO_ID, ITEM_ID, CSI_CURRENT_BALANCE, csi_avr_cost, CSI_ORDER_LEVEL, CSI_LOW_LEVEL,
       CSI_HIGH_LEVEL, CSI_LAST_PUR_PRICE, CSI_LAST_PUR_PRICE_DATE, CSI_LAST_SALES_PRICE,
       CSI_LAST_SALES_PRICE_DATE
FROM COM_STO_ITEMS
"""

# sto_id 0 is a price for every store; a row for one store overrides it there.
_PRICE_SQL = """
SELECT CIP_ID, ITEM_ID, UNIT_ID, CIP_FACTOR, PRICE_TYPE, CIP_PRICE, cip_min_price, cip_max_price,
       CIP_DATE, sto_id, LAST_MODIFY_DATE, LAST_MODIFY_USER_ID, CREATE_USER_ID
FROM COM_ITEM_PRICE
"""

# True5 keeps no due dates (no payment terms are defined), so none is read: only the balances.
_SUPPLIER_BALANCE_SQL = """
SELECT CP_ID, COM_ID, SUPP_ID, CP_START_BALANCE, CP_DB_BALANCE, CP_CR_BALANCE, CP_TOT_PURS,
       CP_TOT_RPURS, CP_PAPER_IN, CP_PAPER_OUT, cp_credit_limit, AC_ID, as_id
FROM COM_SUPPLIERS
"""

_SUPPLIER_BRANCH_BALANCE_SQL = """
SELECT bp_id, com_id, supp_id, brh_id, bp_start_balance, bp_db_balance, bp_cr_balance, bp_tot_purs,
       bp_tot_rpurs, bp_paper_in, bp_paper_out
FROM brh_suppliers
"""

_SHIFT_SQL = """
SELECT PS_ID, SAFE_ID, PS_START_DATE, PS_END_DATE, PS_STATUS, PS_TOTAL_SALES, PS_CALC_BALANCE,
       PS_ACTUAL_BALANCE, CAST(PS_START_DATE AS date)
FROM POS_SHIFTS
WHERE PS_START_DATE IS NOT NULL
"""

# (target level, True5 spec table) -- see the classification table in the reference doc.
_CLASS_LEVELS = (('sector', 3), ('dept', 2), ('category', 1), ('supplier', 4), ('tax', 5))


def connect(driver, server, database):
    import pyodbc
    cnx = pyodbc.connect(
        f'Driver={{{driver}}};Server={server};Database={database};'
        'Trusted_Connection=yes;TrustServerCertificate=yes;',
        autocommit=True,
    )
    return cnx


def _rows(cnx, sql):
    cur = cnx.cursor()
    cur.execute(sql)
    while True:
        batch = cur.fetchmany(FETCH)
        if not batch:
            return
        yield from batch


def months(cnx):
    """Every month that has all three movement tables, oldest first."""
    names = {r[0] for r in _rows(cnx, "SELECT name FROM sys.tables")}
    found = []
    for name in names:
        match = _MONTH_TABLE.match(name)
        if match:
            m = match.group(1)
            if {f'STO_TRANS_LINES_{m}', f'STO_TRANS_POS_{m}'} <= names:
                found.append(m)
    return sorted(found)


def _day_filter(days, column='ps.PS_START_DATE'):
    if days is None:
        return ''
    if not days:
        return 'AND 1 = 0'
    listed = ', '.join(f"'{d.isoformat()}'" for d in sorted(days))
    return f'AND CAST({column} AS date) IN ({listed})'


def _trimmed(rows):
    return [tuple(v.strip() if isinstance(v, str) else v for v in r) for r in rows]


def _movements(cnx, template, shape, month_list, days):
    for m in month_list:
        sql = template.format(m=m, types=_DOC_TYPES, days=_day_filter(days))
        for row in _rows(cnx, sql):
            yield shaped(shape, row)


def invoices(cnx, month_list, days=None):
    return _movements(cnx, _INVOICE_SQL, INVOICE, month_list, days)


def lines(cnx, month_list, days=None):
    return _movements(cnx, _LINE_SQL, LINE, month_list, days)


def payments(cnx, month_list, days=None):
    return _movements(cnx, _PAYMENT_SQL, PAYMENT, month_list, days)


def _documents(cnx, template, shape, month_list, days):
    for m in month_list:
        sql = template.format(m=m, types=_STOCK_TYPES, days=_day_filter(days, 'h.STH_DOC_DATE'))
        for row in _rows(cnx, sql):
            yield shaped(shape, row)


def docs(cnx, month_list, days=None):
    return _documents(cnx, _DOC_SQL, DOC, month_list, days)


def doc_lines(cnx, month_list, days=None):
    return _documents(cnx, _DOC_LINE_SQL, DOC_LINE, month_list, days)


def stock_items(cnx):
    return [shaped(STOCK, row) for row in _rows(cnx, _STOCK_SQL)]


def item_prices(cnx):
    return [shaped(PRICE, row) for row in _rows(cnx, _PRICE_SQL)]


def suppliers(cnx):
    return _trimmed(_rows(cnx, "SELECT SUPP_ID, CAST(SUPP_NAME1 AS nvarchar(120)), SUPP_STATUS FROM SUPPLIERS"))


def supplier_balances(cnx):
    return [shaped(SUPPLIER_BALANCE, row) for row in _rows(cnx, _SUPPLIER_BALANCE_SQL)]


def supplier_branch_balances(cnx):
    return [shaped(SUPPLIER_BRANCH_BALANCE, row) for row in _rows(cnx, _SUPPLIER_BRANCH_BALANCE_SQL)]


def shifts(cnx):
    return [shaped(SHIFT, row) for row in _rows(cnx, _SHIFT_SQL)]


def stores(cnx):
    return _trimmed(_rows(cnx, "SELECT STO_ID, CAST(STO_NAME1 AS nvarchar(60)), sto_brch_id FROM STORES"))


def items(cnx):
    return _trimmed(_rows(cnx, """
        SELECT ITEM_ID, CAST(ITEM_NAME1 AS nvarchar(100)), IS3_ID, IS2_ID, IS1_ID, IS4_ID, IS5_ID,
               ITEM_STATUS, ITEM_DEL_FLAG
        FROM ITEMS"""))


def item_classes(cnx):
    sql = ' UNION ALL '.join(
        f"SELECT '{level}', IS{n}_ID, CAST(RTRIM(IS{n}_CODE) AS nvarchar(40)), "
        f"CAST(IS{n}_NAME1 AS nvarchar(200)) FROM ITEM_SPEC{n}"
        for level, n in _CLASS_LEVELS)
    return _trimmed(_rows(cnx, sql))


def units(cnx):
    return _trimmed(_rows(cnx, "SELECT UNIT_ID, CAST(UNIT_NAME1 AS nvarchar(60)) FROM UNITS"))


def cashiers(cnx):
    # Two columns, named. USERS also holds USER_PW.
    return _trimmed(_rows(cnx, "SELECT USER_ID, CAST(USER_NAME1 AS nvarchar(60)) FROM USERS"))


def safes(cnx):
    return _trimmed(_rows(cnx, "SELECT SAFE_ID, CAST(SAFE_NAME1 AS nvarchar(60)), SAFE_TYPE FROM SAFE"))


def item_codes(cnx):
    return [shaped(ITEM_CODE, row) for row in _rows(cnx, """
        SELECT IC_ID, ITEM_ID, CAST(RTRIM(IC_CODE) AS nvarchar(30)), IC_CODE_TYPE, UNIT_ID,
               IC_UNIT_FACTOR
        FROM ITEM_CODES""")]
