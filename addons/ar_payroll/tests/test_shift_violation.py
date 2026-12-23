"""the owner, general management, operations and HR book a violation to the
branch's shift supervisor of the moment; it goes to HR like any other, and the supervisor is told
who sent it."""
from datetime import date, datetime
from itertools import count

from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestShiftViolation(TransactionCase):

    def setUp(self):
        super().setUp()
        self.branch = self.env['hr.department'].create({
            'name': "Shift Violation Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.manager = self._employee("Day Manager")
        self.branch.manager_id = self.manager
        self.night = self._employee("Night Manager")
        self.night.user_id = self._user_in('base.group_user', 'shiftviol.night')
        self.night_shift = self.env['retail.shift.type'].create({
            'name': 'SV night', 'code': 'SV_NIGHT_%s' % self.branch.id,
            'shift_family': 'evening', 'hour_from': 17.0, 'hour_to': 2.0,
            'effective_date': '2024-01-01'})
        self.env['retail.shift.roster']._write_days(
            self.night, [(date(2025, 1, 11), self.night_shift, False)], supervisors=self.night)
        self.ops = self._user_in('ar_hr.group_operations_manager', 'shiftviol.ops')

    def _employee(self, name):
        n = next(_SERIAL)
        return self.env['hr.employee'].create({
            'name': "%s %s" % (name, n), 'department_id': self.branch.id,
            'private_phone': '01012345678', 'identification_id': '29901029%06d' % n})

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': "%s.%s" % (login, next(_SERIAL)),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])]})

    def _wizard(self, user, when):
        return self.env['retail.shift.violation.wizard'].with_user(user).create({
            'branch_id': self.branch.id, 'incident_at': when, 'violation_type': 'workplace',
            'description': "The branch was left without anyone at the cash desks."})

    def test_operations_books_it_to_the_night_manager_and_hr_decides(self):
        wizard = self._wizard(self.ops, datetime(2025, 1, 11, 22, 0))   # 00:00 Cairo
        self.assertEqual(wizard.supervisor_id, self.night)

        action = wizard.action_record()

        violation = self.env['retail.violation'].browse(action['res_id'])
        self.assertEqual(violation.employee_id, self.night)
        self.assertEqual(violation.state, 'to_approve')
        self.assertEqual(violation.recorded_by, self.ops)
        self.assertEqual(violation.date, date(2025, 1, 12))
        told = violation.message_ids.filtered(
            lambda m: self.night.user_id.partner_id in m.partner_ids)
        self.assertEqual(told.author_id, self.ops.partner_id)
        # operations reads what it recorded
        self.assertTrue(violation.with_user(self.ops).read(['state']))

    def test_no_one_marked_falls_to_the_branch_manager(self):
        wizard = self._wizard(self.ops, datetime(2025, 1, 11, 8, 0))   # 10:00, nobody marked

        self.assertEqual(wizard.supervisor_id, self.manager)

    def test_a_team_leader_cannot_book_one(self):
        branch_user = self._user_in('ar_hr.group_team_leader', 'shiftviol.bm')

        with self.assertRaises(Exception):
            self._wizard(branch_user, datetime(2025, 1, 11, 22, 0)).action_record()
        self.assertFalse(self.env['retail.violation'].search(
            [('shift_branch_id', '=', self.branch.id)]))
