"""The month at a glance: a square per day coloured by its verdict, and the
share kept over the days that were expected and judged -- a day in review held against nobody."""
from datetime import date

from odoo import fields
from odoo.service.model import call_kw
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestMonthMap(RetailAttendanceCase):

    def test_the_map_colours_each_day_and_counts_what_was_kept(self):
        root = self.env.ref('ar_hr.branches_department')
        branch = self._department("Map Branch", parent_id=root.id)
        employee = self._employee("Map Person", department_id=branch.id)
        Day = self.env['retail.attendance.day'].sudo()
        for day, state in ((date(2026, 1, 21), 'ok'), (date(2026, 1, 22), 'warning'),
                           (date(2026, 1, 23), 'absent'), (date(2026, 1, 24), 'ok'),
                           (date(2026, 1, 25), 'review'), (date(2026, 1, 26), 'rest')):
            record = Day.create({'employee_id': employee.id, 'date': day})
            # The verdict is the engine's to write; set straight here to fix the scenario.
            self.env.cr.execute("UPDATE retail_attendance_day SET state = %s WHERE id = %s",
                                (state, record.id))
        Day.invalidate_model(['state'])
        board = self.env['retail.attendance.month.map'].retail_month_map(
            branch.id, '2026-02-01')
        self.assertEqual((board['date_from'], board['date_to']), ('2026-01-21', '2026-02-20'))
        row = next(row for row in board['rows'] if row['id'] == employee.id)
        self.assertEqual([cell['tone'] for cell in row['cells'][:7]],
                         ['present', 'late', 'absent', 'present', 'review', 'rest', 'none'])
        self.assertEqual(row['kept'], 50, "two kept of the four judged and expected")
        self.assertEqual(board['department_id'], branch.id)
        self.assertEqual((row['present'], row['late'], row['absent']), (2, 1, 1))
        card = next(b for b in board['branches'] if b['id'] == branch.id)
        self.assertEqual((card['kept'], card['absent'], card['people']), (50, 1, 1))
        self.assertEqual(board['days'][2]['absent'], 1, 'the 23rd counts its one absence')

    def test_the_card_counts_the_month_as_the_close_does(self):
        """the card's figures must agree with the month close -- absences as
        days judged absent, lateness as the counted minutes, not the raw ones before grace."""
        employee = self._employee("Card Month Person")
        date_from, _date_to = self.env['res.company']._retail_financial_month()
        Day = self.env['retail.attendance.day'].sudo()
        for offset, state, raw, counted in ((0, 'absent', 0, 0), (1, 'warning', 9, 0),
                                            (2, 'deduction', 25, 25)):
            record = Day.create({'employee_id': employee.id,
                                 'date': fields.Date.add(date_from, days=offset)})
            self.env.cr.execute(
                "UPDATE retail_attendance_day SET state = %s, late_minutes = %s, "
                "excess_minutes = %s WHERE id = %s", (state, raw, counted, record.id))
        Day.invalidate_model()
        employee.invalidate_recordset()
        self.assertEqual(employee.retail_month_absent_days, 1)
        self.assertEqual(employee.retail_month_late_minutes, 25,
                         "nine minutes inside the grace period count for nothing")

    def test_a_step_back_from_the_screen_opens_the_month_before(self):
        """the step back did nothing. The screen sends the branch and the anchor
        as plain values, the way call_kw passes them; the date must reach `anchor`."""
        Map = self.env['retail.attendance.month.map']
        shown = call_kw(Map, 'retail_month_map', [False, '2026-10-20'], {})
        self.assertEqual((shown['date_from'], shown['date_to']), ('2026-09-21', '2026-10-20'))
        shown = call_kw(Map, 'retail_month_map', [False, '2026-10-21'], {})
        self.assertEqual((shown['date_from'], shown['date_to']), ('2026-10-21', '2026-11-20'))


@tagged('post_install', '-at_install')
class TestMonthMapMotammem(RetailAttendanceCase):
    """«المتمم» on the card and the map: its own figure and its own square."""

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Motammem Map Branch", parent_id=root.id)
        self.Day = self.env['retail.attendance.day'].sudo()
        self.date_from, _date_to = self.env['res.company']._retail_financial_month()

    def _person(self, name):
        """A person with a late day, an early-leave day and a short day with no shift."""
        employee = self._employee(name, department_id=self.branch.id)
        for offset, values in (
                (0, {'state': 'deduction', 'late_minutes': 25, 'excess_minutes': 25,
                     'late_arrival': True, 'motammem_minutes': 10}),
                (1, {'state': 'ok', 'early_leave_minutes': 40, 'motammem_minutes': 40}),
                (2, {'state': 'ok', 'shift_source': 'unset', 'motammem_minutes': 90}),
                (3, {'state': 'ok'}),
                (4, {'state': 'ok', 'late_minutes': 30, 'late_arrival': True,
                     'late_forgiven': True})):
            self.Day.create({'employee_id': employee.id,
                             'date': fields.Date.add(self.date_from, days=offset), **values})
        return employee

    def _queries(self, run):
        self.env.flush_all()
        self.env.invalidate_all()
        before = self.env.cr.sql_log_count
        run()
        return self.env.cr.sql_log_count - before

    def test_the_card_shows_motammem_beside_the_late_minutes(self):
        employee = self._person("Card Motammem")
        employee.invalidate_recordset()
        self.assertEqual(employee.retail_month_late_minutes, 25)
        self.assertEqual(employee.retail_month_motammem_minutes, 140)

    def test_the_card_reads_any_number_of_people_in_the_same_queries(self):
        people = self._person("Card One")
        read = lambda: people.read(['retail_month_late_minutes',
                                    'retail_month_motammem_minutes'])
        one = self._queries(read)
        for n in range(4):
            people |= self._person("Card More %s" % n)
        self.assertEqual(self._queries(read), one)

    def test_the_map_marks_an_early_leave_and_a_short_day_with_no_shift(self):
        employee = self._person("Map Motammem")
        board = self.env['retail.attendance.month.map'].retail_month_map(
            self.branch.id, fields.Date.to_string(self.date_from))
        row = next(row for row in board['rows'] if row['id'] == employee.id)
        cells = row['cells'][:5]
        self.assertEqual([cell['tone'] for cell in cells],
                         ['late', 'motammem', 'motammem', 'present', 'late'],
                         "a late day stays late, its time not worked in the title")
        self.assertEqual([cell['motammem'] for cell in cells], [0, 40, 90, 0, 0])
        self.assertEqual(cells[0]['late'], 25)
        self.assertIn("10 min not worked", cells[0]['title'])
        self.assertIn("40 min not worked", cells[1]['title'])
        self.assertEqual(cells[4]['late'], 30)
        self.assertIn("not charged: the full day was worked", cells[4]['title'])
        self.assertEqual(board['totals']['motammem'], 2)
        self.assertEqual(row['kept'], 20, "one kept of five: neither «المتمم» nor a late day "
                                          "the full day made up is kept")

    def test_the_map_stays_flat_with_more_people(self):
        self._person("Map One")
        Map = self.env['retail.attendance.month.map']
        show = lambda: Map.retail_month_map(self.branch.id,
                                                fields.Date.to_string(self.date_from))
        show()
        one = self._queries(show)
        for n in range(4):
            self._person("Map More %s" % n)
        self.assertEqual(self._queries(show), one)


