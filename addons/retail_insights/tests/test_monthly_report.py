"""The monthly report to the General Manager, sent once the whole month is closed."""
from datetime import date, timedelta
from unittest.mock import patch

from odoo.tests import new_test_user, tagged

from .common import RetailInsightsCase

# A cycle with no real data in it, on purpose. These tests read chain-wide figures -- how many
# payslips of the month are confirmed, whether payroll is final -- and the real database has its
# first payslip, inside the cycle these tests used to share with it. The branch's own row stayed
# right; the chain's sentence did not. Nothing on the real database predates, so 2025 is the chain
# as the fixture alone makes it.
START, END = date(2025, 8, 21), date(2025, 9, 20)
BEFORE = date(2025, 7, 25)


@tagged('post_install', '-at_install')
class TestMonthlyReport(RetailInsightsCase):

    def setUp(self):
        super().setUp()
        self.Report = self.env['retail.monthly.report']
        self.Close = self.env['retail.attendance.month.close']
        self.gm = new_test_user(self.env, login='rc_month_gm',
                                groups='base.group_user,ar_hr.group_ceo')
        self.branch = self._branch("Month Branch")
        self.person = self._employee("Month Person", department_id=self.branch.id)
        for offset in range(3):
            self._day(self.person, START + timedelta(days=offset), state='absent',
                      deduction_days=1.5)
        for offset in range(3, 5):
            day = START + timedelta(days=offset)
            self._day(self.person, day, actual_check_in=self._at(day, 7), late_arrival=True,
                      late_minutes=20)
        self._day(self.person, BEFORE, state='absent', deduction_days=1.5)

    def _row(self, report):
        return next(row for row in report.facts['branches'] if row['branch'] == "Month Branch")

    def test_every_branch_against_the_month_before(self):
        report = self.Report._retail_build(START, END)
        row = self._row(report)
        self.assertEqual((row['now']['absent'], row['now']['late'], row['now']['deduction_days']),
                         (3, 2, 4.5))
        self.assertEqual((row['before']['absent'], row['before']['deduction_days']), (1, 1.5))
        self.assertEqual(report.facts['previous'], ['2025-07-21', '2025-08-20'])
        self.assertFalse(report.facts['payroll_ready'])
        self.assertIn("Most absence", report.body)
        self.assertIn("not confirmed yet", report.body)
        page = str(report.page)
        self.assertIn("Month Branch", page)
        self.assertIn("text-danger", page, "more absence than the month before reads red")

    def test_the_net_waits_for_every_payslip_of_the_month(self):
        """Review, with one payslip done and the rest open, the report printed a
        fraction of the payroll as the month's."""
        other = self._employee("Month Other", department_id=self.branch.id)
        Slip = self.env['hr.payslip']
        done = Slip.create({'employee_id': self.person.id, 'date_from': START, 'date_to': END})
        Slip.create({'employee_id': other.id, 'date_from': START, 'date_to': END})
        done.sudo().write({'state': 'done'})
        report = self.Report._retail_build(START, END)
        self.assertFalse(report.facts['payroll_ready'])
        self.assertIn("1 of 2", report.body)

    def test_one_branch_closed_is_not_the_month_closed(self):
        branches = self.Anomaly._retail_context()['branches']
        for branch in branches[1:]:
            self.Close.create({'date_from': START, 'date_to': END,
                               'department_id': branch.id}).sudo().state = 'closed'
        self.assertFalse(self.Report._retail_month_is_closed(START, END))
        self.Close.create({'date_from': START, 'date_to': END,
                           'department_id': branches[0].id}).sudo().state = 'closed'
        self.assertTrue(self.Report._retail_month_is_closed(START, END))

    def test_closing_the_month_sends_it_to_management_once(self):
        # The CEO and the CCO only watch; the report reaches them as the brief does.
        watcher = new_test_user(self.env, login='rc_month_watch', groups=(
            'base.group_user,retail_dashboard.group_watch_only'))
        close = self.Close.create({'date_from': START, 'date_to': END})
        # The fixture's three absences are never classified, and since the audit of the close
        # refuses an undecided absence even under the GM's sudo. What is tested here is the report
        # that follows a close, not that gate (ar_leave tests it).
        with patch.object(type(self.Close), '_retail_check_after_rebuild', lambda self: None):
            close.sudo().action_close()
        report = self.Report.search([('date_from', '=', START), ('date_to', '=', END)])
        self.assertEqual(len(report), 1)
        self.assertIn(self.gm, report.recipient_ids)
        self.assertIn(watcher, report.recipient_ids)

        self.assertFalse(self.Report._retail_after_close(close), "sent already")
        self.assertEqual(self.Report.search_count([('date_from', '=', START)]), 1)
        # The heading is translated and the real database runs in Arabic, so matching the
        # English source counted nothing at all. The link in the same message carries the
        # report's own id and no words.
        action = self.env.ref('retail_insights.action_monthly_report')
        messages = self.env['mail.message'].search_count([
            ('model', '=', 'discuss.channel'),
            ('body', 'ilike', 'action-%s/%s' % (action.id, report.id))])
        self.assertEqual(messages, len(report.recipient_ids), "told once each")

    def test_closing_the_payroll_batch_sends_it_too(self):
        """September's batch closed and the attendance never was, so the
        report never went out. Whichever close comes first sends it, and only once."""
        run = self.env['hr.payslip.run'].create({'date_start': START, 'date_end': END})
        self.assertFalse(self.Report.search([('date_from', '=', START)]), "open batch: nothing")

        run.close_payslip_run()
        report = self.Report.search([('date_from', '=', START), ('date_to', '=', END)])
        self.assertEqual(len(report), 1)
        self.assertTrue(report.sent_at)
        self.assertIn(self.gm, report.recipient_ids)

        # The attendance closed afterwards sends nothing more.
        close = self.Close.create({'date_from': START, 'date_to': END})
        close.sudo().state = 'closed'
        self.assertFalse(self.Report._retail_after_close(close), "sent already")
        # Reopened and closed again: still the one report.
        run.draft_payslip_run()
        run.close_payslip_run()
        self.assertEqual(self.Report.search_count([('date_from', '=', START)]), 1)

    def test_catching_up_sends_only_a_recent_closed_month(self):
        run = self.env['hr.payslip.run'].create({'date_start': START, 'date_end': END})
        run.sudo().with_context(tracking_disable=True)._write({'state': 'close'})
        # A copy of the real database may hold a recent closed month of its own; this one is not.
        self.Report._retail_send_latest_closed_payroll()
        self.assertFalse(self.Report.search([('date_from', '=', START)]),
                         "a month long past is not caught up")

    def test_a_branch_manager_reads_no_report(self):
        manager = new_test_user(self.env, login='rc_month_bm',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.assertFalse(self.Report.with_user(manager).has_access('read'))
