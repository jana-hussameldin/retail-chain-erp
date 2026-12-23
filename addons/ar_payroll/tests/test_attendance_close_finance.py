"""The combined deductions-and-advances figure on the monthly close, at the owner's request
: the same total the monthly report gives, read at the point HR actually closes the
month, so Finance never needs a second screen to see what the month costs beyond base payroll.
"""
from datetime import date
from itertools import count

from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestAttendanceCloseFinance(TransactionCase):

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "Close Finance Branch", 'parent_id': self.branches_root.id})
        self.other_branch = self.env['hr.department'].create(
            {'name': "Close Finance Other Branch", 'parent_id': self.branches_root.id})
        self.employee = self._employee(self.branch)
        self.other_employee = self._employee(self.other_branch)
        # Scoped to branches_root itself, not to either branch, so the accountant's own record
        # rule (child_of their department) covers both test branches -- the scoping this test
        # module cares about is the close's, not the accountant's.
        self.accountant_employee = self._employee(self.branches_root)
        self.accountant = self.env['res.users'].create({
            'name': "Close Finance Accountant", 'login': "close.finance.%s" % next(_SERIAL),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ar_payroll.group_branch_accountant').id])],
        })
        self.accountant_employee.user_id = self.accountant

    def _employee(self, department):
        n = next(_SERIAL)
        return self.env['hr.employee'].create({
            'retail_insurance_status': 'uninsured',
            'name': "Close Finance Person %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': department.id,
        })

    def _charge(self, employee, amount, **values):
        charge = self.env['retail.salary.charge'].create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short at closing.",
            'amount': amount, 'date': date(2026, 8, 10), **values,
        })
        charge.with_user(self.accountant).action_confirm()
        charge.with_user(self._hr_officer()).action_approve_hr()
        return charge

    def _hr_officer(self):
        if not getattr(self, '_hr_officer_user', None):
            self._hr_officer_user = self.env['res.users'].create({
                'name': "HR Officer", 'login': "hr.officer.%s" % next(_SERIAL),
                'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                      self.env.ref('hr.group_hr_user').id])],
            })
        return self._hr_officer_user

    def _close(self, **values):
        # Scoped to the test's own branch by default -- department_id empty means the whole
        # COMPANY by design (see retail_attendance_close_finance.py), and a database with any
        # real charges of its own in the window picked would add to the total this test expects.
        # That is exactly what staging caught: August was clean, but September -- the live
        # month -- already had a real entry, and the total-recompute test below failed there
        # while passing on every empty local database. Scoped, the test cannot see anything it
        # did not create itself, wherever it runs.
        values.setdefault('department_id', self.branch.id)
        return self.env['retail.attendance.month.close'].create({
            'date_from': date(2026, 8, 1), 'date_to': date(2026, 8, 31), **values,
        })

    def test_the_total_adds_up_approved_and_posted_charges_in_the_period(self):
        self._charge(self.employee, 250.0)
        self._charge(self.employee, 100.0)

        close = self._close()

        self.assertEqual(close.retail_charges_total, 350.0)

    def test_a_charge_still_a_draft_or_refused_is_not_counted(self):
        approved = self._charge(self.employee, 250.0)
        draft = self.env['retail.salary.charge'].create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Not yet confirmed.",
            'amount': 400.0, 'date': date(2026, 8, 15),
        })

        close = self._close()

        self.assertEqual(close.retail_charges_total, 250.0)
        self.assertEqual(draft.state, 'draft')
        self.assertEqual(approved.state, 'approved')

    def test_a_charge_outside_the_period_is_not_counted(self):
        self._charge(self.employee, 250.0, date=date(2026, 7, 30))

        close = self._close()

        self.assertEqual(close.retail_charges_total, 0.0)

    def test_scoping_to_one_branch_excludes_the_other(self):
        self._charge(self.employee, 250.0)
        self._charge(self.other_employee, 999.0)

        close = self._close(department_id=self.branch.id)

        self.assertEqual(close.retail_charges_total, 250.0)

    def test_no_department_means_the_whole_company(self):
        """The one case _close's own default does not cover: nothing scoped at all.

        Read before and after rather than asserting an exact figure -- unscoped, this is
        whatever the whole company already owes in the window, which a real database is free
        to have some of already, and the two branches created in setUp must add exactly 1249.0
        to it, not replace it."""
        # One close read twice: a second company-wide close of the same days is refused. That
        # also means a real one already over August (staging gets a draft the moment someone
        # opens Monthly Close) must be read rather than duplicated -- the test only measures
        # the change, so any company-wide close holding the charges' day serves.
        close = self.env['retail.attendance.month.close'].sudo().search([
            ('department_id', '=', False),
            ('date_from', '<=', date(2026, 8, 31)), ('date_to', '>=', date(2026, 8, 1)),
        ], limit=1)
        if close and not close.date_from <= date(2026, 8, 10) <= close.date_to:
            self.skipTest("A company-wide close overlaps August without holding 2026-08-10.")
        close = close or self._close(department_id=False)
        before = close.retail_charges_total

        self._charge(self.employee, 250.0)
        self._charge(self.other_employee, 999.0)
        close.invalidate_recordset(['retail_charges_total'])
        after = close.retail_charges_total

        self.assertEqual(after - before, 1249.0)

    def test_the_total_recomputes_when_the_period_changes(self):
        self._charge(self.employee, 250.0, date=date(2026, 9, 5))
        close = self._close()
        self.assertEqual(close.retail_charges_total, 0.0)

        close.write({'date_from': date(2026, 9, 1), 'date_to': date(2026, 9, 30)})

        self.assertEqual(close.retail_charges_total, 250.0)

    # ------------------------------------------------------------------ closed again

    def test_a_month_closed_again_after_finance_decided_raises_a_new_request(self):
        """The decided request keeps what was signed; the new figure goes as a new request."""
        close = self._close()
        close.action_close()
        first = close.expense_approval_id
        self.assertTrue(first)
        first.sudo().write({'state': 'approved', 'total_amount': 1234.0})
        rows_before = first.line_ids.mapped(lambda line: (line.name, line.amount))

        close.action_reopen()
        close.action_close()

        second = close.expense_approval_id
        self.assertNotEqual(second, first)
        self.assertEqual(second.state, 'to_approve')
        self.assertEqual(first.state, 'approved')
        self.assertEqual(first.total_amount, 1234.0, "the signed figure is not rewritten")
        self.assertEqual(first.line_ids.mapped(lambda line: (line.name, line.amount)),
                         rows_before)

    def test_a_month_closed_again_before_finance_decided_keeps_its_request(self):
        close = self._close()
        close.action_close()
        first = close.expense_approval_id
        close.action_reopen()
        close.action_close()
        self.assertEqual(close.expense_approval_id, first)
        self.assertEqual(first.state, 'to_approve')

    # ------------------------------------------------------------------ where HR reaches it

    def test_the_close_is_only_under_attendance(self):
        """one way in, under Attendance beside the queues it waits on; the
        Payroll entry is archived."""
        attendance = self.env.ref('ar_attendance.menu_attendance_month_close')
        self.assertTrue(attendance.active)
        self.assertFalse(self.env.ref('ar_payroll.menu_payroll_month_close').active)
        action = '%s,%s' % (attendance.action._name, attendance.action.id)
        self.assertEqual(self.env['ir.ui.menu'].search([('action', '=', action)]), attendance)

    def test_everyone_who_had_the_payroll_entry_reaches_the_attendance_one(self):
        menus = [self.env.ref('ar_attendance.menu_device_attendance_root'),
                 self.env.ref('ar_attendance.menu_attendance_month_close')]
        for group in ('hr.group_hr_user', 'ar_hr.group_finance_manager', 'ar_hr.group_ceo',
                      'ar_hr.group_executive_viewer'):
            with self.subTest(group=group):
                user = self.env['res.users'].create({
                    'name': group, 'login': 'close.menu.%s' % next(_SERIAL),
                    'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                          self.env.ref(group).id])]})
                visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
                for menu in menus:
                    self.assertIn(menu.id, visible)

    def test_the_menu_opens_the_close(self):
        menu = self.env.ref('ar_attendance.menu_attendance_month_close')
        self.assertTrue(menu.active)
        self.assertEqual(menu.action.res_model, 'retail.attendance.month.close')
