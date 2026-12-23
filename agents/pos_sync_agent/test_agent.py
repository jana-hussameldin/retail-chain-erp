#!/usr/bin/env python3
"""Tests for the parts that would put a wrong number on a screen if they were wrong.

    python pos_sync_agent/test_agent.py

True5 is replaced by rows built in the test; retail_sales is a real PostgreSQL database,
because the risks are in what PostgreSQL does with the rows -- rounding, ordering, the summaries,
the rollback. Point TRUE5_TEST_DSN at a server where the current user may create databases
(default: the local socket); the database tests are skipped when none is reachable.
"""
import os
import re
import sys
import tempfile
import types
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent  # noqa: E402
import checks  # noqa: E402
import sink  # noqa: E402
import source  # noqa: E402
from model import (DOC, DOC_LINE, INVOICE, ITEM_CODE, LINE, PAYMENT, PRICE, SHIFT, STOCK,  # noqa: E402
                   SUPPLIER_BALANCE, SUPPLIER_BRANCH_BALANCE, DayDigest, shaped)

DSN = os.environ.get('TRUE5_TEST_DSN', 'host=/var/run/postgresql dbname=postgres user=root')
TEST_DB = 'retail_sales_test'

D3, D4 = date(2026, 10, 3), date(2026, 10, 4)


class Shaping(unittest.TestCase):

    def test_extra_decimals_are_refused_not_rounded(self):
        row = ('26_10', 1, 1, D3, 2, 17, 5, 1, Decimal('1.123456'), Decimal('1'), Decimal('1'),
               Decimal('1'), 0, 0, 0, 0, Decimal('1'))
        with self.assertRaises(ValueError):
            shaped(LINE, row)

    def test_price_keeps_seven_places(self):
        row = ('26_10', 1, 1, D3, 2, 51, 5, 1, Decimal('1'), Decimal('1'), Decimal('3.1234567'),
               Decimal('2.7654321'), 0, 0, 0, 0, Decimal('3.12346'))
        self.assertEqual(shaped(LINE, row)[10], Decimal('3.1234567'))

    def test_negative_zero_is_zero(self):
        a = shaped(PAYMENT, ('26_10', 1, 1, D3, 2, 51, 0, Decimal('-0.00000')))
        b = shaped(PAYMENT, ('26_10', 1, 1, D3, 2, 51, 0, Decimal('0')))
        self.assertEqual(str(a[7]), str(b[7]))

    def test_char_padding_is_trimmed(self):
        row = list(_invoice(1, D3, 2, 51, '10.00'))
        row[7] = 'A-1            '
        self.assertEqual(shaped(INVOICE, row)[7], 'A-1')


class Digest(unittest.TestCase):

    def test_row_order_does_not_matter(self):
        rows = [_invoice(i, D3, 2, 51, '10.00') for i in range(1, 6)]
        a, b = DayDigest(), DayDigest()
        for r in rows:
            a.add('invoice', r)
        for r in reversed(rows):
            b.add('invoice', r)
        self.assertTrue(a.same_as(b))

    def test_one_piastre_changes_the_digest(self):
        a, b = DayDigest(), DayDigest()
        a.add('invoice', _invoice(1, D3, 2, 51, '10.00'))
        b.add('invoice', _invoice(1, D3, 2, 51, '10.01'))
        self.assertFalse(a.same_as(b))

    def test_scale_is_part_of_the_shape_not_the_digest(self):
        # True5 hands back 10.5 as numeric(15,5); PostgreSQL hands back 10.50000. Same amount,
        # same digest -- or every day would look changed on every run.
        a, b = DayDigest(), DayDigest()
        a.add('payment', shaped(PAYMENT, ('26_10', 1, 1, D3, 2, 51, 0, Decimal('10.5'))))
        b.add('payment', shaped(PAYMENT, ('26_10', 1, 1, D3, 2, 51, 0, Decimal('10.50000'))))
        self.assertTrue(a.same_as(b))


class MonthKeyedJoins(unittest.TestCase):
    """STH_ID restarts every month. Joining lines or payments to their invoice on the id alone
    multiplied the lines 3.4 times in the audit, with no error anywhere."""

    def test_every_check_join_carries_the_month(self):
        queries = checks._queries(['26_09', '26_10'])
        named = list(checks._documents(['26_09', '26_10']).items())
        for name, sql in [(name, sql) for name, _, sql in queries] + named:
            for a, b in re.findall(r'(\w+)\.STH_ID = (\w+)\.STH_ID', sql):
                self.assertTrue(f'{a}.m = {b}.m' in sql or f'{b}.m = {a}.m' in sql, name)
        # Every control that names its invoices is a control that is run.
        self.assertLessEqual({name for name, _sql in named}, {name for name, _, _sql in queries})

    def test_reader_joins_lines_and_payments_inside_the_same_month(self):
        for template in (source._LINE_SQL, source._PAYMENT_SQL, source._DOC_LINE_SQL):
            self.assertIn('STO_TRANS_HEADER_{m} h', template)

    def test_stock_documents_are_dated_by_the_document_not_a_shift(self):
        # Purchases and transfers have no shift; joining POS_SHIFTS would drop every one of them.
        for template in (source._DOC_SQL, source._DOC_LINE_SQL):
            self.assertNotIn('POS_SHIFTS', template)
        self.assertIn('CAST(h.STH_DOC_DATE AS date) IN', source._day_filter({D3}, 'h.STH_DOC_DATE'))


