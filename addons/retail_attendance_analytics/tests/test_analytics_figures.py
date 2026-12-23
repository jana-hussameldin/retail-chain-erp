from datetime import date, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from freezegun import freeze_time

from odoo.tests import TransactionCase, new_test_user, tagged

PAGES = ('overview', 'punches', 'attendance', 'overtime', 'shifts', 'leave', 'commitment')


@tagged('post_install', '-at_install')
class TestAnalyticsFigures(TransactionCase):
    """The figures on the Analytics pages, checked against rows built for the purpose.

    Where a figure is compared with a count, the count comes from the records the test made or
    from the domain the figure hands the browser -- never from calling the same aggregate twice,
    which agrees with any bug that is consistent.
    """

    def setUp(self):
        super().setUp()
        self.Analytics = self.env['retail.attendance.analytics']
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.today = self.env['retail.dashboard']._retail_today()
        # The financial month (25th to 25th), not the calendar month -- computed the same way
        # _period_bounds itself computes it, so this test stays correct on every day of the year
        # rather than only on the days a hand-picked example would cover.
        self.first = self.env.company._retail_financial_month(self.today)[0]

    def _branch(self, name):
        location = self.env['hr.work.location'].create({
            'name': name,
            'address_id': self.env.company.partner_id.id,
        })
        return self.env['hr.department'].create({
            'name': name,
            'parent_id': self.branches_root.id,
            'work_location_id': location.id,
        })

    def _employee(self, name, department):
        return self.env['hr.employee'].create({'name': name, 'department_id': department.id})

    def _day(self, employee, day, **values):
        # Every count reads late_arrival, which only the day judgment sets; a row created here
        # skips the judgment, so it is derived the way the backfill derives it for old days.
        values.setdefault('late_arrival', values.get('late_minutes', 0)
                          > values.get('grace_minutes_applied', 0))
        return self.env['retail.attendance.day'].create({
            'employee_id': employee.id,
            'date': day,
            **values,
        })

    def _card(self, payload, key):
        return next(card for card in payload['cards'] if card['key'] == key)

    def _block(self, payload, key):
        return next(block for block in payload['blocks'] if block['key'] == key)

    def _device(self, branch, serial):
        return self.env['retail.biometric.device'].create({
            'name': "Analytics Terminal %s" % serial, 'serial_number': serial,
            'department_id': branch.id,
        })

    # ------------------------------------------------------------------ the window

    def test_this_month_is_compared_with_as_many_days_before_it(self):
        """Seventeen days of a month against all of the previous one would show every figure
        falling for no reason, so the comparison is the same number of days."""
        start, end, prev_start, prev_end = self.Analytics._period_bounds({'period': 'month'})

        self.assertEqual(start, self.first)
        self.assertEqual(end, self.today)
        self.assertEqual(prev_end, start - timedelta(days=1))
        self.assertEqual((end - start).days, (prev_end - prev_start).days)

    def test_this_month_opens_on_the_21st_not_the_1st(self):
        """Before the 21st, "this month" here must name the same window a payslip defaults to --
        the 21st of the previous calendar month, not its 1st."""
        with freeze_time('2026-09-10'):
            start, end, _before, _until = self.Analytics._period_bounds({'period': 'month'})

        self.assertEqual(start, date(2026, 8, 21))
        self.assertEqual(end, date(2026, 9, 10))

    def test_a_backwards_custom_range_is_read_the_right_way_round(self):
        start, end, _before, _until = self.Analytics._period_bounds({
            'period': 'custom', 'date_from': '2026-09-30', 'date_to': '2026-09-01'})

        self.assertEqual((start, end), (date(2026, 9, 1), date(2026, 9, 30)))

    def test_a_day_starts_at_cairo_midnight_not_utc_midnight(self):
        """A scan at 01:30 in Cairo is stored on the previous UTC date. Filtering on UTC midnight
        filed it under the wrong day, and Cairo's offset is not the same all year."""
        cairo = ZoneInfo('Africa/Cairo')

        self.assertEqual(self.Analytics._utc(date(2026, 1, 15), cairo), '2026-01-14 22:00:00')
        self.assertEqual(self.Analytics._utc(date(2026, 9, 15), cairo), '2026-09-14 21:00:00')

    # ------------------------------------------------------------------ scope

    def test_choosing_a_branch_counts_the_departments_under_it(self):
        branch = self._branch("Analytics Scoped Branch")
        till = self.env['hr.department'].create({'name': "Tills", 'parent_id': branch.id})
        self._day(self._employee("At the till", till), self.first, late_minutes=12)

        attendance = self.Analytics.get_page_data('attendance', {
            'period': 'month', 'branch_ids': [branch.id]})

        self.assertEqual(self._card(attendance, 'late')['value'], 1,
                         "a late day in a sub-department of the chosen branch was left out")

    # ------------------------------------------------------------------ the figures

    def test_the_late_card_counts_only_late_days_inside_the_window(self):
        branch = self._branch("Analytics Late Branch")
        employee = self._employee("Late Person", branch)
        self._day(employee, self.first, late_minutes=15)
        self._day(employee, self.first - timedelta(days=40), late_minutes=30)
        other = self._employee("On Time", branch)
        self._day(other, self.first, late_minutes=0)

        attendance = self.Analytics.get_page_data('attendance', {
            'period': 'month', 'branch_ids': [branch.id]})

        self.assertEqual(self._card(attendance, 'late')['value'], 1)
        self.assertEqual(self._card(attendance, 'late_minutes')['value'], 15)
        self.assertEqual(self._card(attendance, 'days')['value'], 2)

    def test_every_count_opens_exactly_the_rows_it_counted(self):
        """The domain handed to the browser is the one that was counted. If they drift, the card
        says 2 and the list it opens says something else."""
        branch = self._branch("Analytics Drill Branch")
        employee = self._employee("Drilled", branch)
        self._day(employee, self.first, late_minutes=10, state='deduction', deduction_days=0.25)
        self._day(self._employee("Reviewed", branch), self.first, state='review')

        for page in PAGES:
            payload = self.Analytics.get_page_data(
                page, {'period': 'month', 'branch_ids': [branch.id]})
            for card in payload['cards']:
                if card['unit'] != 'number':
                    continue
                with self.subTest(page=page, card=card['key']):
                    self.assertEqual(
                        self.env[card['model']].search_count(card['domain']), card['value'])

    def test_the_punches_by_status_chart_matches_the_punch_screens_own_wording(self):
        """A pair the engine made by itself, and a scan confirmed by hand, must not read the same.

        The punch screen tells them apart as "Normal Attendance" and "Converted to Attendance"; the
        chart used to read the raw state and call both of them "Processed".
        """
        branch = self._branch("Analytics Punch Branch")
        employee = self._employee("Punched", branch)
        device = self._device(branch, 'ANALYTICS_PUNCH_1')
        self.env['retail.device.enrolment'].create(
            {'device_id': device.id, 'device_user_id': 'A1', 'employee_id': employee.id})
        Punch = self.env['retail.attendance.punch']
        Punch.create({'device_id': device.id, 'device_user_id': 'A1',
                      'punch_time': '%s 06:00:00' % self.first})
        Punch.create({'device_id': device.id, 'device_user_id': 'A1',
                      'punch_time': '%s 14:00:00' % self.first})
        Punch._cron_build_attendances(employee_ids=employee.ids)

        payload = self.Analytics.get_page_data(
            'punches', {'period': 'month', 'branch_ids': [branch.id]})
        block = self._block(payload, 'states')
        series = block['series'][0]
        by_key = dict(zip(series['keys'], zip(block['labels'], series['data'])))

        self.assertIn('paired', by_key)
        self.assertEqual(by_key['paired'], ("Normal Attendance", 2))
        self.assertNotIn('processed', by_key, "the raw state is not what the chart groups by")

    def test_the_leave_page_counts_by_state_and_opens_its_own_rows(self):
        self._check_the_leave_page()

    def test_the_leave_page_on_the_first_day_of_the_month(self):
        """Past ten at night UTC on the 20th it is already the 21st in Cairo: the first day of the
        financial month is today, and the leave on the first and the leave today are one day."""
        with freeze_time('2026-10-20 22:00:00'):
            self.today = self.env['retail.dashboard']._retail_today()
            self.first = self.env.company._retail_financial_month(self.today)[0]
            self.assertEqual(self.today, date(2026, 10, 21))
            self.assertEqual(self.first, self.today)
            self._check_the_leave_page()

    def _check_the_leave_page(self):
        branch = self._branch("Analytics Leave Branch")
        employee = self._employee("Leave Analytics Person", branch)
        # Today's leave is somebody else's: on the first day of the month it falls on the same
        # day as the two leaves on the first, and one person cannot hold two leaves on one day.
        on_leave = self._employee("Leave Analytics Today", branch)
        leave_type = self.env['hr.leave.type'].create(
            {'name': "Test Leave Type", 'requires_allocation': False})
        Leave = self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True)
        Leave.create({'employee_id': employee.id, 'holiday_status_id': leave_type.id,
                      'request_date_from': self.first, 'request_date_to': self.first,
                      'state': 'confirm'})
        Leave.create({'employee_id': on_leave.id, 'holiday_status_id': leave_type.id,
                      'request_date_from': self.today, 'request_date_to': self.today,
                      'state': 'validate'})
        Leave.create({'employee_id': employee.id, 'holiday_status_id': leave_type.id,
                      'request_date_from': self.first, 'request_date_to': self.first,
                      'state': 'refuse'})

        payload = self.Analytics.get_page_data(
            'leave', {'period': 'month', 'branch_ids': [branch.id]})

        self.assertEqual(self._card(payload, 'requested')['value'], 3)
        self.assertEqual(self._card(payload, 'pending')['value'], 1)
        self.assertEqual(self._card(payload, 'approved')['value'], 1)
        self.assertEqual(self._card(payload, 'refused')['value'], 1)
        for key in ('requested', 'pending', 'approved', 'refused', 'on_leave_today'):
            with self.subTest(card=key):
                card = self._card(payload, key)
                self.assertEqual(self.env['hr.leave'].search_count(card['domain']), card['value'])

    def test_the_branch_report_total_is_the_sum_of_its_rows(self):
        """A department that is under no branch and is not Administration either -- an orphan,
        which should not exist in practice -- still gets swept into "Other departments": a Total
        the rows above it do not add up to is a table nobody trusts twice."""
        branch = self._branch("Analytics Report Branch")
        orphan = self.env['hr.department'].create({'name': "Analytics Orphan Department"})
        self._day(self._employee("Branch Late", branch), self.first, late_minutes=5)
        self._day(self._employee("Orphan Late", orphan), self.first, late_minutes=7)

        report = self._block(self.Analytics.get_page_data('overview', {'period': 'month'}),
                             'branch_report')

        for column in report['columns']:
            with self.subTest(column=column['key']):
                rows = sum(row['cells'][column['key']]['value'] for row in report['rows'])
                self.assertAlmostEqual(rows, report['totals'][column['key']]['value'], places=2)
        row = next(row for row in report['rows'] if row['id'] == branch.id)
        self.assertEqual(row['cells']['late']['value'], 1)
        self.assertEqual(row['cells']['late_minutes']['value'], 5)

    def test_draft_and_refused_salary_deductions_are_not_counted(self):
        branch = self._branch("Analytics Charge Branch")
        employee = self._employee("Charged", branch)
        Charge = self.env['retail.salary.charge']
        values = {'employee_id': employee.id, 'charge_type': 'deduction',
                  'reason_type': 'penalty', 'reason': "Test", 'date': self.first}
        Charge.create(dict(values, amount=100.0))
        Charge.create(dict(values, amount=40.0)).write({'state': 'refused'})
        Charge.create(dict(values, amount=25.0)).write({'state': 'approved'})

        overview = self.Analytics.get_page_data('overview', {
            'period': 'month', 'branch_ids': [branch.id]})

        self.assertEqual(self._card(overview, 'deductions')['value'], 25.0)

    def test_a_card_with_no_previous_figure_shows_no_percentage(self):
        """Nothing to something is a first reading, not a rise of a hundred percent."""
        branch = self._branch("Analytics Fresh Branch")
        self._day(self._employee("Fresh", branch), self.first, late_minutes=10)

        # Attendance days, which no rule decides: a ruled figure set against a period from before
        # its rule says "no comparison yet" instead, whatever the data.
        card = self._card(self.Analytics.get_page_data('attendance', {
            'period': 'month', 'branch_ids': [branch.id]}), 'days')

        self.assertEqual(card['previous'], 0)
        self.assertIsNone(card['delta'])

    def test_the_daily_trend_adds_up_to_the_card_beside_it(self):
        branch = self._branch("Analytics Trend Branch")
        employee = self._employee("Trend", branch)
        self._day(employee, self.first, late_minutes=3)
        if self.today > self.first:
            self._day(employee, self.today, late_minutes=4)

        overview = self.Analytics.get_page_data('overview', {
            'period': 'month', 'branch_ids': [branch.id]})
        late_series = self._block(overview, 'trend')['series'][1]

        self.assertEqual(sum(late_series['data']), self._card(overview, 'late')['value'])

    # ------------------------------------------------------------------ who is looking

    def test_every_supervising_role_opens_every_page(self):
        """Team leaders may not read terminals, shift types, overtime or rosters. A page that reads
        them unconditionally fails for the people it was built for, which is what the first version
        of the main dashboard did."""
        branch = self._branch("Analytics Managed Branch")
        manager = self._employee("Analytics Boss", branch)
        branch.manager_id = manager
        for group in ('ar_hr.group_team_leader',
                      'ar_hr.group_ceo', 'ar_hr.group_operations_manager',
                      'ar_hr.group_finance_manager', 'hr.group_hr_user'):
            user = new_test_user(self.env, login='rc_analytics_%s' % group.split('.')[1],
                                 groups='base.group_user,%s' % group)
            for page in PAGES:
                with self.subTest(group=group, page=page):
                    self.Analytics.with_user(user).get_page_data(page, {'period': 'quarter'})

    def test_a_branch_manager_sees_overtime_hours_but_never_its_pay(self):
        """House rule 10: the overtime amount is the wage over again. With the amount kept to the
        pay readers -- as ar_attendance gates it -- a branch manager's pages must neither show it
        nor fail on it; the hours stay."""
        branch = self._branch("Analytics Overtime Branch")
        user = new_test_user(self.env, login='rc_analytics_ot_manager',
                             groups='base.group_user,ar_hr.group_team_leader')
        branch.manager_id = self._employee("Analytics Overtime Boss", branch)
        branch.manager_id.user_id = user
        field = self.env['hr.attendance']._fields['retail_overtime_amount']
        with patch.object(field, 'groups', 'hr.group_hr_user'):
            Analytics = self.Analytics.with_user(user)
            overtime = Analytics.get_page_data('overtime', {'period': 'month'})
            overview = Analytics.get_page_data('overview', {'period': 'month'})
            leader = new_test_user(self.env, login='rc_analytics_ot_leader',
                                   groups='base.group_user,ar_hr.group_team_leader')
            for page in PAGES:
                with self.subTest(page=page):
                    self.Analytics.with_user(leader).get_page_data(page, {'period': 'quarter'})
            admin_overtime = self.Analytics.get_page_data('overtime', {'period': 'month'})

        def money(payload):
            return [item['key'] for item in payload['cards'] + payload['blocks']
                    if item.get('unit') == 'money' and item.get('model') == 'hr.attendance'] + [
                column['key'] for block in payload['blocks'] if block['kind'] == 'table'
                for column in block['columns'] if column['unit'] == 'money'
                and column['model'] == 'hr.attendance']

        self.assertIn('approved_hours', {card['key'] for card in overtime['cards']})
        self.assertEqual(money(overtime), [])
        self.assertEqual(money(overview), [])
        self.assertIn('approved_amount', {card['key'] for card in admin_overtime['cards']})

    def test_a_page_the_viewer_may_not_read_comes_back_empty_rather_than_raising(self):
        """No access to attendance days means no attendance figures -- not an error, and not a
        zero that reads as a perfect month."""
        user = new_test_user(self.env, login='rc_analytics_plain', groups='base.group_user')

        attendance = self.Analytics.with_user(user).get_page_data('attendance', {})
        overview = self.Analytics.with_user(user).get_page_data('overview', {})
        pages = self.Analytics.with_user(user).get_filter_options()['pages']

        self.assertEqual(attendance['cards'], [])
        self.assertNotIn('late', {card['key'] for card in overview['cards']})
        self.assertNotIn('attendance', pages)
        self.assertIn('overview', pages)

    def test_an_arbitrary_top_level_department_is_not_offered_as_a_branch(self):
        branch = self._branch("Analytics Chip Branch")
        location = self.env['hr.work.location'].create({
            'name': "Analytics Not A Branch Location",
            'address_id': self.env.company.partner_id.id,
        })
        stray = self.env['hr.department'].create({
            'name': "Analytics Not A Branch Chip", 'work_location_id': location.id})

        chips = {chip['id'] for chip in self.Analytics.get_filter_options()['branches']}

        self.assertIn(branch.id, chips)
        self.assertNotIn(stray.id, chips)

    def test_administration_is_offered_as_a_branch_and_sorts_first(self):
        """The owner's own call: shown exactly like a branch, ahead of every
        numbered one, with the same figures (present, absent, late...) as any other.

        Administration is real, shared production-like data here, not a branch this test builds
        itself, so the card is checked by opening its own rows rather than by a fixed value.
        """
        branch = self._branch("Analytics Sort Order Branch")
        head_office = self.env.ref('hr.dep_administration')
        office_person = self._employee("Analytics Office Person", head_office)
        day = self._day(office_person, self.first, late_minutes=5)

        chips = [chip['id'] for chip in self.Analytics.get_filter_options()['branches']]
        overview = self.Analytics.get_page_data(
            'overview', {'period': 'month', 'branch_ids': [head_office.id]})
        late_card = self._card(overview, 'late')

        self.assertIn(head_office.id, chips)
        self.assertEqual(chips[0], head_office.id, "Administration should be first in the list")
        self.assertLess(chips.index(head_office.id), chips.index(branch.id))
        self.assertIn(day.id, self.env['retail.attendance.day'].search(late_card['domain']).ids,
                     "Administration should get the same cards as any branch")

    def test_the_menu_is_limited_to_supervising_roles(self):
        menu = self.env.ref('retail_attendance_analytics.menu_analytics_overview')

        self.assertNotIn(self.env.ref('base.group_user'), menu.group_ids)
        self.assertIn(self.env.ref('ar_hr.group_operations_manager'), menu.group_ids)
        # A branch reads the commitment page only.
        self.assertNotIn(self.env.ref('ar_hr.group_team_leader'), menu.group_ids)

    def test_a_branch_reads_the_commitment_page_and_nothing_else_here(self):
        """Asserted as a menu a real user sees, not as a groups
        list: on an upgraded database the groups only ever grow unless taken off by name."""
        root = self.env.ref('retail_attendance_analytics.menu_analytics_root')
        pages = self.env['ir.ui.menu'].search([('parent_id', '=', root.id)])
        commitment = self.env.ref('retail_attendance_analytics.menu_analytics_commitment')
        user = new_test_user(self.env, login='rc_an_leader',
                             groups='base.group_user,ar_hr.group_team_leader')
        visible = set(self.env['ir.ui.menu'].with_user(user)._visible_menu_ids())
        self.assertEqual(pages.filtered(lambda menu: menu.id in visible), commitment)

    def test_it_is_an_application_of_its_own(self):
        """Inside the dashboard's application (owner) -- one app for figures --
        and still hidden from employees who have no page in it."""
        root = self.env.ref('retail_attendance_analytics.menu_analytics_root')
        pages = self.env['ir.ui.menu'].search([('parent_id', '=', root.id)])

        self.assertEqual(root.parent_id,
                         self.env.ref('retail_dashboard.menu_retail_dashboard_root'))
        self.assertFalse(root.action, "an action on the root would show the icon to everybody")
        self.assertEqual(len(pages), 9)
        self.assertTrue(all(page.group_ids for page in pages))

        employee = new_test_user(self.env, login='rc_analytics_menu_employee',
                                 groups='base.group_user')
        officer = new_test_user(self.env, login='rc_analytics_menu_officer',
                                groups='base.group_user,hr.group_hr_user')
        visible = lambda user: root.id in self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
        self.assertFalse(visible(employee))
        self.assertTrue(visible(officer))
