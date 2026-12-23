"""Each headline figure, worked out a second way, against rows built for the purpose.

The page adds things up through the ORM and hands the browser a domain. This file asks the same
question of the tables directly, in SQL that shares no code with the page, and expects the same
number. Where the database holds nothing that could move a figure (deductions and approved overtime
were zero in every branch and period on production), a known amount is written, the page is read
again, and the difference has to be exactly what was written -- and the states a figure is meant to
leave out have to move it by nothing at all.

A branch and people made here, and every query limited to them: this also runs against a copy of
production, and a real branch's rows would otherwise be added to the totals asserted.
"""
from datetime import datetime, timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged

WINDOW = {'period': 'custom', 'date_from': '2026-08-01', 'date_to': '2026-08-31'}


@tagged('post_install', '-at_install')
class TestAnalyticsReconciliation(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Analytics = self.env['retail.attendance.analytics']
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._branch("Reconcile Branch", root)
        self.section = self.env['hr.department'].create(
            {'name': "Reconcile Tills", 'parent_id': self.branch.id})
        self.elsewhere = self._branch("Reconcile Elsewhere", root)
        self.alice = self._employee("Reconcile Alice", self.section)
        self.bob = self._employee("Reconcile Bob", self.branch)
        self.stranger = self._employee("Reconcile Stranger", self.elsewhere)
        self.filters = dict(WINDOW, branch_ids=[self.branch.id])

    # ------------------------------------------------------------------ fixtures

    def _branch(self, name, root):
        location = self.env['hr.work.location'].create(
            {'name': name, 'address_id': self.env.company.partner_id.id})
        return self.env['hr.department'].create(
            {'name': name, 'parent_id': root.id, 'work_location_id': location.id})

    def _employee(self, name, department):
        return self.env['hr.employee'].create({'name': name, 'department_id': department.id})

    def _day(self, employee, day, **values):
        # Every count reads late_arrival, which only the day judgment sets; a row created here
        # skips the judgment, so it is derived the way the backfill derives it for old days.
        values.setdefault('late_arrival', values.get('late_minutes', 0)
                          > values.get('grace_minutes_applied', 0))
        return self.env['retail.attendance.day'].create(
            {'employee_id': employee.id, 'date': day, **values})

    def _charge(self, employee, amount, state='approved', kind='deduction', day='2026-08-10'):
        return self.env['retail.salary.charge'].create({
            'employee_id': employee.id, 'charge_type': kind, 'amount': amount, 'date': day,
            'reason_type': 'advance' if kind == 'advance' else 'cashier_shortage',
            'reason': "Reconciliation.", 'state': state})

    def _overtime(self, employee, check_in_utc, amount, state='approved'):
        """One attendance record carrying overtime, at a UTC moment: the boundary cases below sit
        either side of Cairo midnight, which is not UTC midnight."""
        moment = datetime.fromisoformat(check_in_utc)
        attendance = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': moment,
            'check_out': moment + timedelta(minutes=30)})
        attendance.write({'retail_overtime_state': state, 'retail_overtime_amount': amount})
        return attendance

    def _figures(self, page='overview', filters=None):
        payload = self.Analytics.get_page_data(page, filters or self.filters)
        return {card['key']: card['value'] for card in payload['cards']}

    def _sql(self, query, *params):
        self.env.flush_all()
        self.env.cr.execute(query, params)
        row = self.env.cr.fetchone()
        return row[0] if row and row[0] is not None else 0

    def _branch_ids(self):
        return tuple((self.branch | self.section).ids)

    # ------------------------------------------------------------------ attendance days

    def _build_days(self):
        d = self._day
        d(self.alice, '2026-08-03', late_minutes=10, state='deduction', deduction_days=0.25)
        d(self.bob, '2026-08-04', late_minutes=25, state='warning')
        d(self.alice, '2026-08-05', state='absent')
        d(self.bob, '2026-08-06', state='review')
        d(self.bob, '2026-08-07', state='review')
        d(self.alice, '2026-08-08')
        d(self.bob, '2026-08-09')
        d(self.alice, '2026-08-10')
        # Outside the window, and in another branch: neither may count.
        d(self.alice, '2026-07-20', late_minutes=99, state='absent')
        d(self.alice, '2026-09-02', late_minutes=99, state='review')
        d(self.stranger, '2026-08-03', late_minutes=99, state='absent')

    def test_late_absent_review_and_day_counts_match_the_tables(self):
        self._build_days()
        overview, attendance = self._figures(), self._figures('attendance')
        depts = self._branch_ids()
        in_window = "department_id in %s and date between '2026-08-01' and '2026-08-31'"

        self.assertEqual(overview['late'], self._sql(
            "select count(*) from retail_attendance_day where " + in_window +
            " and late_arrival", depts))
        self.assertEqual(overview['absent'], self._sql(
            "select count(*) from retail_attendance_day where " + in_window +
            " and state = 'absent'", depts))
        self.assertEqual(overview['review'], self._sql(
            "select count(*) from retail_attendance_day where " + in_window +
            " and state = 'review'", depts))
        self.assertEqual(attendance['days'], self._sql(
            "select count(*) from retail_attendance_day where " + in_window, depts))
        self.assertEqual(attendance['late_minutes'], self._sql(
            "select sum(late_minutes) from retail_attendance_day where " + in_window +
            " and late_arrival", depts))
        # And against what was built, so that two wrong answers cannot agree with each other.
        self.assertEqual((overview['late'], overview['absent'], overview['review']), (2, 1, 2))
        self.assertEqual((attendance['days'], attendance['late_minutes']), (8, 35))

    def _scan_today(self, employee, device, number):
        self.env['retail.device.enrolment'].create({
            'device_id': device.id, 'device_user_id': number, 'employee_id': employee.id})
        self.env['retail.attendance.punch'].create({
            'device_id': device.id, 'device_user_id': number,
            'punch_time': fields.Datetime.now()})

    def test_checked_in_today_counts_people_who_scanned_and_no_others(self):
        """From the scans, so it does not wait for a paired check-out or for a roster."""
        device = self.env['retail.biometric.device'].create({
            'name': "Reconcile Terminal", 'serial_number': 'RECON0001',
            'department_id': self.branch.id})
        self._scan_today(self.alice, device, 'R1')
        self._scan_today(self.stranger, device, 'R2')

        shown = self._figures(filters={'period': 'today', 'branch_ids': [self.branch.id]})

        self.assertEqual(shown['present_today'], self._sql(
            "select count(distinct p.employee_id) from retail_attendance_punch p "
            "join hr_employee e on e.id = p.employee_id "
            "join hr_version v on v.id = e.current_version_id "
            "where v.department_id in %s and p.state != 'error' and "
            "(p.punch_time at time zone 'UTC' at time zone 'Africa/Cairo')::date = "
            "(now() at time zone 'Africa/Cairo')::date", self._branch_ids()))
        self.assertEqual(shown['present_today'], 1)

    def test_the_five_today_cards_are_a_partition_of_the_active_people_and_open_their_rows(self):
        payload = self.Analytics.get_page_data(
            'overview', {'period': 'today', 'branch_ids': [self.branch.id]})
        cards = {card['key']: card for card in payload['cards']}
        keys = ('present_today', 'not_in_today', 'absent_today', 'later_today', 'leave_today',
                'unknown_today')

        for key in keys + ('late_today',):
            with self.subTest(card=key):
                card = cards[key]
                expected = 'hr.employee' if key == 'unknown_today' else 'retail.attendance.today'
                self.assertEqual(card['model'], expected)
                self.assertEqual(
                    self.env[card['model']].search_count(card['domain']), card['value'])
        # Nobody is rostered here, so nobody can be late; "arrived late" is a part of "in".
        self.assertEqual(sum(cards[key]['value'] for key in keys), 2,
                         "alice and bob, once each: every active person is in exactly one list")

    # ------------------------------------------------------------------ salary deductions

    def test_an_approved_deduction_moves_the_figure_by_exactly_its_amount(self):
        before = self._figures()['deductions']

        self._charge(self.alice, 400.0)

        self.assertAlmostEqual(self._figures()['deductions'] - before, 400.0)

    def test_the_states_and_kinds_that_are_not_deductions_move_it_by_nothing(self):
        """A draft or refused charge is not money anybody agreed to take, and an advance is repaid
        rather than deducted -- so none of them belongs in "salary deductions"."""
        self._charge(self.alice, 400.0)
        settled = self._figures()['deductions']

        self._charge(self.alice, 999.0, state='draft')
        self._charge(self.alice, 999.0, state='refused')
        self._charge(self.alice, 777.0, kind='advance')
        self._charge(self.alice, 555.0, day='2026-09-01')
        self._charge(self.alice, 555.0, day='2026-07-31')
        self._charge(self.stranger, 333.0)

        self.assertAlmostEqual(self._figures()['deductions'], settled)

    def test_the_deduction_figure_matches_the_tables_and_counts_posted_charges_too(self):
        self._charge(self.alice, 400.0)
        self._charge(self.bob, 100.0, state='posted')
        self._charge(self.bob, 999.0, state='draft')

        expected = self._sql(
            "select sum(amount) from retail_salary_charge where department_id in %s "
            "and date between '2026-08-01' and '2026-08-31' and charge_type = 'deduction' "
            "and state not in ('draft', 'refused')", self._branch_ids())

        self.assertAlmostEqual(self._figures()['deductions'], float(expected))
        self.assertAlmostEqual(float(expected), 500.0)

    def test_the_deduction_card_opens_the_records_that_add_up_to_it(self):
        """The card opens the rows it counted. Their sum is the figure, checked here through the
        ORM as a third, independent route."""
        self._charge(self.alice, 400.0)
        self._charge(self.bob, 100.0, state='posted')
        payload = self.Analytics.get_page_data('overview', self.filters)
        card = next(c for c in payload['cards'] if c['key'] == 'deductions')

        opened = self.env[card['model']].search(card['domain'])

        self.assertAlmostEqual(sum(opened.mapped('amount')), card['value'])
        self.assertEqual(len(opened), 2)

    # ------------------------------------------------------------------ approved overtime

    def _overtime_sql(self):
        return float(self._sql(
            "select sum(a.retail_overtime_amount) from hr_attendance a "
            "join hr_employee e on e.id = a.employee_id "
            "join hr_version v on v.id = e.current_version_id "
            "where v.department_id in %s and a.retail_overtime_state = 'approved' "
            "and a.check_in >= ('2026-08-01'::timestamp at time zone 'Africa/Cairo') at time zone 'UTC' "
            "and a.check_in < ('2026-09-01'::timestamp at time zone 'Africa/Cairo') at time zone 'UTC'",
            self._branch_ids()))

    def test_approved_overtime_moves_the_figure_by_exactly_its_amount(self):
        before = self._figures()['overtime']

        self._overtime(self.alice, '2026-08-05 10:00:00', 250.0)

        self.assertAlmostEqual(self._figures()['overtime'] - before, 250.0)

    def test_overtime_that_is_not_approved_moves_it_by_nothing(self):
        self._overtime(self.alice, '2026-08-05 10:00:00', 250.0)
        settled = self._figures()['overtime']

        for hour, state in ((11, 'draft'), (12, 'proposed'), (13, 'refused')):
            self._overtime(self.alice, '2026-08-06 %02d:00:00' % hour, 900.0, state=state)
        self._overtime(self.alice, '2026-09-10 10:00:00', 400.0)          # after the window
        self._overtime(self.alice, '2026-07-10 10:00:00', 400.0)          # before it
        self._overtime(self.stranger, '2026-08-07 10:00:00', 300.0)       # another branch

        self.assertAlmostEqual(self._figures()['overtime'], settled)

    def test_the_overtime_window_starts_and_ends_at_cairo_midnight_not_utc(self):
        """August 1st in Cairo begins at 21:00 UTC on July 31st (Egypt is on summer time), so a
        scan at 22:30 UTC on the 31st is on the 1st -- and one at 21:30 UTC on August 31st is
        already September. Filtering on UTC dates would file both under the wrong month."""
        self._overtime(self.alice, '2026-07-31 22:30:00', 60.0)    # 01:30 on Aug 1: in
        self._overtime(self.alice, '2026-08-31 20:30:00', 40.0)    # 23:30 on Aug 31: in
        self._overtime(self.alice, '2026-08-31 21:30:00', 70.0)    # 00:30 on Sep 1: out
        self._overtime(self.alice, '2026-07-31 20:30:00', 80.0)    # 23:30 on Jul 31: out

        self.assertAlmostEqual(self._figures()['overtime'], 100.0)
        self.assertAlmostEqual(self._figures()['overtime'], self._overtime_sql())

    def test_the_overtime_figure_matches_the_tables(self):
        self._overtime(self.alice, '2026-08-05 10:00:00', 250.0)
        self._overtime(self.bob, '2026-08-06 10:00:00', 100.0)
        self._overtime(self.bob, '2026-08-06 12:00:00', 900.0, state='proposed')

        self.assertAlmostEqual(self._figures()['overtime'], self._overtime_sql())
        self.assertAlmostEqual(self._figures()['overtime'], 350.0)

    # ------------------------------------------------------------------ nothing leaks across branches

    def test_another_branchs_rows_never_reach_this_branchs_figures(self):
        self._day(self.stranger, '2026-08-03', late_minutes=50, state='absent')
        self._charge(self.stranger, 500.0)
        self._overtime(self.stranger, '2026-08-05 10:00:00', 500.0)

        figures = self._figures()

        self.assertEqual((figures['late'], figures['absent'], figures['review']), (0, 0, 0))
        self.assertEqual((figures['deductions'], figures['overtime']), (0, 0))