class SingleInstance(unittest.TestCase):

    def test_a_held_lock_is_not_reported_as_a_finished_sync(self):
        # watch.ps1 marks the backup synced on exit code 0, so a sync that never ran must not exit 0.
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.ini'
            config.write_text("[source]\ndatabase = true5_snapshot\n[target]\ndsn = host=nowhere\n",
                              encoding='utf-8')
            with patch.object(agent, 'LOCK_FILE', Path(tmp) / 'agent.lock'), \
                    patch.object(agent, 'setup_logging'), patch.object(agent, 'run') as run:
                with agent.single_instance() as held:        # an `explain` or `verify` running
                    self.assertTrue(held)
                    code = agent.main(['sync', '--config', str(config)])
        self.assertEqual(code, 75)
        run.assert_not_called()

    def test_every_copy_locks_the_same_byte_on_windows(self):
        # msvcrt locks from the current position; append mode opens at the end, whose length
        # changes with the pid the last run wrote, so two copies could each lock a byte of their own.
        locked = []
        msvcrt = types.SimpleNamespace(
            LK_NBLCK=2, LK_UNLCK=0, locking=lambda fd, mode, n: locked.append((mode, os.lseek(fd, 0, os.SEEK_CUR))))
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / 'agent.lock'
            lock.write_text('12345 2026-10-12T08:00:00.000000+00:00', encoding='utf-8')
            with patch.object(agent, 'LOCK_FILE', lock), patch.dict(sys.modules, {'msvcrt': msvcrt}), \
                    patch.object(agent.os, 'name', 'nt'):
                with agent.single_instance() as held:
                    self.assertTrue(held)
        self.assertEqual(locked, [(2, 0), (0, 0)])


# --------------------------------------------------------------------------- fake True5

def _invoice(sth_id, day, sto, doc_type, net, status=1, month='26_10', hour=10, cashier=7):
    net = Decimal(net)
    return shaped(INVOICE, (month, sth_id, doc_type, status, sto, 100 + sto, cashier, f'N{sth_id}',
                            datetime(day.year, day.month, day.day, hour, 0, 0, 997000), day,
                            net, net, 0, 0, 0, 0))


def _line(sth_id, line_no, day, sto, doc_type, net, item=500, month='26_10', unit=1, qty='1'):
    return shaped(LINE, (month, sth_id, line_no, day, sto, doc_type, item, unit, Decimal(qty),
                         Decimal('1'), Decimal(net), Decimal('1.5'), 0, 0, 0, 0, Decimal(net)))


def _payment(sth_id, day, sto, doc_type, value, pay_type=0, month='26_10'):
    return shaped(PAYMENT, (month, sth_id, 1, day, sto, doc_type, pay_type, Decimal(value)))


def _doc(sth_id, day, sto, doc_type, net, supp=40, entered_late=False, month='26_10'):
    at = datetime(day.year, day.month, day.day, 11, 0)
    entered = datetime(day.year, day.month, day.day + (1 if entered_late else 0), 12, 0)
    return shaped(DOC, (month, sth_id, doc_type, 1, sto, supp, f'P{sth_id}', at, day, entered, 9,
                        Decimal(net), Decimal(net), None))


def _doc_line(sth_id, line_no, day, sto, doc_type, net, item=500, to_sto=None, month='26_10'):
    return shaped(DOC_LINE, (month, sth_id, line_no, day, sto, doc_type, item, 1, Decimal('2'),
                             Decimal('1'), Decimal(net) / 2, Decimal(net) / 2, Decimal(net), to_sto))


def _balance(cp_id, supp, start, debit, credit, purchases='0', returns='0'):
    return shaped(SUPPLIER_BALANCE, (cp_id, 1, supp, Decimal(start), Decimal(debit), Decimal(credit),
                                     Decimal(purchases), Decimal(returns), 0, 0, Decimal('50000'), 210 + supp, 1))


def _branch_balance(bp_id, supp, brh, start, debit, credit):
    return shaped(SUPPLIER_BRANCH_BALANCE, (bp_id, 1, supp, brh, Decimal(start), Decimal(debit), Decimal(credit),
                                            0, 0, 0, 0))


def _stock(sto, item, balance, cost, last_sale=None):
    return shaped(STOCK, (sto, item, Decimal(balance), Decimal(cost), None, None, None, None, None,
                          None, last_sale))


