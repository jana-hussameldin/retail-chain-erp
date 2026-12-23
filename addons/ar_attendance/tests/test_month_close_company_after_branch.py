"""The company-wide close after branch closes of the same month.

The trial October close: HR had opened «All branches» and some branches' own closes for the same
month just by browsing to them. Once one branch had closed, the company-wide close could never be
approved -- a day covered by two closes -- and the people of no branch, covered by it alone, never
reached payroll. It now closes what no branch close has closed already.
"""
import re
from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestMonthCloseCompanyAfterBranch(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Close Remainder Branch", parent_id=root.id)
        self.in_branch = self._employee("Close Remainder In Branch", department_id=self.branch.id)
        self.nowhere = self._employee("Close Remainder No Branch", department_id=False)
        self.Close = self.env['retail.attendance.month.close'].sudo()
        self.Day = self.env['retail.attendance.day'].sudo()
        # Ten years ahead, clear of whatever closes the database being tested already holds.
        self.period = {'date_from': date(2036, 8, 21), 'date_to': date(2036, 9, 20)}
        self.branch_day = self.Day.create({'employee_id': self.in_branch.id,
                                           'date': date(2036, 9, 1), 'state': 'ok'})
        self.nowhere_day = self.Day.create({'employee_id': self.nowhere.id,
                                            'date': date(2036, 9, 1), 'state': 'ok'})
        rebuild = patch.object(type(self.Close), '_retail_rebuild_period', lambda r: None)
        rebuild.start()
        self.addCleanup(rebuild.stop)
        today = patch.object(type(self.env['res.company']), '_retail_today',
                             return_value=date(2036, 10, 1))
        today.start()
        self.addCleanup(today.stop)

    def _close(self, department=False):
        close = self.Close.search([('department_id', '=', department and department.id),
                                   ('date_from', '=', self.period['date_from'])]) \
            or self.Close.create(dict(self.period, department_id=department and department.id))
        close.action_close()
        return close

    def test_the_company_wide_close_takes_what_the_branches_left(self):
        company = self.Close.create(dict(self.period))
        branch = self._close(self.branch)

        company.action_close()

        self.assertEqual(company.state, 'closed')
        self.assertEqual(self.branch_day.close_id, branch, "the branch keeps its own days")
        self.assertEqual(self.nowhere_day.close_id, company,
                         "the people of no branch are closed by the company-wide close")

    def test_all_branches_waits_for_the_branch_closes_still_open(self):
        """closed first, it took the branches' days and they never closed."""
        branch = self.Close.create(dict(self.period, department_id=self.branch.id))
        company = self.Close.create(dict(self.period))

        with self.assertRaisesRegex(UserError, re.escape(branch.display_name)):
            company.action_close()

        self.assertEqual(company.state, 'open')
        branch.action_close()
        company.action_close()
        self.assertEqual(company.state, 'closed')
        self.assertEqual(self.branch_day.close_id, branch)

    def test_a_branch_cannot_close_inside_a_company_wide_close(self):
        self._close()
        branch = self.Close.create(dict(self.period, department_id=self.branch.id))
        with self.assertRaises(ValidationError):
            branch.action_close()

    def test_its_waiting_work_leaves_the_closed_branches_out(self):
        branch = self._close(self.branch)
        company = self.Close.create(dict(self.period))

        scope = company._retail_close_scope()

        self.assertEqual(scope, [('department_id', 'not in', branch.department_scope_ids.ids)])
        self.assertNotIn(self.branch_day, self.Day.search(company._covered_days_domain()))
        self.assertIn(self.nowhere_day, self.Day.search(company._covered_days_domain()))
