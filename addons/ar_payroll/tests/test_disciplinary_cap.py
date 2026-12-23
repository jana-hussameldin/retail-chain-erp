"""Labour Law 14/2025 caps a disciplinary deduction at five days' wage a month, and requires a
written investigation above one day of it -- confirmed with correcting an
earlier draft of this same rule (sent in an earlier prompt) that said the cap itself was one day.
One day is the ceiling below which an oral warning is enough; it was never the cap.

The cap counts two sources as one figure: the manual penalty entries on this screen, and the
disciplinary share of the automatic attendance deductions (retail.attendance.day). Till
shortages, damaged goods and advances are compensation or recovery, not punishment, and are
deliberately left uncapped here -- the owner is checking their own limit for those with a lawyer.
"""
from datetime import date
from itertools import count

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from .common import six_day_calendar

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestDisciplinaryCap(TransactionCase):

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "Discipline Branch", 'parent_id': self.branches_root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')
        self.calendar = six_day_calendar(self.env)
        # The daily wage is the monthly wage over 30, so 9,000 is a daily wage of 300.
        self.employee = self._employee(wage=9000.0)
        self.accountant_employee = self._employee(department_id=self.branches_root.id)
        self.accountant = self.env['res.users'].create({
            'name': "Discipline Accountant", 'login': "discipline.accountant.%s" % next(_SERIAL),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ar_payroll.group_branch_accountant').id])],
        })
        self.accountant_employee.user_id = self.accountant
        self.Charge = self.env['retail.salary.charge']
        self.Day = self.env['retail.attendance.day']

    def _employee(self, wage=0.0, **values):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'retail_insurance_status': 'uninsured',
            'name': "Discipline Person %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': self.branch.id,
            **values,
        })
        if wage:
            employee.sudo().write({
                'wage': wage, 'contract_date_start': date(2024, 1, 1),
                'struct_id': self.structure.id,
                'resource_calendar_id': self.calendar.id,
            })
        return employee

    def _penalty(self, amount, **values):
        return self.Charge.create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'penalty', 'reason': "Late for the third time this month.",
            'amount': amount, 'date': date(2026, 8, 10), **values,
        })

    def _confirm(self, charge):
        """Submitted by the branch and approved by HR -- the path a charge takes to count -- and
        above a day's pay by the operations manager, a branch employee's second signature."""
        charge.with_user(self.accountant).action_confirm()
        charge.with_user(self._hr_officer()).action_approve_hr()
        if charge.state == 'to_approve' and charge.gm_required:
            charge.with_user(self._gm()).action_approve_gm()
        if charge.state == 'to_approve' and charge.operations_required:
            charge.with_user(self._operations()).action_approve_operations()
        return charge

    def _operations(self):
        if not getattr(self, '_operations_user', None):
            self._operations_user = self.env['res.users'].create({
                'name': "Operations Manager", 'login': "discipline.ops.%s" % next(_SERIAL),
                'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                      self.env.ref('ar_hr.group_operations_manager').id])],
            })
        return self._operations_user

    def _gm(self):
        if not getattr(self, '_gm_user', None):
            self._gm_user = self.env['res.users'].create({
                'name': "General Manager", 'login': "discipline.gm.%s" % next(_SERIAL),
                'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                      self.env.ref('ar_hr.group_ceo').id])],
            })
        return self._gm_user

    def _hr_officer(self):
        if not getattr(self, '_hr_officer_user', None):
            self._hr_officer_user = self.env['res.users'].create({
                'name': "HR Officer", 'login': "hr.officer.%s" % next(_SERIAL),
                'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                      self.env.ref('hr.group_hr_user').id])],
            })
        return self._hr_officer_user

    # ------------------------------------------------------------------ the five-day cap

    def test_a_penalty_within_the_cap_is_confirmed_directly(self):
        charge = self._penalty(300.0)  # one day, well inside 1500.0 (five days)
        self.assertFalse(charge.disciplinary_above_cap)

        self._confirm(charge)

        self.assertEqual(charge.state, 'approved')

    def test_a_penalty_that_alone_exceeds_the_cap_is_refused(self):
        charge = self._penalty(1800.0)  # six days' wage, over the five-day cap alone
        self.assertTrue(charge.disciplinary_above_cap)

        with self.assertRaises(UserError):
            self._confirm(charge)

    def test_two_penalties_together_are_capped_even_though_neither_is_alone(self):
        first = self._confirm(self._penalty(
            900.0, investigation_note="Interviewed on 2026-08-09."))   # three days
        self.assertEqual(first.state, 'approved')

        second = self._penalty(900.0)                  # three more -- six days total, over five
        self.assertTrue(second.disciplinary_above_cap)
        with self.assertRaises(UserError):
            self._confirm(second)

        # The first one is untouched -- refusing the second must not unwind what already stood.
        self.assertEqual(first.state, 'approved')

    def test_room_left_only_counts_confirmed_charges_not_drafts(self):
        self._penalty(1200.0)  # left as a draft, never confirmed
        charge = self._penalty(300.0)

        self.assertEqual(charge.disciplinary_room_left, 1500.0)

    def test_non_disciplinary_reasons_are_never_capped(self):
        charge = self.Charge.create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short at closing.",
            'amount': 5000.0, 'date': date(2026, 8, 10),
        })
        self.assertFalse(charge.disciplinary_above_cap)

        self._confirm(charge)

        self.assertEqual(charge.state, 'approved')

    # ------------------------------------------------------------------ the automatic side

    def test_the_automatic_attendance_deductions_count_toward_the_same_cap(self):
        # 0.5 disciplinary day per absence x 8 = 4 disciplinary days already spent = 1200.0.
        for offset in range(8):
            self.Day.create({
                'employee_id': self.employee.id,
                'date': date(2026, 8, 1 + offset),
                'state': 'absent', 'deduction_days': 1.5,
            })

        charge = self._penalty(300.0)  # one more day would make five, exactly at the cap
        self.assertEqual(charge.disciplinary_room_left, 300.0)
        self.assertFalse(charge.disciplinary_above_cap)

        self._confirm(charge)
        self.assertEqual(charge.state, 'approved')

    def test_only_the_absences_disciplinary_half_counts_not_the_full_day_and_a_half(self):
        # If the full 1.5 counted, four absences alone would already be at the five-day cap
        # (6.0 days). Only the 0.5 penalty share does, so four absences spend two days, not six.
        for offset in range(4):
            self.Day.create({
                'employee_id': self.employee.id,
                'date': date(2026, 8, 1 + offset),
                'state': 'absent', 'deduction_days': 1.5,
            })

        charge = self._penalty(300.0)

        self.assertEqual(charge.disciplinary_room_left, 900.0)  # 1500 - (4 x 0.5 x 300)

    def test_a_days_ordinary_lateness_warning_does_not_count(self):
        self.Day.create({
            'employee_id': self.employee.id, 'date': date(2026, 8, 1),
            'state': 'warning', 'deduction_days': 0.0,
        })

        charge = self._penalty(300.0)

        self.assertEqual(charge.disciplinary_room_left, 1500.0)

    # ------------------------------------------------------------------ the written investigation

    def test_a_penalty_at_or_below_one_days_wage_needs_no_investigation(self):
        charge = self._penalty(300.0)
        self.assertFalse(charge.investigation_required)

        self._confirm(charge)

        self.assertEqual(charge.state, 'approved')

    def test_a_penalty_over_one_days_wage_is_refused_without_a_written_investigation(self):
        charge = self._penalty(600.0)  # two days
        self.assertTrue(charge.investigation_required)

        with self.assertRaises(UserError):
            self._confirm(charge)

        self.assertEqual(charge.state, 'draft')

    def test_a_penalty_over_one_days_wage_is_confirmed_once_the_investigation_is_written(self):
        charge = self._penalty(600.0, investigation_note="Interviewed on 2026-08-09, admitted "
                                                          "to the third late arrival this month.")

        self._confirm(charge)

        self.assertEqual(charge.state, 'approved')

    def test_non_disciplinary_reasons_never_need_an_investigation(self):
        charge = self.Charge.create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'damaged_goods', 'reason': "Dropped a tray.",
            'amount': 900.0, 'date': date(2026, 8, 10),
        })
        self.assertFalse(charge.investigation_required)