class FakeTrue5:
    """Stands in for the source module: the same functions, fed from lists."""

    def __init__(self):
        self.invoice_rows, self.line_rows, self.payment_rows = [], [], []
        self.doc_rows, self.doc_line_rows, self.stock_rows, self.price_rows = [], [], [], []
        self.code_rows = []
        # The month tables the backup holds, and the supplier names (or the error reading them).
        self.month_list, self.supplier_rows = ['26_10'], []
        # COM_SUPPLIERS and brh_suppliers (or the error reading the first).
        self.balance_rows, self.branch_balance_rows = [], []

    def connect(self, *args):
        return None

    def months(self, cnx):
        return list(self.month_list)

    def suppliers(self, cnx):
        if isinstance(self.supplier_rows, Exception):
            raise self.supplier_rows
        return list(self.supplier_rows)

    def supplier_balances(self, cnx):
        if isinstance(self.balance_rows, Exception):
            raise self.balance_rows
        return list(self.balance_rows)

    def supplier_branch_balances(self, cnx):
        return list(self.branch_balance_rows)

    @staticmethod
    def _none(cnx):
        return []

    stores = items = item_classes = cashiers = safes = shifts = units = _none

    def receipt(self, sth_id, day, sto, net, doc_type=2, entered_late=False):
        self.doc_rows.append(_doc(sth_id, day, sto, doc_type, net, entered_late=entered_late))
        self.doc_line_rows.append(_doc_line(sth_id, 1, day, sto, doc_type, net))

    def docs(self, cnx, months, days=None):
        return self._pick(DOC, self.doc_rows, days)

    def doc_lines(self, cnx, months, days=None):
        return self._pick(DOC_LINE, self.doc_line_rows, days)

    def stock_items(self, cnx):
        return list(self.stock_rows)

    def item_prices(self, cnx):
        return list(self.price_rows)

    def item_codes(self, cnx):
        return list(self.code_rows)

    def sale(self, sth_id, day, sto, net, status=1, pay_type=0, hour=10, unit=1, qty='1', month='26_10'):
        self.invoice_rows.append(_invoice(sth_id, day, sto, 51, net, status, month=month, hour=hour))
        self.line_rows.append(_line(sth_id, 1, day, sto, 51, net, month=month, unit=unit, qty=qty))
        self.payment_rows.append(_payment(sth_id, day, sto, 51, net, pay_type, month=month))

    def refund(self, sth_id, day, sto, net):
        self.invoice_rows.append(_invoice(sth_id, day, sto, 17, net))
        self.line_rows.append(_line(sth_id, 1, day, sto, 17, net))
        self.payment_rows.append(_payment(sth_id, day, sto, 17, -Decimal(net)))

    @staticmethod
    def _pick(shape, rows, days, months=None):
        return iter([r for r in rows if (days is None or r[agent.DAY_POS[shape]] in days)
                     and (months is None or r[0] in months)])

    def invoices(self, cnx, months, days=None):
        return self._pick(INVOICE, self.invoice_rows, days, months)

    def lines(self, cnx, months, days=None):
        return self._pick(LINE, self.line_rows, days, months)

    def payments(self, cnx, months, days=None):
        return self._pick(PAYMENT, self.payment_rows, days, months)


def _database_available():
    try:
        sink.connect(DSN).close()
        return True
    except Exception:  # noqa: BLE001
        return False


def _test_dsn():
    return ' '.join(p for p in DSN.split() if not p.startswith('dbname=')) + f' dbname={TEST_DB}'


