"""HR is told at once who has not arrived."""
from datetime import datetime, timedelta

from odoo import sql_db
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_attendance.models.retail_attendance_today import REFRESH_LOCK

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestLiveAlerts(RetailAttendanceCase):

    def _no_shows(self, names):
        """An HR officer, and a branch with `names` rostered on a shift that began two hours ago,
        none of them scanned. Returns the branch."""
        Daily = self.env['ar.daily.attendance']
        tz = Daily._local_timezone()
        local_now = datetime.now(tz)
        if local_now.hour < 3:
            self.skipTest("the shift would have begun yesterday")
        root = self.env.ref('ar_hr.branches_department')
        branch = self._department("Alert Branch", parent_id=root.id)
        officer = new_test_user(self.env, login='rc_alert_hr',
                                groups='base.group_user,hr.group_hr_user')
        # The one officer told, whoever else the database holds.
        self.patch(type(self.env['retail.task.board']), '_retail_hr_deciders',
                   lambda board, about=None: officer)
        device = self._device(department=branch, name="Alert Terminal")
        start = (local_now - timedelta(hours=2)).hour
        shift = self.env['retail.shift.type'].create({
            'name': 'Alert shift', 'code': 'ALERT_%s' % branch.id, 'shift_family': 'morning',
            'hour_from': float(start), 'hour_to': float((start + 8) % 24),
            'effective_date': '2024-01-01'})
        self.env['retail.branch.policy'].create({'department_id': branch.id,
                                                     'shift_policy': 'roster'})
        for badge, name in enumerate(names, start=51):
            worker = self._employee(name, department_id=branch.id)
            self._enrol(device, str(badge), worker)
            self.env['retail.shift.roster'].create({
                'employee_id': worker.id, 'date': local_now.date(), 'shift_type_id': shift.id})
        return branch

    def test_a_no_show_is_told_to_hr_once(self):
        self._no_shows(["Alert Worker"])

        Board = self.env['retail.task.board']
        Board._cron_retail_live_alerts()
        Board._cron_retail_live_alerts()

        messages = self.env['mail.message'].search([
            ('model', '=', 'discuss.channel'), ('body', 'ilike', 'Alert Worker'),
            ('author_id', '=', self.env.ref('base.partner_root').id)])
        self.assertEqual(len(messages), 1, "told once, not every quarter of an hour")

    def test_everybody_not_arrived_is_in_one_message(self):
        self._no_shows(["Alert Worker A", "Alert Worker B"])
        self.env['retail.task.board']._cron_retail_live_alerts()

        messages = self.env['mail.message'].search([
            ('model', '=', 'discuss.channel'), ('body', 'ilike', 'Alert Worker A'),
            ('author_id', '=', self.env.ref('base.partner_root').id)])
        self.assertEqual(len(messages), 1)
        self.assertIn('Alert Worker B', messages.body)

    def test_no_one_is_called_absent_on_rows_another_worker_is_rebuilding(self):
        """Review, while a dashboard held the refresh, the job judged "not arrived" on
        the rows of the refresh before, and a person already in could be reported absent, and
        logged so, never to be put right. It leaves the no-shows to the next run instead."""
        self._no_shows(["Alert Worker"])
        Board = self.env['retail.task.board']
        logged = self.env['retail.alert.log'].sudo().search([('key', '=like', 'noshow:%')])
        other = sql_db.db_connect(self.env.cr.dbname).cursor()
        try:
            other.execute("SELECT pg_advisory_xact_lock(%s)", [REFRESH_LOCK])
            Board._cron_retail_live_alerts()
        finally:
            other.rollback()
            other.close()

        def told():
            return self.env['mail.message'].search_count([
                ('model', '=', 'discuss.channel'), ('body', 'ilike', 'Alert Worker'),
                ('author_id', '=', self.env.ref('base.partner_root').id)])

        self.assertEqual(told(), 0)
        self.assertEqual(
            self.env['retail.alert.log'].sudo().search([('key', '=like', 'noshow:%')]), logged,
            "nothing is marked told that nobody was told")
        Board._cron_retail_live_alerts()
        self.assertEqual(told(), 1, "the next run tells it")
