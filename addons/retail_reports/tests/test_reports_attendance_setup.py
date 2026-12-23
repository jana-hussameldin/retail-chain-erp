"""The attendance set-up reports: the roster counts the days the engine reads and names who has
no schedule, the terminals count what they delivered without archived scans, and the monthly close
says which branch month is closed without ever closing one."""
from datetime import date, datetime
from itertools import count

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from .test_reports import ReportFixtures

_SERIAL = count(1)
SETUP_WIZARDS = ('retail.report.roster', 'retail.report.device',
                 'retail.report.month.close')


@tagged('post_install', '-at_install')
class TestAttendanceSetupReports(ReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()
        self.ops = self._user_in('ar_hr.group_operations_manager', 'report.ops')
        self.finance = self._user_in('ar_hr.group_finance_manager', 'report.finance')

    def _row(self, sheet, name):
        return next(row for group in sheet['groups'] for row in group['rows']
                    if row.get('name') == name)

    def _group(self, sheet, department):
        return next(group for group in sheet['groups'] if group['name'] == department.name)

    # ------------------------------------------------------------------ the roster

    def _shift(self, family):
        return self.env['retail.shift.type'].create({
            'name': "Report %s" % family, 'code': 'REPORT_%s_%s' % (family, next(_SERIAL)),
            'shift_family': family, 'hour_from': 8.0, 'hour_to': 16.0,
            'effective_date': date(2024, 1, 1)})

    def _roster(self):
        # A roster policy of their own: whatever the database's branches inherit, these two are
        # read from the roster alone.
        for branch in (self.branch, self.other):
            self.env['retail.branch.policy'].create(
                {'department_id': branch.id, 'shift_policy': 'roster'})
        morning, evening, night = (self._shift(family)
                                   for family in ('morning', 'evening', 'night'))
        Roster = self.env['retail.shift.roster']
        for day, values in ((3, {'shift_type_id': morning.id}), (4, {'shift_type_id': morning.id}),
                            (5, {'is_rest': True}),
                            (6, {'shift_type_id': evening.id, 'is_temporary': True})):
            Roster.create({'employee_id': self.alice.id, 'date': date(2026, 8, day), **values})
        Roster.create({'employee_id': self.carol.id, 'date': date(2026, 8, 3),
                       'shift_type_id': night.id})

    def test_the_roster_counts_each_day_as_the_engine_reads_it(self):
        self._roster()

        sheet = self._wizard('retail.report.roster', self.hr)._sheet_values()

        alice = self._row(sheet, self.alice.name)
        self.assertEqual((alice['morning'], alice['evening'], alice['scheduled'], alice['rest'],
                          alice['copied']), (2, 1, 3, 1, 1))
        self.assertEqual(alice['unset'], 31 - 4)
        carol = self._row(sheet, self.carol.name)
        self.assertEqual((carol['night'], carol['scheduled'], carol['unset']), (1, 1, 30))
        bob = self._row(sheet, self.bob.name)
        self.assertEqual((bob['scheduled'], bob['rest'], bob['unset']), (0, 0, 31))
        self.assertEqual(bob['_tone'], 'bad', "nobody said anything about him all month")
        # The section's person is printed under the branch, which adds her days up.
        self.assertIn(self.alice.name,
                      {row['name'] for row in self._group(sheet, self.branch)['rows']})
        self.assertEqual(sheet['totals']['scheduled'], 4)
        cards = {card['label']: card['value'] for card in sheet['cards']}
        self.assertEqual(cards['With a schedule'], 2)
        # bob and the manager's own record: nothing on any day.
        self.assertEqual(cards['With no schedule at all'], 2)
        keys = [column['key'] for column in sheet['columns']]
        self.assertEqual([key for key in keys if key in ('morning', 'split', 'evening', 'night',
                                                         'fixed')],
                         ['morning', 'evening', 'night'])

    def test_the_roster_can_list_only_the_people_left_unrostered(self):
        self._roster()
        self.env['retail.shift.roster'].create([
            {'employee_id': self.carol.id, 'date': date(2026, 8, day), 'is_rest': True}
            for day in range(1, 32) if day != 3])

        sheet = self._wizard('retail.report.roster', self.hr,
                             show='unscheduled')._sheet_values()

        self.assertIn(self.bob.name, self._names(sheet))
        self.assertNotIn(self.carol.name, self._names(sheet), "every day of hers is answered")

    def test_finance_does_not_open_the_roster(self):
        # ar_attendance gives finance no access to the roster.
        with self.assertRaises(AccessError):
            self._wizard('retail.report.roster', self.finance)

    # ------------------------------------------------------------------ the terminals

    def _terminals(self):
        Device = self.env['retail.biometric.device']
        here = Device.create({'name': "Report Door", 'department_id': self.section.id,
                              'serial_number': 'REPORTDEV%s' % next(_SERIAL)})
        there = Device.create({'name': "Report Gate", 'department_id': self.other.id,
                               'serial_number': 'REPORTDEV%s' % next(_SERIAL)})
        self.env['retail.device.enrolment'].create(
            {'device_id': here.id, 'device_user_id': '1', 'employee_id': self.alice.id})
        Punch = self.env['retail.attendance.punch']
        for number, moment in (('1', datetime(2026, 8, 3, 6, 0)),
                               ('1', datetime(2026, 8, 3, 14, 0)),
                               ('99', datetime(2026, 8, 4, 6, 0))):
            Punch.create({'device_id': here.id, 'device_user_id': number, 'punch_time': moment})
        # Archived: out of every count (house rule 2).
        Punch.create({'device_id': here.id, 'device_user_id': '1', 'active': False,
                      'punch_time': datetime(2026, 8, 7, 6, 0)})
        return here, there

    def test_terminals_count_the_periods_scans_without_the_archived(self):
        here, there = self._terminals()

        sheet = self._wizard('retail.report.device', self.hr)._sheet_values()

        door = self._row(sheet, here.name)
        self.assertEqual((door['punches'], door['heard'], door['silent'], door['enrolled'],
                          door['unknown']), (3, 2, 29, 1, 1))
        gate = self._row(sheet, there.name)
        self.assertEqual((gate['punches'], gate['heard'], gate['silent']), (0, 0, 31))
        self.assertEqual(gate['seen'], "Never")
        self.assertEqual(gate['_tone'], 'bad')
        self.assertIn(here.name, {row['name'] for row in self._group(sheet, self.branch)['rows']},
                      "a terminal in a section stands in its branch")
        self.assertEqual(sheet['totals']['punches'], 3)

    def test_operations_prints_the_terminals_and_a_team_leader_does_not(self):
        self._terminals()
        sheet = self._wizard('retail.report.device', self.ops)._sheet_values()
        self.assertEqual(sheet['totals']['punches'], 3)
        # ar_attendance gives a team leader no access to the terminals.
        with self.assertRaises(AccessError):
            self._wizard('retail.report.device', self.leader)

    # ------------------------------------------------------------------ the monthly close

    def _closes(self):
        Day = self.env['retail.attendance.day']
        Day.create({'employee_id': self.alice.id, 'date': date(2026, 8, 5), 'state': 'deduction',
                    'deduction_days': 0.25, 'missing_punch': True})
        Day.create({'employee_id': self.bob.id, 'date': date(2026, 8, 6), 'state': 'absent',
                    'deduction_days': 1.5})
        Day.create({'employee_id': self.carol.id, 'date': date(2026, 8, 25),
                    'state': 'deduction', 'deduction_days': 0.5})
        # Closed as the system, as a fixture: the report itself never closes anything.
        Close = self.env['retail.attendance.month.close'].sudo()
        # A copy of production can hold a whole-company close for these months, and a close with no
        # branch covers every branch, this test's own included: the month read "Open" where the test
        # made none. Removed inside the test's transaction.
        Close.search([('date_from', '<=', date(2026, 9, 20)),
                      ('date_to', '>=', date(2026, 7, 21))]).unlink()
        closed = Close.create({'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
                               'department_id': self.branch.id, 'state': 'closed',
                               'closed_by': self.gm.id,
                               'closed_on': datetime(2026, 8, 22, 9, 0),
                               'close_requested_by_id': self.hr.id})
        waiting = Close.create({'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
                                'department_id': self.other.id})
        return closed, waiting

    def _month(self, sheet, department, start):
        return next(row for row in self._group(sheet, department)['rows']
                    if row['month'].startswith(start))

    def test_the_close_says_which_branch_month_is_closed_and_what_it_holds(self):
        self._closes()

        sheet = self._wizard('retail.report.month.close', self.finance)._sheet_values()

        closed = self._month(sheet, self.branch, '2026-07-21')
        self.assertEqual((closed['state'], closed['closed_by'], closed['requested']),
                         ("Closed", self.gm.name, self.hr.name))
        self.assertEqual((closed['people'], closed['days'], closed['deducted'],
                          closed['forgotten']), (2, 2, 1.75, 1))
        self.assertEqual(self._month(sheet, self.branch, '2026-08-21')['state'],
                         "No close prepared")
        self.assertEqual(self._month(sheet, self.other, '2026-08-21')['state'], "Open")
        self.assertEqual(self._month(sheet, self.other, '2026-08-21')['deducted'], 0.5)
        self.assertEqual(self._month(sheet, self.other, '2026-07-21')['_tone'], 'warn',
                         "a month already over and not closed")
        self.assertEqual(sheet['totals']['deducted'], 2.25)

    def test_the_close_report_reads_and_changes_nothing(self):
        closed, waiting = self._closes()
        before = [(close.state, close.closed_by, close.closed_on) for close in closed | waiting]

        wizard = self._wizard('retail.report.month.close', self.hr, show='open')
        sheet = wizard._sheet_values()
        self._html(wizard)

        self.assertEqual([(close.state, close.closed_by, close.closed_on)
                          for close in closed | waiting], before)
        self.assertNotIn("Closed", {row['state'] for group in sheet['groups']
                                    for row in group['rows']})

    def test_the_close_is_not_printed_for_who_cannot_read_it(self):
        # ar_attendance gives a team leader no closes; the operations manager has them as one of the
        # roles given every report.
        with self.assertRaises(AccessError):
            self._wizard('retail.report.month.close', self.leader)
        self.assertTrue(self._wizard('retail.report.month.close', self.ops)._sheet_values())

    # ------------------------------------------------------------------ every one of them

    def test_each_prints_on_the_shared_layout_and_to_excel(self):
        for model in SETUP_WIZARDS:
            wizard = self._wizard(model, self.gm)
            html = self._html(wizard)
            self.assertIn('rc-titlebar', html, model)
            self.assertIn(wizard._sheet_values()['title'], html, model)
            report = self.env.ref(wizard._report_xmlid)
            pdf, _kind = self.env['ir.actions.report'].with_user(self.gm)._render_qweb_pdf(
                report.report_name, wizard.ids)
            self.assertTrue(pdf, model)
            action = self._wizard(model, self.gm, output_format='xlsx').action_print()
            self.assertEqual(action['type'], 'ir.actions.act_url', model)
            self.assertIn('download=true', action['url'], model)

    def test_each_menu_shows_to_its_readers_only(self):
        menus = {'retail_reports.menu_report_roster': {self.hr, self.ops, self.gm,
                                                           self.viewer},
                 'retail_reports.menu_report_device': {self.hr, self.ops, self.gm,
                                                           self.viewer},
                 'retail_reports.menu_report_month_close': {self.hr, self.ops, self.finance,
                                                                self.gm, self.viewer}}
        everybody = {self.hr, self.ops, self.gm, self.viewer, self.leader, self.finance}
        for xmlid, readers in menus.items():
            menu = self.env.ref(xmlid)
            for user in everybody:
                visible = menu.id in self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
                self.assertEqual(visible, user in readers, (xmlid, user.name))
                if visible:
                    wizard = self._wizard(menu.action.res_model, user)
                    self.assertTrue(wizard._sheet_values()['title'], (xmlid, user.name))

    def test_a_wizard_is_read_only_by_the_person_who_made_it(self):
        for model in SETUP_WIZARDS:
            wizard = self._wizard(model, self.hr)
            with self.assertRaises(AccessError, msg=model):
                wizard.with_user(self.gm).read(['date_from'])

    def test_the_close_report_counts_the_final_figure_a_waiver_takes_off(self):
        """The printed close reads what the close itself and the payslip read: a deduction HR
        waived costs nothing."""
        self._closes()
        carol = self.env['retail.attendance.day'].search(
            [('employee_id', '=', self.carol.id), ('date', '=', date(2026, 8, 25))])
        self.env['retail.deduction.waiver'].create(
            {'day_id': carol.id, 'reason': "The whole shift was worked."})

        sheet = self._wizard('retail.report.month.close', self.finance)._sheet_values()

        self.assertEqual(self._month(sheet, self.other, '2026-08-21')['deducted'], 0.0)
        self.assertEqual(sheet['totals']['deducted'], 1.75)