@tagged('post_install', '-at_install')
class TestMonthMapPerson(RetailAttendanceCase):
    """What a press on the map opens: one person's month in one read."""

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Person Map Branch", parent_id=root.id)
        self.employee = self._employee("Pressed Person", department_id=self.branch.id)
        self.Map = self.env['retail.attendance.month.map']
        self.day = date(2026, 11, 2)

    def _day(self, offset=0, **values):
        return self.env['retail.attendance.day'].sudo().create({
            'employee_id': self.employee.id, 'date': fields.Date.add(self.day, days=offset),
            **values})

    def _open(self, user=None):
        return self.Map.with_user(user or self.env.user).retail_month_person(
            self.employee.id, '2026-11-02')

    def _late(self, offset, **values):
        return self._day(offset, state='deduction', late_minutes=50, excess_minutes=50,
                         late_arrival=True, grace_minutes_applied=15, violation_sequence=2,
                         deduction_step='quarter', deduction_days=0.25,
                         permission_refusal='no_balance', **values)

    def test_a_day_tells_what_happened_and_how_its_deduction_was_reached(self):
        self._day(0, state='permission', permission_used=True, late_minutes=30,
                  excess_minutes=30, late_arrival=True, grace_minutes_applied=15,
                  permission_minutes_charged=30, permission_balance_left=210,
                  permission_balance_applied=240)
        late = self._late(1)
        self._late(2)
        month = self._open()
        self.assertEqual((month['name'], month['branch']), ("Pressed Person", self.branch.name))
        covered, first, second = month['days']
        facts = {fact['label']: fact['value'] for fact in covered['facts']}
        self.assertEqual(facts["Permission balance"], "30 min taken, 210 of 240 min left")
        self.assertEqual(facts["Grace period"], "15 min")
        self.assertEqual((first['step'], first['why']), (late.ladder_step, late.explanation))
        self.assertEqual([day['deducted_so_far'] for day in month['days']], [0.0, 0.25, 0.5])
        self.assertEqual((second['deducted'], month['deducted']), (0.25, 0.5))
        totals = {line['key']: line['value'] for line in month['totals']}
        self.assertEqual((totals['late_days'], totals['deducted']), (3, '0.5'))

    def test_the_decision_of_hr_is_told_beside_the_systems_own_result(self):
        self._day(0, state='ok', hr_decision='present', hr_decision_reason="Terminal was down",
                  hr_decision_by=self.env.user.id, hr_decision_on=fields.Datetime.now(),
                  auto_state='absent', auto_deduction_days=1.5)
        day = self._open()['days'][0]
        self.assertIn("Terminal was down", day['hr'])
        facts = {fact['label']: fact['value'] for fact in day['facts']}
        self.assertEqual(facts["The system's own result"], "Absent, 1.5 day(s) deducted")
        self.assertEqual(facts["Decided by"], self.env.user.name)

    def test_an_early_leave_says_what_it_costs(self):
        self._day(0, state='ok', early_leave_minutes=60, motammem_minutes=60)
        month = self._open()
        self.assertEqual(month['days'][0]['step'], "60 min not worked, deducted by the minute")
        self.assertEqual(month['not_worked'], 60)

    def test_a_month_with_no_day_opens_empty(self):
        month = self._open()
        self.assertEqual((month['days'], month['totals'], month['deducted']), ([], [], 0))

    def test_somebody_who_cannot_read_the_days_gets_none_of_them(self):
        self._late(0)
        month = self._open(self._user_in('ar_hr.group_team_leader', 'map.stranger'))
        self.assertEqual((month['name'], month['days'], month['totals']), ('', [], []))

    def test_a_whole_month_is_read_in_the_queries_of_a_few_days(self):
        self._late(0)
        self._late(1)

        def queries():
            self.env.flush_all()
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            self._open()
            return self.env.cr.sql_log_count - before

        self._open()
        few = queries()
        for offset in range(2, 18):
            self._late(offset)
        self.assertEqual(queries(), few)
