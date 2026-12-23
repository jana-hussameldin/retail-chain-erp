"""The people reports: branch transfers, resignations and their clearance, and the tasks and
directives given in the period -- each counting what it says, and each read by exactly the roles
its own screen lets read it."""
from datetime import date, datetime

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tools import SQL

from .test_reports import ReportFixtures



@tagged('post_install', '-at_install')
class TestPeopleReports(ReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()
        self.ops = self._user_in('ar_hr.group_operations_manager', 'report.ops')
        self.finance = self._user_in('ar_hr.group_finance_manager', 'report.finance')

    def _set_created(self, record, moment):
        # create_date is the ORM's own: a write leaves it alone.
        self.env.flush_all()
        self.env.cr.execute(SQL("UPDATE %s SET create_date = %s WHERE id = %s",
                                SQL.identifier(record._table), moment, record.id))
        record.invalidate_recordset(['create_date'])

    def _rows(self, sheet):
        return {row['name']: dict(row, _group=group['name'])
                for group in sheet['groups'] for row in group['rows']}

    def _prints(self, wizard, title):
        report = self.env.ref(wizard._report_xmlid)
        content, _kind = self.env['ir.actions.report'].with_user(wizard.env.user)._render_qweb_pdf(
            report.report_name, wizard.ids)
        self.assertIn(title, content.decode())
        wizard.output_format = 'xlsx'
        action = wizard.action_print()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn('download=true', action['url'])

    # ------------------------------------------------------------------ transfers

    def _transfers(self):
        Transfer = self.env['retail.employee.transfer'].sudo()
        moved = Transfer.create({
            'employee_id': self.alice.id, 'from_department_id': self.section.id,
            'to_department_id': self.other.id, 'date': date(2026, 8, 10),
            'reason': "Needed there", 'recorded_by_id': self.hr.id, 'applied': True})
        covering = Transfer.create({
            'employee_id': self.carol.id, 'kind': 'cover', 'from_department_id': self.other.id,
            'to_department_id': self.branch.id, 'date': date(2026, 8, 12),
            'date_end': date(2026, 8, 14), 'reason': "Holiday cover",
            'recorded_by_id': self.hr.id})
        Transfer.create({
            'employee_id': self.bob.id, 'from_department_id': self.branch.id,
            'to_department_id': self.other.id, 'date': date(2026, 9, 5),
            'reason': "Next month", 'recorded_by_id': self.hr.id})
        return moved, covering

    def test_transfers_are_grouped_by_the_branch_they_went_to(self):
        self._transfers()

        sheet = self._wizard('retail.report.transfer', self.hr)._sheet_values()

        rows = self._rows(sheet)
        self.assertEqual(set(rows), {self.alice.name, self.carol.name})
        self.assertEqual(rows[self.alice.name]['_group'], self.other.name)
        # From is the branch, not the section inside it.
        self.assertEqual(rows[self.alice.name]['from'], self.branch.name)
        self.assertEqual(rows[self.alice.name]['state'], "Moved")
        self.assertEqual(rows[self.alice.name]['by'], self.hr.name)
        self.assertEqual(rows[self.carol.name]['_group'], self.branch.name)
        self.assertEqual(rows[self.carol.name]['until'], date(2026, 8, 14))
        cards = {card['label']: card['value'] for card in sheet['cards']}
        self.assertEqual((cards['Transfers'], cards['Covers']), (1, 1))

    def test_one_branch_chosen_finds_the_moves_into_it_and_out_of_it(self):
        self._transfers()

        sheet = self._wizard('retail.report.transfer', self.hr,
                             department_ids=[(6, 0, [self.other.id])])._sheet_values()
        self.assertEqual(set(self._rows(sheet)), {self.alice.name, self.carol.name})

        only = self._wizard('retail.report.transfer', self.hr,
                            kind='transfer')._sheet_values()
        self.assertEqual(set(self._rows(only)), {self.alice.name})
        self.assertNotIn('until', [column['key'] for column in only['columns']])

    def test_operations_and_senior_management_print_transfers_hr_alone_may_read(self):
        """The transfer model is HR's to read; the report opens it to the roles that read every
        branch's people, checked first, then read with sudo."""
        self._transfers()
        for user in (self.ops, self.gm, self.viewer):
            sheet = self._wizard('retail.report.transfer', user)._sheet_values()
            self.assertEqual(set(self._rows(sheet)), {self.alice.name, self.carol.name},
                             user.name)

    def test_a_transfer_touches_two_branches_so_no_branch_opens_it(self):
        for user in (self.leader, self.finance):
            with self.assertRaises(AccessError, msg=user.name):
                self._wizard('retail.report.transfer', user)

    def test_the_transfers_report_prints_and_downloads(self):
        self._transfers()
        self._prints(self._wizard('retail.report.transfer', self.hr),
                     "Branch Transfers Report")

    # ------------------------------------------------------------------ resignations

    def _resignation(self, employee, given, last, state, custody=()):
        resignation = self.env['retail.resignation'].with_user(self.hr).create({
            'employee_id': employee.id, 'submitted_on': given, 'last_working_day': last,
            'reason': "Moving away",
            'custody_ids': [(0, 0, {'name': name, 'returned': returned})
                            for name, returned in custody]})
        resignation.sudo().write({'state': state})
        return resignation

    def _resignations(self):
        self._resignation(self.alice, date(2026, 8, 3), date(2026, 8, 25), 'accepted',
                          [("Till key", True), ("Uniform", False)])
        self._resignation(self.carol, date(2026, 8, 6), date(2026, 8, 30), 'cleared',
                          [("Badge", True)])
        self._resignation(self.bob, date(2026, 8, 5), date(2026, 8, 28), 'cancelled')
        self._resignation(self.bob, date(2026, 9, 2), date(2026, 9, 25), 'submitted')

    def test_resignations_list_the_custody_still_out(self):
        self._resignations()

        sheet = self._wizard('retail.report.resignation', self.hr)._sheet_values()

        rows = self._rows(sheet)
        self.assertEqual(set(rows), {self.alice.name, self.carol.name},
                         "a withdrawn one, or one given next month, was counted")
        alice = rows[self.alice.name]
        self.assertEqual((alice['items'], alice['out'], alice['outstanding']),
                         (2, 1, "Uniform"))
        # The 10th after the financial month (21 August - 20 September) of the last day, the 25th of
        # August.
        self.assertEqual(alice['settlement'], date(2026, 10, 10))
        self.assertEqual(alice['_tone'], 'bad', "past the last day with a uniform still out")
        self.assertNotIn('_tone', rows[self.carol.name])
        self.assertEqual((sheet['totals']['items'], sheet['totals']['out']), (3, 1))
        cards = {card['label']: card['value'] for card in sheet['cards']}
        self.assertEqual((cards['Accepted, waiting for clearance'], cards['Cleared']), (1, 1))

    def test_the_resignation_filters(self):
        self._resignations()
        pending = self._wizard('retail.report.resignation', self.hr, status='pending')
        self.assertEqual(set(self._rows(pending._sheet_values())), {self.alice.name})
        every = self._wizard('retail.report.resignation', self.gm, status='all')
        self.assertIn(self.bob.name, self._rows(every._sheet_values()))

    def test_a_resignation_is_a_persons_file_and_no_branch_prints_it(self):
        """Operations prints it as a role given every report
."""
        self.assertTrue(self._wizard('retail.report.resignation', self.ops)._sheet_values())
        for user in (self.leader, self.finance):
            with self.assertRaises(AccessError, msg=user.name):
                self._wizard('retail.report.resignation', user)
        with self.assertRaises(AccessError):
            self.env['retail.report.resignation'].with_user(self.leader)._check_source()

    def test_the_resignations_report_prints_and_downloads(self):
        self._resignations()
        self._prints(self._wizard('retail.report.resignation', self.viewer),
                     "Resignations and Clearance Report")

    # ------------------------------------------------------------------ tasks and directives

    def _person_user(self, employee, login):
        user = self._user_in('base.group_user', login)
        employee.sudo().user_id = user
        return user

    def _task(self, by, to, name, due, state='open', done_on=None, given=datetime(2026, 8, 4, 9)):
        task = self.env['retail.assigned.task'].sudo().create({
            'name': name, 'user_id': to.id, 'assigned_by_id': by.id, 'date_deadline': due})
        if state != 'open':
            task.write({'state': state, 'done_on': done_on})
        self._set_created(task, given)
        return task

    def _directive(self, branch, name, deadline, state='open', given=datetime(2026, 8, 6, 9)):
        directive = self.env['retail.directive'].sudo().create({
            'name': name, 'department_id': branch.id, 'deadline': deadline})
        directive.write({'sender_id': self.gm.id, 'state': state})
        self._set_created(directive, given)
        return directive

    def _work(self):
        alice_user = self._person_user(self.alice, 'report.alice')
        carol_user = self._person_user(self.carol, 'report.carol')
        self._task(self.hr, alice_user, "Count the tills", date(2026, 8, 10))
        self._task(self.gm, carol_user, "Price check", date(2026, 8, 10), 'done',
                   datetime(2026, 8, 8, 12))
        self._task(self.gm, self.leader, "Weekly stock", date(2030, 1, 1))
        self._task(self.gm, carol_user, "Last month's", date(2026, 7, 10),
                   given=datetime(2026, 7, 4, 9))
        self._directive(self.branch, "Clean the cold room", datetime(2026, 8, 15, 18), 'missed')
        self._directive(self.other, "Change the shelf labels", datetime(2030, 1, 1, 18))

    def test_a_task_prints_for_the_one_who_gave_it_and_the_one_given_it(self):
        """ar_hr shows a task to its two people only, the General Manager included; the report
        never reads it wider. Directives are the senders' to read in full."""
        self._work()

        hr = self._rows(self._wizard('retail.report.task', self.hr)._sheet_values())
        gm = self._rows(self._wizard('retail.report.task', self.gm)._sheet_values())

        self.assertEqual(set(hr), {self.alice.user_id.name, self.branch.name, self.other.name})
        self.assertEqual(hr[self.alice.user_id.name]['_group'], self.branch.name)
        self.assertEqual(set(gm), {self.carol.user_id.name, self.leader.name,
                                   self.branch.name, self.other.name})

    def test_late_is_open_past_the_due_day_done_after_it_or_a_directive_missed(self):
        self._work()

        sheet = self._wizard('retail.report.task', self.gm)._sheet_values()

        rows = self._rows(sheet)
        self.assertEqual(rows[self.carol.user_id.name]['late'], "On time")
        self.assertEqual(rows[self.leader.name]['late'], "")
        self.assertEqual(rows[self.branch.name]['late'], "Late")
        self.assertEqual(rows[self.branch.name]['_tone'], 'bad')
        cards = {card['label']: card['value'] for card in sheet['cards']}
        self.assertEqual((cards['Given'], cards['Done'], cards['Late']), (4, 1, 1))
        late = self._wizard('retail.report.task', self.gm, status='late')._sheet_values()
        self.assertEqual(set(self._rows(late)), {self.branch.name})
        hr = self._rows(self._wizard('retail.report.task', self.hr)._sheet_values())
        self.assertEqual(hr[self.alice.user_id.name]['late'], "Late")

    def test_chosen_people_leave_the_directives_out(self):
        self._work()
        sheet = self._wizard('retail.report.task', self.hr,
                             employee_ids=[(6, 0, [self.alice.id])])._sheet_values()
        self.assertEqual(set(self._rows(sheet)), {self.alice.user_id.name})
        directives = self._wizard('retail.report.task', self.gm,
                                  show='directive')._sheet_values()
        self.assertEqual(set(self._rows(directives)), {self.branch.name, self.other.name})

    def test_finance_gives_no_work_and_has_no_tasks_report(self):
        with self.assertRaises(AccessError):
            self._wizard('retail.report.task', self.finance)

    def test_the_tasks_report_prints_and_downloads(self):
        self._work()
        self._prints(self._wizard('retail.report.task', self.gm),
                     "Tasks and Directives Report")
