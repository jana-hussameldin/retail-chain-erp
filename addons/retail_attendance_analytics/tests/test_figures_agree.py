"""The analytics pages against the board and the brief: senior management's
days, roster coverage and turnover, counted from rows built here in 2024 and scoped to branches
made for the purpose, so nothing a real database holds moves a figure."""
from datetime import date, datetime, timedelta

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged

WINDOW = {'period': 'custom', 'date_from': '2024-03-01', 'date_to': '2024-03-31'}


@tagged('post_install', '-at_install')
class TestAnalyticsAgree(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Analytics = self.env['retail.attendance.analytics']
        self.Dashboard = self.env['retail.dashboard']
        self.Day = self.env['retail.attendance.day']
        self.branch = self._branch("Agree Branch")

    def _branch(self, name):
        location = self.env['hr.work.location'].create(
            {'name': name, 'address_id': self.env.company.partner_id.id})
        return self.env['hr.department'].create({
            'name': name, 'parent_id': self.env.ref('ar_hr.branches_department').id,
            'work_location_id': location.id})

    def _employee(self, name, **values):
        return self.env['hr.employee'].create(
            {'name': name, 'department_id': self.branch.id, **values})

    def _filters(self, **values):
        return dict(WINDOW, branch_ids=[self.branch.id], **values)

    def _page(self, page, filters=None):
        return self.Analytics.get_page_data(page, filters or self._filters())

    def _card(self, payload, key):
        return next(card for card in payload['cards'] if card['key'] == key)

    def _block(self, payload, key):
        return next(block for block in payload['blocks'] if block['key'] == key)

    def test_senior_management_days_are_left_out_as_on_the_board(self):
        staff = self._employee("Agree Staff")
        executive = self._employee("Agree Executive")
        executive.sudo().write({'retail_is_executive': True})
        for offset in range(12):
            day = date(2024, 3, 1) + timedelta(days=offset)
            for person in (staff, executive):
                self.Day.create({'employee_id': person.id, 'date': day, 'state': 'warning',
                                 'late_minutes': 20, 'late_arrival': True})

        overview = self._page('overview')
        self.assertEqual(self._card(overview, 'late')['value'], 12)
        report = self._block(overview, 'branch_report')
        row = next(row for row in report['rows'] if row['id'] == self.branch.id)
        self.assertEqual(row['cells']['late']['value'], 12)
        self.assertEqual(self._card(self._page('attendance'), 'late')['value'], 12)

        filters = self._filters()
        figures = self.Analytics._commitment(filters, self.Analytics._window(filters))
        self.assertEqual([person['employee'] for person in figures['people']], [staff])
        self.assertEqual(figures['counted']['value'], 12)

    def test_senior_management_punches_and_overtime_are_left_out_too(self):
        staff = self._employee("Agree Punching Staff")
        executive = self._employee("Agree Punching Executive")
        executive.sudo().write({'retail_is_executive': True})
        device = self.env['retail.biometric.device'].create({
            'name': "Agree Terminal", 'serial_number': 'SNAGREE0001',
            'department_id': self.branch.id})
        Punch = self.env['retail.attendance.punch'].sudo()
        for person in (staff, executive):
            punch = Punch.create({'device_id': device.id, 'device_user_id': 'agree-%s' % person.id,
                                  'punch_time': '2024-03-05 07:00:00'})
            punch.write({'employee_id': person.id, 'state': 'review'})
        # Nobody matched to it yet: still a punch of this branch's terminal.
        Punch.create({'device_id': device.id, 'device_user_id': 'agree-nobody',
                      'punch_time': '2024-03-05 08:00:00'})
        Attendance = self.env['hr.attendance'].sudo()
        for person in (staff, executive):
            Attendance.create({'employee_id': person.id,
                               'check_in': '2024-03-06 06:00:00',
                               'check_out': '2024-03-06 16:00:00'}).write(
                {'retail_overtime_state': 'refused'})

        overview = self._page('overview')
        self.assertEqual(self._card(overview, 'punches')['value'], 2)
        report = self._block(overview, 'branch_report')
        row = next(row for row in report['rows'] if row['id'] == self.branch.id)
        self.assertEqual(row['cells']['punches']['value'], 2)
        self.assertEqual(self._card(self._page('punches'), 'total')['value'], 2)
        self.assertEqual(self._card(self._page('overtime'), 'refused')['value'], 1)

    def _report_cell(self, payload, key):
        report = self._block(payload, 'branch_report')
        row = next(row for row in report['rows'] if row['id'] == self.branch.id)
        return row['cells'][key]['value']

    def test_senior_management_and_leavers_deductions_are_left_out_as_on_the_board(self):
        """the analytics deduction figures counted the executives' and the
        leavers' charges, which the board's "Recorded deductions" leaves to the final settlement."""
        staff = self._employee("Agree Charged Staff")
        executive = self._employee("Agree Charged Executive")
        executive.sudo().write({'retail_is_executive': True})
        gone = self._employee("Agree Charged Leaver")
        Charge = self.env['retail.salary.charge']
        for person, amount in ((staff, 100.0), (executive, 2000.0), (gone, 2000.0)):
            Charge.create({'employee_id': person.id, 'charge_type': 'deduction',
                           'reason_type': 'cashier_shortage', 'reason': "Agree.",
                           'amount': amount, 'date': date(2024, 3, 10), 'state': 'approved'})
        gone.with_context(no_wizard=True).action_archive()

        overview = self._page('overview')
        self.assertEqual(self._card(overview, 'deductions')['value'], 100.0)
        self.assertEqual(self._report_cell(overview, 'charges'), 100.0)
        by_reason = self._block(self._page('attendance'), 'charges_by_reason')
        self.assertEqual(sum(by_reason['series'][0]['data']), 100.0)

        board = self.env['retail.dashboard'].fetch_overview(self._filters())
        recorded = next(card for card in board['cards'] if card['key'] == 'deductions')
        self.assertEqual(recorded['value'], self._card(overview, 'deductions')['value'])

    def test_overtime_is_counted_by_the_shift_day_on_every_figure(self):
        """the Overtime page and the branch report went by the arrival's date
        while the overview card and the payslip go by the shift's own day."""
        Attendance = self.env['hr.attendance'].sudo()

        def overtime(check_in_utc, shift_day, amount):
            person = self._employee("Agree Overtime %s" % amount)
            moment = datetime.fromisoformat(check_in_utc)
            Attendance.create({'employee_id': person.id, 'check_in': moment,
                               'check_out': moment + timedelta(hours=8)}).write({
                'retail_overtime_state': 'approved', 'retail_overtime_hours': 2.0,
                'retail_overtime_amount': amount, 'retail_shift_day': shift_day})

        # The night of the 31st, checked in at 00:30 Cairo on 1 April: March's, as on the payslip.
        overtime('2024-03-31 22:30:00', date(2024, 3, 31), 100.0)
        # Early for a 00:00 shift on 1 April, at 23:50 Cairo on 31 March: April's.
        overtime('2024-03-31 21:50:00', date(2024, 4, 1), 40.0)

        overview = self._page('overview')
        self.assertEqual(self._card(overview, 'overtime')['value'], 100.0)
        self.assertEqual(self._report_cell(overview, 'overtime'), 100.0)
        page = self._page('overtime')
        self.assertEqual(self._card(page, 'approved_amount')['value'], 100.0)
        self.assertEqual(self._card(page, 'approved_hours')['value'], 2.0)
        approved = self._block(page, 'trend')['series'][0]
        self.assertEqual(approved['data'][-1], 100.0, "the night of the 31st is the 31st's bar")
        self.assertEqual(sum(approved['data']), 100.0)
        self.assertEqual(Attendance.search_count(approved['domains'][-1]), 1)

    def test_roster_coverage_counts_the_same_people_as_its_headcount(self):
        rostered = self._employee("Agree Rostered")
        self._employee("Agree Not Rostered")
        gone = self._employee("Agree Gone")
        shift = self.env['retail.shift.type'].create({
            'name': 'Agree shift', 'code': 'AGREE_%s' % rostered.id, 'shift_family': 'morning',
            'hour_from': 8.0, 'hour_to': 16.0, 'effective_date': '2024-01-01'})
        for person in (rostered, gone):
            self.env['retail.shift.roster'].create(
                {'employee_id': person.id, 'date': date(2024, 3, 4), 'shift_type_id': shift.id})
        gone.with_context(no_wizard=True).action_archive()

        shifts = self._page('shifts')
        self.assertEqual(self._card(shifts, 'rostered')['value'], 1)
        self.assertEqual(self._card(shifts, 'coverage')['value'], 50.0)

    @freeze_time('2026-10-06')
    def test_turnover_is_the_boards_figure(self):
        for n in range(8):
            self._employee("Agree Stays %s" % n, hire_date=date(2025, 1, 1))
        # Left last month and not archived yet: a leaver on both screens.
        self._employee("Agree Not Archived", hire_date=date(2025, 1, 1),
                       departure_date=date(2026, 9, 10))
        # Exactly ninety days: early on neither screen.
        hired = date(2026, 5, 23)
        archived = self._employee("Agree Ninety Days", hire_date=hired,
                                  departure_date=hired + timedelta(days=90))
        archived.with_context(no_wizard=True).action_archive()

        filters = {'period': 'previous_month', 'branch_ids': [self.branch.id]}
        start, end, prev_start, prev_end = self.Dashboard._period_bounds(filters)
        board = {card['key']: card['value'] for card in self.Dashboard._turnover(
            filters, start, end, prev_start, prev_end)['cards']}
        people = {card['key']: card for card in self._page('people', filters)['cards']}

        self.assertEqual(people['departures']['value'], 2)
        self.assertEqual(people['departures']['value'], board['left_period'])
        self.assertEqual(people['turnover']['value'], board['turnover_period'])
        self.assertEqual(people['left_early']['value'], 0)
        self.assertEqual(self.env['hr.employee'].search_count(people['departures']['domain']), 2)
