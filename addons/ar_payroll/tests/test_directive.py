"""the management sends a branch a directive with a deadline; not done in time,
it is a violation on whoever was running the branch, and HR decides it."""
from datetime import date, datetime
from itertools import count
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestDirective(TransactionCase):

    def setUp(self):
        super().setUp()
        Department = self.env['hr.department']
        root = self.env.ref('ar_hr.branches_department')
        self.branch = Department.create({'name': "Directive Branch", 'parent_id': root.id})
        self.manager = self._employee("Day Manager", self.branch)
        self.manager.user_id = self._user_in('ar_hr.group_team_leader', 'directive.leader')
        self.branch.manager_id = self.manager
        self.night = self._employee("Night Manager", self.branch)
        night_shift = self.env['retail.shift.type'].create({
            'name': 'DIR night', 'code': 'DIR_NIGHT_%s' % self.branch.id,
            'shift_family': 'evening', 'hour_from': 17.0, 'hour_to': 2.0,
            'effective_date': '2024-01-01'})
        self.env['retail.shift.roster']._write_days(
            self.night, [(date(2025, 1, 11), night_shift, False)], supervisors=self.night)
        self.ops = self._user_in('ar_hr.group_operations_manager', 'directive.ops')
        self.hr = self._user_in('hr.group_hr_user', 'directive.hr')

    def _employee(self, name, branch):
        n = next(_SERIAL)
        return self.env['hr.employee'].create({
            'name': "%s %s" % (name, n), 'department_id': branch.id,
            'private_phone': '01012345678', 'identification_id': '29902039%06d' % n})

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': "%s.%s" % (login, next(_SERIAL)),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])]})

    def _send(self, deadline, **values):
        return self.env['retail.directive'].with_user(self.ops).create(dict({
            'name': "Clean the fridges", 'department_id': self.branch.id,
            'deadline': deadline}, **values))

    def _run_cron(self, now):
        with patch('odoo.fields.Datetime.now', return_value=now):
            self.env['retail.directive']._cron_directive_deadlines()

    def test_missed_at_night_is_a_violation_on_the_night_manager(self):
        directive = self._send(datetime(2025, 1, 11, 22, 0))   # 00:00 Cairo, the night shift

        self._run_cron(datetime(2025, 1, 11, 22, 5))

        self.assertEqual(directive.state, 'missed')
        violation = directive.violation_id
        self.assertEqual(violation.employee_id, self.night)
        self.assertEqual(violation.violation_type, 'task')
        self.assertEqual(violation.state, 'to_approve')
        self.assertEqual(violation.recorded_by, self.ops)
        self.assertEqual(directive.responsible_id, self.night)

    def test_missed_by_day_falls_to_the_branch_manager(self):
        directive = self._send(datetime(2025, 1, 11, 8, 0))   # 10:00 Cairo, nobody marked

        self._run_cron(datetime(2025, 1, 11, 9, 0))

        self.assertEqual(directive.violation_id.employee_id, self.manager)

    def test_done_in_time_costs_nothing(self):
        directive = self._send(datetime(2025, 1, 11, 22, 0))

        directive.with_user(self.hr).write({'done_note': "Done, photos sent."})
        directive.with_user(self.hr).action_done()
        self._run_cron(datetime(2025, 1, 11, 22, 5))

        self.assertEqual(directive.state, 'done')
        self.assertFalse(directive.violation_id)

    def test_without_penalty_only_marks_it_missed(self):
        directive = self._send(datetime(2025, 1, 11, 22, 0), penalize=False)

        self._run_cron(datetime(2025, 1, 11, 22, 5))

        self.assertEqual(directive.state, 'missed')
        self.assertFalse(directive.violation_id)

    def test_not_yet_due_stays_open(self):
        directive = self._send(datetime(2025, 1, 11, 22, 0))

        self._run_cron(datetime(2025, 1, 11, 21, 0))

        self.assertEqual(directive.state, 'open')

    def test_senior_management_that_only_watches_still_sends_one(self):
        # The CCO reads everything and approves nothing, but directives to a branch are his to give.
        cco = self._user_in('ar_hr.group_executive_viewer', 'directive.cco')
        directive = self.env['retail.directive'].with_user(cco).create({
            'name': "Check the cold room", 'department_id': self.branch.id,
            'deadline': datetime(2025, 1, 11, 12, 0)})
        self.assertEqual(directive.sender_id, cco)
        directive.with_user(cco).action_cancel()
        self.assertEqual(directive.state, 'cancelled')

    def test_whoever_runs_the_branch_has_no_part_in_it(self):
        """The branch has no account: a login its manager holds for something else neither reads
        a directive, nor sends one, nor marks one done."""
        directive = self._send(datetime(2025, 1, 11, 22, 0))
        Directive = self.env['retail.directive'].with_user(self.manager.user_id)
        self.assertFalse(Directive.has_access('read'))
        with self.assertRaises(UserError):
            Directive.create({'name': "x", 'department_id': self.branch.id,
                              'deadline': datetime(2025, 1, 11, 22, 0)})
        with self.assertRaises(UserError):
            directive.with_user(self.manager.user_id).write({'name': "Nothing to do"})

    def test_hr_is_told_and_finds_it_in_its_tasks(self):
        Board = type(self.env['retail.task.board'])
        told = []
        with patch.object(Board, '_retail_chat',
                          lambda board, user, body, **kw: told.append((user, str(body)))):
            self._send(datetime(2025, 1, 11, 22, 0))
        mine = [body for user, body in told if user == self.hr]
        self.assertEqual(len(mine), 1)
        self.assertIn(self.ops.name, mine[0])
        self.assertIn(self.branch.name, mine[0])
        tasks = self.env['retail.task.board'].with_user(self.hr).fetch_tasks()
        self.assertTrue([t for t in tasks if t['key'] == 'directives_open' and t['count']])
