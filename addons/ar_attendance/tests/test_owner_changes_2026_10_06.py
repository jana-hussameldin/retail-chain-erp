"""The owner's attendance changes of one "Permissions and Errands" entry, the monthly
close prepared by every HR officer and found only under Payroll, the attendance report as a button,
the month board on Cairo's days, late days counted as late arrivals, an edited permission judged
again at once, and the buttons and menus each role can actually use."""
from datetime import date, datetime
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestOneEntryForPermissions(RetailAttendanceCase):

    def _visible(self, user):
        return self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def test_my_permissions_is_folded_into_permissions_and_errands(self):
        entry = self.env.ref('ar_attendance.menu_requests_permissions')
        mine = self.env.ref('ar_attendance.menu_my_requests')
        self.assertTrue(entry.active)
        self.assertFalse(mine.active)
        self.assertEqual(entry.action, self.env.ref('ar_attendance.action_permissions_and_errands'))
        for group, login in (('base.group_user', 'one.plain'), ('hr.group_hr_user', 'one.hr')):
            with self.subTest(group=group):
                visible = self._visible(self._user_in(group, login))
                self.assertIn(entry.id, visible)
                self.assertNotIn(mine.id, visible)

    def test_the_entry_opens_the_screen_each_role_had(self):
        action = self.env.ref('ar_attendance.action_permissions_and_errands')
        team = self.env.ref('ar_attendance.action_attendance_permission').id
        own = self.env.ref('ar_attendance.action_my_attendance_permission').id
        for group, expected in (('hr.group_hr_user', team),
                                ('ar_hr.group_team_leader', own),
                                ('ar_hr.group_operations_manager', team),
                                ('base.group_user', own),
                                # The General Manager's team screen.
                                ('ar_hr.group_ceo', team),
                                ('ar_hr.group_executive_viewer', own)):
            with self.subTest(group=group):
                user = self._user_in(group, 'entry.%s' % group.replace('.', '_'))
                self.assertEqual(action.with_user(user).run()['id'], expected)

    def test_the_team_screens_carry_a_mine_button(self):
        for xmlid, model in (('ar_attendance.action_attendance_permission',
                              'retail.attendance.permission'),
                             ('ar_attendance.action_attendance_mission',
                              'retail.attendance.mission')):
            with self.subTest(action=xmlid):
                context = self.env['ir.actions.act_window']._for_xml_id(xmlid)['context']
                self.assertIn('filter_mine', context)
                arch = self.env[model].get_views([(False, 'search')])['views']['search']['arch']
                self.assertTrue(etree.fromstring(arch).xpath("//filter[@name='filter_mine']"))

    def test_mine_holds_only_the_officers_own_permissions(self):
        branch = self._department(name="Mine Branch")
        self.env['retail.branch.policy'].create({'department_id': branch.id})
        officer = self._user_in('hr.group_hr_user', 'mine.officer')
        himself = self._employee("Mine Officer", department_id=branch.id, user_id=officer.id)
        colleague = self._employee("Mine Colleague", department_id=branch.id)
        Permission = self.env['retail.attendance.permission']
        own = Permission.create({'employee_id': himself.id, 'date': date(2026, 9, 10)})
        Permission.create({'employee_id': colleague.id, 'date': date(2026, 9, 10)})

        found = Permission.with_user(officer).search(
            [('employee_id.user_id', '=', officer.id),
             ('employee_id', 'in', (himself | colleague).ids)])
        self.assertEqual(found, own)


