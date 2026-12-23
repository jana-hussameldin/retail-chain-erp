"""The resignation's steps belong to their buttons, and HR's to HR.

None of the five HR officers could clear one (only the administrator holds hr.group_hr_manager),
and the person was judged absent from the last day until the
clearance, which waits on the custody. Also here: the guarded-state mixin the resignation is the
first user of, the employment window, and the hiring-documents alert that came back daily."""
from datetime import date
from itertools import count
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestResignationSecurity(TransactionCase):

    def setUp(self):
        super().setUp()
        n = next(_SERIAL)
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.branch = Department.create({'name': "Resign Branch A %s" % n, 'parent_id': root.id})
        self.other = Department.create({'name': "Resign Branch B %s" % n, 'parent_id': root.id})
        self.leader = new_test_user(self.env, login='rc_resign_leader_%s' % n,
                                    groups='base.group_user,ar_hr.group_team_leader')
        # English named: a user without a language is written to in Arabic wherever Arabic is installed.
        self.hr = new_test_user(self.env, login='rc_resign_hr_%s' % n, lang='en_US',
                                groups='base.group_user,hr.group_hr_user')
        self.employee = self._employee("Resign Leaver %s" % n, self.branch)
        self.employee.version_id.contract_date_start = date(2026, 1, 1)
        self.stranger = self._employee("Resign Other %s" % n, self.other)

    def _employee(self, name, department, **values):
        return self.env['hr.employee'].create({
            'name': name, 'department_id': department.id, 'private_phone': '01012345678',
            'identification_id': '29701039%06d' % next(_SERIAL), 'hire_date': date(2026, 1, 1),
            **values})

    def _resignation(self, employee=None, **values):
        return self.env['retail.resignation'].create({
            'employee_id': (employee or self.employee).id, 'submitted_on': date(2026, 9, 1),
            'last_working_day': date(2026, 9, 30), 'reason': "Moving to another city.",
            **values})

    # ------------------------------------------------------------------ the guarded state

    def test_nobody_sets_the_state_directly(self):
        record = self._resignation()
        with self.assertRaises(UserError):
            record.with_user(self.hr).write({'state': 'cleared'})
        self.assertEqual(record.state, 'draft')

    def test_a_resignation_cannot_be_created_already_decided(self):
        Resignation = self.env['retail.resignation'].with_user(self.hr)
        values = {'employee_id': self.employee.id, 'submitted_on': date(2026, 9, 1),
                  'last_working_day': date(2026, 9, 30), 'reason': "x"}
        with self.assertRaises(UserError):
            Resignation.create(dict(values, state='accepted'))
        record = Resignation.with_context(default_state='accepted').create(values)
        self.assertEqual(record.state, 'draft', "a default_ key in the context sets nothing")
        self.assertEqual(Resignation.create(dict(values, state='draft')).state, 'draft')

    def test_resignations_and_custody_are_hrs_alone(self):
        record = self._resignation(custody_ids=[(0, 0, {'name': "Till key"})])
        for target in (record, record.custody_ids):
            for operation in ('read', 'write', 'create', 'unlink'):
                self.assertFalse(target.with_user(self.leader).has_access(operation),
                                 "%s %s" % (target._name, operation))

    def test_submitting_asks_hr(self):
        record = self._resignation()
        record.with_user(self.hr).action_submit()
        self.assertEqual(record.state, 'submitted')
        self.assertIn(self.hr, record.activity_ids.user_id)

    # ------------------------------------------------------------------ HR clears, any officer

    def test_an_hr_officer_clears(self):
        record = self._resignation(custody_ids=[(0, 0, {'name': "Till key"})])
        record.action_submit()
        record.with_user(self.hr).action_accept()
        record.custody_ids.with_user(self.hr).write({'returned': True})
        record.with_user(self.hr).action_clear()
        self.assertEqual(record.state, 'cleared')
        self.assertEqual(record.cleared_by, self.hr)
        self.assertFalse(self.employee.active)

    # ------------------------------------------------------------------ the last day on file

    def test_accepting_writes_the_last_day_without_archiving(self):
        record = self._resignation()
        record.action_submit()
        record.with_user(self.hr).action_accept()
        self.assertTrue(self.employee.active)
        self.assertEqual(self.employee.departure_date, date(2026, 9, 30))
        self.assertEqual(self.employee.version_id.contract_date_end, date(2026, 9, 30))
        self.assertFalse(self.employee._retail_employed_on(date(2026, 10, 1)))
        self.assertTrue(self.employee._retail_employed_on(date(2026, 9, 30)))

    def test_hr_moving_the_last_day_moves_the_file(self):
        record = self._resignation()
        record.action_submit()
        record.with_user(self.hr).action_accept()
        record.with_user(self.hr).write({'last_working_day': date(2026, 10, 15)})
        self.assertEqual(self.employee.departure_date, date(2026, 10, 15))
        self.assertEqual(self.employee.version_id.contract_date_end, date(2026, 10, 15))

    def test_withdrawing_an_accepted_resignation_reopens_the_file(self):
        record = self._resignation()
        record.action_submit()
        record.with_user(self.hr).action_accept()
        record.with_user(self.hr).action_cancel()
        self.assertEqual(record.state, 'cancelled')
        self.assertFalse(self.employee.departure_date)
        self.assertFalse(self.employee.version_id.contract_date_end)

    def test_the_accept_calls_the_attendance_side(self):
        record = self._resignation()
        record.action_submit()
        Employee = type(self.env['hr.employee'])
        with patch.object(Employee, '_retail_leave_attendance', autospec=True,
                          return_value=True) as leave:
            record.with_user(self.hr).action_accept()
        self.assertTrue(leave.called)

    # ------------------------------------------------------------------ custody

    # ------------------------------------------------------------------ the employment window

    def test_the_window_is_the_later_start_and_the_earlier_end(self):
        employee = self._employee("Window Person", self.branch, hire_date=date(2026, 1, 10))
        employee.version_id.write({'contract_date_start': date(2026, 2, 1),
                                   'contract_date_end': date(2026, 12, 31)})
        employee.departure_date = date(2026, 9, 30)
        self.assertEqual(employee._retail_employment_window(),
                         (date(2026, 2, 1), date(2026, 9, 30)))
        self.assertFalse(employee._retail_employed_on(date(2026, 1, 20)))
        self.assertTrue(employee._retail_employed_on(date(2026, 2, 1)))
        self.assertFalse(employee._retail_employed_on(date(2026, 10, 1)))

    def test_an_open_window(self):
        employee = self._employee("Open Window", self.branch, hire_date=False)
        employee.version_id.contract_date_start = False
        self.assertEqual(employee._retail_employment_window(), (False, False))
        self.assertTrue(employee._retail_employed_on(date(2030, 1, 1)))

    # ------------------------------------------------------------------ the documents alert

    def _alerts(self, employee):
        return employee.activity_ids.filtered(lambda a: 'clause 3' in (a.summary or ''))

    def test_people_hired_before_the_regulation_are_not_alerted(self):
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 10, 6)):
            self.env['hr.employee']._cron_retail_employment_alerts()
        self.assertFalse(self._alerts(self.employee))

    def test_a_done_alert_does_not_come_back(self):
        hire = self._employee("Resign New Hire", self.branch, hire_date=date(2026, 10, 1))
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 11, 5)):
            self.env['hr.employee']._cron_retail_employment_alerts()
        alerts = self._alerts(hire)
        self.assertIn(self.hr, alerts.user_id)
        alerts.action_feedback(feedback="Chased")
        self.assertFalse(self._alerts(hire))
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 11, 6)):
            self.env['hr.employee']._cron_retail_employment_alerts()
        self.assertFalse(self._alerts(hire), "marked done stays done")
