"""The month's absences close the month.

; on the
18th HR alone hears how many still wait; the lists open on the financial month.
"""
from datetime import date
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.ar_leave.models.retail_absence_review import RetailAbsenceReview

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestAbsenceMonthClose(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Month Close Branch", parent_id=root.id)
        self.employee = self._employee("Month Close Absent", department_id=self.branch.id)
        self.employee.sudo().hire_date = date(2020, 1, 1)
        self.hr = self.env['res.users'].create({
            'name': "Month Close HR", 'login': "monthclose.hr",
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Review = self.env['retail.absence.review']
        rejudge = patch.object(RetailAbsenceReview, '_rejudge', lambda self: None)
        rejudge.start()
        self.addCleanup(rejudge.stop)
        self.close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'department_id': self.branch.id})

    def _absent(self, day):
        record = self.Day.create({'employee_id': self.employee.id, 'date': day,
                                  'state': 'absent', 'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=self.employee.ids)
        return self.Review.search([('day_id', '=', record.id)])

    def _decide(self, review):
        review.with_user(self.hr).write({'classification': 'unexcused'})
        review.with_user(self.hr).action_approve()

    # ------------------------------------------------------------------ the close

    def test_the_month_does_not_close_while_an_absence_waits(self):
        review = self._absent(date(2026, 9, 14))

        with self.assertRaises(UserError) as caught:
            self.close.with_user(self.hr).action_close()
        self.assertIn("1", str(caught.exception))
        self.assertEqual(self.close.state, 'open')

        self._decide(review)
        self.close.with_user(self.hr).action_close()

        self.assertEqual(self.close.state, 'to_approve', "sent to the General Manager")

    def test_an_absence_classified_but_not_decided_still_holds_it(self):
        review = self._absent(date(2026, 9, 14))
        review.with_user(self.hr).write({'classification': 'unexcused'})

        with self.assertRaises(UserError):
            self.close.with_user(self.hr).action_close()

    def test_the_general_manager_cannot_approve_over_an_absence_that_opened_since(self):
        self.close.with_user(self.hr).action_close()
        self.assertEqual(self.close.state, 'to_approve')
        self._absent(date(2026, 9, 15))

        with self.assertRaises(UserError):
            self.close.action_retail_gm_approve()
        self.assertEqual(self.close.state, 'to_approve')

    def test_absences_the_request_opens_are_kept_and_hr_is_told(self):
        """The trial October close: the last recalculation opened seventeen
        absences of a new employee, refused the General Manager's approval and was rolled back
        with it, so HR never saw them. It runs on HR's request now, and what it opens stays."""
        def rebuild(record):
            self._absent(date(2026, 9, 16))

        with patch.object(type(self.close), '_retail_rebuild_period', rebuild):
            result = self.close.with_user(self.hr).action_close()

        self.assertEqual(self.close.state, 'open', "not sent to the General Manager")
        self.assertEqual(result['tag'], 'display_notification')
        self.assertIn("1", result['params']['message'])
        self.assertEqual(self.close.undecided_absence_count, 1, "the absence it opened is kept")

    def test_another_months_absence_does_not_hold_this_one(self):
        self._absent(date(2026, 9, 25))

        self.close.with_user(self.hr).action_close()

        self.assertEqual(self.close.state, 'to_approve')

    # ------------------------------------------------------------------ the panel

    def test_the_panel_counts_what_waits_and_what_is_done(self):
        decided = self._absent(date(2026, 9, 10))
        self._decide(decided)
        waiting = self._absent(date(2026, 9, 14))

        gate = self.close.with_user(self.hr).retail_absence_gate()

        self.assertEqual((gate['count'], gate['decided'], gate['total']), (1, 1, 2))
        self.assertEqual([row['id'] for row in gate['rows']], waiting.ids)
        self.assertEqual(gate['branches'][0]['count'], 1)
        self.assertEqual(gate['rows'][0]['branch_id'], gate['branches'][0]['id'])
        self.assertEqual(self.close.undecided_absence_count, 1)

    def test_the_step_and_its_list_say_waiting_for_you(self):
        self._absent(date(2026, 9, 14))

        steps = dict(self.close._retail_close_checks())
        action = self.close.action_view_undecided_absences()

        self.assertEqual(steps["Absences waiting for you"], 1)
        self.assertEqual(action['name'], "Absences waiting for you")

    # ------------------------------------------------------------------ the 18th

    def _told(self, today):
        told = []
        Board = type(self.env['retail.task.board'])
        with patch.object(Board, '_retail_chat',
                          lambda board, user, body, push=None: told.append((user, body, push))):
            count = self.Review._cron_retail_close_reminder(today=today)
        return count, told

    # The reminder counts every branch's waiting absences, so these run ten years ahead: staging
    # runs the tests on a copy of production, whose own months are full of them.

    def test_hr_hears_on_the_18th_how_many_wait(self):
        self._absent(date(2036, 9, 14))

        count, told = self._told(date(2036, 9, 18))

        self.assertEqual(count, 1)
        users = [user for user, _body, _push in told]
        self.assertIn(self.hr, users)
        body, push = next((body, push) for user, body, push in told if user == self.hr)
        self.assertIn("Month Close Branch", str(body))
        self.assertIn("1", push['body'])
        self.assertEqual(push['action'], 'ar_leave.action_absence_review')

    def test_nobody_hears_on_another_day_or_when_nothing_waits(self):
        review = self._absent(date(2036, 9, 14))

        self.assertEqual(self._told(date(2036, 9, 17)), (0, []))
        self._decide(review)
        self.assertEqual(self._told(date(2036, 9, 18)), (0, []))

    def test_the_reminder_runs_every_day(self):
        cron = self.env.ref('ar_leave.ir_cron_absence_close_reminder')
        # The module ships it switched on, daily...
        from lxml import etree
        from odoo.tools import file_open
        with file_open('ar_leave/data/retail_absence_reminder_data.xml', 'rb') as handle:
            record = etree.parse(handle).find(".//record[@id='ir_cron_absence_close_reminder']")
        self.assertEqual(record.find("field[@name='active']").get('eval'), 'True')
        # ...and it is on, but on a neutralized copy (staging), where every scheduled action is
        # switched off on purpose.
        if not self.env['ir.config_parameter'].sudo().get_param('database.is_neutralized'):
            self.assertTrue(cron.active)
        self.assertEqual((cron.interval_number, cron.interval_type), (1, 'days'))

    # ------------------------------------------------------------------ the lists

    def test_the_lists_open_on_the_financial_month(self):
        context = self.env.ref('ar_leave.action_absence_review').context
        self.assertIn("'search_default_this_month': 1", context)

    def test_the_close_anyway_buttons_go_while_an_absence_waits(self):
        from lxml import etree
        arch = etree.fromstring(self.env['retail.attendance.month.close'].get_views(
            [(False, 'form')])['views']['form']['arch'])
        anyway = [button for button in arch.iter('button')
                  if 'anyway' in (button.get('confirm') or '')]
        self.assertEqual(len(anyway), 2)
        for button in anyway:
            self.assertIn('undecided_absence_count', button.get('invisible'))
        self.assertTrue(arch.xpath("//widget[@name='rc_absence_gate']"))


@tagged('post_install', '-at_install')
class TestAbsenceMonthCloseButtons(TransactionCase):

    def test_the_anyway_buttons_wait_for_the_absences_and_not_the_overtime(self):
        """Overtime nobody approved no longer holds the close: the close refuses it. The absences still do."""
        arch = etree.fromstring(self.env['retail.attendance.month.close'].get_views(
            [(False, 'form')])['views']['form']['arch'])
        anyway = [b for b in arch.iter('button')
                  if b.get('name') == 'action_close' and 'btn-danger' in (b.get('class') or '')]
        self.assertEqual(len(anyway), 2)
        for button in anyway:
            self.assertIn('undecided_absence_count', button.get('invisible'))
            self.assertNotIn('pending_overtime_count', button.get('invisible'))