@tagged('post_install', '-at_install')
class TestMonthClosePreparedByHr(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Prepared Close Branch")
        self.Close = self.env['retail.attendance.month.close']

    def _close(self, date_from=date(2024, 10, 1), date_to=date(2024, 10, 31), branch=None,
               user=None):
        Close = self.Close.with_user(user) if user else self.Close
        return Close.create({'date_from': date_from, 'date_to': date_to,
                             'department_id': (branch if branch is not None else self.branch).id})

    def test_every_hr_officer_prepares_and_sends_it_and_the_gm_is_told_once(self):
        Users = type(self.env['res.users'])
        for login in ('close.officer.one', 'close.officer.two'):
            with self.subTest(officer=login):
                officer = self._user_in('hr.group_hr_user', login)
                branch = self._department(name="Branch of %s" % login)
                close = self._close(branch=branch, user=officer)
                with patch.object(Users, '_retail_tell_general_manager') as told:
                    close.with_user(officer).action_close()
                self.assertEqual(close.state, 'to_approve')
                self.assertEqual(close.close_requested_by_id, officer)
                self.assertEqual(told.call_count, 1)

    def test_an_hr_manager_also_only_asks(self):
        manager = self._user_in('hr.group_hr_manager', 'close.hr.manager')
        close = self._close()
        close.with_user(manager).action_close()
        self.assertEqual(close.state, 'to_approve')

    def test_two_drafts_for_one_branch_and_overlapping_dates_are_refused(self):
        self._close()
        with self.assertRaises(ValidationError):
            self._close(date(2024, 10, 15), date(2024, 11, 15))

    def test_an_officer_preparing_a_second_close_of_the_same_days_is_refused(self):
        self._close()
        officer = self._user_in('hr.group_hr_user', 'close.second')
        with self.assertRaises(ValidationError):
            self._close(date(2024, 10, 20), date(2024, 11, 20), user=officer)

    def _no_company_wide_close_in(self, date_from, date_to):
        # Company-wide closes now refuse each other in every state, and the suites also run on
        # staging, where a real one (a draft is made just by opening Monthly Close) would make
        # this test's own create fail. 2001 keeps clear of any real month; the skip is the
        # backstop rather than a red run on someone else's data.
        if self.Close.sudo().search_count([('department_id', '=', False),
                                           ('date_from', '<=', date_to),
                                           ('date_to', '>=', date_from)]):
            self.skipTest("A company-wide close already covers %s..%s here." % (
                date_from, date_to))

    def test_a_company_wide_draft_and_a_branch_draft_may_coexist(self):
        start, end = date(2001, 10, 1), date(2001, 10, 31)
        self._no_company_wide_close_in(start, end)
        self._close(start, end)
        company = self.Close.create({'date_from': start, 'date_to': end, 'department_id': False})
        self.assertTrue(company)

    def _duplicate_of(self, close, state='open'):
        # Straight in SQL: the constraint now refuses this, which is exactly how the server's
        # duplicates differ from anything the screen can make today.
        self.env.cr.execute("""
            INSERT INTO retail_attendance_month_close
                   (date_from, date_to, department_id, state, note, create_date, write_date)
            VALUES (%s, %s, %s, %s, %s, now(), now()) RETURNING id
        """, (close.date_from, close.date_to, close.department_id.id or None, state,
              "Second draft"))
        return self.Close.browse(self.env.cr.fetchone()[0])

    def _run_cleanup(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        path = '%s/migrations/19.0.1.42.0/post-drop_duplicate_open_closes.py' % (
            get_module_path('ar_attendance'))
        spec = importlib.util.spec_from_file_location('drop_duplicate_closes', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env.invalidate_all()
        migration.migrate(self.env.cr, '19.0.1.41.0')
        self.env.invalidate_all()

    def test_the_upgrade_keeps_one_of_two_overlapping_open_closes(self):
        officer = self._user_in('hr.group_hr_user', 'close.after.upgrade')
        self._no_company_wide_close_in(date(2001, 11, 1), date(2001, 11, 28))
        for branch, month in ((self.branch, 10), (self.env['hr.department'], 11)):
            with self.subTest(branch=branch.name or 'company'):
                first = self._close(date(2001, month, 1), date(2001, month, 28), branch=branch)
                first.note = "First draft"
                second = self._duplicate_of(first)

                self._run_cleanup()

                self.assertTrue(first.exists())
                self.assertFalse(second.exists())
                self.assertIn("Second draft", first.note)
                self.assertIn("First draft", first.note)
                with patch.object(type(self.env['res.users']), '_retail_tell_general_manager'):
                    first.with_user(officer).action_close()
                self.assertEqual(first.state, 'to_approve')

    def test_the_upgrade_never_drops_a_close_sent_or_holding_days(self):
        sent = self._close()
        sent.sudo().state = 'to_approve'
        draft = self._duplicate_of(sent)
        held = self._duplicate_of(sent)
        self.env.cr.execute("UPDATE retail_attendance_day SET close_id = %s WHERE id = %s",
                            (held.id, self._day_holder().id))

        self._run_cleanup()

        self.assertTrue(sent.exists())
        self.assertTrue(held.exists())
        self.assertFalse(draft.exists())

    def _day_holder(self):
        employee = self._employee(department_id=self.branch.id)
        return self.env['retail.attendance.day'].create({
            'employee_id': employee.id, 'date': date(2024, 10, 5)})

    def test_navigation_reuses_an_overlapping_close(self):
        current = self._close(date(2026, 7, 21), date(2026, 8, 20))
        odd = self._close(date(2026, 8, 25), date(2026, 9, 20))

        action = current.action_retail_next_cycle()

        self.assertEqual(action['res_id'], odd.id)

    def test_the_close_is_back_in_the_attendance_app(self):
        """back beside the queues it waits on (see ar_payroll's
        test_attendance_close_finance for the archived Payroll entry)."""
        self.assertTrue(self.env.ref('ar_attendance.menu_attendance_month_close').active)

    def test_the_period_is_fixed_on_the_form_once_sent(self):
        """Fixed on the form from the start: the branch and month are chosen on
        the way in, and a period edited on the form could overlap another close of the branch."""
        arch = self.Close.get_views([(False, 'form')])['views']['form']['arch']
        for name in ('date_from', 'date_to', 'department_id'):
            node = etree.fromstring(arch).xpath("//field[@name='%s']" % name)[0]
            self.assertEqual(node.get('readonly'), "1")


@tagged('post_install', '-at_install')
class TestAttendanceReportButton(RetailAttendanceCase):

    def test_the_report_is_a_button_on_the_screens_and_off_the_menu(self):
        self.assertFalse(self.env.ref('ar_attendance.menu_attendance_report').active)
        report = self.env.ref('ar_attendance.action_attendance_report').id
        for group, model, xmlid in (
                ('ar_hr.group_operations_manager', 'ar.daily.attendance',
                 'ar_attendance.view_daily_attendance_list'),
                ('ar_hr.group_operations_manager', 'hr.attendance',
                 'ar_attendance.view_attendance_overtime_list'),
                ('hr.group_hr_user', 'retail.attendance.day',
                 'ar_attendance.view_attendance_day_list')):
            with self.subTest(view=xmlid):
                user = self._user_in(group, 'report.%s' % xmlid.split('.')[1])
                arch = self.env[model].with_user(user).get_views(
                    [(self.env.ref(xmlid).id, 'list')])['views']['list']['arch']
                buttons = etree.fromstring(arch).xpath(
                    "//header/button[@name='%s'][@display='always']" % report)
                self.assertEqual(len(buttons), 1)

    def test_the_overtime_lists_own_buttons_are_still_there(self):
        gm = self._user_in('ar_hr.group_ceo', 'report.gm')
        arch = self.env['hr.attendance'].with_user(gm).get_views(
            [(self.env.ref('ar_attendance.view_attendance_overtime_list').id, 'list')]
        )['views']['list']['arch']
        names = etree.fromstring(arch).xpath("//header/button/@name")
        self.assertIn('action_overtime_approve', names)


@tagged('post_install', '-at_install')
class TestBoardAndLateDays(RetailAttendanceCase):
    """August 2026 in Cairo is UTC+3: 06:00 UTC is 09:00 on the wall."""

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Board Day Branch")
        self.device = self._device(department=self.branch, serial_number='BOARDDAY01')
        self.employee = self._employee(name="Board Day Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'B1', self.employee)
        shift = self.env['retail.shift.type'].create({
            'name': 'Board 09-17', 'code': 'BOARD_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': shift.id, 'rest_dayofweek': '4'})
        self.Board = self.env['retail.attendance.cycle.board']

    def _board(self, date_from, date_to):
        return self.Board.create({'date_from': date_from, 'date_to': date_to,
                                  'employee_id': self.employee.id})

    def test_a_scan_after_cairo_midnight_counts_in_the_new_month(self):
        # 22:30 UTC on the 20th is 01:30 on the 21st in Cairo: the next financial month.
        punch = self._punch(self.device, 'B1', when=datetime(2026, 8, 20, 22, 30))

        self.assertNotIn(punch, self._board(date(2026, 7, 21), date(2026, 8, 20)).punch_ids)
        self.assertIn(punch, self._board(date(2026, 8, 21), date(2026, 9, 20)).punch_ids)

    def test_leaving_early_is_not_a_late_day(self):
        # On time, then left 40 minutes early: «المتمم», not a late arrival.
        self._punch(self.device, 'B1', when='2026-08-05 06:05:00')
        self._punch(self.device, 'B1', when='2026-08-05 13:20:00')
        # One minute past the grace: a late arrival.
        self._punch(self.device, 'B1', when='2026-08-06 06:16:10')
        self._punch(self.device, 'B1', when='2026-08-06 14:00:00')
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)
        Day = self.env['retail.attendance.day']
        Day._cron_build_days(employee_ids=self.employee.ids)
        early = Day.search([('employee_id', '=', self.employee.id), ('date', '=', '2026-08-05')])
        self.assertEqual(early.motammem_minutes, 40, "the early leave is time not worked")
        self.assertFalse(early.late_arrival)

        lines = {line['key']: line['value'] for line in self.employee.retail_month_summary(
            '2026-07-21', '2026-08-20')}
        self.assertEqual(lines['late_days'], 1)
        self.assertEqual(self._board(date(2026, 7, 21), date(2026, 8, 20)).late_day_total, 1)


@tagged('post_install', '-at_install')
class TestEditedPermissionIsJudgedAgain(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Rejudge Branch")
        self.env['retail.branch.policy'].create({'department_id': self.branch.id})
        self.person = self._employee("Rejudge Person", department_id=self.branch.id)
        self.other = self._employee("Rejudge Other", department_id=self.branch.id)
        self.Permission = self.env['retail.attendance.permission']
        self.permission = self.Permission.create({
            'employee_id': self.person.id, 'date': date(2026, 9, 10), 'kind': 'late'})

    def _judged(self, change):
        Day = type(self.env['retail.attendance.day'])
        with patch.object(Day, '_retail_rejudge_from', autospec=True) as rejudge:
            change()
        return {(call.args[1].id, call.args[2]) for call in rejudge.call_args_list}

    def test_moving_it_judges_the_old_day_and_the_new_one(self):
        judged = self._judged(lambda: self.permission.write({'date': date(2026, 9, 14)}))
        self.assertEqual(judged, {(self.person.id, date(2026, 9, 10)),
                                  (self.person.id, date(2026, 9, 14))})

    def test_moving_it_to_another_person_judges_both(self):
        judged = self._judged(lambda: self.permission.write({'employee_id': self.other.id}))
        self.assertEqual(judged, {(self.person.id, date(2026, 9, 10)),
                                  (self.other.id, date(2026, 9, 10))})

    def test_deleting_it_judges_its_day(self):
        judged = self._judged(self.permission.unlink)
        self.assertEqual(judged, {(self.person.id, date(2026, 9, 10))})

    def test_refusing_judges_its_day_once(self):
        self.permission.refusal_reason = "Recorded on the wrong person"
        judged = self._judged(self.permission.action_refuse)
        self.assertEqual(judged, {(self.person.id, date(2026, 9, 10))})

    def test_a_note_judges_nothing(self):
        self.assertFalse(self._judged(lambda: self.permission.write({'reason': "Clinic"})))

    def test_a_refused_one_moved_judges_nothing(self):
        self.permission.refusal_reason = "Recorded on the wrong person"
        self.permission.action_refuse()
        self.assertFalse(self._judged(
            lambda: self.permission.write({'date': date(2026, 9, 14)})))


@tagged('post_install', '-at_install')
class TestWhoSeesWhat(RetailAttendanceCase):

    def test_the_cco_reaches_attendance_changed_by_hr(self):
        cco = self._user_in('ar_hr.group_executive_viewer', 'what.cco')
        self.assertIn(self.env.ref('ar_attendance.menu_manual_attendance_request').id,
                      self.env['ir.ui.menu'].with_user(cco)._visible_menu_ids())

    def test_refuse_and_reinstate_are_only_for_who_records_permissions(self):
        Permission = self.env['retail.attendance.permission']
        for group, shown in (('hr.group_hr_user', True),
                             ('ar_hr.group_team_leader', False),
                             ('ar_hr.group_ceo', False),
                             ('ar_hr.group_executive_viewer', False),
                             ('ar_hr.group_operations_manager', False),
                             ('base.group_user', False)):
            with self.subTest(group=group):
                user = self._user_in(group, 'what.%s' % group.replace('.', '_'))
                arch = etree.fromstring(Permission.with_user(user).get_views(
                    [(False, 'form')])['views']['form']['arch'])
                refuse = arch.xpath("//button[@name='action_refuse'][@invisible=\"state != 'approved'\"]")
                reinstate = arch.xpath("//button[@name='action_reset_to_approved']")
                self.assertEqual(bool(refuse), shown)
                self.assertEqual(bool(reinstate), shown)
