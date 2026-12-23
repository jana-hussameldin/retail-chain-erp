"""The attendance requests a branch runs on -- permissions, official errands, runs of absence --
each counted as it says, and opened by nobody beyond the source's own readers."""
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from .test_reports import ReportFixtures

PERMISSION = 'retail.report.permission'
MISSION = 'retail.report.mission'
STREAK = 'retail.report.absence.streak'


@tagged('post_install', '-at_install')
class TestAttendanceRequestReports(ReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()
        self.alice.identification_id = '29801029999901'

    def _permission(self, employee, day, kind='late', minutes=30, state='approved'):
        permission = self.env['retail.attendance.permission'].create({
            'employee_id': employee.id, 'date': day, 'kind': kind, 'minutes': minutes,
            'reason': "Traffic on the ring road."})
        if state != 'approved':
            permission.write({'state': state, 'refusal_reason': "Recorded by mistake."})
        return permission

    def _mission(self, employee, first, last, extent='full', half=False, state='recorded'):
        mission = self.env['retail.attendance.mission'].create({
            'employee_id': employee.id, 'date_from': first, 'date_to': last,
            'mission_type': extent, 'half_period': half, 'destination': "Head office",
            'reason': "Stocktaking."})
        if state != 'recorded':
            mission.write({'state': state})
        return mission

    def _streak(self, employee, first, last, days, state='open'):
        return self.env['retail.absence.streak'].create({
            'employee_id': employee.id, 'date_from': first, 'date_to': last,
            'day_count': days, 'state': state})

    def _row(self, sheet, name):
        return next(row for group in sheet['groups'] for row in group['rows']
                    if row['name'] == name)

    def _cards(self, sheet):
        return {card['label']: card['value'] for card in sheet['cards']}

    def _xlsx_url(self, model, user):
        action = self._wizard(model, user, output_format='xlsx').action_print()
        self.assertEqual(action['type'], 'ir.actions.act_url', model)
        self.assertIn('download=true', action['url'], model)

    # ------------------------------------------------------------------ permissions

    def test_permissions_are_counted_by_kind_and_minutes(self):
        self._permission(self.alice, date(2026, 8, 10), minutes=30)
        self._permission(self.bob, date(2026, 8, 11), kind='early', minutes=90)
        self._permission(self.carol, date(2026, 8, 12), kind='both', minutes=0)
        self._permission(self.bob, date(2026, 8, 13), state='refused')
        self._permission(self.alice, date(2026, 9, 2))

        sheet = self._wizard(PERMISSION, self.hr)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name, self.bob.name, self.carol.name})
        self.assertEqual(sum(len(group['rows']) for group in sheet['groups']), 3,
                         "a refused permission and one outside the period were counted")
        self.assertEqual(sheet['totals']['minutes'], 120)
        self.assertEqual(self._cards(sheet), {'Permissions': 3, 'Hours asked for': '2',
                                              'Arriving late': 1, 'Leaving early': 1, 'Both': 1})
        branch = next(group for group in sheet['groups'] if group['name'] == self.branch.name)
        self.assertEqual(branch['subtotal']['minutes'], 120, "a section is not a branch")
        self.assertEqual(self._row(sheet, self.bob.name)['kind'], 'Leaving early')

        every = self._wizard(PERMISSION, self.hr, status='all')._sheet_values()
        self.assertEqual(sum(len(group['rows']) for group in every['groups']), 4)
        early = self._wizard(PERMISSION, self.hr, kind='early')._sheet_values()
        self.assertEqual(self._names(early), {self.bob.name})

    def test_the_general_manager_and_operations_print_every_branchs_permissions(self):
        self._permission(self.alice, date(2026, 8, 10))
        self._permission(self.carol, date(2026, 8, 12))
        ops = self._user_in('ar_hr.group_operations_manager', 'report.ops')
        for user in (self.gm, self.viewer, ops):
            sheet = self._wizard(PERMISSION, user)._sheet_values()
            self.assertEqual(self._names(sheet), {self.alice.name, self.carol.name}, user.name)

    # ------------------------------------------------------------------ official errands

    def test_errands_count_their_days_inside_the_period(self):
        self._mission(self.alice, date(2026, 8, 10), date(2026, 8, 12))
        self._mission(self.bob, date(2026, 8, 14), date(2026, 8, 14), 'half', 'first_half')
        self._mission(self.carol, date(2026, 8, 30), date(2026, 9, 3))
        self._mission(self.alice, date(2026, 8, 20), date(2026, 8, 20), state='cancelled')

        sheet = self._wizard(MISSION, self.hr)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name, self.bob.name, self.carol.name})
        self.assertEqual(self._row(sheet, self.carol.name)['days'], 2,
                         "only the 30th and the 31st are August's")
        self.assertEqual(self._row(sheet, self.bob.name)['extent'], "Half day, first half")
        self.assertEqual(sheet['totals']['days'], 5.5)
        self.assertEqual(self._cards(sheet), {'Errands': 3, 'Employees': 3,
                                              'Days on errand': '5.5', 'Half-day errands': 1})

        every = self._wizard(MISSION, self.hr, status='all')._sheet_values()
        self.assertEqual(sum(len(group['rows']) for group in every['groups']), 4)
        halves = self._wizard(MISSION, self.hr, extent='half')._sheet_values()
        self.assertEqual(self._names(halves), {self.bob.name})

    # ------------------------------------------------------------------ consecutive absence

    def test_runs_overlapping_the_period_are_listed_with_their_decision(self):
        self._streak(self.alice, date(2026, 8, 3), date(2026, 8, 6), 4)
        self._streak(self.bob, date(2026, 7, 28), date(2026, 8, 2), 5, state='left')
        self._streak(self.carol, date(2026, 8, 10), date(2026, 8, 12), 3, state='mission')
        self._streak(self.bob, date(2026, 9, 5), date(2026, 9, 8), 4)

        sheet = self._wizard(STREAK, self.hr)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name, self.bob.name, self.carol.name})
        self.assertEqual(sheet['totals']['days'], 12, "a run is counted whole")
        self.assertEqual(self._row(sheet, self.bob.name)['decision'], "Left the job")
        self.assertEqual(self._cards(sheet), {'Runs of absence': 3, 'Employees': 3,
                                              'Working days absent': 12, 'Still to decide': 1})
        still = self._wizard(STREAK, self.hr, decision='open')._sheet_values()
        self.assertEqual(self._names(still), {self.alice.name})
        decided = self._wizard(STREAK, self.hr, decision='decided')._sheet_values()
        self.assertEqual(self._names(decided), {self.bob.name, self.carol.name})

    def test_only_the_runs_readers_open_the_consecutive_absence_report(self):
        """ar_leave gives the runs to HR; the report adds the roles given every report and nobody else."""
        ops = self._user_in('ar_hr.group_operations_manager', 'report.ops')
        for user in (self.gm, ops):
            self.assertTrue(self._wizard(STREAK, user)._sheet_values()['title'], user.name)
        with self.assertRaises(AccessError):
            self._wizard(STREAK, self.viewer)

    # ------------------------------------------------------------------ all three

    def test_the_roles_without_the_attendance_are_refused(self):
        refused = [self._user_in('base.group_user', 'report.plain'), self.leader,
                   self._user_in('ar_hr.group_finance_manager', 'report.fin'),
                   self._user_in('ar_payroll.group_branch_accountant', 'report.acc')]
        for model in (PERMISSION, MISSION, STREAK):
            for user in refused:
                with self.assertRaises(AccessError, msg=(model, user.name)):
                    self._wizard(model, user)

    def test_each_prints_as_pdf_and_downloads_as_excel(self):
        self._permission(self.alice, date(2026, 8, 10))
        self._mission(self.alice, date(2026, 8, 11), date(2026, 8, 11))
        self._streak(self.alice, date(2026, 8, 3), date(2026, 8, 6), 4)
        for model, title in ((PERMISSION, 'Permissions Report'),
                             (MISSION, 'Official Errands Report'),
                             (STREAK, 'Consecutive Absence Report')):
            wizard = self._wizard(model, self.hr)
            self.assertEqual(wizard.action_print()['report_type'], 'qweb-pdf', model)
            report = self.env.ref(wizard._report_xmlid)
            pdf, _kind = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_pdf(
                report.report_name, wizard.ids)
            self.assertTrue(pdf, model)
            html = self._html(wizard)
            self.assertIn(title, html, model)
            self.assertIn(self.alice.name, html, model)
            self.assertIn('Printed by', html, model)
            self._xlsx_url(model, self.hr)

    def test_the_administrator_opens_all_three(self):
        admin = self.env.ref('base.user_admin')
        for model in (PERMISSION, MISSION, STREAK):
            self.assertTrue(self._wizard(model, admin)._sheet_values()['title'], model)

    def test_the_menus_follow_the_access_lines(self):
        menus = {self.env.ref('retail_reports.%s' % name).id: name for name in (
            'menu_report_permission', 'menu_report_mission', 'menu_report_absence_streak')}
        expected = {
            self.leader: set(), self.hr: set(menus.values()),
            self.gm: set(menus.values()),
            self.viewer: {'menu_report_permission', 'menu_report_mission'},
            self._user_in('ar_payroll.group_branch_accountant', 'report.acc'): set(),
            self._user_in('ar_hr.group_finance_manager', 'report.fin'): set(),
        }
        for user, names in expected.items():
            visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
            self.assertEqual({menus[i] for i in visible if i in menus}, names, user.name)

    def test_a_wizard_is_read_only_by_the_person_who_made_it(self):
        for model in (PERMISSION, MISSION, STREAK):
            wizard = self._wizard(model, self.hr)
            with self.assertRaises(AccessError, msg=model):
                wizard.with_user(self.gm).read(['date_from'])