# A database named on purpose (CI names one) must be there: out of reach, these fail, rather than
# being skipped under a green build.
@unittest.skipUnless('TRUE5_TEST_DSN' in os.environ or _database_available(), f"no PostgreSQL at {DSN!r}")
class Sync(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        admin = sink.connect(DSN)
        admin.autocommit = True
        cur = admin.cursor()
        cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        admin.close()

    def setUp(self):
        self.pg = sink.connect(_test_dsn())   # created here, as on a new machine
        with sink.transaction(self.pg) as cur:
            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")
        sink.apply_schema(self.pg)
        self.true5 = FakeTrue5()
        self._real = {n: getattr(source, n) for n in ('invoices', 'lines', 'payments', 'docs', 'doc_lines',
                                                       'stock_items', 'item_prices', 'item_codes', 'connect',
                                                       'months', 'suppliers', 'supplier_balances',
                                                       'supplier_branch_balances', 'stores', 'items', 'item_classes',
                                                       'cashiers', 'safes', 'shifts', 'units')}
        for n in self._real:
            setattr(source, n, getattr(self.true5, n))

    def tearDown(self):
        for n, fn in self._real.items():
            setattr(source, n, fn)
        self.pg.close()

    def _sync(self):
        """Exactly the agent's sync after the controls: digests, compare, write, remove."""
        run_id = sink.start_run(self.pg, 'test')
        expected = agent.read_digests(None, ['26_10'])
        changed, removed = agent._changed(expected, sink.digests(self.pg))
        agent.write_days(None, self.pg, run_id, ['26_10'], changed, expected)
        for day, sto in removed:
            sink.remove_day(self.pg, day, sto)
        return changed, removed

    def _run(self, **options):
        """The whole `sync` command on the fake True5, its controls passing."""
        settings = {'server': 'test', 'database': 'true5_snapshot', 'driver': '', 'dsn': _test_dsn()}
        with patch.object(checks, 'run', lambda cnx, months, log=None: [checks.Check('test', True, 1, 1)]):
            return agent.run(settings, 'sync', **options)

    def _last_run(self):
        return self._one("SELECT status, message FROM sync_run ORDER BY run_id DESC LIMIT 1")

    def _one(self, sql, *args):
        cur = self.pg.cursor()
        cur.execute(sql, args)
        row = cur.fetchone()
        self.pg.commit()
        return tuple(row) if row is not None else None

    def _all(self, sql, *args):
        cur = self.pg.cursor()
        cur.execute(sql, args)
        rows = [tuple(row) for row in cur.fetchall()]
        self.pg.commit()
        return rows

    def _day(self):
        t = self.true5
        t.sale(1, D3, 2, '100.50000')
        t.sale(2, D3, 2, '40.25', pay_type=1, hour=18)
        t.sale(3, D3, 2, '9.99', status=99)
        t.refund(4, D3, 2, '9.99')
        t.sale(5, D3, 3, '70.00')
        t.sale(6, D4, 2, '12.00')

    def test_first_load_writes_every_day_and_matches(self):
        self._day()
        changed, _ = self._sync()
        self.assertEqual(changed, [(D3, 2), (D3, 3), (D4, 2)])
        self.assertEqual(self._one("SELECT count(*) FROM invoice")[0], 6)

    def test_net_sales_is_every_sale_minus_returns(self):
        self._day()
        self._sync()
        sales, returns, net, cash, card = self._one(
            "SELECT sales_value, return_value, net_sales, cash_value, card_value "
            "FROM sales_day_store WHERE business_day = %s AND sto_id = 2", D3)
        # 100.50 + 40.25 + 9.99 (the returned sale counts as sold) and the 9.99 refund taken off.
        self.assertEqual(sales, Decimal('150.74'))
        self.assertEqual(returns, Decimal('9.99'))
        self.assertEqual(net, Decimal('140.75'))
        self.assertEqual(cash + card, net)
        self.assertEqual(card, Decimal('40.25'))

    def test_a_payment_type_other_than_cash_or_card_is_kept_not_a_stuck_mirror(self):
        t = self.true5
        t.sale(1, D3, 2, '50.00')
        t.sale(2, D3, 2, '20.00', pay_type=2)     # a wallet, InstaPay or credit
        t.sale(3, D3, 2, '5.00', pay_type=None)
        self._sync()
        self.assertEqual(self._one("SELECT cash_value, card_value, other_value, net_sales FROM sales_day_store "
                                   "WHERE business_day = %s AND sto_id = 2", D3),
                         (Decimal('50'), Decimal('0'), Decimal('25'), Decimal('75')))
        # Seen before anything is written, as a warning: the mirror carries the new type on.
        control = [hard for name, hard, _ in checks._queries(['26_10']) if name == 'sale/return payment type is 0 or 1']
        self.assertEqual(control, [False])

    def test_hours_follow_the_till_clock(self):
        self._day()
        self._sync()
        self.assertEqual(self._one("SELECT sales_value FROM sales_day_hour WHERE business_day = %s "
                                   "AND sto_id = 2 AND hour = 18", D3)[0], Decimal('40.25'))

    def test_second_run_on_the_same_data_changes_nothing(self):
        self._day()
        self._sync()
        changed, removed = self._sync()
        self.assertEqual((changed, removed), ([], []))

    def test_a_changed_amount_rewrites_only_its_day(self):
        self._day()
        self._sync()
        self.true5.payment_rows[0] = _payment(1, D3, 2, 51, '100.49')
        changed, _ = self._sync()
        self.assertEqual(changed, [(D3, 2)])

    def test_a_day_gone_from_true5_is_removed(self):
        self._day()
        self._sync()
        for shape, rows in ((INVOICE, self.true5.invoice_rows), (LINE, self.true5.line_rows),
                            (PAYMENT, self.true5.payment_rows)):
            rows[:] = [r for r in rows if r[agent.DAY_POS[shape]] != D4]
        _, removed = self._sync()
        self.assertEqual(removed, [(D4, 2)])
        self.assertEqual(self._one("SELECT count(*) FROM invoice WHERE business_day = %s", D4)[0], 0)

    def test_a_digest_mismatch_rolls_the_day_back(self):
        self._day()
        self._sync()
        before = self._one("SELECT net_sales FROM sales_day_store WHERE business_day = %s AND sto_id = 2", D3)
        wrong = DayDigest()
        wrong.add('invoice', _invoice(999, D3, 2, 51, '1.00'))
        with self.assertRaises(sink.Mismatch):
            sink.replace_day(self.pg, 1, D3, 2, [_invoice(1, D3, 2, 51, '5.00')], [], [], wrong)
        self.assertEqual(self._one("SELECT net_sales FROM sales_day_store WHERE business_day = %s "
                                   "AND sto_id = 2", D3), before)

    def test_quantities_add_up_within_a_unit_never_across(self):
        t = self.true5
        t.sale(1, D3, 2, '30.00', unit=1, qty='3')        # 3 pieces
        t.sale(2, D3, 2, '45.00', unit=2, qty='1.250')    # 1.25 kg
        t.sale(3, D3, 2, '10.00', unit=1, qty='1')        # 1 piece
        self._sync()
        cur = self.pg.cursor()
        cur.execute("SELECT unit_id, sold_qty, sales_value FROM sales_day_unit "
                    "WHERE business_day = %s AND sto_id = 2 ORDER BY unit_id", (D3,))
        self.assertEqual([tuple(r) for r in cur.fetchall()],
                         [(1, Decimal('4'), Decimal('40')), (2, Decimal('1.25'), Decimal('45'))])
        self.pg.commit()

    def _move(self, sth_id, day, sto):
        """The invoice `sth_id` as True5 shows it after its shift was re-dated or moved."""
        t = self.true5
        net = next(r for r in t.invoice_rows if r[1] == sth_id)[11]
        for rows in (t.invoice_rows, t.line_rows, t.payment_rows):
            rows[:] = [r for r in rows if r[1] != sth_id]
        t.sale(sth_id, day, sto, net)

    def test_a_sale_moved_to_an_earlier_day_is_rewritten_under_it(self):
        t = self.true5
        t.sale(1, D4, 2, '30.00')
        t.sale(2, D4, 2, '12.00')
        self._sync()
        self._move(1, D3, 2)
        changed, removed = self._sync()
        self.assertEqual((changed, removed), ([(D3, 2), (D4, 2)], []))
        self.assertEqual(self._all("SELECT business_day, sth_id FROM invoice ORDER BY sth_id"), [(D3, 1), (D4, 2)])
        self.assertEqual(self._all("SELECT business_day, net_sales FROM sales_day_store ORDER BY 1"),
                         [(D3, Decimal('30.00')), (D4, Decimal('12.00'))])

    def test_a_sale_moved_off_a_day_that_is_then_gone_is_rewritten(self):
        self.true5.sale(1, D4, 3, '30.00')
        self._sync()
        self._move(1, D3, 2)
        changed, removed = self._sync()
        self.assertEqual((changed, removed), ([(D3, 2)], [(D4, 3)]))
        self.assertEqual(self._all("SELECT business_day, sto_id FROM invoice"), [(D3, 2)])
        self.assertEqual(self._all("SELECT business_day, sto_id FROM sales_day_store"), [(D3, 2)])
        self.assertEqual(self._all("SELECT business_day, sto_id FROM day_digest"), [(D3, 2)])

    def test_the_key_delete_uses_the_primary_key(self):
        # month is char(5): compared as text, the delete read the whole table on every replaced day.
        cur = self.pg.cursor()
        cur.execute("SET enable_seqscan = off")
        for table in ('invoice_line', 'payment', 'invoice', 'stock_doc_line', 'stock_doc'):
            cur.execute("EXPLAIN (FORMAT JSON) " + sink._DELETE_KEYS.format(table=table), (['26_10'], [1]))
            plan = cur.fetchone()[0][0]['Plan']
            # As text, the month is only a filter on whatever the id alone finds.
            self.assertIn('(month = ', ' '.join(n.get('Index Cond', '') for n in agent._nodes(plan)), table)
        self.pg.rollback()

    def test_a_month_missing_from_the_backup_is_not_deleted_from_the_mirror(self):
        t = self.true5
        t.month_list = ['26_09', '26_10']
        t.sale(1, date(2026, 9, 20), 2, '10.00', month='26_09')
        t.sale(1, D3, 2, '20.00')
        self.assertEqual(self._run(), 0)
        t.month_list = ['26_10']            # STO_TRANS_POS_26_09 missing from this backup
        self.assertEqual(self._run(), 1)
        status, message = self._last_run()
        self.assertEqual(status, 'rejected')
        self.assertIn('26_09', message)
        self.assertEqual(self._one("SELECT count(*) FROM invoice WHERE month = '26_09'")[0], 1)

    def _run_failing(self, check):
        """The whole `sync` command with this one control failing and every other passing."""
        settings = {'server': 'test', 'database': 'true5_snapshot', 'driver': '', 'dsn': _test_dsn()}
        with patch.object(checks, 'run', lambda cnx, months, log=None: [check]):
            return agent.run(settings, 'sync')

    def test_a_sale_whose_payments_do_not_add_up_holds_back_only_its_day_and_store(self):
        """One sale whose payments did not add up to its net, typed in, stopped the
        whole chain's sales for eight days, and no run said which sale it was."""
        self._day()
        bad = ('26_10', 6, 'P6', 2, Decimal('12.00'), Decimal('10.00'))
        failing = checks.Check('sale payments = sale net', True, 6, 5, documents=[bad])
        self.assertTrue(failing.holdable)
        self.assertEqual(self._run_failing(failing), 0)
        self.assertEqual(self._all("SELECT DISTINCT business_day, sto_id FROM invoice ORDER BY 1, 2"),
                         [(D3, 2), (D3, 3)])
        status, message = self._last_run()
        self.assertEqual(status, 'ok')
        for said in (str(D4), 'store 2', 'invoice P6', '26_10/6', 'sale payments = sale net', 'net 12.00'):
            self.assertIn(said, message)
        # The run's controls keep the invoice too, for whoever reads the run later.
        checks_kept = self._one("SELECT checks FROM sync_run ORDER BY run_id DESC LIMIT 1")[0]
        self.assertEqual(checks_kept[0]['documents'][0]['doc_no'], 'P6')
        self.assertEqual(checks_kept[0]['documents'][0]['day'], str(D4))
        # True5 corrected: the next backup writes the day held back.
        self.assertEqual(self._run(), 0)
        self.assertEqual(self._one("SELECT count(*) FROM invoice WHERE business_day = %s", D4)[0], 1)
        self.assertIsNone(self._last_run()[1])

    def test_more_invoices_failing_than_can_be_held_stop_the_run_as_before(self):
        self._day()
        many = [('26_10', n, f'P{n}', 2, Decimal('1'), Decimal('0')) for n in range(checks.MAX_HELD + 1)]
        for check in (checks.Check('sale payments = sale net', True, 100, 79, documents=many),
                      # Not every failure named: the control is not read invoice by invoice.
                      checks.Check('sale payments = sale net', True, 100, 97, documents=many[:2]),
                      # A control that does not name its invoices.
                      checks.Check('every sale/return store exists', True, 6, 5)):
            self.assertFalse(check.holdable)
            self.assertEqual(self._run_failing(check), 1)
            self.assertEqual(self._last_run()[0], 'rejected')
            self.assertEqual(self._one("SELECT count(*) FROM invoice")[0], 0)

    def test_many_days_gone_at_once_wait_for_a_person(self):
        t = self.true5
        for n in range(1, 10):
            t.sale(n, date(2026, 10, n), 2, '10.00')
        self._run()
        for rows in (t.invoice_rows, t.line_rows, t.payment_rows):
            rows[1:] = []                    # an older backup restored, or True5 purged its history
        self.assertEqual(self._run(), 1)
        self.assertEqual(self._last_run()[0], 'rejected')
        self.assertEqual(self._one("SELECT count(*) FROM invoice")[0], 9)
        self.assertEqual(self._run(accept_removals=True), 0)   # a person looked and said yes
        self.assertEqual(self._one("SELECT count(*) FROM invoice")[0], 1)

    def test_a_shift_dated_in_the_future_does_not_pin_the_stock_snapshot(self):
        t = self.true5
        t.sale(1, D3, 2, '10.00')
        t.sale(2, date(2099, 1, 1), 2, '10.00')     # a till's clock, or a start date typed wrong
        t.stock_rows = [_stock(2, 500, '4', '2')]
        self._run()
        self.assertEqual(self._all("SELECT DISTINCT snap_day FROM stock_day_store"), [(D3,)])

    def test_verify_compares_the_stock_value_at_the_column_s_scale(self):
        # A kilo item: a fractional balance at a seven-place cost has more places than the column keeps.
        self.true5.stock_rows = [_stock(2, 500, '1.235', '87.6543210'), _stock(2, 501, '2', '10.5')]
        self.true5.balance_rows = [_balance(1, 40, '10.12345', '1', '5'), _balance(2, 40, '20', '2', '7')]
        self._stock_sync()
        self.assertEqual(agent.verify({'dsn': _test_dsn()}), 0)

    def test_explain_times_the_screens_heavy_queries_and_a_cte_read_per_row(self):
        self._day()
        self._sync()
        self.true5.price_rows = [shaped(PRICE, (1, 500, 1, 1, 1, Decimal('150'), 0, 0, datetime(2026, 9, 1), 0,
                                                None, 3, 3))]
        self.true5.stock_rows = [_stock(2, 500, '1', '2')]
        self._stock_sync()
        with self.assertLogs(agent._log, 'INFO') as logs:
            self.assertEqual(agent.explain({'dsn': _test_dsn()}), 0)
        timed = '\n'.join(logs.output)
        for shape in ('price points', 'lines drill', 'margin drill', 'invoices per department', 'runs out',
                      'bought together'):
            self.assertIn(shape, timed)
        # How the price spans once took a one-month drill past the 20 s timeout: fast on a small mirror.
        once_per_line = {'Node Type': 'Nested Loop', 'Plans': [
            {'Node Type': 'Seq Scan', 'Actual Loops': 1},
            {'Node Type': 'CTE Scan', 'Actual Loops': 5000}]}
        self.assertEqual(agent._cte_loops(once_per_line), 5000)

    def test_reference_refresh_keeps_the_hand_set_mapping(self):
        sink.refresh_reference(self.pg, [(2, 'مخزن زايد', 2)], [], [], [], [(3, 'خزينة', 0)], [])
        with sink.transaction(self.pg) as cur:
            cur.execute("UPDATE store SET kind = 'branch', odoo_branch = 'Zayed' WHERE sto_id = 2")
            cur.execute("UPDATE safe SET sto_id = 2 WHERE safe_id = 3")
        sink.refresh_reference(self.pg, [(2, 'مخزن زايد الجديد', 2)], [], [], [], [(3, 'خزينة 1', 0)],
                               [shaped(SHIFT, (102, 3, datetime(2026, 10, 3, 8), None, 2, 0, 0, 0, D3))])
        self.assertEqual(self._one("SELECT name, kind, odoo_branch FROM store WHERE sto_id = 2"),
                         ('مخزن زايد الجديد', 'branch', 'Zayed'))
        self.assertEqual(self._one("SELECT sto_id FROM safe WHERE safe_id = 3")[0], 2)


    # ------------------------------------------------------------------ the stock side

    def _stock_sync(self, snap_day=D4):
        run_id = sink.start_run(self.pg, 'test')
        return agent.sync_stock_side(None, self.pg, run_id, ['26_10'], snap_day)

    def test_receipts_land_with_their_summary_and_a_second_run_changes_nothing(self):
        t = self.true5
        t.receipt(1, D3, 2, '1000.00')
        t.receipt(2, D3, 2, '250.50', entered_late=True)
        t.receipt(3, D3, 2, '40.00', doc_type=6)
        t.receipt(4, D4, 3, '75.00', doc_type=15)
        changed, _, _, _ = self._stock_sync()
        self.assertEqual(changed, 2)          # two day/store: (3rd, store 2) and (4th, store 3)
        self.assertEqual(self._one("SELECT docs, entered_same_day, lines, net_value FROM stock_doc_day_store "
                                   "WHERE doc_day = %s AND sto_id = 2 AND doc_type = 2", D3),
                         (2, 1, 2, Decimal('1250.50')))
        self.assertEqual(self._stock_sync()[0], 0)

    def test_a_stock_out_note_and_a_count_settlement_are_kept_apart_from_receipts(self):
        t = self.true5
        t.receipt(1, D3, 2, '1000.00')
        t.receipt(2, D3, 2, '120.00', doc_type=10)
        t.receipt(3, D3, 2, '-35.00', doc_type=19)
        self._stock_sync()
        self.assertEqual(self._all("SELECT doc_type, docs, net_value FROM stock_doc_day_store "
                                   "WHERE doc_day = %s AND sto_id = 2 ORDER BY doc_type", D3),
                         [(2, 1, Decimal('1000.00')), (10, 1, Decimal('120.00')), (19, 1, Decimal('-35.00'))])

    def test_a_receipt_moved_to_an_earlier_day_is_rewritten_under_it(self):
        t = self.true5
        t.receipt(1, D4, 2, '100.00')
        self._stock_sync()
        t.doc_rows = [_doc(1, D3, 2, 2, '100.00')]
        t.doc_line_rows = [_doc_line(1, 1, D3, 2, 2, '100.00')]
        self._stock_sync()
        self.assertEqual(self._all("SELECT doc_day, net_value FROM stock_doc"), [(D3, Decimal('100.00'))])
        self.assertEqual(self._all("SELECT doc_day, docs FROM stock_doc_day_store"), [(D3, 1)])

    def test_an_undated_document_and_a_duplicate_stock_row_do_not_stop_the_stock(self):
        t = self.true5
        t.receipt(1, D3, 2, '100.00')
        undated = list(_doc(2, D3, 2, 2, '5.00'))
        undated[8] = None
        t.doc_rows.append(tuple(undated))
        t.stock_rows = [_stock(2, 500, '10', '3.5'), _stock(2, 500, '99', '3.5')]
        self._stock_sync()
        self.assertEqual(self._one("SELECT count(*) FROM stock_doc")[0], 1)
        self.assertEqual(self._all("SELECT balance FROM stock_item"), [(Decimal('10'),)])

    def test_a_receipt_typed_in_later_rewrites_only_its_day(self):
        t = self.true5
        t.receipt(1, D3, 2, '1000.00')
        t.receipt(2, D4, 2, '10.00')
        self._stock_sync()
        t.receipt(3, D3, 2, '5.00')
        self.assertEqual(self._stock_sync()[0], 1)
        self.assertEqual(self._one("SELECT sum(net_value) FROM stock_doc WHERE doc_day = %s", D3)[0],
                         Decimal('1005.00'))

    def test_stock_is_replaced_whole_and_its_day_kept_in_the_history(self):
        t = self.true5
        t.stock_rows = [_stock(2, 500, '10', '3.5'), _stock(2, 501, '-4', '2'), _stock(3, 500, '1', '0')]
        self._stock_sync(D3)
        t.stock_rows = [_stock(2, 500, '7', '3.5')]
        self._stock_sync(D4)
        self.assertEqual(self._one("SELECT count(*), sum(balance) FROM stock_item"), (1, Decimal('7')))
        self.assertEqual(self._one("SELECT items_in_stock, stock_value, no_cost_items, negative_items, negative_value "
                                   "FROM stock_day_store WHERE snap_day = %s AND sto_id = 2", D3),
                         (1, Decimal('35'), 0, 1, Decimal('8')))
        self.assertEqual(self._one("SELECT no_cost_items FROM stock_day_store WHERE snap_day = %s AND sto_id = 3", D3),
                         (1,))
        self.assertEqual(self._one("SELECT stock_value FROM stock_day_store WHERE snap_day = %s AND sto_id = 2", D4),
                         (Decimal('24.5'),))

    def test_a_surprise_in_the_supplier_table_does_not_stop_the_sales(self):
        t = self.true5
        t.sale(1, D3, 2, '10.00')
        t.receipt(1, D3, 2, '100.00')
        t.stock_rows = [_stock(2, 500, '4', '2')]
        t.supplier_rows = RuntimeError("Invalid object name 'SUPPLIERS'")
        self.assertEqual(self._run(), 1)        # non-zero, so the scheduled task tries again
        self.assertEqual(self._one("SELECT count(*) FROM invoice")[0], 1)
        self.assertEqual(self._one("SELECT count(*) FROM stock_item")[0], 1)
        status, message = self._last_run()
        self.assertEqual(status, 'ok')
        self.assertIn('SUPPLIERS', message)

    # ------------------------------------------------------------------ supplier balances

    def test_supplier_balances_are_replaced_whole_and_each_day_kept_in_their_history(self):
        t = self.true5
        t.balance_rows = [_balance(1, 40, '1000.12345', '300', '2500', '2400', '100'), _balance(2, 41, '0', '50', '0')]
        t.branch_balance_rows = [_branch_balance(7, 40, 2, '600', '100', '1500'),
                                 _branch_balance(8, 40, 3, '400.12345', '200', '1000')]
        self.assertEqual(self._stock_sync(D3)[3], 2)
        # Copied as True5 keeps them, never netted: the page reads which side is the supplier's.
        self.assertEqual(self._all("SELECT supp_id, start_balance, debit, credit, purchases, purchase_returns, "
                                   "credit_limit, ac_id FROM supplier_balance ORDER BY supp_id"),
                         [(40, Decimal('1000.12345'), Decimal('300'), Decimal('2500'), Decimal('2400'),
                           Decimal('100'), Decimal('50000'), 250),
                          (41, Decimal('0'), Decimal('50'), Decimal('0'), Decimal('0'), Decimal('0'),
                           Decimal('50000'), 251)])
        self.assertEqual(self._all("SELECT brh_id, credit FROM supplier_branch_balance ORDER BY brh_id"),
                         [(2, Decimal('1500')), (3, Decimal('1000'))])
        t.balance_rows = [_balance(1, 40, '1000.12345', '900', '2500')]
        t.branch_balance_rows = []
        self._stock_sync(D4)
        self.assertEqual(self._all("SELECT supp_id, debit FROM supplier_balance"), [(40, Decimal('900'))])
        self.assertEqual(self._one("SELECT count(*) FROM supplier_branch_balance")[0], 0)
        self.assertEqual(self._all("SELECT snap_day, supp_id, debit FROM supplier_balance_day ORDER BY 1, 2"),
                         [(D3, 40, Decimal('300')), (D3, 41, Decimal('50')), (D4, 40, Decimal('900'))])

    def test_two_companies_of_one_supplier_are_one_line_of_its_history(self):
        self.true5.balance_rows = [_balance(1, 40, '10', '1', '5'), _balance(2, 40, '20', '2', '7')]
        self._stock_sync()
        self.assertEqual(self._all("SELECT start_balance, debit, credit FROM supplier_balance_day"),
                         [(Decimal('30'), Decimal('3'), Decimal('12'))])

    def test_supplier_balances_written_other_than_read_are_rolled_back(self):
        t = self.true5
        t.balance_rows = [_balance(1, 40, '10', '1', '5')]
        self._stock_sync(D3)
        t.balance_rows = [_balance(1, 40, '10', '1', '6')]
        real = sink._read_sums
        with patch.object(sink, '_read_sums', lambda shape, rows: tuple(v + 1 for v in real(shape, rows))):
            with self.assertRaises(sink.Mismatch):
                self._stock_sync(D4)
        self.assertEqual(self._all("SELECT credit FROM supplier_balance"), [(Decimal('5'),)])
        self.assertEqual(self._all("SELECT snap_day FROM supplier_balance_day"), [(D3,)])

    def test_a_surprise_in_the_supplier_balances_does_not_stop_the_sales(self):
        t = self.true5
        t.sale(1, D3, 2, '10.00')
        t.receipt(1, D3, 2, '100.00')
        t.stock_rows = [_stock(2, 500, '4', '2')]
        t.supplier_rows = [(40, 'بيبسيكو', 1)]
        t.balance_rows = RuntimeError("Invalid column name 'CP_CR_BALANCE'")
        self.assertEqual(self._run(), 1)        # non-zero, so the scheduled task tries again
        self.assertEqual(self._one("SELECT count(*) FROM invoice")[0], 1)
        self.assertEqual(self._one("SELECT count(*) FROM stock_doc")[0], 1)
        self.assertEqual(self._one("SELECT count(*) FROM stock_item")[0], 1)
        self.assertEqual(self._one("SELECT name FROM supplier WHERE supp_id = 40")[0], 'بيبسيكو')
        status, message = self._last_run()
        self.assertEqual(status, 'ok')
        self.assertIn('CP_CR_BALANCE', message)

    def test_the_supplier_balance_controls_read_every_column_and_never_stop_a_run(self):
        found = {name: (hard, sql) for name, hard, sql in checks._queries(['26_10'])}
        hard, sql = found['every supplier balance has its supplier']
        self.assertFalse(hard)
        for column in ('CP_START_BALANCE', 'CP_DB_BALANCE', 'CP_CR_BALANCE', 'CP_TOT_PURS', 'CP_TOT_RPURS',
                       'cp_credit_limit', 'as_id'):
            self.assertIn(column, sql)
            self.assertIn(column, source._SUPPLIER_BALANCE_SQL)
        self.assertFalse(found['supplier branch balances add up to the company balance'][0])

    def test_the_newest_price_is_the_price_today(self):
        self.true5.price_rows = [
            shaped(PRICE, (1, 22773, 1, 1, 1, Decimal('145'), 0, 0, datetime(2026, 7, 15), 0, None, 3, 3)),
            shaped(PRICE, (2, 22773, 1, 1, 1, Decimal('105'), 0, 0, datetime(2026, 10, 7), 0, None, 3, 3)),
        ]
        self._stock_sync()
        self.assertEqual(self._one("SELECT DISTINCT ON (item_id) price FROM item_price WHERE item_id = 22773 "
                                   "ORDER BY item_id, price_date DESC")[0], Decimal('105'))

    def test_item_codes_are_replaced_whole(self):
        self.true5.code_rows = [shaped(ITEM_CODE, (1, 22773, '6221001234561', 0, 1, Decimal('1')))]
        self._stock_sync()
        self.true5.code_rows = [shaped(ITEM_CODE, (2, 22773, '6221001234578', 0, 1, Decimal('12')))]
        self._stock_sync()
        self.assertEqual(self._one("SELECT count(*), max(code) FROM item_code"), (1, '6221001234578'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
